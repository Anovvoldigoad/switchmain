"""Synthetic liveness-merge regressions plus exact-main exhausted-window continuation."""
import argparse, copy, hashlib, json, struct
from pathlib import Path
from portlib.native_fileload_resume_next_hop_liveness import (
    _canonical_json_bytes, _validate_budget_frontier, inspect
)
from portlib.native_fileload_table_access import TABLE_END, TABLE_PAGE, TABLE_START, _zero_register_state
from portlib.native_fileload_table_cfg import _bounded_branch_state_slice
from portlib.native_fileload_resume_next_hop_followup import STATIC_POINTER_VALUE_PAGE


def put_word(data, offset, word):
    struct.pack_into("<I", data, offset, word)


def encode_adrp(pc, register, page):
    delta = (page - (pc & ~0xFFF)) >> 12
    if not -(1 << 20) <= delta < (1 << 20):
        raise ValueError("Synthetic ADRP page delta is out of range")
    imm21 = delta & 0x1FFFFF
    return 0x90000000 | ((imm21 & 3) << 29) | (((imm21 >> 2) & 0x7FFFF) << 5) | register


def encode_add(rd, rn, immediate):
    if not 0 <= immediate <= 0xFFF:
        raise ValueError("Synthetic ADD immediate is out of range")
    return 0x91000000 | (immediate << 10) | (rn << 5) | rd


def encode_add_register(rd, rn, rm):
    return 0x8B000000 | (rm << 16) | (rn << 5) | rd


def encode_str64(rt, rn, displacement):
    if displacement < 0 or displacement % 8 or displacement // 8 > 0xFFF:
        raise ValueError("Synthetic STR displacement is out of range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def encode_branch(pc, target):
    delta = target - pc
    if delta % 4:
        raise ValueError("Synthetic branch target is not aligned")
    immediate = delta // 4
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("Synthetic branch target is out of range")
    return 0x14000000 | (immediate & 0x03FFFFFF)


def encode_b_cond(pc, target, condition=0):
    delta = target - pc
    if delta % 4 or not 0 <= condition <= 15:
        raise ValueError("Synthetic conditional branch parameters are invalid")
    immediate = delta // 4
    if not -(1 << 18) <= immediate < (1 << 18):
        raise ValueError("Synthetic conditional branch target is out of range")
    return 0x54000000 | ((immediate & 0x7FFFF) << 5) | condition


def trace_synthetic(code, window, max_states=64, capture_frontier=False):
    return _bounded_branch_state_slice(
        bytes(code), 0, _zero_register_state(),
        target_start=TABLE_START, target_end=TABLE_END,
        pointer_cells={}, pointer_value_pages={STATIC_POINTER_VALUE_PAGE},
        window_bytes=window, max_states=max_states, merge_branch_histories=True,
        capture_budget_frontier=capture_frontier)


def synthetic_dead_register_histories_merge():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, encode_adrp(0x0C, 9, 0x5000))
    put_word(code, 0x10, encode_branch(0x10, 0x28))
    put_word(code, 0x20, encode_adrp(0x20, 9, 0x6000))
    put_word(code, 0x24, encode_branch(0x24, 0x28))
    put_word(code, 0x28, encode_str64(0, 8, 0x10))
    put_word(code, 0x2C, 0xD65F03C0)  # RET closes the bounded CFG window.
    report = trace_synthetic(code, 0x30, 9)
    assert report["reachable_state_count"] == 9
    assert report["instruction_budget_exceeded"] is False
    assert report["bounded_slice_complete"] is True
    under_budget = trace_synthetic(code, 0x30, 8)
    assert under_budget["reachable_state_count"] == 8
    assert under_budget["instruction_budget_exceeded"] is True
    assert report["liveness_state_merges"] >= 1
    assert report["equivalent_branch_histories_merged"] >= 1
    assert report["liveness_pruned_register_count"] > 0
    assert report["branch_path_witnesses_are_exhaustive"] is False
    assert len(report["direct_table_write_candidates"]) == 1
    assert report["direct_table_write_candidates"][0]["effective_address"] == hex(TABLE_START + 0x10)


