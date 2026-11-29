"""Synthetic boundaries and exact-main continuation for resumed FileLoad edges."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_budget_loop_next_hop import trace_parent_slices
from portlib.native_fileload_budget_loop_resume_next_hop import (
    EXPECTED_REFERENCE_SITES, _parent_slice_from_loop, _pointer_cells_from_table_report, inspect,
)
from portlib.native_fileload_table_cfg import TABLE_END, TABLE_START


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_str64(rt, rn, displacement):
    if displacement < 0 or (displacement & 7) or displacement // 8 >= 1 << 12:
        raise ValueError("STR displacement is outside the unsigned scaled range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def state(address):
    return {"x8": {"address": address, "dynamic_terms": [],
                   "chain": [{"site": "0x10", "kind": "SYNTHETIC_POINTER_SEED"}]}}


def synthetic_text():
    code = bytearray(0x1000)
    put_word(code, 0x40, encode_str64(1, 8, 0))
    put_word(code, 0x44, 0xD65F03C0)
    return bytes(code)


def synthetic_loop(address=TABLE_START):
    window_hash, seed_hash = "a" * 64, "b" * 64
    edge = {"from": "0x3c", "kind": "fallthrough", "target": "0x40",
            "branch_sites": ["0x3c"], "register_state": state(address)}
    resumed = {"site": "0xab42ec", "reachable_state_count": 4096,
               "instruction_budget_exceeded": True, "bounded_slice_complete": False,
               "window_sha256": window_hash, "seed_state_sha256": seed_hash,
               "branch_history_merge_enabled": True,
               "branch_path_witnesses_are_exhaustive": False,
               "out_of_window_edges": [edge]}
    return {"source_reference_site": "0xab42e8", "resume_site": "0xab42ec",
            "target_page": "0x2143000", "original_state_budget": 256,
            "original_reachable_state_count": 256, "original_window_sha256": window_hash,
            "reconstructed_seed_state_sha256": seed_hash, "resumed_state_budget": 4096,
            "resumed_slice": resumed}


def pointer_cells():
    return {0x1000 + i * 8: [{"value": TABLE_START, "source": "synthetic:" + str(i)}]
            for i in range(214)}


def trace_synthetic(address):
    text = synthetic_text()
    parent = _parent_slice_from_loop(synthetic_loop(address), len(text))
    return trace_parent_slices(text, [parent], pointer_cells())


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_positive_negative_boundaries():
    for address, expected in (
        (TABLE_START, 1), (TABLE_END - 8, 1), (TABLE_START - 8, 0),
        (TABLE_END, 0), (TABLE_END - 4, 1),
    ):
        result = trace_synthetic(address)
        assert result["summary"]["direct_table_write_candidate_count"] == expected

    result = trace_synthetic(TABLE_START)
    edge = result["stateful_slices"][0]["source_edges"][0]
    assert result["summary"]["parent_edge_count"] == 1
    assert result["summary"]["unique_target_state_path_signature_count"] == 1
    assert edge["parent_reference_site"] == "0xab42e8"
    assert edge["parent_reachable_state_count"] == 4096
    assert edge["parent_state_budget_exceeded"] is True
    assert edge["parent_slice_complete"] is False


def synthetic_pointer_cell_page_regression():
    rows = [
        {"cell": hex(0x100000 + i * 8),
         "candidate_values": [hex(0x4371800)],
         "sources": ["SYNTHETIC"], "unique_value": True}
        for i in range(214)
    ]
    report = {"static_pointer_cells": {
        "target_page": "0x4371000", "candidate_cell_count": 214, "cells": rows
    }}
    assert len(_pointer_cells_from_table_report(report)) == 214
    changed = json.loads(json.dumps(report))
    changed["static_pointer_cells"]["target_page"] = "0x2143000"
    expect_reject(lambda: _pointer_cells_from_table_report(changed),
                  "confused loop-reference page and static-cell value page")
    changed = json.loads(json.dumps(report))
    changed["static_pointer_cells"]["candidate_cell_count"] = 213
    expect_reject(lambda: _pointer_cells_from_table_report(changed),
                  "static pointer-cell count mismatch")


def synthetic_lineage_rejections():
    size = len(synthetic_text())
    loop = synthetic_loop()
    mutations = (
        ("root", lambda x: x.update(source_reference_site="0xab42ec")),
        ("resume site", lambda x: x.update(resume_site="0xab42f0")),
        ("pointer page", lambda x: x.update(target_page="0x2144000")),
        ("resumed budget", lambda x: x.update(resumed_state_budget=2048)),
        ("budget flag", lambda x: x["resumed_slice"].update(instruction_budget_exceeded=False)),
        ("complete slice", lambda x: x["resumed_slice"].update(bounded_slice_complete=True)),
        ("merge mode", lambda x: x["resumed_slice"].update(branch_history_merge_enabled=False)),
        ("window hash", lambda x: x["resumed_slice"].update(window_sha256="c" * 64)),
        ("edge target", lambda x: x["resumed_slice"]["out_of_window_edges"][0].update(target="0x1000")),
        ("branch alignment", lambda x: x["resumed_slice"]["out_of_window_edges"][0].update(branch_sites=["0x3d"])),
        ("register state", lambda x: x["resumed_slice"]["out_of_window_edges"][0].update(register_state=[])),
    )
    for label, mutate in mutations:
        changed = json.loads(json.dumps(loop))
        mutate(changed)
        expect_reject(lambda changed=changed: _parent_slice_from_loop(changed, size), label)


def run(main, resume_report, parent_table_report, output):
    synthetic_positive_negative_boundaries()
    synthetic_pointer_cell_page_regression()
    synthetic_lineage_rejections()
    raw_main = main.read_bytes()
    resume_bytes = resume_report.read_bytes()
    table_bytes = parent_table_report.read_bytes()
    report = inspect(raw_main, resume_bytes, table_bytes)
    assert report["original_main_bytes"] == 27701509
    assert report["summary"]["parent_edge_count"] == 281
    assert report["summary"]["unique_target_state_path_signature_count"] == 281
    assert report["summary"]["selected_seed_count"] == 281
    assert report["summary"]["stateful_slice_count"] == 281
    assert report["summary"]["parent_loop_edge_counts"] == {
        "0xab42e8": 3, "0xc14000": 153, "0xcd6574": 125
    }
    assert report["summary"]["parent_loop_target_counts"] == {
        "0xab42e8": {"0xab43ec": 3},
        "0xc14000": {"0xc14128": 152, "0xc142a0": 1},
        "0xcd6574": {"0xcd6684": 62, "0xcd66a0": 63},
    }
    assert report["summary"]["selected_parent_incomplete_reference_sites"] == list(EXPECTED_REFERENCE_SITES)
    assert report["next_hop"]["call_targets_followed"] is False
    assert report["analysis_scope"]["child_branch_path_witnesses_exhaustive"] is False
    assert all(value is False for value in report["limits"].values())

    mutated = bytearray(raw_main)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated), resume_bytes, table_bytes), "mutated main")
    expect_reject(lambda: inspect(raw_main, resume_bytes + b"x", table_bytes), "mutated resume report")
    expect_reject(lambda: inspect(raw_main, resume_bytes, table_bytes + b"x"), "mutated table report")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_resume_next_hop.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print("PINNED_FILELOAD_BUDGET_LOOP_RESUME_NEXT_HOP_PASS",
          "edges", report["summary"]["parent_edge_count"],
          "signatures", report["summary"]["unique_target_state_path_signature_count"],
          "windows", report["summary"]["stateful_slice_count"],
          "complete", report["summary"]["complete_window_count"],
          "budget_exhausted", report["summary"]["budget_exhausted_window_count"],
          "writes", report["summary"]["direct_table_write_candidate_count"],
          "reads", report["summary"]["direct_table_read_candidate_count"],
          "calls", report["summary"]["call_barrier_count"],
          "next_edges", report["summary"]["next_hop_edge_count"],
          "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--resume-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.resume_report, args.parent_table_report, args.output)
