"""Synthetic regressions and exact-main continuation for FileLoad next-hop edges."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_table_cfg import TABLE_END, TABLE_START
from portlib.native_fileload_next_hop import (
    build_parent_slices,
    build_pointer_cells,
    inspect,
    trace_next_hop,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_str64(rt, rn, displacement):
    if displacement < 0 or (displacement & 7) or displacement // 8 >= 1 << 12:
        raise ValueError("STR displacement is outside the unsigned scaled range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_parent(address, target="0x40", ancestor_complete=False):
    edge = {
        "from": "0x3c",
        "kind": "unconditional",
        "target": target,
        "branch_sites": ["0x3c"],
        "register_state": {
            "x8": {
                "address": address,
                "dynamic_terms": [],
                "chain": [{"site": "0x10", "kind": "SYNTHETIC_POINTER_SEED"}],
            }
        },
    }
    return build_parent_slices({
        "stateful_slices": [{
            "source_edges": [{
                "parent_reference_site": "0x10",
                "parent_target_page": "0x2143000",
                "parent_reachable_state_count": 256,
                "parent_state_budget_exceeded": True,
                "parent_slice_complete": ancestor_complete,
                "from": "0x3c",
                "kind": "unconditional",
                "target": target,
            }],
            "slice": {
                "bounded_slice_complete": True,
                "out_of_window_edges": [edge],
            },
        }]
    })


def synthetic_trace(address, ancestor_complete=False):
    code = bytearray(0x100)
    put_word(code, 0x40, encode_str64(1, 8, 0))
    put_word(code, 0x44, 0xD65F03C0)  # RET
    return trace_next_hop(
        bytes(code),
        synthetic_parent(address, ancestor_complete=ancestor_complete),
        {},
        {TABLE_START & ~0xFFF},
        window_bytes=0x20,
        max_states=8,
        max_seeds=4,
    )


def synthetic_positive_and_negative_ranges():
    positive = synthetic_trace(TABLE_START)
    assert positive["direct_table_write_candidate_count"] == 1
    assert positive["direct_table_write_candidates"][0]["effective_address"] == hex(TABLE_START)
    assert positive["selected_seed_windows_complete"] is True
    assert positive["selected_parent_incomplete_slice_count"] == 1
    assert positive["selected_seed_paths_exhaustive"] is False
    assert positive["call_targets_followed"] is False

    complete_ancestor = synthetic_trace(TABLE_START, ancestor_complete=True)
    assert complete_ancestor["selected_parent_incomplete_slice_count"] == 0
    assert complete_ancestor["selected_seed_paths_exhaustive"] is True

    below = synthetic_trace(TABLE_START - 8)
    assert below["direct_table_write_candidate_count"] == 0

    end_exclusive = synthetic_trace(TABLE_END)
    assert end_exclusive["direct_table_write_candidate_count"] == 0

    partial_overlap = synthetic_trace(TABLE_END - 4)
    assert partial_overlap["direct_table_write_candidate_count"] == 1
    assert partial_overlap["direct_table_write_candidates"][0]["effective_address"] == hex(TABLE_END - 4)


def synthetic_parent_and_pointer_validation():
    valid = synthetic_parent(TABLE_START)
    assert len(valid) == 1
    assert valid[0]["source_reference_site"] == "0x10"
    expect_reject(
        lambda: build_parent_slices({"stateful_slices": [{
            "source_edges": [], "slice": {"out_of_window_edges": [], "bounded_slice_complete": True}
        }]}),
        "missing parent lineage",
    )
    expect_reject(
        lambda: build_parent_slices({"stateful_slices": [{
            "source_edges": [{
                "parent_reference_site": "0x10",
                "parent_target_page": "0x2143001",
                "parent_slice_complete": True,
            }],
            "slice": {"out_of_window_edges": [], "bounded_slice_complete": True},
        }]}),
        "unaligned parent page",
    )

    cells = {
        "target_page": hex(TABLE_START & ~0xFFF),
        "candidate_cell_count": 1,
        "cells": [{
            "cell": "0x1929840",
            "candidate_values": [hex(TABLE_START)],
            "sources": ["FILE_BACKED_LITERAL"],
            "unique_value": True,
        }],
    }
    mapped = build_pointer_cells(cells)
    assert mapped[0x1929840] == [{
        "value": TABLE_START, "source": "FILE_BACKED_LITERAL"
    }]
    ambiguous = json.loads(json.dumps(cells))
    ambiguous["cells"][0]["candidate_values"].append(hex(TABLE_END))
    expect_reject(
        lambda: build_pointer_cells(ambiguous),
        "ambiguous pointer-cell values",
    )
    duplicate = json.loads(json.dumps(cells))
    duplicate["cells"].append(dict(duplicate["cells"][0]))
    duplicate["candidate_cell_count"] = 2
    expect_reject(
        lambda: build_pointer_cells(duplicate),
        "duplicate pointer-cell address",
    )


def synthetic_invalid_target_is_not_followed():
    code = bytearray(0x100)
    put_word(code, 0x40, encode_str64(1, 8, 0))
    put_word(code, 0x44, 0xD65F03C0)
    report = trace_next_hop(
        bytes(code),
        synthetic_parent(TABLE_START, target="0x41"),
        {},
        {TABLE_START & ~0xFFF},
        window_bytes=0x20,
        max_states=8,
        max_seeds=4,
    )
    assert report["invalid_target_count"] == 1
    assert report["stateful_slice_count"] == 0
    assert report["selected_seed_windows_complete"] is False
    assert report["call_targets_followed"] is False


def run(main, parent_report, output):
    synthetic_positive_and_negative_ranges()
    synthetic_parent_and_pointer_validation()
    synthetic_invalid_target_is_not_followed()

    raw_main = main.read_bytes()
    parent_bytes = parent_report.read_bytes()
    report = inspect(raw_main, parent_bytes)
    assert report["original_main_bytes"] == 27701509
    assert report["parent_report_bytes"] == 202329303
    assert report["summary"]["parent_edge_count"] == 399
    assert report["summary"]["parent_unique_target_state_path_signatures"] == 43
    assert report["summary"]["parent_stateful_slice_count"] == 37
    assert report["summary"]["static_pointer_cell_count"] == 214
    assert report["summary"]["next_hop_unique_seed_count"] == 43
    assert report["summary"]["next_hop_selected_seed_count"] == 43
    assert report["summary"]["original_incomplete_parent_reference_sites"] == [
        "0xab42e8", "0xc14000", "0xcd6574"
    ]
    child = report["next_hop"]
    assert child["observed_parent_edge_count"] == 399
    assert child["unique_seed_count"] == len(child["stateful_slices"])
    assert child["selected_seed_count"] == len(child["stateful_slices"])
    assert child["selected_parent_incomplete_slice_count"] == 2
    assert child["selected_seed_paths_exhaustive"] is False
    assert report["summary"]["next_hop_represented_incomplete_parent_reference_sites"] == [
        "0xc14000", "0xcd6574"
    ]
    assert report["summary"]["unrepresented_original_incomplete_parent_reference_sites"] == [
        "0xab42e8"
    ]
    assert child["direct_table_write_candidate_count"] == len(child["direct_table_write_candidates"])
    assert child["direct_table_read_candidate_count"] == len(child["direct_table_read_candidates"])
    assert child["indexed_table_access_candidate_count"] == len(child["indexed_table_access_candidates"])
    assert child["memory_loaded_alias_count"] == len(child["memory_loaded_aliases"])
    assert child["ambiguous_pointer_load_count"] == len(child["ambiguous_pointer_loads"])
    assert child["call_barrier_count"] == len(child["call_barriers"])
    assert child["next_hop_edge_count"] == len(child["next_hop_edges"])
    assert child["call_targets_followed"] is False
    assert child["function_extents_verified"] is False
    assert child["runtime_values_verified"] is False
    following = report["following_hop"]
    assert following["observed_parent_edge_count"] == child["next_hop_edge_count"]
    assert following["unique_seed_count"] == report["summary"]["following_hop_unique_seed_count"]
    assert following["selected_seed_count"] == len(following["stateful_slices"])
    assert following["selected_parent_incomplete_slice_count"] == 1
    assert following["selected_seed_paths_exhaustive"] is False
    assert report["summary"]["following_hop_represented_incomplete_parent_reference_sites"] == [
        "0xc14000"
    ]
    assert report["summary"]["following_hop_unrepresented_incomplete_parent_reference_sites"] == [
        "0xcd6574"
    ]
    assert following["direct_table_write_candidate_count"] == len(following["direct_table_write_candidates"])
    assert following["direct_table_read_candidate_count"] == len(following["direct_table_read_candidates"])
    assert following["indexed_table_access_candidate_count"] == len(following["indexed_table_access_candidates"])
    assert following["memory_loaded_alias_count"] == len(following["memory_loaded_aliases"])
    assert following["ambiguous_pointer_load_count"] == len(following["ambiguous_pointer_loads"])
    assert following["call_barrier_count"] == len(following["call_barriers"])
    assert following["next_hop_edge_count"] == len(following["next_hop_edges"])
    for key, value in report["limits"].items():
        assert value is False, (key, value)

    mutated_main = bytearray(raw_main)
    mutated_main[0] ^= 1
    expect_reject(
        lambda: inspect(bytes(mutated_main), parent_bytes),
        "mutated original main",
    )
    expect_reject(
        lambda: inspect(raw_main, parent_bytes + b"x"),
        "mutated parent report",
    )

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_next_hop.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_NEXT_HOP_EDGE_CONTINUATION_PASS",
        "parent_edges", report["summary"]["parent_edge_count"],
        "unique_seeds", report["summary"]["next_hop_unique_seed_count"],
        "windows_complete", report["summary"]["next_hop_windows_complete"],
        "writes", report["summary"]["next_hop_direct_table_writes"],
        "reads", report["summary"]["next_hop_direct_table_reads"],
        "calls", report["summary"]["next_hop_call_barriers"],
        "next_edges", report["summary"]["next_hop_outgoing_edges"],
        "following_seeds", report["summary"]["following_hop_unique_seed_count"],
        "following_edges", report["summary"]["following_hop_outgoing_edges"],
        "NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.output)