def synthetic_unknown_bound_self_add_widening():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, 0xF9400100)  # ldr x0, [x8]
    put_word(code, 0x0C, encode_add(8, 8, 1))
    put_word(code, 0x10, 0xEB09011F)  # cmp x8, x9; x9 is intentionally unknown.
    put_word(code, 0x14, encode_b_cond(0x14, 0x08, condition=1))
    put_word(code, 0x18, 0xD65F03C0)
    report = trace_synthetic(code, 0x1C, 64, True)
    assert report["bounded_slice_complete"] is True
    assert report["instruction_budget_exceeded"] is False
    assert report["unknown_bound_loop_widening_count"] == 1
    widening = report["unknown_bound_loop_widenings"][0]
    assert widening["counter_register"] == "x8"
    assert widening["stride"] == 1
    assert widening["update_kind"] == "SELF_ADD_IMMEDIATE"
    assert widening["bound_verified"] is False
    assert widening["iteration_count_verified"] is False
    assert widening["call_preservation_verified"] is False
    assert len(report["direct_table_read_candidates"]) == 1
    assert len(report["indexed_table_access_candidates"]) == 1
    indexed = report["indexed_table_access_candidates"][0]
    assert indexed["effective_address_resolved"] is False
    assert indexed["dynamic_index_terms"][0]["extension"] == "LOOP_INDUCTION_UNKNOWN_BOUND"
    assert report["branch_path_witnesses_are_exhaustive"] is False

    reinitialized = bytearray(code)
    put_word(reinitialized, 0x14, encode_b_cond(0x14, 0x00, condition=1))
    no_widen = trace_synthetic(reinitialized, 0x1C, 64, True)
    assert no_widen["unknown_bound_loop_widening_count"] == 0

    capped = trace_synthetic(code, 0x1C, 2, True)
    assert capped["instruction_budget_exceeded"] is True
    assert capped["unknown_bound_loop_widening_count"] == 0
    assert capped["budget_frontier"]["frontier_state_count"] > 0


def synthetic_unknown_bound_copy_back_widening():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, 0xF9400100)  # ldr x0, [x8]
    put_word(code, 0x0C, encode_add(9, 8, 1))
    put_word(code, 0x10, 0xAA0903E8)  # mov x8, x9
    put_word(code, 0x14, 0xEB0A011F)  # cmp x8, x10; x10 is unknown.
    put_word(code, 0x18, encode_b_cond(0x18, 0x08, condition=1))
    put_word(code, 0x1C, 0xD65F03C0)
    report = trace_synthetic(code, 0x20, 64, True)
    assert report["bounded_slice_complete"] is True
    assert report["unknown_bound_loop_widening_count"] == 1
    widening = report["unknown_bound_loop_widenings"][0]
    assert widening["counter_register"] == "x8"
    assert widening["stride"] == 1
    assert widening["update_kind"] == "COPY_BACK_ADD_IMMEDIATE"
    assert widening["bound_verified"] is False
    assert len(report["indexed_table_access_candidates"]) == 1
    assert report["indexed_table_access_candidates"][0]["effective_address_resolved"] is False


def synthetic_distinct_live_states_do_not_merge():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, 0xAA1F03E9)
    put_word(code, 0x10, encode_add(9, 9, 0x10))
    put_word(code, 0x14, encode_branch(0x14, 0x28))
    put_word(code, 0x20, 0xAA1F03E9)
    put_word(code, 0x24, encode_add(9, 9, 0x20))
    put_word(code, 0x28, encode_add_register(10, 8, 9))
    put_word(code, 0x2C, encode_str64(0, 10, 0))
    report = trace_synthetic(code, 0x30, 32)
    writes = report["direct_table_write_candidates"]
    assert {row["effective_address"] for row in writes} == {hex(TABLE_START + 0x10), hex(TABLE_START + 0x20)}
    assert len(writes) == 2
    assert report["liveness_state_merges"] == 0
    assert report["branch_path_witnesses_are_exhaustive"] is False




def _rehash_frontier(frontier):
    for row in frontier["rows"]:
        body = {key: value for key, value in row.items() if key != "row_sha256"}
        row["row_sha256"] = hashlib.sha256(_canonical_json_bytes(body)).hexdigest()
    frontier["frontier_sha256"] = hashlib.sha256(
        _canonical_json_bytes(frontier["rows"])
    ).hexdigest()


def synthetic_budget_frontier_integrity():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, encode_adrp(0x0C, 9, 0x5000))
    put_word(code, 0x10, encode_branch(0x10, 0x28))
    put_word(code, 0x20, encode_adrp(0x20, 9, 0x6000))
    put_word(code, 0x24, encode_branch(0x24, 0x28))
    put_word(code, 0x28, encode_str64(0, 8, 0x10))
    put_word(code, 0x2C, 0xD65F03C0)
    first = trace_synthetic(code, 0x30, 7, True)
    second = trace_synthetic(code, 0x30, 7, True)
    frontier = first["budget_frontier"]
    assert frontier == second["budget_frontier"]
    assert frontier["budget_exceeded"] is True
    assert frontier["complete"] is True and frontier["truncated"] is False
    assert frontier["frontier_state_count"] > 0
    assert frontier["frontier_state_count"] <= frontier["frontier_max_rows"]
    assert frontier["queue_entries_at_budget"] >= frontier["frontier_state_count"]
    assert _validate_budget_frontier(first, bytes(code))["state_count"] == frontier["frontier_state_count"]
    row = frontier["rows"][0]
    assert row["register_state"]
    assert row["branch_witness"]
    assert row["instruction_word_le"] == bytes(code[int(row["pc"], 16):int(row["pc"], 16) + 4]).hex()

    bad_word = copy.deepcopy(first)
    bad_word["budget_frontier"]["rows"][0]["instruction_word_le"] = "00000000"
    _rehash_frontier(bad_word["budget_frontier"])
    _expect_reject(lambda: _validate_budget_frontier(bad_word, bytes(code)),
                   "tampered frontier instruction bytes")

    bad_state = copy.deepcopy(first)
    state_row = bad_state["budget_frontier"]["rows"][0]
    register = next(iter(state_row["register_state"]))
    state_row["register_state"][register]["address"] += 1
    _rehash_frontier(bad_state["budget_frontier"])
    _expect_reject(lambda: _validate_budget_frontier(bad_state, bytes(code)),
                   "tampered frontier register provenance")

    bad_branch = copy.deepcopy(first)
    branch_row = bad_branch["budget_frontier"]["rows"][0]
    branch_row["branch_witness"][0]["word_le"] = "00000000"
    branch_row["branch_witness_sha256"] = hashlib.sha256(
        _canonical_json_bytes(branch_row["branch_witness"])
    ).hexdigest()
    _rehash_frontier(bad_branch["budget_frontier"])
    _expect_reject(lambda: _validate_budget_frontier(bad_branch, bytes(code)),
                   "tampered frontier branch bytes")

    bad_digest = copy.deepcopy(first)
    bad_digest["budget_frontier"]["frontier_sha256"] = "0" * 64
    _expect_reject(lambda: _validate_budget_frontier(bad_digest, bytes(code)),
                   "tampered frontier aggregate digest")

    no_capture = trace_synthetic(code, 0x30, 8, False)
    assert "budget_frontier" not in no_capture


