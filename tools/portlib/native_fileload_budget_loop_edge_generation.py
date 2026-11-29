"""Trace one bounded generation from the exact pinned FileLoad budget-loop edges.

Read-only AArch64 provenance. Calls remain barriers; no function, ABI, owner,
runtime pointer, lifecycle, or archive-precedence claim is made.
"""
import argparse
import hashlib
import json
import struct
from collections import Counter
from pathlib import Path

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_next_hop import build_pointer_cells
from .native_fileload_table_cfg import (
    TABLE_END,
    TABLE_START,
    _bounded_branch_state_slice,
    _read_image,
    _restore_known_state,
    _state_signature,
)

PARENT_HOP_REPORT_BYTES = 14614349
PARENT_HOP_REPORT_SHA256 = "dcb70cfcfdb89f4a4f1f094c070fd9bc6d551c5d5d8a5100a308c3c43bb03493"
PARENT_BUDGET_REPORT_BYTES = 2129014
PARENT_BUDGET_REPORT_SHA256 = "d27307d85cb0654aae6f4c62f0b6fef5d1fc5c012dfb8dd9e8573e82dc0b0de1"
PARENT_TABLE_REPORT_BYTES = 202329303
PARENT_TABLE_REPORT_SHA256 = "ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836"
ORIGINAL_MAIN_BYTES = 27701509
EXPECTED_POINTER_PAGE = 0x2143000
EXPECTED_ROOT_SITES = {"0xc14000", "0xcd6574"}
ORIGINAL_INCOMPLETE_ROOT_SITES = ["0xab42e8", "0xc14000", "0xcd6574"]
EXPECTED_PARENT_TARGET_COUNTS = {
    "0xc1412c": 1,
    "0xc14228": 912,
    "0xc14254": 456,
    "0xc1425c": 456,
    "0xc14268": 912,
    "0xc1427c": 3192,
    "0xcd6678": 184,
}
EXPECTED_ROOT_EDGE_COUNTS = {"0xc14000": 5929, "0xcd6574": 184}
EXPECTED_SEED_TARGET_COUNTS = {
    "0xc1412c": 1, "0xc14228": 6, "0xc14254": 3,
    "0xc1425c": 3, "0xc14268": 6, "0xc1427c": 21, "0xcd6678": 14,
}
MAX_SEEDS_PER_BATCH = 128
WINDOW_BYTES = 0x100
MAX_STATES = 256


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


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _lineage_key(row):
    return _canonical_json(row)


def _address_in_text(value, label, text_size):
    address = _parse_hex(value, label)
    if (address & 3) or address + 4 > text_size:
        raise ValueError(label + " is unaligned or outside original AArch64 text")
    return address


def _validate_ancestor_edges(edge, text_size):
    rows = edge.get("source_edges")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Next-generation edge has no authenticated parent lineage")
    root_sites = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Ancestor edge is malformed")
        site = row.get("parent_reference_site")
        if site not in EXPECTED_ROOT_SITES:
            raise ValueError("Ancestor reference site is outside the pinned root set")
        _parse_hex(site, "Ancestor reference site")
        page = _parse_hex(row.get("parent_target_page"), "Ancestor target page")
        if page != EXPECTED_POINTER_PAGE:
            raise ValueError("Ancestor target page differs from the pinned pointer page")
        if (row.get("parent_reachable_state_count") != 4096
                or row.get("parent_state_budget_exceeded") is not True
                or row.get("parent_slice_complete") is not False):
            raise ValueError("Incomplete 4096-state parent lineage was not preserved")
        if not isinstance(row.get("kind"), str):
            raise ValueError("Ancestor edge kind is malformed")
        _address_in_text(row.get("from"), "Ancestor edge source", text_size)
        _address_in_text(row.get("target"), "Ancestor edge target", text_size)
        root_sites.add(site)
    return rows, root_sites


