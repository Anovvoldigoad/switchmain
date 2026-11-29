"""Synthetic boundaries plus exact-main targeted FileLoad loop resume."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_fileload_table_access import TABLE_END, TABLE_START
from portlib.native_fileload_budget_loop_resume import inspect, resume_reference


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_adrp(rd, pc, target):
    page_delta = (target & ~0xFFF) - (pc & ~0xFFF)
    if page_delta & 0xFFF:
        raise ValueError("ADRP target must be page aligned")
    immediate = page_delta >> 12
    if not -(1 << 20) <= immediate < (1 << 20):
        raise ValueError("ADRP target is out of range")
    immediate &= (1 << 21) - 1
    return (
        0x90000000
        | ((immediate & 3) << 29)
        | (((immediate >> 2) & 0x7FFFF) << 5)
        | rd
    )


def encode_add_imm(rd, rn, immediate):
    if immediate < 0 or immediate >= 1 << 12:
        raise ValueError("ADD immediate is outside the unsigned 12-bit range")
    return 0x91000000 | (immediate << 10) | (rn << 5) | rd


def encode_b_cond(pc, target):
    delta = target - pc
    if delta & 3:
        raise ValueError("B.cond target must be instruction aligned")
    immediate = delta >> 2
    if not -(1 << 18) <= immediate < (1 << 18):
        raise ValueError("B.cond target is out of range")
    return 0x54000000 | ((immediate & 0x7FFFF) << 5)


def encode_b(pc, target):
    delta = target - pc
    if delta & 3:
        raise ValueError("B target must be instruction aligned")
    immediate = delta >> 2
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("B target is out of range")
    return 0x14000000 | (immediate & 0x3FFFFFF)


def synthetic_text(address=None, page=None):
    code = bytearray(0x100)
    page = TABLE_START & ~0xFFF if page is None else page
    put_word(code, 0, encode_adrp(8, 0, page))
    if address is not None:
        put_word(code, 4, encode_add_imm(8, 8, address - page))
        store_site = 8
    else:
        store_site = 4
    put_word(code, store_site, 0xF9000101)  # STR X1,[X8]
    put_word(code, store_site + 4, 0xD65F03C0)  # RET
    return bytes(code)


def synthetic_diamond(different_register_state=False):
    code = bytearray(0x100)
    put_word(code, 0, encode_adrp(8, 0, TABLE_START & ~0xFFF))
    if different_register_state:
        put_word(code, 4, encode_b_cond(4, 20))
        put_word(code, 8, encode_add_imm(8, 8, 0x800))
        put_word(code, 12, encode_b(12, 20))
        put_word(code, 16, 0xD503201F)  # NOP, not on either path
        store_site = 20
    else:
        put_word(code, 4, encode_b_cond(4, 16))
        put_word(code, 8, encode_b(8, 16))
        put_word(code, 12, 0xD503201F)  # NOP, not on either path
        put_word(code, 16, encode_add_imm(8, 8, 0x800))
        store_site = 20
    put_word(code, store_site, 0xF9000101)  # STR X1,[X8]
    put_word(code, store_site + 4, 0xD65F03C0)  # RET
    return bytes(code)


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_positive_negative_boundaries():
    inside = resume_reference(synthetic_text(TABLE_START), 0, max_states=16)
    assert len(inside["direct_table_write_candidates"]) == 1
    assert inside["direct_table_write_candidates"][0]["effective_address"] == hex(TABLE_START)
    assert inside["bounded_slice_complete"] is True

    last_full = resume_reference(synthetic_text(TABLE_END - 8), 0, max_states=16)
    assert len(last_full["direct_table_write_candidates"]) == 1
    assert last_full["direct_table_write_candidates"][0]["effective_address"] == hex(TABLE_END - 8)

    below = resume_reference(synthetic_text(TABLE_START - 8), 0, max_states=16)
    assert len(below["direct_table_write_candidates"]) == 0

    end_exclusive = resume_reference(synthetic_text(TABLE_END), 0, max_states=16)
    assert len(end_exclusive["direct_table_write_candidates"]) == 0

    partial_overlap = resume_reference(synthetic_text(TABLE_END - 4), 0, max_states=16)
    assert len(partial_overlap["direct_table_write_candidates"]) == 1
    assert partial_overlap["direct_table_write_candidates"][0]["effective_address"] == hex(TABLE_END - 4)

    wrong_page = resume_reference(
        synthetic_text(page=(TABLE_START & ~0xFFF) + 0x1000), 0, max_states=16
    )
    assert len(wrong_page["direct_table_write_candidates"]) == 0

    exhausted = resume_reference(synthetic_text(TABLE_START), 0, max_states=1)
    assert exhausted["instruction_budget_exceeded"] is True
    assert exhausted["bounded_slice_complete"] is False

    expect_reject(
        lambda: resume_reference(synthetic_text(TABLE_START), 0, max_states=0),
        "zero state budget",
    )
    expect_reject(
        lambda: resume_reference(synthetic_text(TABLE_START), 0, max_states=4097),
        "state budget above hard maximum",
    )
    expect_reject(
        lambda: resume_reference(synthetic_text(TABLE_START), 0, merge_branch_histories=1),
        "non-boolean branch-history mode",
    )
    expect_reject(
        lambda: resume_reference(synthetic_text(TABLE_START), 0, max_states=True),
        "boolean state budget",
    )
    malformed = bytearray(synthetic_text(TABLE_START))
    put_word(malformed, 0, 0xD503201F)  # NOP instead of ADRP
    expect_reject(
        lambda: resume_reference(bytes(malformed), 0, max_states=16),
        "non-ADRP seed",
    )


def synthetic_branch_history_join():
    text = synthetic_diamond()
    unmerged = resume_reference(text, 0, max_states=32)
    merged = resume_reference(text, 0, max_states=32, merge_branch_histories=True)
    assert merged["reachable_state_count"] < unmerged["reachable_state_count"]
    assert len(unmerged["direct_table_write_candidates"]) == 2
    assert len(merged["direct_table_write_candidates"]) == 1
    assert merged["branch_history_merge_enabled"] is True
    assert merged["branch_path_witnesses_are_exhaustive"] is False
    assert len(merged["direct_table_write_candidates"][0]["branch_sites"]) <= 2

    different = synthetic_diamond(different_register_state=True)
    distinct_unmerged = resume_reference(different, 0, max_states=32)
    distinct_merged = resume_reference(
        different, 0, max_states=32, merge_branch_histories=True
    )
    # X8 differs at the store and must preserve the same table-write evidence.
    # The paths may merge after the store because X8 is dead at the RET.
    assert distinct_merged["reachable_state_count"] < distinct_unmerged["reachable_state_count"]
    assert {
        row["effective_address"]
        for row in distinct_merged["direct_table_write_candidates"]
    } == {
        row["effective_address"]
        for row in distinct_unmerged["direct_table_write_candidates"]
    }
    assert len(distinct_merged["direct_table_write_candidates"]) == 1


def run(main, parent_report, output, max_states=4096):
    synthetic_positive_negative_boundaries()
    synthetic_branch_history_join()
    raw_main = main.read_bytes()
    parent_bytes = parent_report.read_bytes()
    report = inspect(raw_main, parent_bytes, max_states)
    assert report["original_main_bytes"] == 27701509
    assert report["parent_report_bytes"] == 202329303
    assert report["summary"]["loop_count"] == 3
    assert [row["source_reference_site"] for row in report["loops"]] == [
        "0xab42e8", "0xc14000", "0xcd6574"
    ]
    assert 0 <= report["summary"]["complete_loop_count"] <= 3
    assert 0 <= report["summary"]["budget_exhausted_loop_count"] <= 3
    for row in report["loops"]:
        resumed = row["resumed_slice"]
        assert resumed["reachable_state_count"] <= report["max_states_per_loop"]
        for key in (
            "direct_table_write_candidates",
            "direct_table_read_candidates",
            "indexed_table_access_candidates",
            "memory_loaded_aliases",
            "ambiguous_pointer_loads",
            "call_barriers",
            "out_of_window_edges",
        ):
            assert isinstance(resumed[key], list)
        assert resumed["seed_state_sha256"] == row["reconstructed_seed_state_sha256"]
        assert resumed["window_sha256"] == row["original_window_sha256"]
        assert resumed["branch_history_merge_enabled"] is True
        assert resumed["branch_path_witnesses_are_exhaustive"] is False
    for value in report["limits"].values():
        assert value is False

    mutated_main = bytearray(raw_main)
    mutated_main[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated_main), parent_bytes, max_states), "mutated original main")
    expect_reject(lambda: inspect(raw_main, parent_bytes + b"x", max_states), "mutated parent report")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_resume.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_RESUME_REPRODUCED",
        "loops", report["summary"]["loop_count"],
        "complete", report["summary"]["complete_loop_count"],
        "budget_exhausted", report["summary"]["budget_exhausted_loop_count"],
        "states", report["summary"]["total_resumed_states"],
        "writes", report["summary"]["direct_table_write_candidate_count"],
        "reads", report["summary"]["direct_table_read_candidate_count"],
        "edges", report["summary"]["out_of_window_edge_count"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-states", type=int, default=4096)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.output, args.max_states)
