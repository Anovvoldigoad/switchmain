"""Synthetic, negative, boundary and exact-main tests for pointer-edge resume."""
import argparse
import copy
import hashlib
import json
import struct
from pathlib import Path

from portlib.native_fileload_pointer_edge_resume import (
    CHILD_WINDOW_BYTES,
    _validate_trace,
    build_edge_groups,
    trace_groups,
    inspect,
)
from portlib.native_fileload_table_cfg import _restore_known_state

ZERO_STATE = {
    "xzr": {
        "address": 0,
        "dynamic_terms": [],
        "chain": [{"kind": "ZERO_REGISTER", "register": "xzr"}],
    }
}


def _parent_lineage(followup_target="0xc14128", site="0xc14000"):
    return [{
        "parent_reference_site": site,
        "parent_target_page": "0x2143000",
        "parent_reachable_state_count": 256,
        "parent_state_budget_exceeded": True,
        "parent_slice_complete": False,
        "from": "0xc14090" if site == "0xc14000" else "0xcd666c",
        "kind": "conditional" if site == "0xc14000" else "unconditional",
        "target": followup_target,
    }]


def _edge(target="0xc1427c", path=None, source="0xc14170",
          followup_target="0xc14128", state=None, kind="conditional",
          parent_site="0xc14000"):
    return {
        "followup_target": followup_target,
        "from": source,
        "kind": kind,
        "target": target,
        "branch_sites": list(path or ["0xc14144", "0xc14170"]),
        "register_state": copy.deepcopy(ZERO_STATE if state is None else state),
        "source_edges": _parent_lineage(followup_target, parent_site),
    }


def _expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_grouping_and_provenance():
    first = _edge(source="0xc14170")
    duplicate = _edge(source="0xc14174", kind="fallthrough")
    distinct_path = _edge(path=["0xc14148", "0xc14170"])
    groups, census = build_edge_groups(
        [first, duplicate, distinct_path], text_size=0xD00000
    )
    assert len(groups) == 2
    assert census["source_edge_count"] == 3
    assert census["unique_signature_count"] == 2
    assert census["group_target_counts"] == {"0xc1427c": 2}
    assert sorted(row["seed_signature_count"] for row in groups) == [1, 2]
    assert sum(len(row["source_edges"]) for row in groups) == 3
    assert all(len(row["seed_signature_sha256"]) == 64 for row in groups)
    _expect_reject(
        lambda: build_edge_groups([first], 0xD00000, require_pinned_census=True),
        "partial synthetic edge set in pinned-census mode",
    )

    distinct_state = copy.deepcopy(ZERO_STATE)
    distinct_state["x22"] = {
        "address": 0x1000,
        "dynamic_terms": [],
        "chain": [{"kind": "TEST_REGISTER_SOURCE", "register": "x22"}],
    }
    groups, _ = build_edge_groups(
        [first, _edge(state=distinct_state)], text_size=0xD00000
    )
    assert len(groups) == 2


def synthetic_negative_and_boundary_cases():
    valid = _edge()
    bad = copy.deepcopy(valid)
    bad["followup_target"] = "0xc14124"
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "unknown parent window")

    bad = copy.deepcopy(valid)
    bad["kind"] = "call"
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "unknown edge kind")

    bad = copy.deepcopy(valid)
    bad["register_state"] = {"x31": ZERO_STATE["xzr"]}
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "invalid register")

    bad = copy.deepcopy(valid)
    bad["branch_sites"] = ["0xc14144", "0xc14144"]
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "duplicate branch witness")

    bad = copy.deepcopy(valid)
    bad["branch_sites"] = ["0xc14228"]
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "branch witness outside parent window")

    bad = copy.deepcopy(valid)
    bad["source_edges"][0]["target"] = "0xc1412c"
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "parent target mismatch")

    bad = copy.deepcopy(valid)
    bad["source_edges"][0]["parent_state_budget_exceeded"] = False
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "parent budget witness mismatch")

    bad = copy.deepcopy(valid)
    bad["from"] = "0xd00000"
    _expect_reject(lambda: build_edge_groups([bad], 0xD00000), "source outside text")

    # A 0x100-byte child window ending exactly at text_size is valid.
    boundary_size = 0xC1432C
    boundary = _edge(target=hex(boundary_size - CHILD_WINDOW_BYTES))
    groups, _ = build_edge_groups([boundary], boundary_size)
    assert groups[0]["target"] == hex(boundary_size - CHILD_WINDOW_BYTES)
    _expect_reject(
        lambda: build_edge_groups([boundary], boundary_size - 4),
        "child window extends four bytes past text",
    )