def _expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_state_budget_boundaries():
    code = bytearray(8)
    put_word(code, 0, 0xD503201F)
    put_word(code, 4, 0xD65F03C0)
    report = trace_synthetic(code, 8, 4096)
    assert report["reachable_state_count"] == 2
    assert report["instruction_budget_exceeded"] is False
    _expect_reject(lambda: trace_synthetic(code, 8, 4097), "state budget above hard cap")
    _expect_reject(lambda: trace_synthetic(code, 8, 0), "zero state budget")
    _expect_reject(lambda: trace_synthetic(code, 0x1004, 4096), "window above hard cap")
    _expect_reject(
        lambda: _bounded_branch_state_slice(
            bytes(code), 0, _zero_register_state(),
            target_start=TABLE_START, target_end=TABLE_END,
            pointer_cells={}, pointer_value_pages={STATIC_POINTER_VALUE_PAGE},
            window_bytes=8, max_states=2, capture_budget_frontier=True,
        ),
        "frontier capture without liveness merging",
    )


def run_exact(main, deep, followup, table, output):
    synthetic_dead_register_histories_merge()
    synthetic_unknown_bound_self_add_widening()
    synthetic_unknown_bound_copy_back_widening()
    synthetic_distinct_live_states_do_not_merge()
    synthetic_state_budget_boundaries()
    synthetic_budget_frontier_integrity()
    report = inspect(main.read_bytes(), deep.read_bytes(), followup.read_bytes(), table.read_bytes())
    assert report["summary"]["budget_group_count"] == 3
    assert report["summary"]["seed_signature_count"] == 13
    assert report["summary"]["equivalent_branch_histories_merged"] > 0
    assert report["summary"]["unknown_bound_loop_widening_count"] > 0
    assert report["summary"]["budget_exhausted_group_count"] < 3
    assert report["summary"]["budget_frontier_queue_entry_count"] >= report["summary"]["budget_frontier_state_count"]
    assert report["summary"]["budget_frontier_queue_entry_count"] >= report["summary"]["budget_frontier_state_count"]
    assert all(row["slice"]["branch_history_merge_enabled"] is True for row in report["budget_groups"])
    assert report["analysis_scope"]["completed_parent_groups_rerun"] is False
    assert all(value is False for value in report["limits"].values())
    changed = bytearray(main.read_bytes())
    changed[0] ^= 1
    _expect_reject(lambda: inspect(bytes(changed), deep.read_bytes(), followup.read_bytes(), table.read_bytes()), "mutated original main")
    _expect_reject(lambda: inspect(main.read_bytes(), deep.read_bytes() + b"x", followup.read_bytes(), table.read_bytes()), "mutated deep report")
    _expect_reject(lambda: inspect(main.read_bytes(), deep.read_bytes(), followup.read_bytes() + b"x", table.read_bytes()), "mutated follow-up report")
    _expect_reject(lambda: inspect(main.read_bytes(), deep.read_bytes(), followup.read_bytes(), table.read_bytes() + b"x"), "mutated table report")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_resume_next_hop_liveness.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PINNED_FILELOAD_LIVENESS_MERGE_TEST_PASS",
          "synthetic_dead_merge", 1, "synthetic_live_states", 2,
          "budget_groups", report["summary"]["budget_group_count"],
          "seed_signatures", report["summary"]["seed_signature_count"],
          "merged_paths", report["summary"]["equivalent_branch_histories_merged"],
          "STATIC_ONLY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-deep-report", required=True, type=Path)
    parser.add_argument("--parent-followup-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_deep_report, args.parent_followup_report, args.parent_table_report, args.output)
