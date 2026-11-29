"""Read-only third-hop continuation of exact-main FileLoad target-page edges."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from .native_cpk_cfg import _edges
from .native_fileload_pointer_edge_resume import (
    PARENT_REPORT_BYTES as TABLE_REPORT_BYTES,
    PARENT_REPORT_SHA256 as TABLE_REPORT_SHA256,
    _load_parent_report,
    _validate_parent_report,
    _parse_hex,
    _address,
)
from .native_fileload_resume_next_hop_followup import (
    MAIN_BYTES,
    MAIN_SHA256,
    STATIC_POINTER_VALUE_PAGE,
    CHILD_WINDOW_BYTES,
    _pointer_cells_from_table_report,
)
from .native_fileload_table_cfg import (
    TABLE_START,
    TABLE_END,
    _bounded_branch_state_slice,
    _read_image,
    _restore_known_state,
    _state_signature,
    _decode_one,
)
from .native_fileload_target_page_edge_resume import _validate_trace

SECOND_HOP_REPORT_BYTES = 383609
SECOND_HOP_REPORT_SHA256 = (
    "0d157c67195b4fe421ef2e2584c2c288b00f052ac9e707c47dbcfa275569e898"
)
SECOND_HOP_STATUS = "PINNED_FILELOAD_TARGET_PAGE_SECOND_HOP_RESUME_STATIC_ONLY"
MAX_STATES = 256
EDGE_KINDS = {"conditional", "unconditional", "fallthrough"}


def _expect(condition, message):
    if not condition:
        raise ValueError(message)


def _canonical_json_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def _load_second_hop_report(raw):
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError("Second-hop report must be bytes-like")
    data = bytes(raw)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != SECOND_HOP_REPORT_BYTES or digest != SECOND_HOP_REPORT_SHA256:
        raise ValueError("Second-hop report SHA256/size mismatch")
    try:
        report = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Second-hop report is not valid JSON") from error
    return report, digest


def _edge_group_key(edge):
    known = _restore_known_state(edge.get("register_state"))
    path = edge.get("branch_sites")
    if not isinstance(path, list):
        raise ValueError("Third-hop branch path must be a list")
    return (
        _parse_hex(edge.get("target"), "Third-hop target"),
        _state_signature(known, bool(path)),
        tuple(path),
    )


def _edge_byte_witness(text, edge, decoder=None):
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    text = bytes(text)
    if decoder is None:
        decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    source = _address(edge.get("from"), "Third-hop edge source", len(text))
    target = _address(
        edge.get("target"), "Third-hop edge target", len(text),
        size=CHILD_WINDOW_BYTES,
    )
    kind = edge.get("kind")
    _expect(kind in EDGE_KINDS, "Third-hop edge kind is unsupported")
    instruction = _decode_one(decoder, text, source)
    _expect(instruction is not None, "Third-hop edge source is undecodable")
    successors = _edges(source, instruction.mnemonic, instruction.op_str)
    _expect(
        (kind, target) in successors,
        "Third-hop edge kind/target does not match the pinned instruction bytes",
    )
    word = text[source:source + 4]

    branch_witnesses = []
    path = edge.get("branch_sites")
    _expect(
        isinstance(path, list)
        and all(isinstance(site, str) for site in path)
        and len(path) == len(set(path)),
        "Third-hop branch path is malformed",
    )
    for site_value in path:
        site = _address(site_value, "Third-hop branch site", len(text))
        branch = _decode_one(decoder, text, site)
        _expect(branch is not None, "Third-hop branch-site witness is undecodable")
        branch_edges = _edges(site, branch.mnemonic, branch.op_str)
        _expect(
            any(edge_kind in {"conditional", "unconditional"}
                for edge_kind, _ in branch_edges),
            "Third-hop branch-site witness is not a control-flow branch",
        )
        branch_word = text[site:site + 4]
        branch_witnesses.append({
            "site": hex(site),
            "word_le": branch_word.hex(),
            "sha256": hashlib.sha256(branch_word).hexdigest(),
            "mnemonic": branch.mnemonic,
            "operands": branch.op_str,
        })

    return {
        "from": hex(source),
        "kind": kind,
        "target": hex(target),
        "word_le": word.hex(),
        "instruction_sha256": hashlib.sha256(word).hexdigest(),
        "mnemonic": instruction.mnemonic,
        "operands": instruction.op_str,
        "successors": [
            {"kind": edge_kind, "target": hex(edge_target) if edge_target is not None else None}
            for edge_kind, edge_target in successors
        ],
        "branch_site_witnesses": branch_witnesses,
    }


def build_third_hop_groups(edges, text):
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    text = bytes(text)
    _expect(isinstance(edges, list) and edges, "Third-hop edges are empty")
    groups = {}
    edge_kinds, parent_targets, target_counts = Counter(), Counter(), Counter()
    for edge in edges:
        parent_ref = edge.get("parent_group_ref")
        _expect(isinstance(parent_ref, dict), "Parent-group reference is missing")
        group_index = parent_ref.get("group_index")
        _expect(isinstance(group_index, int) and not isinstance(group_index, bool)
                and group_index >= 0, "Parent-group index is invalid")
        parent_start = _address(parent_ref.get("target"), "Parent-group target",
                                len(text), size=CHILD_WINDOW_BYTES)
        for name in ("seed_signature_sha256", "source_edges_sha256", "window_sha256"):
            value = parent_ref.get(name)
            _expect(isinstance(value, str) and len(value) == 64
                    and all(ch in "0123456789abcdef" for ch in value),
                    "Parent-group digest is malformed: " + name)
        count = parent_ref.get("source_edge_count")
        _expect(isinstance(count, int) and not isinstance(count, bool) and count > 0,
                "Parent-group source-edge count is invalid")

        source = _address(edge.get("from"), "Third-hop source", len(text))
        target = _address(edge.get("target"), "Third-hop target", len(text),
                          size=CHILD_WINDOW_BYTES)
        _expect(parent_start <= source < parent_start + CHILD_WINDOW_BYTES,
                "Third-hop source is outside its parent window")
        kind = edge.get("kind")
        _expect(kind in EDGE_KINDS, "Third-hop edge kind is unsupported")
        path = edge.get("branch_sites")
        _expect(isinstance(path, list) and all(isinstance(x, str) for x in path)
                and len(path) == len(set(path)), "Third-hop branch path is malformed")
        for site_value in path:
            site = _address(site_value, "Third-hop branch site", len(text))
            _expect(parent_start <= site < parent_start + CHILD_WINDOW_BYTES,
                    "Third-hop branch site is outside its parent window")
        known = _restore_known_state(edge.get("register_state"))
        witness = _edge_byte_witness(text, edge)
        signature = _state_signature(known, bool(path))
        key = (target, signature, tuple(path))
        group = groups.get(key)
        if group is None:
            group = {
                "target": hex(target), "known": known,
                "register_state": edge["register_state"],
                "branch_sites": list(path), "parent_group_refs": {},
                "parent_edges": [], "edge_byte_witnesses": [],
            }
            groups[key] = group
        group["parent_group_refs"][group_index] = dict(parent_ref)
        group["parent_edges"].append({
            "parent_group_index": group_index,
            "parent_group_target": hex(parent_start),
            "parent_group_seed_signature_sha256": parent_ref["seed_signature_sha256"],
            "parent_group_source_edges_sha256": parent_ref["source_edges_sha256"],
            "parent_group_window_sha256": parent_ref["window_sha256"],
            "from": hex(source), "kind": kind, "target": hex(target),
            "branch_sites": list(path), "register_state": edge["register_state"],
        })
        group["edge_byte_witnesses"].append(witness)
        edge_kinds[kind] += 1
        parent_targets[hex(parent_start)] += 1
        target_counts[hex(target)] += 1

    ordered = []
    for group in groups.values():
        signature = (int(group["target"], 16),
                     _state_signature(group["known"], bool(group["branch_sites"])),
                     tuple(group["branch_sites"]))
        group["seed_signature_sha256"] = hashlib.sha256(
            repr(signature).encode("utf-8")).hexdigest()
        group["parent_group_refs"] = sorted(group["parent_group_refs"].values(),
                                             key=lambda row: row["group_index"])
        group["parent_edges_sha256"] = hashlib.sha256(
            _canonical_json_bytes(group["parent_edges"])).hexdigest()
        group["edge_byte_witness_count"] = len(group["edge_byte_witnesses"])
        group["parent_group_ref_count"] = len(group["parent_group_refs"])
        ordered.append(group)
    ordered.sort(key=lambda row: (int(row["target"], 16), tuple(row["branch_sites"]),
                                  row["seed_signature_sha256"]))
    return ordered, {
        "source_edge_count": len(edges),
        "unique_signature_count": len(ordered),
        "unique_target_count": len(target_counts),
        "edge_kind_counts": dict(sorted(edge_kinds.items())),
        "parent_group_target_counts": dict(sorted(parent_targets.items())),
        "edge_target_counts": dict(sorted(target_counts.items())),
        "parent_group_reference_count": sum(row["parent_group_ref_count"] for row in ordered),
        "edge_instruction_witness_count": sum(row["edge_byte_witness_count"] for row in ordered),
    }


def trace_third_hop_groups(text, groups, pointer_cells):
    text = bytes(text)
    results = []
    for group in groups:
        target = _parse_hex(group["target"], "Third-hop child target")
        traced = _bounded_branch_state_slice(
            text, target, group["known"],
            target_start=TABLE_START, target_end=TABLE_END,
            pointer_cells=pointer_cells,
            pointer_value_pages={STATIC_POINTER_VALUE_PAGE},
            window_bytes=CHILD_WINDOW_BYTES, max_states=MAX_STATES,
            merge_branch_histories=True, capture_budget_frontier=True,
        )
        frontier = _validate_trace(group, traced, text)
        results.append({
            "target": group["target"], "branch_sites": group["branch_sites"],
            "register_state": group["register_state"],
            "seed_signature_sha256": group["seed_signature_sha256"],
            "parent_group_refs": group["parent_group_refs"],
            "parent_group_ref_count": group["parent_group_ref_count"],
            "parent_edges": group["parent_edges"],
            "parent_edges_sha256": group["parent_edges_sha256"],
            "edge_byte_witnesses": group["edge_byte_witnesses"],
            "edge_byte_witness_count": group["edge_byte_witness_count"],
            "frontier_summary": frontier, "slice": traced,
        })
    return results


def _validate_parent_group(group, text):
    _expect(isinstance(group, dict), "Second-hop parent group is malformed")
    target = _address(
        group.get("target"), "Second-hop group target", len(text),
        size=CHILD_WINDOW_BYTES,
    )
    path = group.get("branch_sites")
    _expect(
        isinstance(path, list)
        and all(isinstance(site, str) for site in path)
        and len(path) == len(set(path)),
        "Second-hop parent branch path is malformed",
    )

    known = _restore_known_state(group.get("register_state"))
    signature = (
        target,
        _state_signature(known, bool(path)),
        tuple(path),
    )
    expected_seed = hashlib.sha256(
        repr(signature).encode("utf-8")
    ).hexdigest()
    _expect(group.get("seed_signature_sha256") == expected_seed,
            "Second-hop parent seed signature differs from register/path state")

    source_edges = group.get("source_edges")
    _expect(isinstance(source_edges, list) and source_edges,
            "Second-hop parent source-edge lineage is missing")
    _expect(
        group.get("source_edges_sha256") == hashlib.sha256(
            _canonical_json_bytes(source_edges)
        ).hexdigest(),
        "Second-hop parent source-edge digest mismatch",
    )
    for source_edge in source_edges:
        _expect(isinstance(source_edge, dict),
                "Second-hop parent source edge is malformed")
        parent_start = _address(
            source_edge.get("second_hop_target"),
            "Second-hop source parent", len(text), size=CHILD_WINDOW_BYTES,
        )
        source = _address(
            source_edge.get("from"), "Second-hop source edge", len(text)
        )
        _expect(parent_start <= source < parent_start + CHILD_WINDOW_BYTES,
                "Second-hop source edge is outside its source window")
        _expect(source_edge.get("target") == hex(target),
                "Second-hop source edge target differs from its group")
        _expect(source_edge.get("kind") in EDGE_KINDS,
                "Second-hop source edge kind is unsupported")
        _expect(source_edge.get("branch_sites") == path,
                "Second-hop source edge branch path differs from its group")
        source_known = _restore_known_state(source_edge.get("register_state"))
        _expect(
            _state_signature(source_known, bool(path))
            == _state_signature(known, bool(path)),
            "Second-hop source edge register provenance differs from its group",
        )
        lineage = source_edge.get("first_hop_lineage")
        _expect(isinstance(lineage, list) and lineage,
                "Second-hop source edge lost first-hop lineage")
        for site_value in path:
            site = _address(site_value, "Second-hop parent branch site", len(text))
            _expect(parent_start <= site < parent_start + CHILD_WINDOW_BYTES,
                    "Second-hop parent branch site is outside its source window")

    traced = group.get("slice")
    _expect(
        isinstance(traced, dict)
        and traced.get("site") == hex(target)
        and traced.get("window_end_exclusive") == hex(target + CHILD_WINDOW_BYTES)
        and traced.get("window_sha256") == hashlib.sha256(
            text[target:target + CHILD_WINDOW_BYTES]
        ).hexdigest(),
        "Second-hop parent instruction-window bytes mismatch",
    )
    expected_state = hashlib.sha256(
        repr(_state_signature(known, False)).encode("utf-8")
    ).hexdigest()
    _expect(traced.get("seed_state_sha256") == expected_state,
            "Second-hop parent seed-register state mismatch")
    _expect(
        traced.get("bounded_slice_complete") is True
        and traced.get("instruction_budget_exceeded") is False
        and traced.get("branch_history_merge_enabled") is True
        and traced.get("liveness_aware_state_merge_enabled") is True
        and traced.get("branch_path_witnesses_are_exhaustive") is False
        and traced.get("call_targets_followed") is False
        and traced.get("function_extent_verified") is False
        and traced.get("runtime_values_verified") is False,
        "Second-hop parent exceeded its authenticated bounded static scope",
    )
    return {
        "target": hex(target),
        "branch_sites": list(path),
        "seed_signature_sha256": expected_seed,
        "source_edges_sha256": group["source_edges_sha256"],
        "source_edge_count": len(source_edges),
        "window_sha256": traced["window_sha256"],
    }


def _collect_outgoing_edges(parent, text):
    edges = []
    parent_edge_count = 0
    parent_call_count = 0
    parent_outgoing_count = 0
    for group_index, group in enumerate(parent["edge_groups"]):
        parent_ref = _validate_parent_group(group, text)
        parent_ref["group_index"] = group_index
        parent_edge_count += len(group["source_edges"])
        traced = group["slice"]
        parent_call_count += len(traced.get("call_barriers", []))
        outgoing = traced.get("out_of_window_edges")
        _expect(isinstance(outgoing, list), "Parent out-of-window edge list is malformed")
        parent_outgoing_count += len(outgoing)
        for edge in outgoing:
            edges.append({
                "parent_group_ref": parent_ref,
                "from": edge.get("from"), "kind": edge.get("kind"),
                "target": edge.get("target"), "branch_sites": edge.get("branch_sites"),
                "register_state": edge.get("register_state"),
            })
    return edges, {
        "parent_source_edge_count": parent_edge_count,
        "parent_group_count": len(parent["edge_groups"]),
        "parent_call_barrier_count": parent_call_count,
        "parent_out_of_window_edge_count": parent_outgoing_count,
    }



def inspect(main_bytes, parent_report_bytes, table_report_bytes):
    if not isinstance(main_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(main_bytes)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    _expect(
        len(raw_main) == MAIN_BYTES and main_digest == MAIN_SHA256,
        "Original Switch v1.70 main SHA256/size mismatch",
    )

    parent, parent_digest = _load_second_hop_report(parent_report_bytes)
    _expect(
        isinstance(parent, dict)
        and parent.get("status") == SECOND_HOP_STATUS
        and parent.get("original_main_sha256") == MAIN_SHA256
        and parent.get("original_main_bytes") == MAIN_BYTES,
        "Second-hop parent report is not bound to the pinned original main",
    )

    table, table_digest = _load_parent_report(table_report_bytes)
    _validate_parent_report(table)
    _expect(
        parent.get("parent_report_sha256") == table_digest == TABLE_REPORT_SHA256
        and parent.get("parent_report_bytes") == TABLE_REPORT_BYTES,
        "Second-hop parent is not bound to the pinned pointer-table report",
    )

    segments, _memory = _read_image(raw_main)
    _expect(
        len(segments) == 3 and segments[0][0] == 0,
        "Original NSO text segment layout changed",
    )
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    _expect(parent.get("text_sha256") == text_digest,
            "Second-hop parent text digest differs from original main")
    pointer_cells = _pointer_cells_from_table_report(table)
    _expect(len(pointer_cells) == 214,
            "Authenticated static pointer-cell inventory changed")

    parent_summary = parent.get("summary")
    expected_parent_summary = {
        "source_edge_count": 64,
        "unique_signature_count": 34,
        "complete_group_count": 34,
        "budget_exhausted_group_count": 0,
        "call_barrier_count": 62,
        "out_of_window_edge_count": 75,
        "direct_table_write_candidate_count": 0,
        "direct_table_read_candidate_count": 0,
        "indexed_table_access_candidate_count": 0,
        "memory_loaded_alias_count": 6,
        "ambiguous_pointer_load_count": 0,
    }
    _expect(isinstance(parent_summary, dict),
            "Second-hop parent summary is missing")
    for key, expected in expected_parent_summary.items():
        _expect(parent_summary.get(key) == expected,
                "Second-hop parent summary changed: " + key)
    _expect(
        parent.get("child_window_bytes") == CHILD_WINDOW_BYTES
        and parent.get("child_state_budget") == MAX_STATES
        and parent.get("static_pointer_cell_count") == len(pointer_cells)
        and parent.get("analysis_scope", {}).get("call_targets_followed") is False
        and parent.get("analysis_scope", {}).get("function_extents_verified") is False
        and parent.get("analysis_scope", {}).get("complete_writer_census_verified") is False,
        "Second-hop parent scope or bounded configuration changed",
    )
    _expect(
        isinstance(parent.get("limits"), dict)
        and all(value is False for value in parent["limits"].values()),
        "Second-hop parent promoted a runtime or release flag",
    )

    edges, parent_counts = _collect_outgoing_edges(parent, text)
    _expect(
        len(edges) == parent_counts["parent_out_of_window_edge_count"] == 75,
        "Not every second-hop out-of-window edge was preserved",
    )
    groups, census = build_third_hop_groups(edges, text)
    results = trace_third_hop_groups(text, groups, pointer_cells)

    slices = [row["slice"] for row in results]
    outgoing = [edge for row in slices for edge in row["out_of_window_edges"]]
    outgoing_targets = Counter(
        edge["target"] for edge in outgoing if edge.get("target") is not None
    )
    summary = {
        **parent_counts,
        **census,
        "edge_instruction_witness_count": sum(
            row["edge_byte_witness_count"] for row in results
        ),
        "complete_group_count": sum(
            row["bounded_slice_complete"] for row in slices
        ),
        "budget_exhausted_group_count": sum(
            row["instruction_budget_exceeded"] for row in slices
        ),
        "reachable_state_count": sum(
            row["reachable_state_count"] for row in slices
        ),
        "liveness_state_merges": sum(
            row.get("liveness_state_merges", 0) for row in slices
        ),
        "equivalent_branch_histories_merged": sum(
            row.get("equivalent_branch_histories_merged", 0) for row in slices
        ),
        "liveness_pruned_register_count": sum(
            row.get("liveness_pruned_register_count", 0) for row in slices
        ),
        "direct_table_write_candidate_count": sum(
            len(row["direct_table_write_candidates"]) for row in slices
        ),
        "direct_table_read_candidate_count": sum(
            len(row["direct_table_read_candidates"]) for row in slices
        ),
        "indexed_table_access_candidate_count": sum(
            len(row["indexed_table_access_candidates"]) for row in slices
        ),
        "memory_loaded_alias_count": sum(
            len(row["memory_loaded_aliases"]) for row in slices
        ),
        "ambiguous_pointer_load_count": sum(
            len(row["ambiguous_pointer_loads"]) for row in slices
        ),
        "call_barrier_count": sum(
            len(row["call_barriers"]) for row in slices
        ),
        "out_of_window_edge_count": len(outgoing),
        "out_of_window_target_counts": dict(sorted(outgoing_targets.items())),
        "unknown_bound_loop_widening_count": sum(
            row.get("unknown_bound_loop_widening_count", 0) for row in slices
        ),
        "budget_frontier_state_count": sum(
            row["budget_frontier"]["frontier_state_count"] for row in slices
        ),
        "budget_frontier_queue_entry_count": sum(
            row["budget_frontier"]["queue_entries_at_budget"] for row in slices
        ),
    }

    return {
        "status": "PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "text_sha256": text_digest,
        "parent_report_sha256": parent_digest,
        "parent_report_bytes": SECOND_HOP_REPORT_BYTES,
        "parent_table_report_sha256": table_digest,
        "parent_table_report_bytes": TABLE_REPORT_BYTES,
        "child_window_bytes": CHILD_WINDOW_BYTES,
        "child_state_budget": MAX_STATES,
        "static_pointer_cell_count": len(pointer_cells),
        "parent_summary": parent_summary,
        "summary": summary,
        "edge_groups": results,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "second_hop_parent_bytes_and_sha256_verified": True,
            "pointer_table_parent_bytes_and_sha256_verified": True,
            "all_parent_second_hop_out_of_window_edges_preserved": True,
            "all_unique_target_state_path_groups_traced": True,
            "all_edge_source_instruction_bytes_verified": True,
            "all_branch_site_instruction_bytes_verified": True,
            "all_child_windows_fixed_at_0x100": True,
            "child_state_budget_fixed_at_256": True,
            "liveness_aware_state_merging_enabled": True,
            "budget_frontier_capture_enabled": True,
            "parent_branch_path_witnesses_exhaustive": False,
            "child_branch_path_witnesses_exhaustive": False,
            "calls_remain_clobber_barriers": True,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "complete_writer_census_verified": False,
        },
        "limits": {
            "producer_identity_verified": False,
            "native_consumer_abi_verified": False,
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


def run(main, parent_report, table_report, output):
    report = inspect(
        main.read_bytes(), parent_report.read_bytes(), table_report.read_bytes()
    )
    summary = report["summary"]
    if summary["complete_group_count"] + summary["budget_exhausted_group_count"] != summary["unique_signature_count"]:
        raise AssertionError("Not all third-hop child groups reached a terminal state")
    if summary["edge_instruction_witness_count"] != summary["source_edge_count"]:
        raise AssertionError("Not every third-hop source edge has a byte witness")
    if any(value is not False for value in report["limits"].values()):
        raise AssertionError("Static analysis cannot promote runtime or release flags")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_target_page_third_hop_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_PASS",
        "edges", summary["source_edge_count"],
        "signatures", summary["unique_signature_count"],
        "targets", summary["unique_target_count"],
        "complete", summary["complete_group_count"],
        "budget", summary["budget_exhausted_group_count"],
        "writes", summary["direct_table_write_candidate_count"],
        "reads", summary["direct_table_read_candidate_count"],
        "calls", summary["call_barrier_count"],
        "outgoing", summary["out_of_window_edge_count"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.table_report, args.output)
