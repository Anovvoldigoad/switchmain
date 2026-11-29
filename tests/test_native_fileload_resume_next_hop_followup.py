"""Synthetic state/path boundaries plus exact-main FileLoad follow-up proof."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_resume_next_hop_followup import (
    EXPECTED_EDGE_COUNT,
    EXPECTED_SEED_COUNT,
    _expect_reject,
    build_followup_seeds,
    inspect,
    TABLE_END as FOLLOWUP_TABLE_END,
)
from portlib.native_fileload_table_cfg import (
    TABLE_END,
    TABLE_START,
    _bounded_branch_state_slice,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_str64(rt, rn, displacement):
    if displacement < 0 or (displacement & 7) or displacement // 8 >= 1 << 12:
        raise ValueError("STR displacement is outside the unsigned scaled range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def register_state(address, provenance_site="0x100"):
    return {
        "x0": {
            "address": address,
            "dynamic_terms": [],
            "chain": [{"site": provenance_site, "kind": "SYNTHETIC_POINTER_SEED"}],
        },
        "x8": {
            "address": 0,
            "dynamic_terms": [],
            "chain": [{"site": "0x104", "kind": "SYNTHETIC_VALUE_SEED"}],
        },
    }


def parent_lineage(source="0xc14090", target="0xc14128", root="0xc14000"):
    return [{
        "parent_reference_site": root,
        "parent_target_page": "0x2143000",
        "parent_reachable_state_count": 4096,
        "parent_state_budget_exceeded": True,
        "parent_slice_complete": False,
        "from": source,
        "kind": "conditional",
        "target": target,
    }]


def edge(target="0xc1427c", path=None, state=None, source="0xc14170",
         followup="0xc14128", lineage=None):
    return {
        "followup_target": followup,
        "from": source,
        "kind": "conditional",
        "target": target,
        "branch_sites": ["0xc14144"] if path is None else path,
        "register_state": register_state(0x100) if state is None else state,
        "source_edges": parent_lineage(target=followup) if lineage is None else lineage,
    }


def synthetic_seed_dedup_and_lineage():
    repeated = edge(source="0xc14174")
    rows = [
        edge(source="0xc14170"),
        repeated,
        dict(repeated),
        edge(path=["0xc14148"], source="0xc14180"),
        edge(path=["0xc14144"], state=register_state(0x108), source="0xc14184"),
    ]
    seeds, counts = build_followup_seeds(rows, 0xd00000)
    assert len(seeds) == 3
    assert sorted(len(row["source_edges"]) for row in seeds) == [1, 1, 3]
    assert sum(len(row["source_edges"]) for row in seeds) == 5
    assert counts["edge_kind_counts"] == {"conditional": 5}
    assert counts["followup_target_counts"] == {"0xc14128": 5}
    assert counts["parent_reference_site_counts"] == {"0xc14000": 5}


def synthetic_address_boundaries():
    text_size = 0xd00000
    valid = edge(target=hex(text_size - 4), source=hex(text_size - 8),
                 path=[hex(text_size - 4)])
    seeds, _ = build_followup_seeds([valid], text_size)
    assert len(seeds) == 1

    for label, changed in (
        ("unaligned target", edge(target=hex(text_size - 3))),
        ("end-exclusive target", edge(target=hex(text_size))),
        ("unaligned source", edge(source=hex(text_size - 7))),
        ("out-of-range branch site", edge(path=[hex(text_size)])),
        ("unaligned branch site", edge(path=[hex(text_size - 3)])),
    ):
        _expect_reject(
            lambda changed=changed: build_followup_seeds([changed], text_size),
            label,
        )


def synthetic_lineage_and_register_rejections():
    bad_rows = [
        ("unknown parent root", edge(lineage=parent_lineage(root="0xc14004"))),
        ("wrong pointer page", edge(lineage=[{**parent_lineage()[0],
                                               "parent_target_page": "0x2144000"}])),
        ("wrong parent budget", edge(lineage=[{**parent_lineage()[0],
                                                "parent_reachable_state_count": 2048}])),
        ("parent unexpectedly complete", edge(lineage=[{**parent_lineage()[0],
                                                         "parent_slice_complete": True}])),
        ("parent target mismatch", edge(lineage=parent_lineage(target="0xc142a0"))),
        ("missing parent lineage", edge(lineage=[])),
        ("unknown followup target", edge(followup="0xc1412c")),
        ("unknown edge kind", {**edge(), "kind": "call"}),
        ("unknown register", edge(state={"q0": {"address": 0, "dynamic_terms": [],
                                                 "chain": []}})),
        ("negative register address", edge(state={"x0": {"address": -1,
                                                           "dynamic_terms": [],
                                                           "chain": []}})),
    ]
    for label, row in bad_rows:
        _expect_reject(lambda row=row: build_followup_seeds([row], 0xd00000), label)


def synthetic_memory_write_boundaries():
    assert FOLLOWUP_TABLE_END == TABLE_END
    code = bytearray(0x1000)
    put_word(code, 0x40, encode_str64(8, 0, 0x20))
    put_word(code, 0x44, 0xD65F03C0)

    def trace(base):
        return _bounded_branch_state_slice(
            bytes(code), 0x40, register_state(base),
            target_start=TABLE_START,
            target_end=TABLE_END,
            pointer_cells={},
            pointer_value_pages={0x4371000},
            window_bytes=0x100,
            max_states=256,
            merge_branch_histories=False,
        )

    assert len(trace(TABLE_START - 0x20)["direct_table_write_candidates"]) == 1
    assert len(trace(TABLE_END - 0x28)["direct_table_write_candidates"]) == 1
    assert len(trace(TABLE_END - 0x24)["direct_table_write_candidates"]) == 1
    assert len(trace(TABLE_START - 0x28)["direct_table_write_candidates"]) == 0
    assert len(trace(TABLE_END - 0x20)["direct_table_write_candidates"]) == 0


def run(main, parent_report, parent_table_report, output):
    synthetic_seed_dedup_and_lineage()
    synthetic_address_boundaries()
    synthetic_lineage_and_register_rejections()
    synthetic_memory_write_boundaries()

    raw_main = main.read_bytes()
    raw_parent = parent_report.read_bytes()
    raw_table = parent_table_report.read_bytes()
    report = inspect(raw_main, raw_parent, raw_table)
    assert report["summary"]["parent_edge_count"] == EXPECTED_EDGE_COUNT
    assert report["summary"]["unique_target_state_path_signature_count"] == EXPECTED_SEED_COUNT
    assert report["summary"]["duplicate_signature_count"] == EXPECTED_EDGE_COUNT - EXPECTED_SEED_COUNT
    assert report["summary"]["source_parent_reference_site_counts"] == {
        "0xc14000": 5929, "0xcd6574": 124
    }
    assert report["summary"]["source_followup_target_counts"] == {
        "0xc14128": 5928, "0xc142a0": 1, "0xcd6684": 124
    }
    assert report["analysis_scope"]["all_parent_lineage_records_preserved"] is True
    assert report["followup"]["call_targets_followed"] is False
    assert all(value is False for value in report["limits"].values())

    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    _expect_reject(lambda: inspect(bytes(changed_main), raw_parent, raw_table), "mutated main")
    _expect_reject(lambda: inspect(raw_main, raw_parent + b"x", raw_table), "mutated parent report")
    _expect_reject(lambda: inspect(raw_main, raw_parent, raw_table + b"x"), "mutated table report")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_resume_next_hop_followup.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_TEST_PASS",
        "synthetic_groups", 4,
        "edges", report["summary"]["parent_edge_count"],
        "seeds", report["summary"]["unique_target_state_path_signature_count"],
        "STATIC_ONLY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.parent_table_report, args.output)