def synthetic_trace_and_byte_integrity():
    text = bytearray(0x200)
    struct.pack_into("<I", text, 0x00, 0xD65F03C0)  # RET
    struct.pack_into("<I", text, 0x100, 0xD65F03C0)  # RET
    groups = []
    for target in ("0x0", "0x100"):
        known = _restore_known_state(ZERO_STATE)
        groups.append({
            "target": target,
            "branch_sites": [],
            "register_state": ZERO_STATE,
            "known": known,
            "source_edges": [],
            "seed_signature_count": 1,
            "seed_signature_sha256": "0" * 64,
        })
    results = trace_groups(bytes(text), groups, {})
    assert len(results) == 2
    assert all(row["slice"]["bounded_slice_complete"] for row in results)
    assert all(row["slice"]["branch_history_merge_enabled"] for row in results)
    assert all(row["frontier_summary"]["state_count"] == 0 for row in results)

    original = results[0]["slice"]
    tampered = copy.deepcopy(original)
    tampered["window_sha256"] = "0" * 64
    _expect_reject(
        lambda: _validate_trace(groups[0], tampered, bytes(text)),
        "tampered child instruction-window digest",
    )
    changed = bytearray(text)
    struct.pack_into("<I", changed, 0x00, 0xD503201F)  # NOP replaces RET
    _expect_reject(
        lambda: _validate_trace(groups[0], original, bytes(changed)),
        "changed child instruction bytes",
    )


def run_exact(main, parent_report, output):
    synthetic_grouping_and_provenance()
    synthetic_negative_and_boundary_cases()
    synthetic_trace_and_byte_integrity()

    raw_main = main.read_bytes()
    raw_parent = parent_report.read_bytes()
    report = inspect(raw_main, raw_parent)
    summary = report["summary"]
    assert report["original_main_sha256"] == (
        "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
    )
    assert report["original_main_bytes"] == 27701509
    assert report["parent_report_bytes"] == len(raw_parent)
    assert report["parent_report_sha256"] == hashlib.sha256(raw_parent).hexdigest()
    assert summary["source_edge_count"] == 399
    assert summary["unique_signature_count"] == 43
    assert summary["unique_target_count"] == 7
    assert summary["complete_group_count"] + summary["budget_exhausted_group_count"] == 43
    assert sum(row["seed_signature_count"] for row in report["edge_groups"]) == 399
    assert sum(len(row["source_edges"]) for row in report["edge_groups"]) == 399
    assert report["analysis_scope"]["call_targets_followed"] is False
    assert report["analysis_scope"]["function_extents_verified"] is False
    assert report["analysis_scope"]["complete_writer_census_verified"] is False
    assert all(value is False for value in report["limits"].values())

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_pointer_edge_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_POINTER_EDGE_RESUME_TEST_PASS",
        "edges", summary["source_edge_count"],
        "signatures", summary["unique_signature_count"],
        "complete", summary["complete_group_count"],
        "budget", summary["budget_exhausted_group_count"],
        "writes", summary["direct_table_write_candidate_count"],
        "reads", summary["direct_table_read_candidate_count"],
        "STATIC_ONLY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_report, args.output)
