"""Liveness-merged, read-only continuation of FileLoad pointer-page next-hop edges."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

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
)
from .native_fileload_resume_next_hop_liveness import _validate_budget_frontier

PARENT_REPORT_BYTES = 202327838
PARENT_REPORT_SHA256 = "b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367"
LOOP_REFERENCE_PAGE = 0x2143000
MAX_STATES = 256
EXPECTED_FOLLOWUP_TARGETS = ("0xc14128", "0xc142a0", "0xcd6684")
EXPECTED_PARENT_SITES = ("0xc14000", "0xcd6574")
EXPECTED_PARENT_SITE_TARGETS = {
    "0xc14000": ("0xc14128", "0xc142a0"),
    "0xcd6574": ("0xcd6684",),
}
EXPECTED_EDGE_KINDS = {"conditional", "unconditional", "fallthrough"}
EXPECTED_PARENT_EDGE_KINDS = {"conditional", "unconditional"}
EXPECTED_FOLLOWUP_TARGET_COUNTS = {
    "0xc14128": 390, "0xc142a0": 1, "0xcd6684": 8,
}
EXPECTED_PARENT_SITE_COUNTS = {"0xc14000": 391, "0xcd6574": 8}
EXPECTED_EDGE_KIND_COUNTS = {
    "conditional": 214, "unconditional": 125, "fallthrough": 60,
}
EXPECTED_TARGET_COUNTS = {
    "0xc1412c": 1, "0xc14228": 60, "0xc14254": 30,
    "0xc1425c": 30, "0xc14268": 60, "0xc1427c": 210,
    "0xcd6678": 8,
}
EXPECTED_GROUP_TARGET_COUNTS = {
    "0xc1412c": 1, "0xc14228": 6, "0xc14254": 3,
    "0xc1425c": 3, "0xc14268": 6, "0xc1427c": 21,
    "0xcd6678": 3,
}
EXPECTED_EDGE_COUNT = 399
EXPECTED_GROUP_COUNT = 43


def _expect(condition, message):
    if not condition:
        raise ValueError(message)


def _canonical_json_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be hexadecimal text")
    try:
        result = int(value, 16)
    except ValueError as error:
        raise ValueError(label + " is not valid hexadecimal text") from error
    if result < 0 or value != hex(result):
        raise ValueError(label + " is not canonical lowercase hexadecimal text")
    return result


def _address(value, label, text_size, size=4):
    result = _parse_hex(value, label)
    if (result & 3) or result + size > text_size:
        raise ValueError(label + " is unaligned or outside original AArch64 text")
    return result


def _load_parent_report(raw):
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError("Parent pointer-table report must be bytes-like")
    data = bytes(raw)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != PARENT_REPORT_BYTES or digest != PARENT_REPORT_SHA256:
        raise ValueError("Parent pointer-table report SHA256/size mismatch")
    try:
        report = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Parent pointer-table report is not valid JSON") from error
    return report, digest


def _validate_parent_report(report):
    _expect(
        isinstance(report, dict)
        and report.get("status") ==
        "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
        and report.get("original_main_sha256") == MAIN_SHA256,
        "Parent pointer-table report is not bound to the pinned original main",
    )
    followups = report.get("pointer_page_budget_edge_followups")
    _expect(
        isinstance(followups, dict)
        and followups.get("status") ==
        "BOUNDED_POINTER_PAGE_BUDGET_EDGE_FOLLOWUPS_STATIC_ONLY",
        "Parent pointer-page edge follow-up section is missing",
    )
    expected = {
        "observed_parent_edge_count": 37,
        "unique_seed_count": 37,
        "selected_seed_count": 37,
        "seed_budget": 64,
        "seed_budget_exceeded": False,
        "missing_target_edge_count": 0,
        "invalid_target_count": 0,
        "selected_parent_incomplete_slice_count": 3,
        "stateful_slice_count": 37,
        "stateful_slice_complete_count": 37,
        "selected_seed_windows_complete": True,
        "selected_seed_paths_exhaustive": False,
        "direct_table_write_candidate_count": 0,
        "direct_table_read_candidate_count": 0,
        "indexed_table_access_candidate_count": 0,
        "memory_loaded_alias_count": 0,
        "ambiguous_pointer_load_count": 0,
        "call_barrier_count": 33,
        "next_hop_edge_count": EXPECTED_EDGE_COUNT,
        "call_targets_followed": False,
        "function_extents_verified": False,
        "runtime_values_verified": False,
    }
    _expect(
        all(followups.get(key) == value for key, value in expected.items()),
        "Parent pointer-page follow-up metrics or scope changed",
    )
    _expect(
        isinstance(followups.get("next_hop_edges"), list)
        and len(followups["next_hop_edges"]) == EXPECTED_EDGE_COUNT
        and len(followups.get("stateful_slices", [])) == 37
        and len(followups.get("call_barriers", [])) == 33,
        "Parent pointer-page edge arrays do not match their authenticated counts",
    )
    scope = report.get("analysis_scope")
    _expect(
        isinstance(scope, dict)
        and scope.get("pointer_page_budget_edge_followups_sliced") is True
        and scope.get("pointer_page_budget_edge_followups_bounded_one_additional_window") is True
        and scope.get("pointer_page_budget_edge_followups_paths_exhaustive") is False
        and scope.get("direct_and_authenticated_calls_are_clobber_barriers") is True
        and scope.get("function_extents_or_object_types_inferred") is False,
        "Parent pointer-page analysis scope changed",
    )
    limits = report.get("limits")
    _expect(
        isinstance(limits, dict) and all(value is False for value in limits.values()),
        "Parent pointer-table report contains a positive runtime/ABI claim",
    )
    return followups


def _validate_parent_lineage(lineage, followup_target, text_size):
    _expect(
        isinstance(lineage, list) and len(lineage) == 1
        and isinstance(lineage[0], dict),
        "Each next-hop edge must retain exactly one parent-edge witness",
    )
    parent = lineage[0]
    site = parent.get("parent_reference_site")
    _expect(site in EXPECTED_PARENT_SITES, "Parent reference site is outside the pinned set")
    _expect(
        parent.get("parent_target_page") == hex(LOOP_REFERENCE_PAGE)
        and parent.get("parent_reachable_state_count") == 256
        and parent.get("parent_state_budget_exceeded") is True
        and parent.get("parent_slice_complete") is False,
        "Parent edge no longer carries the incomplete 256-state witness",
    )
    _expect(
        followup_target in EXPECTED_PARENT_SITE_TARGETS[site]
        and parent.get("target") == followup_target,
        "Parent lineage target differs from the pinned follow-up target",
    )
    _expect(
        parent.get("kind") in EXPECTED_PARENT_EDGE_KINDS,
        "Parent edge kind is outside the pinned branch set",
    )
    _address(parent.get("from"), "Parent edge source", text_size)
    _address(parent.get("target"), "Parent edge target", text_size)
    return {
        "parent_reference_site": site,
        "parent_target_page": parent["parent_target_page"],
        "parent_reachable_state_count": parent["parent_reachable_state_count"],
        "parent_state_budget_exceeded": parent["parent_state_budget_exceeded"],
        "parent_slice_complete": parent["parent_slice_complete"],
        "from": parent["from"],
        "kind": parent["kind"],
        "target": parent["target"],
    }


def build_edge_groups(edges, text_size, require_pinned_census=False):
    """Group identical target/state/path rows; optionally enforce the exact parent census."""
    if not isinstance(require_pinned_census, bool):
        raise ValueError("Pinned-census mode must be boolean")
    if not isinstance(edges, list) or not edges:
        raise ValueError("Pointer-page next-hop edge inventory must be non-empty")

    groups = {}
    edge_kinds = Counter()
    followup_counts = Counter()
    parent_counts = Counter()
    target_counts = Counter()

    for edge in edges:
        _expect(isinstance(edge, dict), "Next-hop edge must be an object")
        followup_target = edge.get("followup_target")
        _expect(
            followup_target in EXPECTED_FOLLOWUP_TARGETS,
            "Next-hop edge has an unexpected parent-window target",
        )
        parent_start = _address(
            followup_target, "Follow-up parent target", text_size,
            size=CHILD_WINDOW_BYTES,
        )
        source = _address(edge.get("from"), "Next-hop edge source", text_size)
        target = _address(
            edge.get("target"), "Next-hop edge target", text_size,
            size=CHILD_WINDOW_BYTES,
        )
        _expect(
            parent_start <= source < parent_start + CHILD_WINDOW_BYTES,
            "Next-hop edge source is outside its authenticated parent window",
        )
        kind = edge.get("kind")
        _expect(kind in EXPECTED_EDGE_KINDS, "Next-hop edge kind is not supported")

        path = edge.get("branch_sites")
        _expect(
            isinstance(path, list) and path and len(path) == len(set(path)),
            "Next-hop branch path must be non-empty and duplicate-free",
        )
        for branch_site in path:
            branch = _address(branch_site, "Next-hop branch site", text_size)
            _expect(
                parent_start <= branch < parent_start + CHILD_WINDOW_BYTES,
                "Next-hop branch witness is outside its authenticated parent window",
            )

        serialized_state = edge.get("register_state")
        known = _restore_known_state(serialized_state)
        lineage = _validate_parent_lineage(
            edge.get("source_edges"), followup_target, text_size
        )
        state_signature = _state_signature(known, True)
        key = (target, state_signature, tuple(path))
        group = groups.get(key)
        if group is None:
            group = {
                "target": hex(target),
                "branch_sites": list(path),
                "register_state": serialized_state,
                "known": known,
                "source_edges": [],
            }
            groups[key] = group

        group["source_edges"].append({
            "followup_target": followup_target,
            "from": hex(source),
            "kind": kind,
            "target": hex(target),
            "branch_sites": list(path),
            "parent_lineage": lineage,
        })
        edge_kinds[kind] += 1
        followup_counts[followup_target] += 1
        parent_counts[lineage["parent_reference_site"]] += 1
        target_counts[hex(target)] += 1

    ordered = sorted(
        groups.values(),
        key=lambda row: (
            int(row["target"], 16),
            tuple(row["branch_sites"]),
            _canonical_json_bytes(row["register_state"]),
        ),
    )
    for group in ordered:
        group["source_edges"].sort(key=_canonical_json_bytes)
        group["seed_signature_count"] = len(group["source_edges"])
        group["seed_signature_sha256"] = hashlib.sha256(
            _canonical_json_bytes({
                "target": group["target"],
                "register_state": group["register_state"],
                "branch_sites": group["branch_sites"],
            })
        ).hexdigest()

    census = {
        "edge_kind_counts": dict(sorted(edge_kinds.items())),
        "followup_target_counts": dict(sorted(followup_counts.items())),
        "parent_reference_site_counts": dict(sorted(parent_counts.items())),
        "edge_target_counts": dict(sorted(target_counts.items())),
        "source_edge_count": len(edges),
        "unique_signature_count": len(ordered),
        "unique_target_count": len(target_counts),
        "group_target_counts": dict(sorted(Counter(
            row["target"] for row in ordered
        ).items())),
    }
    if require_pinned_census:
        _expect(census["source_edge_count"] == EXPECTED_EDGE_COUNT,
                "Pointer-page edge count differs from the pinned parent")
        _expect(census["unique_signature_count"] == EXPECTED_GROUP_COUNT,
                "Pointer-page target/state/path signature count changed")
        _expect(census["edge_kind_counts"] == EXPECTED_EDGE_KIND_COUNTS,
                "Pointer-page edge-kind census changed")
        _expect(census["followup_target_counts"] == EXPECTED_FOLLOWUP_TARGET_COUNTS,
                "Pointer-page follow-up target census changed")
        _expect(census["parent_reference_site_counts"] == EXPECTED_PARENT_SITE_COUNTS,
                "Pointer-page parent reference census changed")
        _expect(census["edge_target_counts"] == EXPECTED_TARGET_COUNTS,
                "Pointer-page target census changed")
        _expect(census["group_target_counts"] == EXPECTED_GROUP_TARGET_COUNTS,
                "Pointer-page target/state/path group census changed")
    return ordered, census


def _validate_trace(group, traced, text):
    site = _parse_hex(group["target"], "Child target")
    window_end = site + CHILD_WINDOW_BYTES
    _expect(
        traced.get("site") == hex(site)
        and traced.get("window_end_exclusive") == hex(window_end),
        "Child trace window differs from its authenticated seed",
    )
    _expect(
        traced.get("window_sha256") ==
        hashlib.sha256(text[site:window_end]).hexdigest(),
        "Child trace instruction bytes differ from original main",
    )
    seed_digest = hashlib.sha256(
        repr(_state_signature(group["known"], False)).encode("utf-8")
    ).hexdigest()
    _expect(
        traced.get("seed_state_sha256") == seed_digest,
        "Child trace register-state provenance differs from its seed",
    )
    _expect(
        traced.get("branch_history_merge_enabled") is True
        and traced.get("liveness_aware_state_merge_enabled") is True
        and traced.get("branch_path_witnesses_are_exhaustive") is False
        and traced.get("call_targets_followed") is False
        and traced.get("function_extent_verified") is False
        and traced.get("runtime_values_verified") is False,
        "Child trace exceeded its static-only scope",
    )
    frontier = _validate_budget_frontier(traced, text)
    return frontier


def trace_groups(text, groups, pointer_cells):
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    text = bytes(text)
    if not isinstance(groups, list) or not groups:
        raise ValueError("Child edge groups must be a non-empty list")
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
            "seed_signature_count": group["seed_signature_count"],
            "source_edges": group["source_edges"],
            "frontier_summary": frontier,
            "slice": traced,
        })
    return results


def inspect(main_bytes, parent_report_bytes):
    if not isinstance(main_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(main_bytes)
    digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != MAIN_BYTES or digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    parent, parent_digest = _load_parent_report(parent_report_bytes)
    followups = _validate_parent_report(parent)
    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO text segment layout changed")
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    pointer_cells = _pointer_cells_from_table_report(parent)
    if len(pointer_cells) != 214:
        raise ValueError("Authenticated static pointer-cell inventory changed")

    groups, census = build_edge_groups(
        followups["next_hop_edges"], len(text), require_pinned_census=True
    )
    results = trace_groups(text, groups, pointer_cells)
    slices = [row["slice"] for row in results]
    outgoing = [
        edge for result in results for edge in result["slice"]["out_of_window_edges"]
    ]
    outgoing_targets = Counter(
        edge["target"] for edge in outgoing if edge.get("target") is not None
    )
    summary = {
        **census,
        "complete_group_count": sum(row["bounded_slice_complete"] for row in slices),
        "budget_exhausted_group_count": sum(
            row["instruction_budget_exceeded"] for row in slices
        ),
        "reachable_state_count": sum(row["reachable_state_count"] for row in slices),
        "liveness_state_merges": sum(row.get("liveness_state_merges", 0) for row in slices),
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
        "memory_loaded_alias_count": sum(len(row["memory_loaded_aliases"]) for row in slices),
        "ambiguous_pointer_load_count": sum(
            len(row["ambiguous_pointer_loads"]) for row in slices
        ),
        "call_barrier_count": sum(len(row["call_barriers"]) for row in slices),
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
        "status": "PINNED_FILELOAD_POINTER_EDGE_RESUME_STATIC_ONLY",
        "original_main_sha256": digest,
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
            "parent_pointer_table_report_bytes_and_sha256_verified": True,
            "all_399_parent_edges_preserved": True,
            "all_43_target_state_path_signatures_preserved": True,
            "all_child_windows_fixed_at_0x100": True,
            "child_state_budget_fixed_at_256": True,
            "liveness_aware_state_merging_enabled": True,
            "budget_frontier_capture_enabled": True,
            "budget_frontier_instruction_bytes_verified": True,
            "budget_frontier_register_provenance_digest_verified": True,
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
    if summary["source_edge_count"] != EXPECTED_EDGE_COUNT:
        raise AssertionError("Expected all 399 authenticated parent edges")
    if summary["unique_signature_count"] != EXPECTED_GROUP_COUNT:
        raise AssertionError("Expected all 43 exact target/state/path signatures")
    if (summary["complete_group_count"] + summary["budget_exhausted_group_count"]
            != EXPECTED_GROUP_COUNT):
        raise AssertionError("Not all 43 child windows have a terminal budget state")
    if any(value is not False for value in report["limits"].values()):
        raise AssertionError("Static analysis cannot promote runtime or release flags")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_pointer_edge_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_POINTER_EDGE_RESUME_PASS",
        "parent_edges", summary["source_edge_count"],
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
