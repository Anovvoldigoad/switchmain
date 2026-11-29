"""Resume only pinned FileLoad state-budget windows and trace their recorded edges.

The analyzer is read-only. It keeps the 0x100-byte window fixed, caps each
resume at 4096 states, merges only identical register/provenance states, and
never follows calls or claims exhaustive branch-path witnesses.
"""
import argparse
import hashlib
import json
import re
import struct
from collections import Counter
from pathlib import Path

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_budget_loop_edge_generation import trace_edge_generation
from .native_fileload_next_hop import build_pointer_cells
from .native_fileload_table_cfg import (
    TABLE_END,
    TABLE_START,
    _bounded_branch_state_slice,
    _read_image,
)

ORIGINAL_MAIN_BYTES = 27701509
EDGEGEN_REPORT_BYTES = 4949370
EDGEGEN_REPORT_SHA256 = "df69102f2c7a57fb162e28c91db4f673bf4e8b900deb6368710d8736c90043f2"
TABLE_REPORT_BYTES = 202329303
TABLE_REPORT_SHA256 = "ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836"
EDGEGEN_RUN_ID = 46232444664
EDGEGEN_HEAD = "fa7d731c393f989e671ad79fdb4f7547b11a83d1"
TABLE_RUN_ID = 46212118154
TABLE_HEAD = "93cb4efe8185d1d526d8c07d8f3f8d5540be24b0"
POINTER_PAGE = 0x2143000
WINDOW_BYTES = 0x100
PARENT_STATE_BUDGET = 256
MAX_RESUME_STATES = 4096
EXPECTED_BUDGET_WINDOWS = 19
EXPECTED_NEXT_EDGES = 39
EXPECTED_ROOT_SITES = {"0xc14000", "0xcd6574"}


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be hexadecimal text")
    try:
        parsed = int(value, 16)
    except ValueError as error:
        raise ValueError(label + " is not valid hexadecimal text") from error
    if parsed < 0:
        raise ValueError(label + " must be non-negative")
    return parsed


def _address_in_text(value, label, text_size):
    address = _parse_hex(value, label)
    if (address & 3) or address + 4 > text_size:
        raise ValueError(label + " is unaligned or outside original AArch64 text")
    return address


def _digest(value, label):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError(label + " must be a lowercase SHA-256 digest")
    return value


def _load_exact_json(raw, expected_bytes, expected_sha256, label):
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError(label + " must be bytes-like")
    data = bytes(raw)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != expected_bytes or digest != expected_sha256:
        raise ValueError(label + " SHA256/size mismatch")
    try:
        return json.loads(data), digest
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(label + " is not valid JSON") from error


def _validate_ancestor_rows(ancestors, root_sites, text_size):
    if not isinstance(ancestors, list) or not ancestors:
        raise ValueError("Budget-window lineage is missing")
    found = set()
    for row in ancestors:
        if not isinstance(row, dict):
            raise ValueError("Budget-window ancestor row is malformed")
        site = row.get("parent_reference_site")
        if site not in EXPECTED_ROOT_SITES:
            raise ValueError("Budget-window ancestor is outside the pinned root set")
        _parse_hex(site, "Ancestor reference site")
        if (_parse_hex(row.get("parent_target_page"), "Ancestor target page")
                != POINTER_PAGE):
            raise ValueError("Budget-window ancestor page changed")
        if (row.get("parent_reachable_state_count") != 4096
                or row.get("parent_state_budget_exceeded") is not True
                or row.get("parent_slice_complete") is not False):
            raise ValueError("Incomplete 4096-state root lineage was not preserved")
        if not isinstance(row.get("kind"), str):
            raise ValueError("Ancestor edge kind is malformed")
        _address_in_text(row.get("from"), "Ancestor edge source", text_size)
        _address_in_text(row.get("target"), "Ancestor edge target", text_size)
        found.add(site)
    if not isinstance(root_sites, list) or set(root_sites) != found:
        raise ValueError("Budget-window root-site summary differs from its lineage")
    return sorted(found, key=lambda value: int(value, 16))


