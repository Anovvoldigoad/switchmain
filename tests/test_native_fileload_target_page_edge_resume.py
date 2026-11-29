"""Synthetic, negative, boundary and exact-main tests for target-page edge resume."""
import argparse
import copy
import hashlib
import json
import struct
from pathlib import Path

from portlib.native_fileload_target_page_edge_resume import (
    _validate_trace, build_edge_groups, trace_groups, inspect,
)

ZERO_STATE = {
    "xzr": {
        "address": 0,
        "dynamic_terms": [],
        "chain": [{"kind": "ZERO_REGISTER", "register": "xzr"}],
    }
}


def _lineage(second_target="0x100", parent_target="0x80"):
    return [{
        "parent_hop_number": 1,
        "parent_target": parent_target,
        "from": "0x90",
        "kind": "conditional",
        "target": second_target,
        "first_hop_target": parent_target,
        "first_hop_source_edges": [{
            "source_reference_site": "0x40",
            "from": "0x50",
            "kind": "conditional",
            "target": parent_target,
        }],
    }]


def _edge(target="0x200", parent="0x100", source="0x110",
          path=None, state=None, kind="conditional"):
    return {
        "second_hop_target": parent,
        "from": source,
        "kind": kind,
        "target": target,
        "branch_sites": ["0x108"] if path is None else list(path),
        "register_state": copy.deepcopy(ZERO_STATE if state is None else state),
        "source_edges": _lineage(parent),
    }


def _expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_grouping_and_lineage():
    first = _edge(source="0x110")
    duplicate = _edge(source="0x114", kind="fallthrough")
    distinct_path = _edge(path=["0x10c"])
    groups, census = build_edge_groups(
        [first, duplicate, distinct_path], text_size=0x300
    )
    assert len(groups) == 2
    assert census["source_edge_count"] == 3
    assert census["unique_signature_count"] == 2
    assert census["edge_target_counts"] == {"0x200": 3}
    assert sorted(len(row["source_edges"]) for row in groups) == [1, 2]
    assert all(len(row["seed_signature_sha256"]) == 64 for row in groups)
    assert all(len(row["source_edges_sha256"]) == 64 for row in groups)

    distinct_state = copy.deepcopy(ZERO_STATE)
    distinct_state["x22"] = {
        "address": 0x4371800,
        "dynamic_terms": [],
        "chain": [{"kind": "TEST_REGISTER_SOURCE", "register": "x22"}],
    }
    groups, _ = build_edge_groups(
        [first, _edge(state=distinct_state)], text_size=0x300
    )
    assert len(groups) == 2

    fallthrough, _ = build_edge_groups(
        [_edge(path=[], kind="fallthrough")], text_size=0x300
    )
    assert fallthrough[0]["branch_sites"] == []


def synthetic_negative_and_boundary_cases():
    valid = _edge()
    bad = copy.deepcopy(valid)
    bad["kind"] = "call"
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "call edge")

    bad = copy.deepcopy(valid)
    bad["branch_sites"] = ["0x108", "0x108"]
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "duplicate branch witness")

    bad = copy.deepcopy(valid)
    bad["branch_sites"] = ["0x200"]
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "branch witness outside parent")

    bad = copy.deepcopy(valid)
    bad["from"] = "0x200"
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "source outside parent")

    bad = copy.deepcopy(valid)
    bad["target"] = "0x202"
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "unaligned child target")

    bad = copy.deepcopy(valid)
    bad["register_state"] = {"x31": ZERO_STATE["xzr"]}
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "invalid register state")

    bad = copy.deepcopy(valid)
    bad["source_edges"] = []
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "missing first-hop lineage")

    bad = copy.deepcopy(valid)
    bad["source_edges"][0]["target"] = "0x104"
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "lineage target mismatch")

    bad = copy.deepcopy(valid)
    bad["source_edges"][0]["parent_target"] = "0x300"
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "lineage parent outside text")

    boundary = _edge(
        target="0x200", parent="0x100", source="0x1fc", path=["0x1f8"]
    )
    groups, _ = build_edge_groups([boundary], text_size=0x300)
    assert groups[0]["target"] == "0x200"
    _expect_reject(
        lambda: build_edge_groups([boundary], text_size=0x2fc),
        "child window extends four bytes past text",
    )


def synthetic_trace_and_byte_integrity():
    text = bytearray(0x300)
    struct.pack_into("<I", text, 0x200, 0xD65F03C0)  # RET
    groups, _ = build_edge_groups([_edge()], len(text))
    results = trace_groups(bytes(text), groups, {})
    assert len(results) == 1
    traced = results[0]["slice"]
    assert traced["bounded_slice_complete"] is True
    assert traced["branch_history_merge_enabled"] is True
    assert results[0]["frontier_summary"]["state_count"] == 0

    tampered = copy.deepcopy(traced)
    tampered["window_sha256"] = "0" * 64
    _expect_reject(
        lambda: _validate_trace(groups[0], tampered, bytes(text)),
        "tampered child instruction-window digest",
    )
    changed = bytearray(text)
    struct.pack_into("<I", changed, 0x200, 0xD503201F)  # NOP replaces RET
    _expect_reject(
        lambda: _validate_trace(groups[0], traced, bytes(changed)),
        "changed child instruction bytes",
    )


def run_exact(main, parent_report, output):
    synthetic_grouping_and_lineage()
    synthetic_negative_and_boundary_cases()
    synthetic_trace_and_byte_integrity()
    raw_main, raw_parent = main.read_bytes(), parent_report.read_bytes()
    report = inspect(raw_main, raw_parent)
    summary = report["summary"]
    assert report["original_main_sha256"] == (
        "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
    )
    assert report["original_main_bytes"] == 27701509
    assert report["parent_report_bytes"] == len(raw_parent)
    assert report["parent_report_sha256"] == hashlib.sha256(raw_parent).hexdigest()
    assert summary["source_edge_count"] > 0
    assert summary["complete_group_count"] + summary["budget_exhausted_group_count"] == summary["unique_signature_count"]
    assert sum(len(row["source_edges"]) for row in report["edge_groups"]) == summary["source_edge_count"]
    assert report["analysis_scope"]["call_targets_followed"] is False
    assert report["analysis_scope"]["function_extents_verified"] is False
    assert report["analysis_scope"]["complete_writer_census_verified"] is False
    assert all(value is False for value in report["limits"].values())

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_target_page_second_hop_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_TARGET_PAGE_SECOND_HOP_RESUME_TEST_PASS",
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
