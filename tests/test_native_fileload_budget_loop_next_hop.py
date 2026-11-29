"""Synthetic regressions plus exact-main FileLoad budget-loop edge continuation."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_table_access import TABLE_END, TABLE_START
from portlib.native_fileload_budget_loop_next_hop import inspect, trace_parent_slices


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def state(address):
    return {
        "x8": {
            "address": address,
            "dynamic_terms": [],
            "chain": [{"site": "0x0", "kind": "SYNTHETIC_ADDRESS_SEED"}],
        }
    }


def edge(target="0x40", source="0x20", branch_sites=None, register_state=None):
    return {
        "from": source,
        "kind": "unconditional",
        "target": target,
        "branch_sites": ["0x24"] if branch_sites is None else branch_sites,
        "register_state": state(TABLE_START) if register_state is None else register_state,
    }


def parent(edges, site="0xab42e8"):
    return {
        "source_reference_site": site,
        "target_page": "0x2143000",
        "original_reachable_state_count": 4096,
        "original_state_budget_exceeded": True,
        "slice": {
            "bounded_slice_complete": False,
            "out_of_window_edges": edges,
        },
    }


def synthetic_text():
    code = bytearray(0x1000)
    put_word(code, 0x40, 0xF9000101)  # STR X1,[X8]
    put_word(code, 0x44, 0xD65F03C0)  # RET
    return bytes(code)


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_boundaries_and_lineage():
    text = synthetic_text()
    pointer_cells = {
        0x1000 + i * 8: [{"value": TABLE_START, "source": "SYNTHETIC"}]
        for i in range(214)
    }
    inside = trace_parent_slices(text, [parent([edge()])], pointer_cells)
    assert inside["summary"]["parent_edge_count"] == 1
    assert inside["summary"]["unique_target_state_path_signature_count"] == 1
    assert inside["summary"]["stateful_slice_count"] == 1
    assert inside["summary"]["direct_table_write_candidate_count"] == 1
    item = inside["stateful_slices"][0]
    assert item["source_edges"][0]["parent_reference_site"] == "0xab42e8"
    assert item["source_edges"][0]["parent_slice_complete"] is False

    last_full = trace_parent_slices(
        text, [parent([edge(register_state=state(TABLE_END - 8))])], pointer_cells
    )
    assert last_full["summary"]["direct_table_write_candidate_count"] == 1

    end_exclusive = trace_parent_slices(
        text, [parent([edge(register_state=state(TABLE_END))])], pointer_cells
    )
    assert end_exclusive["summary"]["direct_table_write_candidate_count"] == 0

    wrong_page = trace_parent_slices(
        text, [parent([edge(register_state=state(TABLE_START - 0x1000))])], pointer_cells
    )
    assert wrong_page["summary"]["direct_table_write_candidate_count"] == 0
    assert wrong_page["summary"]["selected_seed_paths_exhaustive"] is False


def synthetic_batching_and_deduplication():
    text = synthetic_text()
    pointer_cells = {
        0x1000 + i * 8: [{"value": TABLE_START, "source": "SYNTHETIC"}]
        for i in range(214)
    }
    rows = [
        edge(source=hex(0x80 + i * 4), branch_sites=[hex(0x400 + i * 4)])
        for i in range(129)
    ]
    batched = trace_parent_slices(text, [parent(rows)], pointer_cells)
    assert batched["summary"]["parent_edge_count"] == 129
    assert batched["summary"]["unique_target_state_path_signature_count"] == 129
    assert batched["summary"]["selected_seed_count"] == 129
    assert batched["summary"]["stateful_slice_count"] == 129
    assert batched["summary"]["seed_budget_exceeded"] is False
    assert batched["summary"]["direct_table_write_candidate_count"] == 129

    duplicate = trace_parent_slices(
        text, [parent([edge(), edge(source="0x28")])], pointer_cells
    )
    assert duplicate["summary"]["parent_edge_count"] == 2
    assert duplicate["summary"]["unique_target_state_path_signature_count"] == 1
    assert duplicate["summary"]["duplicate_signature_count"] == 1
    assert duplicate["summary"]["stateful_slice_count"] == 1
    assert len(duplicate["stateful_slices"][0]["source_edges"]) == 2


def synthetic_rejections():
    text = synthetic_text()
    cells = {
        0x1000 + i * 8: [{"value": TABLE_START, "source": "SYNTHETIC"}]
        for i in range(214)
    }
    expect_reject(lambda: trace_parent_slices(text, [parent([edge(target="0x41")])], cells),
                  "unaligned target")
    expect_reject(lambda: trace_parent_slices(text, [parent([edge(target="0x1000")])], cells),
                  "target outside text")
    malformed = edge()
    del malformed["register_state"]
    expect_reject(lambda: trace_parent_slices(text, [parent([malformed])], cells),
                  "missing register state")
    malformed = edge()
    malformed["branch_sites"] = "0x24"
    expect_reject(lambda: trace_parent_slices(text, [parent([malformed])], cells),
                  "malformed branch path")
    expect_reject(lambda: trace_parent_slices(text, [parent([edge()])], cells, max_seeds=129),
                  "batch cap above 128")
    expect_reject(lambda: trace_parent_slices(text, [parent([edge()])], cells, max_states=0),
                  "zero state budget")


def run(main, budget_report_path, parent_table_report_path, output):
    synthetic_boundaries_and_lineage()
    synthetic_batching_and_deduplication()
    synthetic_rejections()

    raw_main = main.read_bytes()
    budget_bytes = budget_report_path.read_bytes()
    parent_table_bytes = parent_table_report_path.read_bytes()
    report = inspect(raw_main, budget_bytes, parent_table_bytes)
    assert report["original_main_bytes"] == 27701509
    assert report["budget_report_bytes"] == 2129014
    assert report["parent_table_report_bytes"] == 202329303
    assert report["summary"]["parent_edge_count"] == 343
    assert report["summary"]["unique_target_state_path_signature_count"] == 343
    assert report["summary"]["stateful_slice_count"] == 343
    assert report["summary"]["selected_parent_incomplete_reference_sites"] == [
        "0xab42e8", "0xc14000", "0xcd6574"
    ]
    assert [row["source_reference_site"] for row in report["parent_loop_results"]] == [
        "0xab42e8", "0xc14000", "0xcd6574"
    ]
    assert all(value is False for value in report["limits"].values())

    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    expect_reject(lambda: inspect(bytes(changed_main), budget_bytes, parent_table_bytes),
                  "mutated original main")
    expect_reject(lambda: inspect(raw_main, budget_bytes + b"x", parent_table_bytes),
                  "mutated budget report")
    expect_reject(lambda: inspect(raw_main, budget_bytes, parent_table_bytes + b"x"),
                  "mutated table parent report")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_next_hop.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_NEXT_HOP_PASS",
        "edges", report["summary"]["parent_edge_count"],
        "seeds", report["summary"]["unique_target_state_path_signature_count"],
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
    parser.add_argument("--budget-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.budget_report, args.parent_table_report, args.output)