def trace_edge_generation(text, incoming_edges, pointer_cells,
                          window_bytes=WINDOW_BYTES, max_states=MAX_STATES,
                          max_seeds=MAX_SEEDS_PER_BATCH):
    """Trace unique target/register/path signatures without dropping edge lineage."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(incoming_edges, list) or not incoming_edges:
        raise ValueError("Incoming FileLoad edge inventory must be non-empty")
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    if (not isinstance(window_bytes, int) or isinstance(window_bytes, bool)
            or window_bytes != WINDOW_BYTES):
        raise ValueError("Generation window must remain exactly 0x100 bytes")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states != MAX_STATES):
        raise ValueError("Generation state budget must remain exactly 256")
    if (not isinstance(max_seeds, int) or isinstance(max_seeds, bool)
            or max_seeds <= 0 or max_seeds > MAX_SEEDS_PER_BATCH):
        raise ValueError("Generation batch size must be within 1..128")

    text_size = len(text)
    groups = {}
    root_edge_counts = Counter()
    parent_target_counts = Counter()
    for edge in incoming_edges:
        if not isinstance(edge, dict) or not isinstance(edge.get("kind"), str):
            raise ValueError("Incoming FileLoad edge is malformed")
        _address_in_text(edge.get("followup_target"), "Prior follow-up target", text_size)
        _address_in_text(edge.get("from"), "Incoming edge source", text_size)
        target = _address_in_text(edge.get("target"), "Incoming edge target", text_size)
        path = edge.get("branch_sites")
        if (not isinstance(path, list)
                or any(not isinstance(site, str) for site in path)):
            raise ValueError("Incoming branch path is malformed")
        for site in path:
            _address_in_text(site, "Incoming branch site", text_size)
        known = _restore_known_state(edge.get("register_state"))
        ancestors, root_sites = _validate_ancestor_edges(edge, text_size)
        for site in root_sites:
            root_edge_counts[site] += 1
        parent_target_counts[hex(target)] += 1

        signature = _state_signature(known, bool(path))
        key = (target, signature, tuple(path))
        group = groups.get(key)
        if group is None:
            state_bytes = _canonical_json(edge["register_state"]).encode("utf-8")
            group = {
                "target": target,
                "known": known,
                "register_state": json.loads(state_bytes),
                "branch_sites": list(path),
                "source_signature_sha256": hashlib.sha256(
                    _canonical_json({
                        "target": hex(target),
                        "register_state": json.loads(state_bytes),
                        "branch_sites": list(path),
                    }).encode("utf-8")
                ).hexdigest(),
                "incoming_edge_witnesses": [],
                "ancestor_edges": {},
                "root_reference_sites": set(),
            }
            groups[key] = group

        witness = {
            "followup_target": edge["followup_target"],
            "from": edge["from"],
            "kind": edge["kind"],
            "target": edge["target"],
            "branch_sites": list(path),
            "source_edges": [dict(row) for row in ancestors],
        }
        group["incoming_edge_witnesses"].append(witness)
        group["root_reference_sites"].update(root_sites)
        for row in ancestors:
            group["ancestor_edges"][_lineage_key(row)] = dict(row)

    ordered = sorted(groups.values(), key=lambda row: (
        row["target"], tuple(row["branch_sites"]), row["source_signature_sha256"]
    ))
    stateful_slices = []
    writes, reads, indexed, aliases, ambiguous, calls, next_edges = (
        [], [], [], [], [], [], []
    )
    batch_sizes = []
    pointer_pages = {TABLE_START & ~0xFFF}
    for start in range(0, len(ordered), max_seeds):
        batch = ordered[start:start + max_seeds]
        batch_sizes.append(len(batch))
        for seed in batch:
            ancestor_edges = [
                seed["ancestor_edges"][key]
                for key in sorted(seed["ancestor_edges"])
            ]
            root_sites = sorted(seed["root_reference_sites"], key=lambda item: int(item, 16))
            incoming_witnesses = sorted(
                seed["incoming_edge_witnesses"], key=_canonical_json
            )
            branch_slice = _bounded_branch_state_slice(
                text,
                seed["target"],
                seed["known"],
                target_start=TABLE_START,
                target_end=TABLE_END,
                pointer_cells=pointer_cells,
                pointer_value_pages=pointer_pages,
                window_bytes=window_bytes,
                max_states=max_states,
            )
            item = {
                "target": hex(seed["target"]),
                "branch_sites": seed["branch_sites"],
                "source_signature_sha256": seed["source_signature_sha256"],
                "register_state": seed["register_state"],
                "root_reference_sites": root_sites,
                "ancestor_edges": ancestor_edges,
                "incoming_edge_count": len(incoming_witnesses),
                "incoming_edge_witnesses": incoming_witnesses,
                "slice": branch_slice,
            }
            stateful_slices.append(item)
            provenance = {
                "followup_target": item["target"],
                "source_signature_sha256": item["source_signature_sha256"],
                "root_reference_sites": root_sites,
                "ancestor_edges": ancestor_edges,
            }
            writes.extend({**provenance, **row}
                          for row in branch_slice["direct_table_write_candidates"])
            reads.extend({**provenance, **row}
                         for row in branch_slice["direct_table_read_candidates"])
            indexed.extend({**provenance, **row}
                           for row in branch_slice["indexed_table_access_candidates"])
            aliases.extend({**provenance, **row}
                           for row in branch_slice["memory_loaded_aliases"])
            ambiguous.extend({**provenance, **row}
                             for row in branch_slice["ambiguous_pointer_loads"])
            calls.extend({**provenance, **row}
                         for row in branch_slice["call_barriers"])
            next_edges.extend({**provenance, **row}
                              for row in branch_slice["out_of_window_edges"])

    complete_count = sum(
        item["slice"]["bounded_slice_complete"] for item in stateful_slices
    )
    budget_exhausted_count = sum(
        item["slice"]["instruction_budget_exceeded"] for item in stateful_slices
    )
    seed_target_counts = dict(sorted(Counter(
        item["target"] for item in stateful_slices
    ).items()))
    next_target_counts = dict(sorted(Counter(
        row["target"] for row in next_edges
    ).items()))
    root_seed_counts = Counter(
        site for item in stateful_slices for site in item["root_reference_sites"]
    )
    represented_roots = sorted(root_seed_counts, key=lambda item: int(item, 16))
    summary = {
        "parent_edge_count": len(incoming_edges),
        "retained_incoming_edge_witness_count": sum(
            len(item["incoming_edge_witnesses"]) for item in stateful_slices
        ),
        "unique_target_state_path_signature_count": len(ordered),
        "collapsed_edge_count": len(incoming_edges) - len(ordered),
        "selected_seed_count": len(ordered),
        "stateful_slice_count": len(stateful_slices),
        "complete_window_count": complete_count,
        "incomplete_window_count": len(stateful_slices) - complete_count,
        "budget_exhausted_window_count": budget_exhausted_count,
        "invalid_target_count": 0,
        "batch_count": len(batch_sizes),
        "batch_sizes": batch_sizes,
        "seed_target_counts": seed_target_counts,
        "parent_next_hop_target_counts": dict(sorted(parent_target_counts.items())),
        "root_reference_site_edge_counts": dict(sorted(root_edge_counts.items())),
        "root_reference_site_seed_counts": dict(sorted(root_seed_counts.items())),
        "represented_incomplete_root_sites": represented_roots,
        "unrepresented_incomplete_root_sites": [
            site for site in ORIGINAL_INCOMPLETE_ROOT_SITES if site not in represented_roots
        ],
        "direct_table_write_candidate_count": len(writes),
        "direct_table_read_candidate_count": len(reads),
        "indexed_table_access_candidate_count": len(indexed),
        "memory_loaded_alias_count": len(aliases),
        "ambiguous_pointer_load_count": len(ambiguous),
        "call_barrier_count": len(calls),
        "next_hop_edge_count": len(next_edges),
        "next_hop_target_counts": next_target_counts,
        "selected_seed_paths_exhaustive": False,
    }
    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_EDGE_GENERATION_STATIC_ONLY",
        "summary": summary,
        "stateful_slices": stateful_slices,
        "direct_table_write_candidates": writes,
        "direct_table_read_candidates": reads,
        "indexed_table_access_candidates": indexed,
        "memory_loaded_aliases": aliases,
        "ambiguous_pointer_loads": ambiguous,
        "call_barriers": calls,
        "next_hop_edges": next_edges,
        "call_targets_followed": False,
        "function_extents_verified": False,
        "runtime_values_verified": False,
        "parent_loop_paths_exhaustive": False,
    }


def inspect(nso, parent_hop_report_bytes, parent_table_report_bytes):
    """Authenticate the exact parent artifacts and trace their 6,113 outgoing edges."""
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(nso)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != ORIGINAL_MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    parent_report, parent_digest = _load_exact_json(
        parent_hop_report_bytes, PARENT_HOP_REPORT_BYTES,
        PARENT_HOP_REPORT_SHA256, "Pinned budget-loop next-hop report",
    )
    table_report, table_digest = _load_exact_json(
        parent_table_report_bytes, PARENT_TABLE_REPORT_BYTES,
        PARENT_TABLE_REPORT_SHA256, "Pinned table-CFG parent report",
    )
    if (not isinstance(parent_report, dict)
            or parent_report.get("status") != "PINNED_FILELOAD_BUDGET_LOOP_NEXT_HOP_STATIC_ONLY"
            or parent_report.get("original_main_sha256") != MAIN_SHA256
            or parent_report.get("original_main_bytes") != ORIGINAL_MAIN_BYTES
            or parent_report.get("budget_report_sha256") != PARENT_BUDGET_REPORT_SHA256
            or parent_report.get("budget_report_bytes") != PARENT_BUDGET_REPORT_BYTES
            or parent_report.get("parent_table_report_sha256") != PARENT_TABLE_REPORT_SHA256
            or parent_report.get("parent_table_report_bytes") != PARENT_TABLE_REPORT_BYTES
            or parent_report.get("pointer_page") != hex(EXPECTED_POINTER_PAGE)
            or parent_report.get("table_range") != [hex(TABLE_START), hex(TABLE_END)]):
        raise ValueError("Parent next-hop report is not bound to the pinned input chain")
    if (not isinstance(table_report, dict)
            or table_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or table_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Table-CFG parent report is not bound to the pinned main")

    parent_summary = parent_report.get("summary")
    if (not isinstance(parent_summary, dict)
            or parent_summary.get("parent_edge_count") != 343
            or parent_summary.get("unique_target_state_path_signature_count") != 343
            or parent_summary.get("stateful_slice_count") != 343
            or parent_summary.get("complete_window_count") != 343
            or parent_summary.get("budget_exhausted_window_count") != 0
            or parent_summary.get("direct_table_write_candidate_count") != 0
            or parent_summary.get("direct_table_read_candidate_count") != 0
            or parent_summary.get("indexed_table_access_candidate_count") != 0
            or parent_summary.get("memory_loaded_alias_count") != 0
            or parent_summary.get("ambiguous_pointer_load_count") != 0
            or parent_summary.get("call_barrier_count") != 491
            or parent_summary.get("next_hop_edge_count") != 6113
            or parent_summary.get("next_hop_target_counts") != EXPECTED_PARENT_TARGET_COUNTS
            or parent_summary.get("selected_parent_incomplete_reference_sites") !=
            ORIGINAL_INCOMPLETE_ROOT_SITES
            or parent_summary.get("selected_seed_paths_exhaustive") is not False):
        raise ValueError("Pinned 343-window parent metrics changed")
    parent_next_hop = parent_report.get("next_hop")
    if (not isinstance(parent_next_hop, dict)
            or parent_next_hop.get("call_targets_followed") is not False
            or parent_next_hop.get("function_extents_verified") is not False
            or parent_next_hop.get("runtime_values_verified") is not False
            or parent_next_hop.get("parent_loop_paths_exhaustive") is not False):
        raise ValueError("Parent next-hop analysis boundary changed")

    static_cells = table_report.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214
            or static_cells.get("target_page") != hex(TABLE_START & ~0xFFF)):
        raise ValueError("Pinned 214-cell static pointer inventory changed")
    pointer_cells = build_pointer_cells(static_cells)
    if len(pointer_cells) != 214:
        raise ValueError("Pinned unique static pointer-cell reconstruction changed")

    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    bss_size = struct.unpack_from("<I", raw_main, 60)[0]
    bss_start = segments[2][0] + len(segments[2][1])
    bss_end = bss_start + bss_size
    if not (bss_start <= TABLE_START < TABLE_END <= bss_end):
        raise ValueError("Pinned FileLoad table range is no longer inside BSS")

    incoming_edges = parent_next_hop.get("next_hop_edges")
    if not isinstance(incoming_edges, list) or len(incoming_edges) != 6113:
        raise ValueError("Pinned 6,113-edge parent inventory is missing")
    root_counts = Counter()
    for edge in incoming_edges:
        for row in edge.get("source_edges", []):
            root_counts[row.get("parent_reference_site")] += 1
    if dict(sorted(root_counts.items())) != EXPECTED_ROOT_EDGE_COUNTS:
        raise ValueError("Pinned incomplete-root edge distribution changed")

    traced = trace_edge_generation(text, incoming_edges, pointer_cells)
    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_EDGE_GENERATION_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "parent_hop_report_sha256": parent_digest,
        "parent_hop_report_bytes": len(parent_hop_report_bytes),
        "parent_table_report_sha256": table_digest,
        "parent_table_report_bytes": len(parent_table_report_bytes),
        "parent_hop_run_id": 46230621310,
        "parent_hop_head": "a8e529853dacc550b4f4b9af5e3f32928fb91213",
        "parent_table_run_id": 46212118154,
        "parent_table_head": "93cb4efe8185d1d526d8c07d8f3f8d5540be24b0",
        "pointer_page": hex(EXPECTED_POINTER_PAGE),
        "table_range": [hex(TABLE_START), hex(TABLE_END)],
        "original_incomplete_root_sites": ORIGINAL_INCOMPLETE_ROOT_SITES,
        "parent_summary": parent_summary,
        "summary": traced["summary"],
        "generation": traced,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "parent_hop_report_bytes_and_sha256_verified": True,
            "parent_table_report_bytes_and_sha256_verified": True,
            "all_6113_parent_edges_consumed": True,
            "all_unique_target_state_path_signatures_traced": True,
            "child_windows_fixed_at_0x100_bytes": True,
            "child_state_budget_fixed_at_256": True,
            "batch_size_capped_at_128": True,
            "all_ancestor_edge_lineage_retained": True,
            "parent_loop_paths_exhaustive": False,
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
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


def run(main, parent_hop_report, parent_table_report, output):
    raw_main = main.read_bytes()
    parent_hop_bytes = parent_hop_report.read_bytes()
    parent_table_bytes = parent_table_report.read_bytes()
    report = inspect(raw_main, parent_hop_bytes, parent_table_bytes)
    assert report["original_main_bytes"] == ORIGINAL_MAIN_BYTES
    assert report["parent_hop_report_bytes"] == PARENT_HOP_REPORT_BYTES
    assert report["parent_table_report_bytes"] == PARENT_TABLE_REPORT_BYTES
    assert report["summary"]["parent_edge_count"] == 6113
    assert report["summary"]["unique_target_state_path_signature_count"] == 54
    assert report["summary"]["stateful_slice_count"] == 54
    assert report["summary"]["represented_incomplete_root_sites"] == [
        "0xc14000", "0xcd6574"
    ]
    assert report["summary"]["unrepresented_incomplete_root_sites"] == ["0xab42e8"]
    assert report["summary"]["root_reference_site_edge_counts"] == EXPECTED_ROOT_EDGE_COUNTS
    assert report["summary"]["seed_target_counts"] == EXPECTED_SEED_TARGET_COUNTS
    assert report["summary"]["retained_incoming_edge_witness_count"] == 6113
    assert report["summary"]["parent_next_hop_target_counts"] == EXPECTED_PARENT_TARGET_COUNTS
    assert all(value is False for value in report["limits"].values())

    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    try:
        inspect(bytes(changed_main), parent_hop_bytes, parent_table_bytes)
    except ValueError:
        pass
    else:
        raise AssertionError("mutated original main was accepted")
    try:
        inspect(raw_main, parent_hop_bytes + b"x", parent_table_bytes)
    except ValueError:
        pass
    else:
        raise AssertionError("mutated parent hop report was accepted")
    try:
        inspect(raw_main, parent_hop_bytes, parent_table_bytes + b"x")
    except ValueError:
        pass
    else:
        raise AssertionError("mutated table report was accepted")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_edge_generation.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_EDGE_GENERATION_PASS",
        "edges", report["summary"]["parent_edge_count"],
        "signatures", report["summary"]["unique_target_state_path_signature_count"],
        "windows", report["summary"]["stateful_slice_count"],
        "complete", report["summary"]["complete_window_count"],
        "budget_exhausted", report["summary"]["budget_exhausted_window_count"],
        "writes", report["summary"]["direct_table_write_candidate_count"],
        "reads", report["summary"]["direct_table_read_candidate_count"],
        "calls", report["summary"]["call_barrier_count"],
        "next_edges", report["summary"]["next_hop_edge_count"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-hop-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_hop_report, args.parent_table_report, args.output)
