"""Read-only liveness-merged continuation of target-page pointer-state second-hop edges."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .native_fileload_resume_next_hop_followup import (
    MAIN_BYTES, MAIN_SHA256, STATIC_POINTER_VALUE_PAGE, CHILD_WINDOW_BYTES,
    _pointer_cells_from_table_report,
)
from .native_fileload_pointer_edge_resume import (
    PARENT_REPORT_BYTES, _load_parent_report, _validate_parent_report,
    _parse_hex, _address,
)
from .native_fileload_resume_next_hop_liveness import _validate_budget_frontier
from .native_fileload_table_cfg import (
    TABLE_START, TABLE_END, _bounded_branch_state_slice, _read_image,
    _restore_known_state, _state_signature,
)

MAX_STATES = 256
EDGE_KINDS = {"conditional", "unconditional", "fallthrough"}


def _expect(condition, message):
    if not condition:
        raise ValueError(message)


def _canonical_json_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def _validate_first_hop_lineage(source_edges, second_hop_target, text_size):
    _expect(isinstance(source_edges, list) and source_edges,
            "Second-hop edge must retain first-hop lineage")
    normalized = []
    for row in source_edges:
        _expect(isinstance(row, dict), "First-hop lineage row is malformed")
        _expect(row.get("parent_hop_number") == 1,
                "Unexpected parent hop number")
        parent_target = _address(
            row.get("parent_target"), "First-hop parent target", text_size,
            size=CHILD_WINDOW_BYTES,
        )
        source = _address(row.get("from"), "First-hop source", text_size)
        _expect(parent_target <= source < parent_target + CHILD_WINDOW_BYTES,
                "First-hop source is outside its parent window")
        target = _address(
            row.get("target"), "First-hop target", text_size,
            size=CHILD_WINDOW_BYTES,
        )
        _expect(target == second_hop_target,
                "First-hop lineage target differs from second-hop seed")
        _expect(row.get("first_hop_target") == row.get("parent_target"),
                "First-hop target witness is inconsistent")
        _expect(row.get("kind") in EDGE_KINDS,
                "First-hop lineage edge kind is unsupported")
        ancestors = row.get("first_hop_source_edges")
        _expect(isinstance(ancestors, list) and ancestors,
                "First-hop source-edge ancestry is missing")
        for ancestor in ancestors:
            _expect(isinstance(ancestor, dict),
                    "First-hop source-edge ancestry row is malformed")
            _address(ancestor.get("source_reference_site"),
                     "Original reference site", text_size)
            _address(ancestor.get("from"), "Original edge source", text_size)
            ancestor_target = _address(
                ancestor.get("target"), "Original edge target", text_size,
                size=CHILD_WINDOW_BYTES,
            )
            _expect(ancestor_target == parent_target,
                    "Original edge target differs from first-hop parent")
            _expect(ancestor.get("kind") in EDGE_KINDS,
                    "Original edge kind is unsupported")
        normalized.append({
            "parent_hop_number": 1,
            "parent_target": row["parent_target"],
            "from": row["from"],
            "kind": row["kind"],
            "target": row["target"],
            "first_hop_target": row["first_hop_target"],
            "first_hop_source_edges": ancestors,
        })
    return normalized


def build_edge_groups(edges, text_size):
    """Group only equal target, full register provenance, and ordered branch path."""
    _expect(isinstance(edges, list) and edges,
            "Target-page second-hop edge inventory must be non-empty")
    groups = {}
    edge_kinds, parent_targets, target_counts = Counter(), Counter(), Counter()
    for edge in edges:
        _expect(isinstance(edge, dict), "Second-hop edge must be an object")
        parent_start = _address(
            edge.get("second_hop_target"), "Second-hop parent target",
            text_size, size=CHILD_WINDOW_BYTES,
        )
        source = _address(edge.get("from"), "Second-hop edge source", text_size)
        target = _address(
            edge.get("target"), "Second-hop edge target", text_size,
            size=CHILD_WINDOW_BYTES,
        )
        _expect(parent_start <= source < parent_start + CHILD_WINDOW_BYTES,
                "Second-hop edge source is outside its parent window")
        kind = edge.get("kind")
        _expect(kind in EDGE_KINDS, "Second-hop edge kind is unsupported")
        path = edge.get("branch_sites")
        _expect(
            isinstance(path, list)
            and all(isinstance(site, str) for site in path)
            and len(path) == len(set(path)),
            "Second-hop branch path is malformed or duplicated",
        )
        for branch_site in path:
            branch = _address(branch_site, "Second-hop branch witness", text_size)
            _expect(parent_start <= branch < parent_start + CHILD_WINDOW_BYTES,
                    "Second-hop branch witness is outside its parent window")

        serialized_state = edge.get("register_state")
        known = _restore_known_state(serialized_state)
        lineage = _validate_first_hop_lineage(
            edge.get("source_edges"), parent_start, text_size
        )
        state_signature = _state_signature(known, bool(path))
        key = (target, state_signature, tuple(path))
        group = groups.get(key)
        if group is None:
            group = {
                "target": hex(target), "register_state": serialized_state,
                "known": known, "branch_sites": list(path), "source_edges": [],
            }
            groups[key] = group
        group["source_edges"].append({
            "second_hop_target": hex(parent_start), "from": hex(source),
            "kind": kind, "target": hex(target), "branch_sites": list(path),
            "register_state": serialized_state, "first_hop_lineage": lineage,
        })
        edge_kinds[kind] += 1
        parent_targets[hex(parent_start)] += 1
        target_counts[hex(target)] += 1

    ordered = []
    for group in groups.values():
        signature = (
            int(group["target"], 16),
            _state_signature(group["known"], bool(group["branch_sites"])),
            tuple(group["branch_sites"]),
        )
        group["seed_signature_sha256"] = hashlib.sha256(
            repr(signature).encode("utf-8")
        ).hexdigest()
        group["source_edges_sha256"] = hashlib.sha256(
            _canonical_json_bytes(group["source_edges"])
        ).hexdigest()
        ordered.append(group)
    ordered.sort(key=lambda row: (
        int(row["target"], 16), tuple(row["branch_sites"]),
        row["seed_signature_sha256"],
    ))
    return ordered, {
        "source_edge_count": len(edges),
        "unique_signature_count": len(ordered),
        "unique_target_count": len(target_counts),
        "edge_kind_counts": dict(sorted(edge_kinds.items())),
        "second_hop_parent_counts": dict(sorted(parent_targets.items())),
        "edge_target_counts": dict(sorted(target_counts.items())),
    }


def _validate_trace(group, traced, text):
    start = _parse_hex(group["target"], "Child target")
    end = start + CHILD_WINDOW_BYTES
    _expect(
        traced.get("window_end_exclusive") == hex(end)
        and traced.get("window_sha256") ==
        hashlib.sha256(bytes(text[start:end])).hexdigest(),
        "Child trace window bytes differ from original main",
    )
    seed_digest = hashlib.sha256(
        repr(_state_signature(group["known"], False)).encode("utf-8")
    ).hexdigest()
    _expect(traced.get("seed_state_sha256") == seed_digest,
            "Child trace seed register provenance differs from parent")
    _expect(
        traced.get("branch_history_merge_enabled") is True
        and traced.get("liveness_aware_state_merge_enabled") is True
        and traced.get("branch_path_witnesses_are_exhaustive") is False
        and traced.get("call_targets_followed") is False
        and traced.get("function_extent_verified") is False
        and traced.get("runtime_values_verified") is False,
        "Child trace exceeded its bounded static-only scope",
    )
    return _validate_budget_frontier(traced, text)


def trace_groups(text, groups, pointer_cells):
    _expect(isinstance(text, (bytes, bytearray, memoryview)),
            "AArch64 text must be bytes-like")
    _expect(isinstance(groups, list) and groups,
            "Second-hop child groups must be non-empty")
    text = bytes(text)
    results = []
    for group in groups:
        target = _parse_hex(group.get("target"), "Child target")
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
            "target": group["target"],
            "branch_sites": list(group["branch_sites"]),
            "register_state": group["register_state"],
            "seed_signature_sha256": group["seed_signature_sha256"],
            "source_edges_sha256": group["source_edges_sha256"],
            "source_edges": group["source_edges"],
            "frontier_summary": frontier,
            "slice": traced,
        })
    return results


def inspect(main_bytes, parent_report_bytes):
    _expect(isinstance(main_bytes, (bytes, bytearray, memoryview)),
            "Original main must be bytes-like")
    raw_main = bytes(main_bytes)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    _expect(len(raw_main) == MAIN_BYTES and main_digest == MAIN_SHA256,
            "Original Switch v1.70 main SHA256/size mismatch")
    parent, parent_digest = _load_parent_report(parent_report_bytes)
    _validate_parent_report(parent)

    second = parent.get("target_page_pointer_state_second_hop")
    _expect(
        isinstance(second, dict)
        and second.get("status") == "BOUNDED_POINTER_STATE_SECOND_HOP_STATIC_ONLY"
        and second.get("hop_number") == 2
        and second.get("pointer_value_pages") == [hex(STATIC_POINTER_VALUE_PAGE)],
        "Authenticated target-page second-hop parent is missing or changed",
    )
    edges, parent_slices, calls = (
        second.get("next_hop_edges"),
        second.get("stateful_slices"),
        second.get("call_barriers"),
    )
    _expect(
        isinstance(edges, list) and edges
        and second.get("next_hop_edge_count") == len(edges)
        and isinstance(parent_slices, list)
        and second.get("stateful_slice_count") == len(parent_slices)
        and isinstance(calls, list)
        and second.get("call_barrier_count") == len(calls),
        "Second-hop parent arrays do not match their authenticated counts",
    )
    _expect(
        second.get("call_targets_followed") is False
        and second.get("function_extents_verified") is False
        and second.get("runtime_values_verified") is False
        and second.get("global_writer_census_complete") is False
        and second.get("selected_seed_paths_exhaustive") is False,
        "Second-hop parent scope was promoted beyond static evidence",
    )

    segments, _memory = _read_image(raw_main)
    _expect(len(segments) == 3 and segments[0][0] == 0,
            "Original NSO text segment layout changed")
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    pointer_cells = _pointer_cells_from_table_report(parent)
    _expect(len(pointer_cells) == 214,
            "Authenticated static pointer-cell inventory changed")

    groups, census = build_edge_groups(edges, len(text))
    results = trace_groups(text, groups, pointer_cells)
    _expect(sum(len(row["source_edges"]) for row in results) == len(edges),
            "Not every parent second-hop edge was preserved")
    slices = [row["slice"] for row in results]
    outgoing = [edge for row in results
                for edge in row["slice"]["out_of_window_edges"]]
    outgoing_targets = Counter(
        edge["target"] for edge in outgoing if edge.get("target") is not None
    )
    summary = {
        **census,
        "parent_stateful_slice_count": len(parent_slices),
        "parent_call_barrier_count": len(calls),
        "complete_group_count": sum(row["bounded_slice_complete"] for row in slices),
        "budget_exhausted_group_count": sum(row["instruction_budget_exceeded"] for row in slices),
        "reachable_state_count": sum(row["reachable_state_count"] for row in slices),
        "liveness_state_merges": sum(row.get("liveness_state_merges", 0) for row in slices),
        "equivalent_branch_histories_merged": sum(row.get("equivalent_branch_histories_merged", 0) for row in slices),
        "liveness_pruned_register_count": sum(row.get("liveness_pruned_register_count", 0) for row in slices),
        "direct_table_write_candidate_count": sum(len(row["direct_table_write_candidates"]) for row in slices),
        "direct_table_read_candidate_count": sum(len(row["direct_table_read_candidates"]) for row in slices),
        "indexed_table_access_candidate_count": sum(len(row["indexed_table_access_candidates"]) for row in slices),
        "memory_loaded_alias_count": sum(len(row["memory_loaded_aliases"]) for row in slices),
        "ambiguous_pointer_load_count": sum(len(row["ambiguous_pointer_loads"]) for row in slices),
        "call_barrier_count": sum(len(row["call_barriers"]) for row in slices),
        "out_of_window_edge_count": len(outgoing),
        "out_of_window_target_counts": dict(sorted(outgoing_targets.items())),
        "unknown_bound_loop_widening_count": sum(row.get("unknown_bound_loop_widening_count", 0) for row in slices),
        "budget_frontier_state_count": sum(row["budget_frontier"]["frontier_state_count"] for row in slices),
        "budget_frontier_queue_entry_count": sum(row["budget_frontier"]["queue_entries_at_budget"] for row in slices),
    }
    return {
        "status": "PINNED_FILELOAD_TARGET_PAGE_SECOND_HOP_RESUME_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "text_sha256": text_digest,
        "parent_report_sha256": parent_digest,
        "parent_report_bytes": PARENT_REPORT_BYTES,
        "child_window_bytes": CHILD_WINDOW_BYTES,
        "child_state_budget": MAX_STATES,
        "static_pointer_cell_count": len(pointer_cells),
        "summary": summary,
        "edge_groups": results,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "parent_table_report_bytes_and_sha256_verified": True,
            "all_parent_second_hop_edges_preserved": True,
            "all_unique_target_state_path_groups_traced": True,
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


def run(main, parent_report, output):
    report = inspect(main.read_bytes(), parent_report.read_bytes())
    summary = report["summary"]
    if summary["complete_group_count"] + summary["budget_exhausted_group_count"] != summary["unique_signature_count"]:
        raise AssertionError("Not all second-hop child groups reached a terminal state")
    if any(value is not False for value in report["limits"].values()):
        raise AssertionError("Static analysis cannot promote runtime or release flags")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_target_page_second_hop_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_TARGET_PAGE_SECOND_HOP_RESUME_PASS",
        "edges", summary["source_edge_count"],
        "signatures", summary["unique_signature_count"],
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
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.output)
