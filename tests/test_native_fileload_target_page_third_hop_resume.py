"""Synthetic, negative, boundary and exact-main tests for third-hop FileLoad tracing."""
import argparse
import copy
import hashlib
import json
import struct
from pathlib import Path

from portlib.native_fileload_target_page_third_hop_resume import (
    _edge_byte_witness, _load_second_hop_report, _validate_parent_group,
    _canonical_json_bytes, build_third_hop_groups, trace_third_hop_groups, inspect,
)
from portlib.native_fileload_table_cfg import _restore_known_state, _state_signature
from portlib.native_fileload_target_page_edge_resume import _validate_trace

ZERO_STATE = {
    "xzr": {"address": 0, "dynamic_terms": [],
            "chain": [{"kind": "ZERO_REGISTER", "register": "xzr"}]}
}


def _lineage(second_target="0x100", parent_target="0x80"):
    return [{
        "parent_hop_number": 1, "parent_target": parent_target,
        "from": "0x90", "kind": "conditional", "target": second_target,
        "first_hop_target": parent_target,
        "first_hop_source_edges": [{
            "source_reference_site": "0x40", "from": "0x50",
            "kind": "conditional", "target": parent_target,
        }],
    }]


def _parent_ref(index=0, target="0x100"):
    return {
        "group_index": index, "target": target, "branch_sites": ["0x108"],
        "seed_signature_sha256": "a" * 64,
        "source_edges_sha256": "b" * 64, "source_edge_count": 1,
        "window_sha256": "c" * 64,
    }


def _edge(target="0x200", parent="0x100", source="0x110",
          path=None, state=None, kind="unconditional", parent_index=0):
    return {
        "parent_group_ref": _parent_ref(parent_index, parent),
        "from": source, "kind": kind, "target": target,
        "branch_sites": [source] if path is None else list(path),
        "register_state": copy.deepcopy(ZERO_STATE if state is None else state),
    }


def _expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def _put_b(text, source, target):
    offset = (target - source) // 4
    assert (target - source) % 4 == 0
    struct.pack_into("<I", text, source, 0x14000000 | offset)


def synthetic_grouping_and_lineage():
    text = bytearray(0x300)
    for source in (0x110, 0x114, 0x118, 0x11c):
        _put_b(text, source, 0x200)
    first = _edge(source="0x110", path=["0x110"], parent_index=0)
    duplicate = _edge(source="0x114", path=["0x110"], parent_index=1)
    distinct_path = _edge(source="0x118", path=["0x114"])
    groups, census = build_third_hop_groups([first, duplicate, distinct_path], bytes(text))
    assert len(groups) == 2
    assert census["source_edge_count"] == 3
    assert census["unique_signature_count"] == 2
    assert census["edge_target_counts"] == {"0x200": 3}
    assert sorted(len(row["parent_edges"]) for row in groups) == [1, 2]
    assert sorted(row["parent_group_ref_count"] for row in groups) == [1, 2]
    assert census["edge_instruction_witness_count"] == 3

    state = copy.deepcopy(ZERO_STATE)
    state["x22"] = {"address": 0x4371800, "dynamic_terms": [],
                    "chain": [{"kind": "TEST_REGISTER_SOURCE", "register": "x22"}]}
    groups, _ = build_third_hop_groups(
        [first, _edge(source="0x11c", path=["0x110"], state=state)], bytes(text)
    )
    assert len(groups) == 2


def synthetic_negative_and_boundary_cases():
    text = bytearray(0x300)
    _put_b(text, 0x110, 0x200)
    valid = _edge()
    bad = copy.deepcopy(valid); bad["kind"] = "call"
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "unsupported kind")
    bad = copy.deepcopy(valid); bad["branch_sites"] = ["0x110", "0x110"]
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "duplicate path")
    bad = copy.deepcopy(valid); bad["branch_sites"] = ["0x200"]
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "path outside parent")
    bad = copy.deepcopy(valid); bad["from"] = "0x200"
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "source outside parent")
    bad = copy.deepcopy(valid); bad["target"] = "0x202"
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "unaligned target")
    bad = copy.deepcopy(valid); bad["register_state"] = {"x31": ZERO_STATE["xzr"]}
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "invalid register")
    bad = copy.deepcopy(valid); bad["parent_group_ref"]["source_edges_sha256"] = "bad"
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "bad parent digest")
    bad = copy.deepcopy(valid); bad["parent_group_ref"]["group_index"] = True
    _expect_reject(lambda: build_third_hop_groups([bad], bytes(text)), "boolean parent index")

    boundary_text = bytearray(0x300)
    _put_b(boundary_text, 0x1fc, 0x200)
    boundary = _edge(target="0x200", parent="0x100", source="0x1fc", path=["0x1fc"])
    groups, _ = build_third_hop_groups([boundary], bytes(boundary_text))
    assert groups[0]["target"] == "0x200"
    too_late = copy.deepcopy(boundary); too_late["target"] = "0x204"
    _expect_reject(lambda: build_third_hop_groups([too_late], bytes(boundary_text)),
                    "child window beyond text")


