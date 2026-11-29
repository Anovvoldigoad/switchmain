"""Synthetic lineage/grouping regressions plus exact-main FileLoad continuation."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_resume_next_hop_deep import (
    EXPECTED_EDGE_SEED_SIGNATURE,
    EXPECTED_RESUME_WINDOW_SHA256,
    _digest,
    _expect_reject,
    build_edge_execution_groups,
    build_resume_execution_groups,
    inspect,
    TABLE_END as DEEP_TABLE_END,
)
from portlib.native_fileload_table_cfg import TABLE_END, TABLE_START, _bounded_branch_state_slice

TEXT_SIZE = 0xd00000


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_str64(rt, rn, displacement):
    if displacement < 0 or (displacement & 7) or displacement // 8 >= 1 << 12:
        raise ValueError("STR displacement is outside the unsigned scaled range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def state(x8=0):
    return {
        "xzr": {"address": 0, "dynamic_terms": [], "chain": [{"kind": "ZERO_REGISTER", "register": "xzr"}]},
        "x8": {"address": x8, "dynamic_terms": [], "chain": [{"site": "0xc14120", "kind": "SYNTHETIC_VALUE_SEED"}]},
    }


def resume_row(target, path, register_state=None):
    register_state = {"xzr": state()["xzr"]} if register_state is None else register_state
    signature = _digest({"target": target, "branch_sites": path, "register_state": register_state})
    source_count = 152 if target == "0xc14228" else 62
    return {
        "target": target, "branch_sites": path, "register_state": register_state,
        "seed_signature_sha256": signature, "source_edge_count": source_count,
        "source_edges": [{"source": "synthetic"} for _ in range(source_count)],
        "slice": {
            "site": target, "window_end_exclusive": hex(int(target, 16) + 0x100),
            "window_sha256": EXPECTED_RESUME_WINDOW_SHA256[target],
            "reachable_state_count": 256, "instruction_budget_exceeded": True,
            "bounded_slice_complete": False,
        },
    }


def next_edge(target, path, register_state=None, source="0xc14170", kind="conditional"):
    return {
        "seed_target": "0xc1412c", "seed_signature_sha256": EXPECTED_EDGE_SEED_SIGNATURE,
        "source_edge_count": 1, "from": source, "kind": kind, "target": target,
        "branch_sites": path,
        "register_state": {"xzr": state()["xzr"]} if register_state is None else register_state,
    }


def synthetic_resume_grouping():
    rows = [
        resume_row("0xc14228", ["0xc14144"]),
        resume_row("0xc14228", ["0xc14148"]),
        resume_row("0xcd6678", ["0xcd6690"], {"xzr": state()["xzr"], "x23": state()["x8"]}),
    ]
    groups = build_resume_execution_groups(rows, TEXT_SIZE)
    assert len(groups) == 2
    assert sum(len(group["signatures"]) for group in groups) == 3
    c14228 = next(group for group in groups if group["target"] == "0xc14228")
    assert len(c14228["signatures"]) == 2
    changed_state = resume_row("0xc14228", ["0xc14150"], state(8))
    assert len(build_resume_execution_groups(rows + [changed_state], TEXT_SIZE)) == 3
    for label, changed in (
        ("tampered resume signature", {**rows[0], "seed_signature_sha256": "0" * 64}),
        ("wrong resume window", {**rows[0], "slice": {**rows[0]["slice"], "window_sha256": "0" * 64}}),
        ("short source lineage", {**rows[0], "source_edges": []}),
        ("wrong target", {**rows[0], "target": "0xc1422c"}),
        ("empty path", {**rows[0], "branch_sites": []}),
    ):
        _expect_reject(lambda changed=changed: build_resume_execution_groups([changed], TEXT_SIZE), label)


def synthetic_edge_grouping():
    rows = [
        next_edge("0xc1427c", ["0xc14144", "0xc14170"]),
        next_edge("0xc1427c", ["0xc14148", "0xc14170"], source="0xc14174", kind="unconditional"),
        next_edge("0xc14254", ["0xc14144", "0xc14180"], kind="fallthrough"),
    ]
    groups, records, targets, kinds = build_edge_execution_groups(rows, TEXT_SIZE)
    assert len(groups) == 2 and len(records) == 3
    assert sum(len(group["edge_signature_sha256s"]) for group in groups) == 3
    assert targets == {"0xc14254": 1, "0xc1427c": 2}
    assert kinds == {"conditional": 1, "fallthrough": 1, "unconditional": 1}
    for label, changed in (
        ("wrong parent seed", {**rows[0], "seed_target": "0xc14128"}),
        ("wrong parent signature", {**rows[0], "seed_signature_sha256": "0" * 64}),
        ("unknown edge target", {**rows[0], "target": "0xc14230"}),
        ("unaligned edge source", {**rows[0], "from": "0xc14171"}),
        ("out-of-window branch site", {**rows[0], "branch_sites": ["0xd00000"]}),
        ("unknown register", {**rows[0], "register_state": {"q0": {"address": 0, "dynamic_terms": [], "chain": []}}}),
        ("duplicate path witness", [rows[0], {**rows[0], "from": "0xc14174"}]),
    ):
        _expect_reject(
            lambda changed=changed: build_edge_execution_groups(changed if isinstance(changed, list) else [changed], TEXT_SIZE),
            label,
        )


def synthetic_memory_write_boundaries():
    assert DEEP_TABLE_END == TABLE_END
    code = bytearray(0x1000)
    put_word(code, 0x40, encode_str64(8, 0, 0x20))
    put_word(code, 0x44, 0xD65F03C0)

    def trace(base):
        registers = {
            "x0": {"address": base, "dynamic_terms": [], "chain": [{"site": "0x100", "kind": "SYNTHETIC_POINTER_SEED"}]},
            "x8": {"address": 0, "dynamic_terms": [], "chain": [{"site": "0x104", "kind": "SYNTHETIC_VALUE_SEED"}]},
        }
        return _bounded_branch_state_slice(
            bytes(code), 0x40, registers, target_start=TABLE_START, target_end=TABLE_END,
            pointer_cells={}, pointer_value_pages={0x4371000}, window_bytes=0x100,
            max_states=256, merge_branch_histories=False,
        )

    assert len(trace(TABLE_START - 0x20)["direct_table_write_candidates"]) == 1
    assert len(trace(TABLE_END - 0x28)["direct_table_write_candidates"]) == 1
    assert len(trace(TABLE_END - 0x24)["direct_table_write_candidates"]) == 1
    assert len(trace(TABLE_START - 0x28)["direct_table_write_candidates"]) == 0
    assert len(trace(TABLE_END - 0x20)["direct_table_write_candidates"]) == 0


def run(main, parent_report, parent_table_report, output):
    synthetic_resume_grouping()
    synthetic_edge_grouping()
    synthetic_memory_write_boundaries()
    raw_main, raw_parent, raw_table = main.read_bytes(), parent_report.read_bytes(), parent_table_report.read_bytes()
    report = inspect(raw_main, raw_parent, raw_table)
    assert report["summary"]["resume_signature_count"] == 7
    assert report["summary"]["resume_execution_group_count"] == 2
    assert report["summary"]["next_hop_edge_record_count"] == 39
    assert report["summary"]["next_hop_edge_execution_group_count"] == 5
    assert report["analysis_scope"]["all_seven_exhausted_window_signatures_preserved"] is True
    assert report["analysis_scope"]["all_39_next_hop_edge_signatures_preserved"] is True
    assert all(value is False for value in report["limits"].values())
    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    _expect_reject(lambda: inspect(bytes(changed_main), raw_parent, raw_table), "mutated main")
    _expect_reject(lambda: inspect(raw_main, raw_parent + b"x", raw_table), "mutated parent report")
    _expect_reject(lambda: inspect(raw_main, raw_parent, raw_table + b"x"), "mutated table report")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_resume_next_hop_deep.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        "PINNED_FILELOAD_RESUME_NEXT_HOP_DEEP_TEST_PASS",
        "synthetic_resume_groups", 3, "synthetic_edge_records", 3,
        "resume_signatures", report["summary"]["resume_signature_count"],
        "edge_records", report["summary"]["next_hop_edge_record_count"], "STATIC_ONLY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.parent_table_report, args.output)