def resume_budget_exhausted_slices(text, stateful_slices, pointer_cells,
                                   max_states=MAX_RESUME_STATES):
    """Resume only the parent windows that actually exhausted their 256-state cap."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(stateful_slices, list) or not stateful_slices:
        raise ValueError("Parent stateful slices must be a non-empty list")
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states <= PARENT_STATE_BUDGET
            or max_states > MAX_RESUME_STATES):
        raise ValueError("Resume budget must be within 257..4096")

    text_size = len(text)
    selected = []
    signatures = set()
    for row in stateful_slices:
        if not isinstance(row, dict) or not isinstance(row.get("slice"), dict):
            raise ValueError("Parent stateful slice is malformed")
        parent_slice = row["slice"]
        if parent_slice.get("instruction_budget_exceeded") is not True:
            continue
        if parent_slice.get("bounded_slice_complete") is not False:
            raise ValueError("Budget-exhausted parent was marked complete")
        if parent_slice.get("reachable_state_count") != PARENT_STATE_BUDGET:
            raise ValueError("Parent did not exhaust the pinned 256-state cap")
        target = _address_in_text(row.get("target"), "Budget-window target", text_size)
        if parent_slice.get("site") != hex(target):
            raise ValueError("Budget-window site differs from its target")
        expected_end = min(text_size, target + WINDOW_BYTES)
        if parent_slice.get("window_end_exclusive") != hex(expected_end):
            raise ValueError("Budget-window extent differs from the fixed 0x100-byte window")
        _digest(parent_slice.get("window_sha256"), "Parent window hash")
        _digest(parent_slice.get("seed_state_sha256"), "Parent seed-state hash")
        signature = _digest(row.get("source_signature_sha256"), "Parent source signature")
        branch_sites = row.get("branch_sites")
        if (not isinstance(branch_sites, list)
                or any(not isinstance(site, str) for site in branch_sites)):
            raise ValueError("Budget-window parent branch path is malformed")
        for site in branch_sites:
            _address_in_text(site, "Budget-window parent branch site", text_size)
        known = row.get("register_state")
        if not isinstance(known, dict):
            raise ValueError("Budget-window register state is malformed")

        canonical_seed = json.dumps({
            "target": hex(target),
            "register_state": known,
            "branch_sites": branch_sites,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if hashlib.sha256(canonical_seed).hexdigest() != signature:
            raise ValueError("Serialized budget-window seed does not match its source signature")
        if signature in signatures:
            raise ValueError("Duplicate budget-window source signature")
        signatures.add(signature)

        _validate_ancestor_rows(row.get("ancestor_edges"),
                                row.get("root_reference_sites"), text_size)

        resumed = _bounded_branch_state_slice(
            text,
            target,
            known,
            target_start=TABLE_START,
            target_end=TABLE_END,
            pointer_cells=pointer_cells,
            pointer_value_pages={TABLE_START & ~0xFFF},
            window_bytes=WINDOW_BYTES,
            max_states=max_states,
            merge_branch_histories=True,
        )
        if resumed.get("window_sha256") != parent_slice["window_sha256"]:
            raise ValueError(
                "Resumed window hash differs at " + row["target"] + ": "
                + str(resumed.get("window_sha256")) + " != "
                + str(parent_slice["window_sha256"])
            )
        if (resumed.get("branch_history_merge_enabled") is not True
                or resumed.get("branch_path_witnesses_are_exhaustive") is not False):
            raise ValueError("Resume branch-history boundary changed")
        selected.append({
            "target": row["target"],
            "source_signature_sha256": signature,
            "root_reference_sites": list(row["root_reference_sites"]),
            "ancestor_edges": [dict(item) for item in row["ancestor_edges"]],
            "parent_reachable_state_count": parent_slice["reachable_state_count"],
            "parent_window_sha256": parent_slice["window_sha256"],
            "parent_seed_state_sha256": parent_slice["seed_state_sha256"],
            "rehydrated_seed_state_sha256": resumed["seed_state_sha256"],
            "serialized_source_signature_verified": True,
            "parent_seed_state_hash_reproduced_from_canonical_json": False,
            "resumed_slice": resumed,
        })

    if not selected:
        raise ValueError("No budget-exhausted parent windows were selected")
    summary = {
        "resumed_window_count": len(selected),
        "complete_window_count": sum(
            item["resumed_slice"]["bounded_slice_complete"] for item in selected
        ),
        "still_budget_exhausted_window_count": sum(
            item["resumed_slice"]["instruction_budget_exceeded"] for item in selected
        ),
        "total_resumed_states": sum(
            item["resumed_slice"]["reachable_state_count"] for item in selected
        ),
        "direct_table_write_candidate_count": sum(
            len(item["resumed_slice"]["direct_table_write_candidates"])
            for item in selected
        ),
        "direct_table_read_candidate_count": sum(
            len(item["resumed_slice"]["direct_table_read_candidates"])
            for item in selected
        ),
        "indexed_table_access_candidate_count": sum(
            len(item["resumed_slice"]["indexed_table_access_candidates"])
            for item in selected
        ),
        "memory_loaded_alias_count": sum(
            len(item["resumed_slice"]["memory_loaded_aliases"])
            for item in selected
        ),
        "ambiguous_pointer_load_count": sum(
            len(item["resumed_slice"]["ambiguous_pointer_loads"])
            for item in selected
        ),
        "call_barrier_count": sum(
            len(item["resumed_slice"]["call_barriers"]) for item in selected
        ),
        "out_of_window_edge_count": sum(
            len(item["resumed_slice"]["out_of_window_edges"]) for item in selected
        ),
    }
    return {
        "status": "PINNED_FILELOAD_BUDGET_WINDOWS_RESUMED_STATIC_ONLY",
        "window_bytes": WINDOW_BYTES,
        "parent_state_budget": PARENT_STATE_BUDGET,
        "resume_state_budget": max_states,
        "branch_history_merge_enabled": True,
        "branch_path_witnesses_are_exhaustive": False,
        "summary": summary,
        "windows": selected,
    }


def trace_next_generation(text, next_edges, pointer_cells, source_signatures=None):
    """Trace recorded out-of-window edges without following calls or dropping lineage."""
    if not isinstance(next_edges, list) or not next_edges:
        raise ValueError("Next-generation edge inventory must be non-empty")
    if len(next_edges) > 128:
        raise ValueError("Next-generation edge batch exceeds the 128-seed hard cap")
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    known_signatures = None if source_signatures is None else set(source_signatures)
    normalized = []
    for edge in next_edges:
        if not isinstance(edge, dict):
            raise ValueError("Next-generation edge is malformed")
        signature = _digest(edge.get("source_signature_sha256"),
                            "Next-generation source signature")
        if known_signatures is not None and signature not in known_signatures:
            raise ValueError("Next-generation edge has no parent-slice signature")
        ancestors = edge.get("ancestor_edges")
        roots = edge.get("root_reference_sites")
        _validate_ancestor_rows(ancestors, roots, len(text))
        normalized.append({
            "followup_target": edge.get("followup_target"),
            "from": edge.get("from"),
            "kind": edge.get("kind"),
            "target": edge.get("target"),
            "branch_sites": edge.get("branch_sites"),
            "register_state": edge.get("register_state"),
            "source_edges": [dict(item) for item in ancestors],
        })
    return trace_edge_generation(
        text,
        normalized,
        pointer_cells,
        window_bytes=WINDOW_BYTES,
        max_states=PARENT_STATE_BUDGET,
        max_seeds=128,
    )



def resume_next_generation_budget_slices(text, stateful_slices, pointer_cells,
                                         max_states=MAX_RESUME_STATES):
    """Resume 256-state windows, grouping exact seeds and merging dead-register states.

    Distinct branch-path signatures remain attached as separate lineage rows. The
    merged traversal deliberately does not claim exhaustive branch-path witnesses.
    """
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(stateful_slices, list) or not stateful_slices:
        raise ValueError("Next-generation stateful slices must be non-empty")
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states <= PARENT_STATE_BUDGET
            or max_states > MAX_RESUME_STATES):
        raise ValueError("Next-generation resume budget must be within 257..4096")

    text_size = len(text)
    groups = {}
    signatures = set()
    complete_window_count = 0
    for row in stateful_slices:
        if not isinstance(row, dict) or not isinstance(row.get("slice"), dict):
            raise ValueError("Next-generation parent slice is malformed")
        parent_slice = row["slice"]
        if parent_slice.get("instruction_budget_exceeded") is not True:
            if (parent_slice.get("instruction_budget_exceeded") is not False
                    or parent_slice.get("bounded_slice_complete") is not True):
                raise ValueError("Non-budget next-generation slice is incomplete")
            target = _address_in_text(
                row.get("target"), "Completed next-generation target", text_size
            )
            if parent_slice.get("site") != hex(target):
                raise ValueError("Completed next-generation site differs from its target")
            expected_end = min(text_size, target + WINDOW_BYTES)
            if parent_slice.get("window_end_exclusive") != hex(expected_end):
                raise ValueError("Completed next-generation window extent changed")
            window_digest = _digest(
                parent_slice.get("window_sha256"),
                "Completed next-generation window hash",
            )
            if hashlib.sha256(bytes(text[target:expected_end])).hexdigest() != window_digest:
                raise ValueError("Completed next-generation window hash differs from original text")
            reachable = parent_slice.get("reachable_state_count")
            if (not isinstance(reachable, int) or isinstance(reachable, bool)
                    or reachable <= 0 or reachable > PARENT_STATE_BUDGET):
                raise ValueError("Completed next-generation state count exceeds its 256-state parent cap")
            complete_window_count += 1
            continue
        if parent_slice.get("bounded_slice_complete") is not False:
            raise ValueError("Budget-exhausted next-generation slice was marked complete")
        if parent_slice.get("reachable_state_count") != PARENT_STATE_BUDGET:
            raise ValueError("Next-generation parent did not exhaust the 256-state cap")

        target = _address_in_text(
            row.get("target"), "Next-generation resume target", text_size
        )
        if parent_slice.get("site") != hex(target):
            raise ValueError("Next-generation parent site differs from its target")
        expected_end = min(text_size, target + WINDOW_BYTES)
        if parent_slice.get("window_end_exclusive") != hex(expected_end):
            raise ValueError("Next-generation parent window extent changed")
        window_digest = _digest(
            parent_slice.get("window_sha256"), "Next-generation parent window hash"
        )
        if hashlib.sha256(bytes(text[target:expected_end])).hexdigest() != window_digest:
            raise ValueError("Next-generation parent window hash differs from original text")
        parent_seed_digest = _digest(
            parent_slice.get("seed_state_sha256"),
            "Next-generation parent seed-state hash",
        )

        branch_sites = row.get("branch_sites")
        if (not isinstance(branch_sites, list)
                or any(not isinstance(site, str) for site in branch_sites)):
            raise ValueError("Next-generation parent branch path is malformed")
        for site in branch_sites:
            _address_in_text(site, "Next-generation branch site", text_size)
        known = row.get("register_state")
        if not isinstance(known, dict):
            raise ValueError("Next-generation parent register state is malformed")

        canonical_seed = json.dumps({
            "target": hex(target),
            "register_state": known,
            "branch_sites": branch_sites,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")
        signature = _digest(
            row.get("source_signature_sha256"),
            "Next-generation parent source signature",
        )
        if hashlib.sha256(canonical_seed).hexdigest() != signature:
            raise ValueError("Next-generation serialized source signature mismatch")
        if signature in signatures:
            raise ValueError("Duplicate next-generation source signature")
        signatures.add(signature)

        ancestors = row.get("ancestor_edges")
        root_sites = _validate_ancestor_rows(
            ancestors, row.get("root_reference_sites"), text_size
        )
        witnesses = row.get("incoming_edge_witnesses")
        if (not isinstance(witnesses, list) or not witnesses
                or row.get("incoming_edge_count") != len(witnesses)):
            raise ValueError("Next-generation incoming edge witnesses are incomplete")
        ancestor_keys = {
            json.dumps(item, sort_keys=True, separators=(",", ":"))
            for item in ancestors
        }
        for witness in witnesses:
            if not isinstance(witness, dict) or witness.get("branch_sites") != branch_sites:
                raise ValueError("Incoming witness branch path differs from its parent seed")
            witness_ancestors = witness.get("source_edges")
            _validate_ancestor_rows(witness_ancestors, root_sites, text_size)
            witness_keys = {
                json.dumps(item, sort_keys=True, separators=(",", ":"))
                for item in witness_ancestors
            }
            if not witness_keys.issubset(ancestor_keys):
                raise ValueError("Incoming witness lineage is absent from its parent summary")

        state_json = json.dumps(known, sort_keys=True, separators=(",", ":"))
        group_key = (target, state_json, window_digest)
        group = groups.get(group_key)
        if group is None:
            group = {
                "target": target,
                "register_state": json.loads(state_json),
                "window_sha256": window_digest,
                "parent_seed_state_sha256s": set(),
                "paths": [],
            }
            groups[group_key] = group
        group["parent_seed_state_sha256s"].add(parent_seed_digest)
        group["paths"].append({
            "source_signature_sha256": signature,
            "parent_seed_state_sha256": parent_seed_digest,
            "branch_sites": list(branch_sites),
            "root_reference_sites": list(row["root_reference_sites"]),
            "ancestor_edges": [dict(item) for item in ancestors],
            "incoming_edge_witnesses": [dict(item) for item in witnesses],
        })

    if not groups:
        return {
            "status": "PINNED_FILELOAD_NEXT_GENERATION_NO_RESUME_REQUIRED_STATIC_ONLY",
            "window_bytes": WINDOW_BYTES,
            "parent_state_budget": PARENT_STATE_BUDGET,
            "resume_state_budget": max_states,
            "merge_only_identical_live_target_register_provenance": True,
            "liveness_aware_state_merge_enabled": True,
            "branch_history_merge_enabled": True,
            "branch_path_witnesses_are_exhaustive": False,
            "no_resume_required": True,
            "summary": {
                "input_window_count": 0,
                "complete_input_window_count": complete_window_count,
                "equivalence_group_count": 0,
                "resumed_window_count": 0,
                "merged_path_signature_count": 0,
                "complete_window_count": 0,
                "still_budget_exhausted_window_count": 0,
                "total_resumed_states": 0,
                "direct_table_write_candidate_count": 0,
                "direct_table_read_candidate_count": 0,
                "indexed_table_access_candidate_count": 0,
                "call_barrier_count": 0,
                "out_of_window_edge_count": 0,
                "liveness_pruned_register_count": 0,
                "liveness_state_merges": 0,
                "equivalent_branch_histories_merged": 0,
            },
            "stateful_slices": [],
        }

    resumed_groups = []
    for group in sorted(groups.values(), key=lambda item: (
            item["target"], item["window_sha256"],
            tuple(sorted(item["parent_seed_state_sha256s"])),
            json.dumps(item["register_state"], sort_keys=True, separators=(",", ":")),
    )):
        resumed = _bounded_branch_state_slice(
            text,
            group["target"],
            group["register_state"],
            target_start=TABLE_START,
            target_end=TABLE_END,
            pointer_cells=pointer_cells,
            pointer_value_pages={TABLE_START & ~0xFFF},
            window_bytes=WINDOW_BYTES,
            max_states=max_states,
            merge_branch_histories=True,
        )
        if resumed.get("window_sha256") != group["window_sha256"]:
            raise ValueError("Resumed next-generation window hash changed")
        if (resumed.get("branch_history_merge_enabled") is not True
                or resumed.get("branch_path_witnesses_are_exhaustive") is not False):
            raise ValueError("Next-generation branch-history merge boundary changed")
        paths = sorted(group["paths"], key=lambda item: item["source_signature_sha256"])
        resumed_groups.append({
            "target": hex(group["target"]),
            "parent_window_sha256": group["window_sha256"],
            "parent_seed_state_sha256s": sorted(group["parent_seed_state_sha256s"]),
            "rehydrated_seed_state_sha256": resumed["seed_state_sha256"],
            "parent_seed_state_hash_reproduced_from_serialized_json": (
                len(group["parent_seed_state_sha256s"]) == 1
                and resumed["seed_state_sha256"] in group["parent_seed_state_sha256s"]
            ),
            "source_signature_sha256s": [
                item["source_signature_sha256"] for item in paths
            ],
            "input_paths": paths,
            "resumed_slice": resumed,
        })

    slices = [item["resumed_slice"] for item in resumed_groups]
    summary = {
        "input_window_count": len(signatures),
        "complete_input_window_count": complete_window_count,
        "equivalence_group_count": len(resumed_groups),
        "resumed_window_count": len(resumed_groups),
        "merged_path_signature_count": sum(
            len(item["input_paths"]) for item in resumed_groups
        ),
        "complete_window_count": sum(
            item["bounded_slice_complete"] for item in slices
        ),
        "still_budget_exhausted_window_count": sum(
            item["instruction_budget_exceeded"] for item in slices
        ),
        "total_resumed_states": sum(
            item["reachable_state_count"] for item in slices
        ),
        "direct_table_write_candidate_count": sum(
            len(item["direct_table_write_candidates"]) for item in slices
        ),
        "direct_table_read_candidate_count": sum(
            len(item["direct_table_read_candidates"]) for item in slices
        ),
        "indexed_table_access_candidate_count": sum(
            len(item["indexed_table_access_candidates"]) for item in slices
        ),
        "call_barrier_count": sum(len(item["call_barriers"]) for item in slices),
        "out_of_window_edge_count": sum(
            len(item["out_of_window_edges"]) for item in slices
        ),
        "liveness_pruned_register_count": sum(
            item["liveness_pruned_register_count"] for item in slices
        ),
        "liveness_state_merges": sum(
            item["liveness_state_merges"] for item in slices
        ),
        "equivalent_branch_histories_merged": sum(
            item["equivalent_branch_histories_merged"] for item in slices
        ),
    }
    return {
        "status": "PINNED_FILELOAD_NEXT_GENERATION_BUDGET_RESUME_STATIC_ONLY",
        "window_bytes": WINDOW_BYTES,
        "parent_state_budget": PARENT_STATE_BUDGET,
        "resume_state_budget": max_states,
        "merge_only_identical_live_target_register_provenance": True,
        "liveness_aware_state_merge_enabled": True,
        "branch_history_merge_enabled": True,
        "branch_path_witnesses_are_exhaustive": False,
        "no_resume_required": False,
        "summary": summary,
        "stateful_slices": resumed_groups,
    }

def inspect(original_main, edgegen_report_bytes, table_report_bytes):
    """Authenticate the producing artifacts and continue only their bounded unresolved slices."""
    if not isinstance(original_main, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(original_main)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != ORIGINAL_MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    edgegen_report, edgegen_digest = _load_exact_json(
        edgegen_report_bytes, EDGEGEN_REPORT_BYTES, EDGEGEN_REPORT_SHA256,
        "Pinned FileLoad edge-generation report",
    )
    table_report, table_digest = _load_exact_json(
        table_report_bytes, TABLE_REPORT_BYTES, TABLE_REPORT_SHA256,
        "Pinned FileLoad static-pointer report",
    )
    if (not isinstance(edgegen_report, dict)
            or edgegen_report.get("status") !=
            "PINNED_FILELOAD_BUDGET_LOOP_EDGE_GENERATION_STATIC_ONLY"
            or edgegen_report.get("original_main_sha256") != MAIN_SHA256
            or edgegen_report.get("original_main_bytes") != ORIGINAL_MAIN_BYTES
            or edgegen_report.get("parent_hop_report_sha256") !=
            "dcb70cfcfdb89f4a4f1f094c070fd9bc6d551c5d5d8a5100a308c3c43bb03493"
            or edgegen_report.get("parent_hop_report_bytes") != 14614349
            or edgegen_report.get("parent_hop_run_id") != 46230621310
            or edgegen_report.get("parent_hop_head") !=
            "a8e529853dacc550b4f4b9af5e3f32928fb91213"
            or edgegen_report.get("parent_table_report_sha256") != TABLE_REPORT_SHA256
            or edgegen_report.get("parent_table_report_bytes") != TABLE_REPORT_BYTES
            or edgegen_report.get("parent_table_run_id") != TABLE_RUN_ID
            or edgegen_report.get("parent_table_head") != TABLE_HEAD
            or edgegen_report.get("pointer_page") != hex(POINTER_PAGE)
            or edgegen_report.get("table_range") != [hex(TABLE_START), hex(TABLE_END)]):
        raise ValueError("Edge-generation report is not bound to the pinned evidence chain")

    parent_summary = edgegen_report.get("summary")
    generation = edgegen_report.get("generation")
    if (not isinstance(parent_summary, dict)
            or parent_summary.get("parent_edge_count") != 6113
            or parent_summary.get("unique_target_state_path_signature_count") != 54
            or parent_summary.get("stateful_slice_count") != 54
            or parent_summary.get("complete_window_count") != 35
            or parent_summary.get("budget_exhausted_window_count") != EXPECTED_BUDGET_WINDOWS
            or parent_summary.get("call_barrier_count") != 30
            or parent_summary.get("next_hop_edge_count") != EXPECTED_NEXT_EDGES
            or parent_summary.get("direct_table_write_candidate_count") != 0
            or parent_summary.get("direct_table_read_candidate_count") != 0
            or parent_summary.get("indexed_table_access_candidate_count") != 0
            or parent_summary.get("memory_loaded_alias_count") != 0
            or parent_summary.get("ambiguous_pointer_load_count") != 0
            or parent_summary.get("unrepresented_incomplete_root_sites") != ["0xab42e8"]
            or not isinstance(generation, dict)
            or generation.get("status") !=
            "PINNED_FILELOAD_BUDGET_LOOP_EDGE_GENERATION_STATIC_ONLY"
            or generation.get("summary") != parent_summary
            or generation.get("call_targets_followed") is not False
            or generation.get("function_extents_verified") is not False
            or generation.get("runtime_values_verified") is not False
            or generation.get("parent_loop_paths_exhaustive") is not False):
        raise ValueError("Pinned edge-generation metrics or safety boundary changed")

    slices = generation.get("stateful_slices")
    next_edges = generation.get("next_hop_edges")
    if not isinstance(slices, list) or len(slices) != 54:
        raise ValueError("Pinned 54-window edge-generation inventory is missing")
    if not isinstance(next_edges, list) or len(next_edges) != EXPECTED_NEXT_EDGES:
        raise ValueError("Pinned 39-edge next-generation inventory is missing")
    if (not isinstance(table_report, dict)
            or table_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or table_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Static-pointer report is not bound to the pinned original main")
    static_cells = table_report.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214
            or static_cells.get("target_page") != hex(TABLE_START & ~0xFFF)):
        raise ValueError("Pinned 214-cell static-pointer inventory changed")
    pointer_cells = build_pointer_cells(static_cells)
    if len(pointer_cells) != 214:
        raise ValueError("Static pointer-cell reconstruction changed")

    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    bss_size = struct.unpack_from("<I", raw_main, 60)[0]
    bss_start = segments[2][0] + len(segments[2][1])
    bss_end = bss_start + bss_size
    if not (bss_start <= TABLE_START < TABLE_END <= bss_end):
        raise ValueError("Pinned FileLoad table range is no longer inside BSS")

    source_signatures = {
        _digest(row.get("source_signature_sha256"), "Parent slice signature")
        for row in slices
    }
    resumed = resume_budget_exhausted_slices(
        text, slices, pointer_cells, max_states=MAX_RESUME_STATES
    )
    if resumed["summary"]["resumed_window_count"] != EXPECTED_BUDGET_WINDOWS:
        raise ValueError("Expected exactly 19 budget-exhausted windows to resume")
    next_generation = trace_next_generation(
        text, next_edges, pointer_cells, source_signatures
    )
    next_summary = next_generation["summary"]
    if (next_summary.get("parent_edge_count") != EXPECTED_NEXT_EDGES
            or next_summary.get("unique_target_state_path_signature_count") !=
            EXPECTED_NEXT_EDGES
            or next_summary.get("stateful_slice_count") != EXPECTED_NEXT_EDGES
            or next_summary.get("incomplete_window_count") !=
            next_summary.get("budget_exhausted_window_count")):
        raise ValueError("Pinned 39-edge next-generation signatures or completion states changed")
    next_generation_unknown_bound_loop_widenings = sum(
        item["slice"].get("unknown_bound_loop_widening_count", 0)
        for item in next_generation["stateful_slices"]
    )
    next_budget_resume = resume_next_generation_budget_slices(
        text, next_generation["stateful_slices"], pointer_cells,
        max_states=MAX_RESUME_STATES,
    )
    next_budget_summary = next_budget_resume["summary"]
    if next_budget_resume.get("no_resume_required") is True:
        if (next_summary.get("complete_window_count") != EXPECTED_NEXT_EDGES
                or next_summary.get("budget_exhausted_window_count") != 0
                or next_budget_summary.get("complete_input_window_count") != EXPECTED_NEXT_EDGES):
            raise ValueError("No-resume result is not backed by 39 complete 256-state windows")
    elif (next_budget_summary.get("input_window_count") != 6
            or next_budget_summary.get("equivalence_group_count") != 1
            or next_budget_summary.get("merged_path_signature_count") != 6
            or next_budget_resume["stateful_slices"][0]["target"] != "0xc1422c"):
        raise ValueError("Six exhausted next-generation paths did not retain one exact seed group")

    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_CONTINUATION_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "edgegen_report_sha256": edgegen_digest,
        "edgegen_report_bytes": len(edgegen_report_bytes),
        "table_report_sha256": table_digest,
        "table_report_bytes": len(table_report_bytes),
        "edgegen_run_id": EDGEGEN_RUN_ID,
        "edgegen_head": EDGEGEN_HEAD,
        "table_run_id": TABLE_RUN_ID,
        "table_head": TABLE_HEAD,
        "pointer_page": hex(POINTER_PAGE),
        "table_range": [hex(TABLE_START), hex(TABLE_END)],
        "parent_summary": parent_summary,
        "summary": {
            "parent_edgegen_windows": parent_summary["stateful_slice_count"],
            "parent_complete_windows": parent_summary["complete_window_count"],
            "parent_budget_exhausted_windows": parent_summary["budget_exhausted_window_count"],
            "resumed_complete_windows": resumed["summary"]["complete_window_count"],
            "resumed_still_budget_exhausted_windows":
                resumed["summary"]["still_budget_exhausted_window_count"],
            "resumed_table_writes": resumed["summary"]["direct_table_write_candidate_count"],
            "resumed_table_reads": resumed["summary"]["direct_table_read_candidate_count"],
            "resumed_indexed_accesses":
                resumed["summary"]["indexed_table_access_candidate_count"],
            "resumed_call_barriers": resumed["summary"]["call_barrier_count"],
            "resumed_next_edges": resumed["summary"]["out_of_window_edge_count"],
            "next_generation_edges": next_summary["parent_edge_count"],
            "next_generation_complete_windows": next_summary["complete_window_count"],
            "next_generation_incomplete_windows": next_summary["incomplete_window_count"],
            "next_generation_budget_exhausted_windows":
                next_summary["budget_exhausted_window_count"],
            "next_generation_unknown_bound_loop_widenings":
                next_generation_unknown_bound_loop_widenings,
            "next_generation_table_writes":
                next_summary["direct_table_write_candidate_count"],
            "next_generation_table_reads":
                next_summary["direct_table_read_candidate_count"],
            "next_generation_call_barriers": next_summary["call_barrier_count"],
            "next_generation_out_of_window_edges": next_summary["next_hop_edge_count"],
            "next_budget_input_windows": next_budget_summary["input_window_count"],
            "next_budget_complete_input_windows":
                next_budget_summary.get("complete_input_window_count", 0),
            "next_budget_no_resume_required": next_budget_resume.get("no_resume_required") is True,
            "next_budget_equivalence_groups": next_budget_summary["equivalence_group_count"],
            "next_budget_resumed_windows": next_budget_summary["resumed_window_count"],
            "next_budget_merged_path_signatures": next_budget_summary["merged_path_signature_count"],
            "next_budget_complete_windows": next_budget_summary["complete_window_count"],
            "next_budget_still_exhausted_windows":
                next_budget_summary["still_budget_exhausted_window_count"],
            "next_budget_resumed_states": next_budget_summary["total_resumed_states"],
            "next_budget_table_writes":
                next_budget_summary["direct_table_write_candidate_count"],
            "next_budget_table_reads":
                next_budget_summary["direct_table_read_candidate_count"],
            "next_budget_liveness_pruned_registers":
                next_budget_summary["liveness_pruned_register_count"],
            "next_budget_liveness_state_merges":
                next_budget_summary["liveness_state_merges"],
            "next_budget_equivalent_branch_merges":
                next_budget_summary["equivalent_branch_histories_merged"],
        },
        "budget_resume": resumed,
        "next_generation": next_generation,
        "next_generation_budget_resume": next_budget_resume,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "edgegen_report_bytes_and_sha256_verified": True,
            "table_report_bytes_and_sha256_verified": True,
            "only_budget_exhausted_parent_windows_resumed": True,
            "resume_window_fixed_at_0x100_bytes": True,
            "resume_state_budget_capped_at_4096": True,
            "equal_register_provenance_branch_histories_merged": True,
            "branch_path_witnesses_exhaustive": False,
            "canonical_parent_seed_signatures_reverified": True,
            "parent_seed_state_hash_reproduced_from_canonical_json": False,
            "recorded_39_next_edges_traced": True,
            "next_generation_budget_windows_resumed_only_when_exhausted": True,
            "next_generation_no_resume_required": next_budget_resume.get("no_resume_required") is True,
            "all_39_next_generation_windows_complete_at_256":
                next_summary.get("complete_window_count") == EXPECTED_NEXT_EDGES,
            "identical_target_register_provenance_groups_merged": True,
            "bounded_cfg_liveness_used_for_state_merging": True,
            "call_and_out_of_window_barriers_preserve_all_registers": True,
            "all_39_next_generation_source_signatures_preserved": True,
            "unknown_bound_loop_widening_count": next_generation_unknown_bound_loop_widenings,
            "next_generation_branch_path_witnesses_exhaustive": False,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "complete_writer_census_verified": False,
        },
        "limits": {
            "native_consumer_abi_verified": False,
            "function_identity_or_extent_verified": False,
            "runtime_pointer_values_verified": False,
            "object_type_verified": False,
            "callback_identity_or_invocation_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "emulated_arm64_analyzer_test": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "native_hook_added": False,
            "original_main_modified": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


def run(main, edgegen_report_path, table_report_path, output):
    report = inspect(
        main.read_bytes(), edgegen_report_path.read_bytes(), table_report_path.read_bytes()
    )
    assert report["original_main_bytes"] == ORIGINAL_MAIN_BYTES
    assert report["edgegen_report_bytes"] == EDGEGEN_REPORT_BYTES
    assert report["table_report_bytes"] == TABLE_REPORT_BYTES
    assert report["summary"]["parent_budget_exhausted_windows"] == 19
    assert report["summary"]["next_generation_edges"] == 39
    assert report["summary"]["next_generation_complete_windows"] == 39
    assert report["summary"]["next_generation_budget_exhausted_windows"] == 0
    assert report["summary"]["next_budget_no_resume_required"] is True
    assert all(value is False for value in report["limits"].values())
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_continuation.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_CONTINUATION_PASS",
        "resumed", report["summary"]["parent_budget_exhausted_windows"],
        "resume_complete", report["summary"]["resumed_complete_windows"],
        "resume_budget_exhausted",
        report["summary"]["resumed_still_budget_exhausted_windows"],
        "resume_writes", report["summary"]["resumed_table_writes"],
        "resume_edges", report["summary"]["resumed_next_edges"],
        "next_edges", report["summary"]["next_generation_edges"],
        "next_complete", report["summary"]["next_generation_complete_windows"],
        "next_budget_exhausted",
        report["summary"]["next_generation_budget_exhausted_windows"],
        "next_writes", report["summary"]["next_generation_table_writes"],
        "next_out_edges", report["summary"]["next_generation_out_of_window_edges"],
        "next_widenings", report["summary"]["next_generation_unknown_bound_loop_widenings"],
        "next_no_resume", report["summary"]["next_budget_no_resume_required"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--edgegen-report", required=True, type=Path)
    parser.add_argument("--table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.edgegen_report, args.table_report, args.output)
