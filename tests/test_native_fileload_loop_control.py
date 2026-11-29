from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from portlib.native_fileload_loop_control import analyze_widening, inspect


def put_word(code: bytearray, address: int, word: int) -> None:
    code[address:address + 4] = word.to_bytes(4, "little")


def encode_b_cond(pc: int, target: int, condition: int = 3) -> int:
    delta = target - pc
    if delta % 4:
        raise ValueError("unaligned branch target")
    immediate = delta // 4
    return 0x54000000 | ((immediate & 0x7FFFF) << 5) | condition


def make_loop(compare_register="x8", flag_clobber=False, wrong_update=False):
    main = bytearray(0x2000)
    for offset in range(0, len(main), 4):
        put_word(main, offset, 0xD503201F)  # NOP
    start, end = 0x1004, 0x1104
    put_word(main, 0x1000, 0xAA1F03E8)  # MOV X8, XZR
    put_word(main, start, 0x91000908 if wrong_update else 0x91000508)
    cmp_word = 0xF100111F if compare_register == "x8" else 0xF100113F
    put_word(main, 0x1008, cmp_word)  # CMP X8/X9, #4
    backedge = 0x1010 if flag_clobber else 0x100C
    if flag_clobber:
        put_word(main, 0x100C, 0xB1000529)  # ADDS X9, X9, #1
    put_word(main, backedge, encode_b_cond(backedge, start))
    put_word(main, backedge + 4, 0xD65F03C0)  # RET
    loop = {
        "backedge_target": hex(start),
        "backedge_site": hex(backedge),
        "counter_register": "x8",
        "stride": 2 if wrong_update else 1,
        "update_site": hex(start),
        "update_kind": "SELF_ADD_IMMEDIATE",
        "origin_chain": [
            {"kind": "ZERO_REGISTER", "register": "xzr"},
            {"site": "0x1000", "kind": "MOV_REGISTER",
             "source_register": "xzr", "destination_register": "x8"},
        ],
    }
    window = bytes(main[start:end])
    section = {
        "site": hex(start),
        "window_end_exclusive": hex(end),
        "window_sha256": hashlib.sha256(window).hexdigest(),
    }
    return bytes(main), loop, section


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_positive():
    main, loop, section = make_loop()
    row = analyze_widening(main, loop, section)
    assert row["update_verified"] and row["backedge_verified"]
    assert row["origin"]["matches_mov_counter_from_xzr"]
    assert row["update_site_is_counter_write"]
    assert row["update_site_is_counter_write"]
    assert len(row["compare_branch_pairs"]) == 1
    pair = row["compare_branch_pairs"][0]
    assert pair["compare"]["instruction"].startswith("cmp x8")
    assert pair["branch"]["instruction"].startswith("b.lo")
    assert pair["targets_loop_header"] and pair["is_reported_backedge"]
    assert pair["bound_candidate"] and pair["bound_verified"] is False
    assert row["loop_bound_verified"] is False


def synthetic_forward_exit_candidate():
    main, loop, section = make_loop()
    main = bytearray(main)
    start = int(section["site"], 16)
    put_word(main, 0x100C, encode_b_cond(0x100C, 0x1020, condition=2))  # B.HS forward exit
    put_word(main, 0x1010, encode_b_cond(0x1010, start, condition=1))  # B.NE backedge
    window = bytes(main[start:int(section["window_end_exclusive"], 16)])
    section["window_sha256"] = hashlib.sha256(window).hexdigest()
    loop["backedge_site"] = "0x1010"
    row = analyze_widening(bytes(main), loop, section)
    pair = row["compare_branch_pairs"][0]
    assert pair["forward_exit_candidate"] is True
    assert pair["bound_candidate"] is False
    assert len(row["compare_branch_pairs"]) == 2
    assert row["compare_branch_pairs"][1]["bound_candidate"] is True
    assert row["backedge_flag_producer"]["address"] == "0x1008"
    assert [item["address"] for item in row["branches_between_flag_producer_and_backedge"]] == ["0x100c"]


def synthetic_negative_and_boundaries():
    main, loop, section = make_loop(compare_register="x9")
    assert analyze_widening(main, loop, section)["compare_branch_pairs"] == []

    main, loop, section = make_loop(flag_clobber=True)
    assert analyze_widening(main, loop, section)["compare_branch_pairs"] == []

    main, loop, section = make_loop(wrong_update=True)
    loop["stride"] = 1
    expect_reject(lambda: analyze_widening(main, loop, section), "changed update immediate")

    main, loop, section = make_loop()
    changed = bytearray(main)
    changed[0x1074] ^= 1
    expect_reject(lambda: analyze_widening(bytes(changed), loop, section), "window tampering")

    short = dict(section)
    short["window_end_exclusive"] = hex(int(section["window_end_exclusive"], 16) - 4)
    expect_reject(lambda: analyze_widening(main, loop, short), "short window")

    unaligned = dict(section)
    unaligned["site"] = "0x1005"
    unaligned["window_end_exclusive"] = "0x1105"
    expect_reject(lambda: analyze_widening(main, loop, unaligned), "unaligned window")


def run_exact(main_path: Path, parent_path: Path, output: Path):
    synthetic_positive()
    synthetic_forward_exit_candidate()
    synthetic_negative_and_boundaries()
    report = inspect(main_path.read_bytes(), parent_path.read_bytes())
    assert report["summary"]["loop_windows"] == 3
    assert report["summary"]["updates_verified"] == 3
    assert report["summary"]["backedges_verified"] == 3
    assert report["summary"]["bound_candidates"] <= 3
    assert report["summary"]["unique_backedge_bound_candidates"] <= 2
    assert report["summary"]["forward_exit_candidates"] <= 3
    assert all(value is False for value in report["limits"].values())
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_loop_control.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(
        "PINNED_FILELOAD_LOOP_CONTROL_WITNESS_TEST_PASS",
        "synthetic_positive", 1,
        "negative_boundary_cases", 5,\n        "forward_exit_positive", 1,
        "exact_main_loops", report["summary"]["loop_windows"],
        "bound_candidates", report["summary"]["bound_candidates"],
        "STATIC_ONLY",
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--liveness-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.liveness_report, args.output)
