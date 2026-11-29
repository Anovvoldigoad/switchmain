"""Synthetic, negative, boundary and exact-main tests for third-hop FileLoad tracing."""
import argparse
import copy
import hashlib
import struct
from pathlib import Path

from portlib.native_fileload_target_page_edge_resume import (
    build_edge_groups,
    trace_groups,
    _validate_trace,
)
from portlib.native_fileload_target_page_third_hop_resume import (
    _edge_byte_witness,
    _load_second_hop_report,
    _validate_parent_group,
    _canonical_json_bytes,
    inspect,
)
from portlib.native_fileload_table_cfg import (
    _restore_known_state,
    _state_signature,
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
          path=None, state=None, kind="unconditional"):
    return {
        "second_hop_target": parent,
        "from": source,
        "kind": kind,
        "target": target,
        "branch_sites": ["0x110"] if path is None else list(path),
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
    distinct_path = _edge(path=["0x114"])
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


def synthetic_negative_and_boundary_cases():
    valid = _edge()
    bad = copy.deepcopy(valid)
    bad["kind"] = "call"
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "unsupported edge kind")

    bad = copy.deepcopy(valid)
    bad["branch_sites"] = ["0x110", "0x110"]
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "duplicate branch site")

    bad = copy.deepcopy(valid)
    bad["branch_sites"] = ["0x200"]
    _expect_reject(lambda: build_edge_groups([bad], 0x300), "branch site outside parent")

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
        target="0x200", parent="0x100", source="0x1fc", path=["0x1fc"]
    )
    groups, _ = build_edge_groups([boundary], text_size=0x300)
    assert groups[0]["target"] == "0x200"
    _expect_reject(
        lambda: build_edge_groups([boundary], text_size=0x2fc),
        "child window extends four bytes past text",
    )


def synthetic_edge_byte_witnesses():
    text = bytearray(0x300)
    struct.pack_into("<I", text, 0x110, 0x1400003C)  # B +0xF0 -> 0x200
    edge = _edge()
    witness = _edge_byte_witness(bytes(text), edge)
    assert witness["from"] == "0x110"
    assert witness["target"] == "0x200"
    assert witness["word_le"] == "3c000014"
    assert witness["instruction_sha256"] == hashlib.sha256(
        bytes(text[0x110:0x114])
    ).hexdigest()
    assert witness["branch_site_witnesses"][0]["site"] == "0x110"

    changed = bytearray(text)
    struct.pack_into("<I", changed, 0x110, 0xD503201F)  # NOP
    _expect_reject(
        lambda: _edge_byte_witness(bytes(changed), edge),
        "changed edge source instruction",
    )

    wrong_target = copy.deepcopy(edge)
    wrong_target["target"] = "0x204"
    _expect_reject(
        lambda: _edge_byte_witness(bytes(text), wrong_target),
        "edge target differs from decoded branch",
    )

    non_branch_path = copy.deepcopy(edge)
    non_branch_path["branch_sites"] = ["0x114"]
    _expect_reject(
        lambda: _edge_byte_witness(bytes(text), non_branch_path),
        "non-branch path witness",
    )

    conditional = bytearray(0x300)
    struct.pack_into("<I", conditional, 0x110, 0xB4000780)  # CBZ X0, +0xF0
    fallthrough = _edge(
        target="0x114", source="0x110", path=["0x110"], kind="fallthrough"
    )
    witness = _edge_byte_witness(bytes(conditional), fallthrough)
    assert witness["successors"] == [
        {"kind": "conditional", "target": "0x200"},
        {"kind": "fallthrough", "target": "0x114"},
    ]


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



