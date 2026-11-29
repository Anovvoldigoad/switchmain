"""Trace a bounded child generation from three resumed FileLoad loops."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_budget_loop_next_hop import (
    PARENT_REPORT_BYTES, PARENT_REPORT_SHA256, build_pointer_cells, trace_parent_slices,
)
from .native_fileload_table_cfg import _read_image

ORIGINAL_MAIN_BYTES = 27701509
RESUME_REPORT_BYTES = 2667003
RESUME_REPORT_SHA256 = "d31f5c5f10ca865b6234d1e31b2570ceacbc260b908965312c86740e3ce89218"
EXPECTED_POINTER_PAGE = 0x2143000
EXPECTED_STATIC_CELL_PAGE = 0x4371000
EXPECTED_REFERENCE_SITES = ("0xab42e8", "0xc14000", "0xcd6574")
EXPECTED_LOOP_EDGE_COUNTS = {"0xab42e8": 3, "0xc14000": 153, "0xcd6574": 125}
EXPECTED_LOOP_TARGET_COUNTS = {
    "0xab42e8": {"0xab43ec": 3},
    "0xc14000": {"0xc14128": 152, "0xc142a0": 1},
    "0xcd6574": {"0xcd6684": 62, "0xcd66a0": 63},
}
EXPECTED_RESUME_SUMMARY = {
    "loop_count": 3, "complete_loop_count": 0, "budget_exhausted_loop_count": 3,
    "total_resumed_states": 12288, "direct_table_write_candidate_count": 0,
    "direct_table_read_candidate_count": 0, "indexed_table_access_candidate_count": 0,
    "memory_loaded_alias_count": 0, "ambiguous_pointer_load_count": 0,
    "call_barrier_count": 7, "out_of_window_edge_count": 281,
}
CHILD_WINDOW_BYTES = 0x100
CHILD_MAX_STATES = 256
MAX_SEEDS_PER_BATCH = 128


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be hexadecimal text")
    try:
        result = int(value, 16)
    except ValueError as error:
        raise ValueError(label + " is not valid hexadecimal text") from error
    if result < 0:
        raise ValueError(label + " must be non-negative")
    return result


def _address(value, label, text_size):
    result = _parse_hex(value, label)
    if (result & 3) or result + 4 > text_size:
        raise ValueError(label + " is unaligned or outside original AArch64 text")
    return result


def _sha256_text(value, label):
    if (not isinstance(value, str) or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)):
        raise ValueError(label + " must be lowercase SHA-256 text")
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


def _parent_slice_from_loop(loop, text_size):
    if not isinstance(loop, dict):
        raise ValueError("Resumed loop must be an object")
    site_text = loop.get("source_reference_site")
    site = _parse_hex(site_text, "Resumed loop source reference")
    if site_text not in EXPECTED_REFERENCE_SITES or (site & 3):
        raise ValueError("Resumed loop source reference is outside the pinned root set")
    if loop.get("resume_site") != hex(site + 4):
        raise ValueError("Resumed loop site no longer follows its original ADRP")
    if loop.get("target_page") != hex(EXPECTED_POINTER_PAGE):
        raise ValueError("Resumed loop target page differs from the pinned pointer page")
    if (loop.get("original_state_budget") != 256
            or loop.get("original_reachable_state_count") != 256
            or loop.get("resumed_state_budget") != 4096):
        raise ValueError("Original or resumed loop state-budget witness changed")

    window_hash = _sha256_text(loop.get("original_window_sha256"), "Original loop window hash")
    seed_hash = _sha256_text(loop.get("reconstructed_seed_state_sha256"), "Reconstructed seed hash")
    resumed = loop.get("resumed_slice")
    if not isinstance(resumed, dict):
        raise ValueError("Resumed loop slice is missing")
    if (resumed.get("site") != loop["resume_site"]
            or resumed.get("reachable_state_count") != 4096
            or resumed.get("instruction_budget_exceeded") is not True
            or resumed.get("bounded_slice_complete") is not False):
        raise ValueError("Resumed loop is not the expected incomplete 4096-state slice")
    if (resumed.get("window_sha256") != window_hash
            or resumed.get("seed_state_sha256") != seed_hash):
        raise ValueError("Resumed loop seed/window hash differs from its original witness")
    if (resumed.get("branch_history_merge_enabled") is not True
            or resumed.get("branch_path_witnesses_are_exhaustive") is not False):
        raise ValueError("Parent branch-history merge semantics changed")

    edges = resumed.get("out_of_window_edges")
    if not isinstance(edges, list) or not edges:
        raise ValueError("Resumed loop edge inventory is missing")
    for edge in edges:
        if not isinstance(edge, dict) or not isinstance(edge.get("kind"), str):
            raise ValueError("Resumed loop edge is malformed")
        _address(edge.get("from"), "Resumed edge source", text_size)
        _address(edge.get("target"), "Resumed edge target", text_size)
        if not isinstance(edge.get("register_state"), dict):
            raise ValueError("Resumed edge register state is missing")
        path = edge.get("branch_sites")
        if not isinstance(path, list) or any(not isinstance(item, str) for item in path):
            raise ValueError("Resumed edge branch path is malformed")
        for item in path:
            _address(item, "Resumed edge branch site", text_size)

    return {
        "source_reference_site": site_text,
        "target_page": loop["target_page"],
        "original_reachable_state_count": resumed["reachable_state_count"],
        "original_state_budget_exceeded": resumed["instruction_budget_exceeded"],
        "slice": resumed,
    }


def _parent_slices_from_resume_report(report, text_size):
    if (not isinstance(report, dict)
            or report.get("status") != "PINNED_FILELOAD_BUDGET_LOOP_RESUME_STATIC_ONLY"
            or report.get("original_main_sha256") != MAIN_SHA256
            or report.get("original_main_bytes") != ORIGINAL_MAIN_BYTES
            or report.get("window_bytes") != CHILD_WINDOW_BYTES
            or report.get("max_states_per_loop") != 4096):
        raise ValueError("Resume report is not the pinned three-loop 4096-state artifact")
    if report.get("summary") != EXPECTED_RESUME_SUMMARY:
        raise ValueError("Pinned resumed-loop summary changed")
    scope = report.get("analysis_scope")
    required = {
        "original_main_bytes_verified": True,
        "parent_report_bytes_and_sha256_verified": True,
        "all_three_original_reference_seeds_reconstructed": True,
        "original_seed_and_window_hashes_reproduced": True,
        "only_three_pinned_budget_slices_rerun": True,
        "parent_window_unchanged": True,
        "per_loop_state_budget_increased_only": True,
        "branch_history_merge_enabled": True,
        "branch_path_witnesses_are_exhaustive": False,
        "call_targets_followed": False,
        "function_extents_verified": False,
        "runtime_values_verified": False,
        "global_writer_census_verified": False,
    }
    if not isinstance(scope, dict) or any(scope.get(k) is not v for k, v in required.items()):
        raise ValueError("Resume report analysis-scope assertions changed")
    limits = report.get("limits")
    if not isinstance(limits, dict) or any(value is not False for value in limits.values()):
        raise ValueError("Resume report contains an unsupported positive runtime/ABI claim")

    rows = report.get("loops")
    if not isinstance(rows, list) or len(rows) != len(EXPECTED_REFERENCE_SITES):
        raise ValueError("The three resumed loop rows are missing")
    by_site = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("source_reference_site"), str):
            raise ValueError("Malformed resumed loop row")
        site = row["source_reference_site"]
        if site in by_site:
            raise ValueError("Duplicate resumed loop root")
        by_site[site] = row
    if tuple(sorted(by_site, key=lambda value: int(value, 16))) != EXPECTED_REFERENCE_SITES:
        raise ValueError("Resumed loop root inventory changed")

    parents, edge_counts, target_counts = [], {}, {}
    for site in EXPECTED_REFERENCE_SITES:
        parent = _parent_slice_from_loop(by_site[site], text_size)
        edges = parent["slice"]["out_of_window_edges"]
        edge_counts[site] = len(edges)
        target_counts[site] = dict(sorted(Counter(e["target"] for e in edges).items()))
        if edge_counts[site] != EXPECTED_LOOP_EDGE_COUNTS[site]:
            raise ValueError("Resumed edge count changed at " + site)
        if target_counts[site] != EXPECTED_LOOP_TARGET_COUNTS[site]:
            raise ValueError("Resumed target distribution changed at " + site)
        parents.append(parent)
    if sum(edge_counts.values()) != 281:
        raise ValueError("Resumed edge total changed")
    return parents, edge_counts, target_counts


def _pointer_cells_from_table_report(table_report):
    static_cells = table_report.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214
            or static_cells.get("target_page") != hex(EXPECTED_STATIC_CELL_PAGE)):
        raise ValueError("Pinned 214-cell static pointer inventory changed")
    pointer_cells = build_pointer_cells(static_cells)
    if len(pointer_cells) != 214:
        raise ValueError("Unique static pointer-cell reconstruction changed")
    return pointer_cells


def inspect(nso, resume_report_bytes, parent_table_report_bytes):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(nso)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != ORIGINAL_MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    resume_report, resume_digest = _load_exact_json(
        resume_report_bytes, RESUME_REPORT_BYTES, RESUME_REPORT_SHA256, "Pinned resume report"
    )
    table_report, table_digest = _load_exact_json(
        parent_table_report_bytes, PARENT_REPORT_BYTES, PARENT_REPORT_SHA256, "Pinned table parent"
    )
    if (resume_report.get("parent_report_sha256") != table_digest
            or resume_report.get("parent_report_bytes") != len(parent_table_report_bytes)):
        raise ValueError("Resume artifact is not bound to this exact table-pointer parent")
    if (not isinstance(table_report, dict)
            or table_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or table_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Table-pointer parent is not bound to the pinned original main")

    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    if resume_report.get("text_sha256") != text_digest:
        raise ValueError("Resume artifact text segment hash differs from original main")

    pointer_cells = _pointer_cells_from_table_report(table_report)

    parents, edge_counts, target_counts = _parent_slices_from_resume_report(resume_report, len(text))
    traced = trace_parent_slices(
        text, parents, pointer_cells,
        window_bytes=CHILD_WINDOW_BYTES,
        max_states=CHILD_MAX_STATES,
        max_seeds=MAX_SEEDS_PER_BATCH,
    )
    summary = dict(traced["summary"])
    if (summary.get("parent_edge_count") != 281
            or summary.get("unique_target_state_path_signature_count") != 281
            or summary.get("selected_seed_count") != 281
            or summary.get("stateful_slice_count") != 281
            or summary.get("invalid_target_count") != 0
            or summary.get("missing_target_edge_count") != 0
            or summary.get("seed_budget_exceeded") is not False):
        raise ValueError("Child edge accounting did not preserve all 281 unique seeds")
    if summary.get("selected_parent_incomplete_reference_sites") != list(EXPECTED_REFERENCE_SITES):
        raise ValueError("Child trace lost one or more incomplete parent-loop roots")
    summary["parent_loop_edge_counts"] = edge_counts
    summary["parent_loop_target_counts"] = target_counts

    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_RESUME_NEXT_HOP_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "text_sha256": text_digest,
        "resume_report_sha256": resume_digest,
        "resume_report_bytes": RESUME_REPORT_BYTES,
        "parent_table_report_sha256": table_digest,
        "parent_table_report_bytes": PARENT_REPORT_BYTES,
        "child_window_bytes": CHILD_WINDOW_BYTES,
        "child_max_states": CHILD_MAX_STATES,
        "summary": summary,
        "next_hop": traced,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "resume_report_bytes_and_sha256_verified": True,
            "parent_table_report_bytes_and_sha256_verified": True,
            "all_three_incomplete_parent_loops_reconstructed": True,
            "all_281_parent_edges_preserved": True,
            "all_281_target_state_path_signatures_unique": True,
            "child_window_fixed_at_0x100": True,
            "child_state_budget_fixed_at_256": True,
            "parent_branch_path_witnesses_exhaustive": False,
            "child_branch_path_witnesses_exhaustive": False,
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


def _expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def run(main, resume_report, parent_table_report, output):
    raw_main = main.read_bytes()
    resume_bytes = resume_report.read_bytes()
    table_bytes = parent_table_report.read_bytes()
    report = inspect(raw_main, resume_bytes, table_bytes)
    assert report["original_main_bytes"] == ORIGINAL_MAIN_BYTES
    assert report["summary"]["parent_edge_count"] == 281
    assert report["summary"]["unique_target_state_path_signature_count"] == 281
    assert report["summary"]["selected_seed_count"] == 281
    assert report["summary"]["stateful_slice_count"] == 281
    assert report["summary"]["parent_loop_edge_counts"] == EXPECTED_LOOP_EDGE_COUNTS
    assert report["summary"]["parent_loop_target_counts"] == EXPECTED_LOOP_TARGET_COUNTS
    assert report["summary"]["selected_parent_incomplete_reference_sites"] == list(EXPECTED_REFERENCE_SITES)
    assert report["next_hop"]["call_targets_followed"] is False
    assert report["analysis_scope"]["child_branch_path_witnesses_exhaustive"] is False
    assert all(value is False for value in report["limits"].values())

    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    _expect_reject(lambda: inspect(bytes(changed_main), resume_bytes, table_bytes), "mutated original main")
    _expect_reject(lambda: inspect(raw_main, resume_bytes + b"x", table_bytes), "mutated resume report")
    _expect_reject(lambda: inspect(raw_main, resume_bytes, table_bytes + b"x"), "mutated table report")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_resume_next_hop.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_RESUME_NEXT_HOP_PASS",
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
    parser.add_argument("--resume-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.resume_report, args.parent_table_report, args.output)