def synthetic_edge_byte_witnesses():
    text = bytearray(0x300); _put_b(text, 0x110, 0x200)
    edge = _edge()
    witness = _edge_byte_witness(bytes(text), edge)
    assert witness["word_le"] == "3c000014"
    assert witness["instruction_sha256"] == hashlib.sha256(text[0x110:0x114]).hexdigest()
    assert witness["branch_site_witnesses"][0]["site"] == "0x110"
    changed = bytearray(text); struct.pack_into("<I", changed, 0x110, 0xD503201F)
    _expect_reject(lambda: _edge_byte_witness(bytes(changed), edge), "changed source bytes")
    bad = copy.deepcopy(edge); bad["target"] = "0x204"
    _expect_reject(lambda: _edge_byte_witness(bytes(text), bad), "wrong branch target")
    bad = copy.deepcopy(edge); bad["branch_sites"] = ["0x114"]
    _expect_reject(lambda: _edge_byte_witness(bytes(text), bad), "non-branch path site")

    conditional = bytearray(0x300)
    struct.pack_into("<I", conditional, 0x110, 0xB4000780)  # CBZ X0, +0xF0
    fallthrough = _edge(target="0x114", source="0x110", path=["0x110"], kind="fallthrough")
    witness = _edge_byte_witness(bytes(conditional), fallthrough)
    assert witness["successors"] == [
        {"kind": "conditional", "target": "0x200"},
        {"kind": "fallthrough", "target": "0x114"},
    ]


def synthetic_trace_and_byte_integrity():
    text = bytearray(0x300); _put_b(text, 0x110, 0x200)
    struct.pack_into("<I", text, 0x200, 0xD65F03C0)  # RET
    groups, _ = build_third_hop_groups([_edge()], bytes(text))
    results = trace_third_hop_groups(bytes(text), groups, {})
    assert len(results) == 1 and results[0]["slice"]["bounded_slice_complete"] is True
    tampered = copy.deepcopy(results[0]["slice"]); tampered["window_sha256"] = "0" * 64
    _expect_reject(lambda: _validate_trace(groups[0], tampered, bytes(text)), "tampered digest")
    changed = bytearray(text); struct.pack_into("<I", changed, 0x200, 0xD503201F)
    _expect_reject(lambda: _validate_trace(groups[0], results[0]["slice"], bytes(changed)),
                    "changed child bytes")


def synthetic_parent_group_path_domain():
    text = bytearray(0x400); _put_b(text, 0x110, 0x200)
    known = _restore_known_state(ZERO_STATE); path = ["0x110"]; target = 0x200
    signature = (target, _state_signature(known, True), tuple(path))
    source_edges = [{
        "second_hop_target": "0x100", "from": "0x110", "kind": "unconditional",
        "target": "0x200", "branch_sites": path, "register_state": copy.deepcopy(ZERO_STATE),
        "first_hop_lineage": _lineage("0x100", "0x80"),
    }]
    group = {
        "target": "0x200", "branch_sites": path, "register_state": copy.deepcopy(ZERO_STATE),
        "seed_signature_sha256": hashlib.sha256(repr(signature).encode()).hexdigest(),
        "source_edges": source_edges,
        "source_edges_sha256": hashlib.sha256(_canonical_json_bytes(source_edges)).hexdigest(),
        "slice": {
            "site": "0x200", "window_end_exclusive": "0x300",
            "window_sha256": hashlib.sha256(text[0x200:0x300]).hexdigest(),
            "seed_state_sha256": hashlib.sha256(repr(_state_signature(known, False)).encode()).hexdigest(),
            "bounded_slice_complete": True, "instruction_budget_exceeded": False,
            "branch_history_merge_enabled": True, "liveness_aware_state_merge_enabled": True,
            "branch_path_witnesses_are_exhaustive": False, "call_targets_followed": False,
            "function_extent_verified": False, "runtime_values_verified": False,
        },
    }
    assert _validate_parent_group(group, bytes(text))["target"] == "0x200"
    bad = copy.deepcopy(group); bad["source_edges"][0]["second_hop_target"] = "0x180"
    bad["source_edges_sha256"] = hashlib.sha256(_canonical_json_bytes(bad["source_edges"])).hexdigest()
    _expect_reject(lambda: _validate_parent_group(bad, bytes(text)), "path outside source window")


def synthetic_parent_digest_fail_closed():
    _expect_reject(lambda: _load_second_hop_report(b"{}"), "un-pinned parent report")


def run_exact(main, parent_report, table_report, output):
    synthetic_grouping_and_lineage()
    synthetic_negative_and_boundary_cases()
    synthetic_edge_byte_witnesses()
    synthetic_trace_and_byte_integrity()
    synthetic_parent_group_path_domain()
    synthetic_parent_digest_fail_closed()

    raw_main, raw_parent, raw_table = main.read_bytes(), parent_report.read_bytes(), table_report.read_bytes()
    report = inspect(raw_main, raw_parent, raw_table); summary = report["summary"]
    assert report["original_main_sha256"] == "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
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
    assert sum(len(row["parent_edges"]) for row in report["edge_groups"]) == 75
    assert report["analysis_scope"]["all_edge_source_instruction_bytes_verified"] is True
    assert report["analysis_scope"]["all_branch_site_instruction_bytes_verified"] is True
    assert report["analysis_scope"]["call_targets_followed"] is False
    assert report["analysis_scope"]["function_extents_verified"] is False
    assert report["analysis_scope"]["complete_writer_census_verified"] is False
    assert all(value is False for value in report["limits"].values())
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_target_page_third_hop_resume.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_TEST_PASS",
          "edges", summary["source_edge_count"], "signatures", summary["unique_signature_count"],
          "targets", summary["unique_target_count"], "complete", summary["complete_group_count"],
          "budget", summary["budget_exhausted_group_count"], "writes",
          summary["direct_table_write_candidate_count"], "reads",
          summary["direct_table_read_candidate_count"], "calls", summary["call_barrier_count"],
          "outgoing", summary["out_of_window_edge_count"], "STATIC_ONLY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_report, args.table_report, args.output)