def synthetic_parent_group_path_domain():
    text = bytearray(0x400)
    struct.pack_into("<I", text, 0x110, 0x1400003C)
    known = _restore_known_state(ZERO_STATE)
    path = ["0x110"]
    target = 0x200
    signature = (target, _state_signature(known, True), tuple(path))
    source_edges = [{
        "second_hop_target": "0x100",
        "from": "0x110",
        "kind": "unconditional",
        "target": "0x200",
        "branch_sites": path,
        "register_state": copy.deepcopy(ZERO_STATE),
        "first_hop_lineage": _lineage("0x100", "0x80"),
    }]
    group = {
        "target": "0x200",
        "branch_sites": path,
        "register_state": copy.deepcopy(ZERO_STATE),
        "seed_signature_sha256": hashlib.sha256(
            repr(signature).encode("utf-8")
        ).hexdigest(),
        "source_edges": source_edges,
        "source_edges_sha256": hashlib.sha256(
            _canonical_json_bytes(source_edges)
        ).hexdigest(),
        "slice": {
            "site": "0x200",
            "window_end_exclusive": "0x300",
            "window_sha256": hashlib.sha256(text[0x200:0x300]).hexdigest(),
            "seed_state_sha256": hashlib.sha256(
                repr(_state_signature(known, False)).encode("utf-8")
            ).hexdigest(),
            "bounded_slice_complete": True,
            "instruction_budget_exceeded": False,
            "branch_history_merge_enabled": True,
            "liveness_aware_state_merge_enabled": True,
            "branch_path_witnesses_are_exhaustive": False,
            "call_targets_followed": False,
            "function_extent_verified": False,
            "runtime_values_verified": False,
        },
    }
    # The branch path belongs to the source window 0x100..0x200, not the
    # destination child window 0x200..0x300.
    assert _validate_parent_group(group, bytes(text))["target"] == "0x200"

    bad = copy.deepcopy(group)
    bad["source_edges"][0]["second_hop_target"] = "0x180"
    bad["source_edges_sha256"] = hashlib.sha256(
        _canonical_json_bytes(bad["source_edges"])
    ).hexdigest()
    _expect_reject(
        lambda: _validate_parent_group(bad, bytes(text)),
        "parent branch path outside its source window",
    )

    bad = copy.deepcopy(group)
    bad["source_edges"][0]["target"] = "0x204"
    bad["source_edges_sha256"] = hashlib.sha256(
        _canonical_json_bytes(bad["source_edges"])
    ).hexdigest()
    _expect_reject(
        lambda: _validate_parent_group(bad, bytes(text)),
        "parent source edge target differs from group",
    )


def synthetic_parent_digest_fail_closed():
    _expect_reject(
        lambda: _load_second_hop_report(b"{}"),
        "un-pinned parent report",
    )


def run_exact(main, parent_report, table_report, output):
    synthetic_grouping_and_lineage()
    synthetic_negative_and_boundary_cases()
    synthetic_edge_byte_witnesses()
    synthetic_trace_and_byte_integrity()
    synthetic_parent_group_path_domain()
    synthetic_parent_digest_fail_closed()

    raw_main = main.read_bytes()
    raw_parent = parent_report.read_bytes()
    raw_table = table_report.read_bytes()
    report = inspect(raw_main, raw_parent, raw_table)
    summary = report["summary"]

    assert report["original_main_sha256"] == (
        "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
    )
    assert report["original_main_bytes"] == 27701509
    assert report["parent_report_bytes"] == len(raw_parent) == 383609
    assert report["parent_table_report_bytes"] == len(raw_table) == 202327838
    assert report["parent_report_sha256"] == hashlib.sha256(raw_parent).hexdigest()
    assert report["parent_table_report_sha256"] == hashlib.sha256(raw_table).hexdigest()
    assert summary["parent_source_edge_count"] == 64
    assert summary["parent_group_count"] == 34
    assert summary["parent_call_barrier_count"] == 62
    assert summary["parent_out_of_window_edge_count"] == 75
    assert summary["source_edge_count"] == 75
    assert summary["unique_signature_count"] == 18
    assert summary["unique_target_count"] == 11
    assert summary["edge_instruction_witness_count"] == 75
    assert summary["complete_group_count"] + summary["budget_exhausted_group_count"] == 18
    assert sum(row["edge_byte_witness_count"] for row in report["edge_groups"]) == 75
    assert sum(len(row["source_edges"]) for row in report["edge_groups"]) > 0
    assert report["analysis_scope"]["all_edge_source_instruction_bytes_verified"] is True
    assert report["analysis_scope"]["all_branch_site_instruction_bytes_verified"] is True
    assert report["analysis_scope"]["call_targets_followed"] is False
    assert report["analysis_scope"]["function_extents_verified"] is False
    assert report["analysis_scope"]["complete_writer_census_verified"] is False
    assert all(value is False for value in report["limits"].values())

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_target_page_third_hop_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_TEST_PASS",
        "edges", summary["source_edge_count"],
        "signatures", summary["unique_signature_count"],
        "targets", summary["unique_target_count"],
        "complete", summary["complete_group_count"],
        "budget", summary["budget_exhausted_group_count"],
        "writes", summary["direct_table_write_candidate_count"],
        "reads", summary["direct_table_read_candidate_count"],
        "calls", summary["call_barrier_count"],
        "outgoing", summary["out_of_window_edge_count"],
        "STATIC_ONLY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_report, args.table_report, args.output)
