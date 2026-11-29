"""Synthetic regressions and exact-main continuation for FileLoad edge generation."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_table_cfg import TABLE_END, TABLE_START
from portlib.native_fileload_budget_loop_edge_generation import trace_edge_generation


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_str64(rt, rn, displacement):
    if displacement < 0 or (displacement & 7) or displacement // 8 >= 1 << 12:
        raise ValueError("STR displacement is outside the unsigned scaled range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def state(address):
    return {
        "x8": {
            "address": address,
            "dynamic_terms": [],
            "chain": [{"site": "0x10", "kind": "SYNTHETIC_POINTER_SEED"}],
        }
    }


def edge(target="0x40", address=TABLE_START, source="0x3c",
         branch_sites=None, parent_from="0x20", parent_site="0xc14000"):
    path = ["0x3c"] if branch_sites is None else list(branch_sites)
    return {
        "followup_target": "0x40",
        "from": source,
        "kind": "unconditional",
        "target": target,
        "branch_sites": path,
        "register_state": state(address),
        "source_edges": [{
            "parent_reference_site": parent_site,
            "parent_target_page": "0x2143000",
            "parent_reachable_state_count": 4096,
            "parent_state_budget_exceeded": True,
            "parent_slice_complete": False,
            "from": parent_from,
            "kind": "conditional",
            "target": "0x40",
        }],
    }


def synthetic_text():
    code = bytearray(0x1000)
    put_word(code, 0x40, encode_str64(1, 8, 0))
    put_word(code, 0x44, 0xD65F03C0)  # RET
    return bytes(code)


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_ranges_and_boundaries():
    code = synthetic_text()
    pointer_cells = {}
    inside = trace_edge_generation(code, [edge()], pointer_cells)
    assert inside["summary"]["parent_edge_count"] == 1
    assert inside["summary"]["unique_target_state_path_signature_count"] == 1
    assert inside["summary"]["direct_table_write_candidate_count"] == 1
    assert inside["stateful_slices"][0]["slice"]["bounded_slice_complete"] is True
    assert inside["stateful_slices"][0]["incoming_edge_count"] == 1

    below = trace_edge_generation(code, [edge(address=TABLE_START - 8)], pointer_cells)
    assert below["summary"]["direct_table_write_candidate_count"] == 0

    end_exclusive = trace_edge_generation(code, [edge(address=TABLE_END)], pointer_cells)
    assert end_exclusive["summary"]["direct_table_write_candidate_count"] == 0

    partial = trace_edge_generation(code, [edge(address=TABLE_END - 4)], pointer_cells)
    assert partial["summary"]["direct_table_write_candidate_count"] == 1

    wrong_page = trace_edge_generation(code, [edge(address=TABLE_START - 0x1000)], pointer_cells)
    assert wrong_page["summary"]["direct_table_write_candidate_count"] == 0


def synthetic_dedup_and_lineage():
    code = synthetic_text()
    first = edge(source="0x3c", parent_from="0x20")
    second = edge(source="0x38", parent_from="0x24")
    merged = trace_edge_generation(code, [first, second], {})
    assert merged["summary"]["parent_edge_count"] == 2
    assert merged["summary"]["unique_target_state_path_signature_count"] == 1
    assert merged["summary"]["retained_incoming_edge_witness_count"] == 2
    item = merged["stateful_slices"][0]
    assert item["incoming_edge_count"] == 2
    assert len(item["incoming_edge_witnesses"]) == 2
    assert len(item["ancestor_edges"]) == 2
    assert item["root_reference_sites"] == ["0xc14000"]

    different = trace_edge_generation(
        code,
        [edge(address=TABLE_START), edge(address=TABLE_END)],
        {},
    )
    assert different["summary"]["unique_target_state_path_signature_count"] == 2
    assert different["summary"]["stateful_slice_count"] == 2


def synthetic_rejections():
    code = synthetic_text()
    expect_reject(
        lambda: trace_edge_generation(code, [edge(target="0x41")], {}),
        "unaligned target",
    )
    malformed = edge()
    malformed["register_state"] = {"x99": {"address": 1, "dynamic_terms": [], "chain": []}}
    expect_reject(
        lambda: trace_edge_generation(code, [malformed], {}),
        "unknown tracked register",
    )
    malformed = edge()
    malformed["source_edges"][0]["parent_slice_complete"] = True
    expect_reject(
        lambda: trace_edge_generation(code, [malformed], {}),
        "complete parent substituted for incomplete parent",
    )
    expect_reject(
        lambda: trace_edge_generation(code, [edge()], {}, max_seeds=129),
        "batch size above hard cap",
    )
    expect_reject(
        lambda: trace_edge_generation(code, [edge()], {}, max_states=257),
        "state budget above hard cap",
    )
    expect_reject(
        lambda: trace_edge_generation(code, [edge()], {}, window_bytes=0x80),
        "window below pinned bound",
    )


def synthetic_batch_boundary():
    code = bytearray(0x10000)
    rows = []
    for index in range(129):
        target = 0x100 + index * 0x100
        put_word(code, target, 0xD65F03C0)  # RET at each unique seed
        row = edge(
            target=hex(target),
            address=TABLE_START,
            source=hex(target - 4),
            branch_sites=[],
            parent_from=hex(target - 8),
        )
        row["followup_target"] = hex(target)
        rows.append(row)
    report = trace_edge_generation(bytes(code), rows, {})
    assert report["summary"]["parent_edge_count"] == 129
    assert report["summary"]["unique_target_state_path_signature_count"] == 129
    assert report["summary"]["batch_count"] == 2
    assert report["summary"]["batch_sizes"] == [128, 1]
    assert report["summary"]["stateful_slice_count"] == 129


def run(main, parent_hop_report, parent_table_report, output):
    synthetic_ranges_and_boundaries()
    synthetic_dedup_and_lineage()
    synthetic_rejections()
    synthetic_batch_boundary()

    raw_main = main.read_bytes()
    parent_hop_bytes = parent_hop_report.read_bytes()
    parent_table_bytes = parent_table_report.read_bytes()
    from portlib.native_fileload_budget_loop_edge_generation import inspect
    report = inspect(raw_main, parent_hop_bytes, parent_table_bytes)
    assert report["original_main_bytes"] == 27701509
    assert report["parent_hop_report_bytes"] == 14614349
    assert report["parent_table_report_bytes"] == 202329303
    assert report["summary"]["parent_edge_count"] == 6113
    assert report["summary"]["unique_target_state_path_signature_count"] == 54
    assert report["summary"]["stateful_slice_count"] == 54
    assert report["summary"]["represented_incomplete_root_sites"] == [
        "0xc14000", "0xcd6574"
    ]
    assert report["summary"]["unrepresented_incomplete_root_sites"] == ["0xab42e8"]
    assert report["summary"]["root_reference_site_edge_counts"] == {
        "0xc14000": 5929, "0xcd6574": 184
    }
    assert report["summary"]["seed_target_counts"] == {
        "0xc1412c": 1, "0xc14228": 6, "0xc14254": 3,
        "0xc1425c": 3, "0xc14268": 6, "0xc1427c": 21, "0xcd6678": 14,
    }
    assert report["summary"]["retained_incoming_edge_witness_count"] == 6113
    assert all(value is False for value in report["limits"].values())

    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    expect_reject(
        lambda: inspect(bytes(changed_main), parent_hop_bytes, parent_table_bytes),
        "mutated original main",
    )
    expect_reject(
        lambda: inspect(raw_main, parent_hop_bytes + b"x", parent_table_bytes),
        "mutated parent report",
    )
    expect_reject(
        lambda: inspect(raw_main, parent_hop_bytes, parent_table_bytes + b"x"),
        "mutated table parent report",
    )

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_edge_generation.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_EDGE_GENERATION_PASS",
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
    parser.add_argument("--parent-hop-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_hop_report, args.parent_table_report, args.output)
