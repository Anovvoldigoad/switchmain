from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM
import unicorn.arm64_const as ar

from portlib.native_fileload_loop_control import analyze_widening, inspect
from portlib.native_fileload_table_cfg import _read_image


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


def encode_b_unconditional(pc: int, target: int) -> int:
    delta = target - pc
    if delta % 4:
        raise ValueError("unaligned branch target")
    return 0x14000000 | ((delta // 4) & 0x03FFFFFF)


def encode_bl(pc: int, target: int) -> int:
    delta = target - pc
    if delta % 4:
        raise ValueError("unaligned call target")
    return 0x94000000 | ((delta // 4) & 0x03FFFFFF)


def encode_cmp_register(rn: int, rm: int) -> int:
    return 0xEB00001F | (rm << 16) | (rn << 5)


def make_register_bound_loop():
    main = bytearray(0x2000)
    for offset in range(0, len(main), 4):
        put_word(main, offset, 0xD503201F)
    start, end = 0x1004, 0x1104
    put_word(main, 0x1000, 0xAA1F03E8)  # MOV X8, XZR
    put_word(main, start, 0x91000508)  # ADD X8, X8, #1
    put_word(main, 0x1008, encode_cmp_register(9, 8))  # CMP X9, X8
    backedge = 0x100C
    put_word(main, backedge, encode_b_cond(backedge, start, condition=1))  # B.NE
    put_word(main, 0x1010, 0xD65F03C0)
    loop = {
        "backedge_target": hex(start),
        "backedge_site": hex(backedge),
        "counter_register": "x8",
        "stride": 1,
        "update_site": hex(start),
        "update_kind": "SELF_ADD_IMMEDIATE",
        "origin_chain": [
            {"kind": "ZERO_REGISTER", "register": "xzr"},
            {"site": "0x1000", "kind": "MOV_REGISTER",
             "source_register": "xzr", "destination_register": "x8"},
        ],
    }
    section = {
        "site": hex(start),
        "window_end_exclusive": hex(end),
        "window_sha256": hashlib.sha256(bytes(main[start:end])).hexdigest(),
    }
    return bytes(main), loop, section


def make_forward_exit_loop(second_backedge=False, clobber_bound=False,
                           clobber_counter=False, wrong_compare=False):
    main = bytearray(0x2000)
    for offset in range(0, len(main), 4):
        put_word(main, offset, 0xD503201F)
    start, end = 0x1004, 0x1104
    put_word(main, 0x1000, 0xAA1F03F6)  # MOV X22, XZR
    put_word(main, start, 0x910006D6)  # ADD X22, X22, #1
    put_word(main, 0x1008, 0xEB15001F if wrong_compare else 0xEB2842DF)
    put_word(main, 0x100C, encode_b_cond(0x100C, 0x1030, condition=2))  # B.HS exit
    put_word(main, 0x1010, 0xEB15001F)  # CMP X0, X21
    backedge = 0x1014
    put_word(main, backedge, encode_b_cond(backedge, start, condition=0))  # B.EQ
    if second_backedge:
        if clobber_bound:
            put_word(main, 0x1010, 0x2A1F03E8)  # MOV W8, WZR
            put_word(main, 0x1018, 0xD65F03C0)
        elif clobber_counter:
            put_word(main, 0x1010, 0x910006D6)  # ADD X22, X22, #1
            put_word(main, 0x1018, 0xD65F03C0)
        else:
            put_word(main, 0x1018, encode_bl(0x1018, 0x1200))
            put_word(main, 0x101C, 0xB9405A68)  # LDR W8, [X19, #0x58]
            put_word(main, 0x1020, encode_b_unconditional(0x1020, start))
    else:
        put_word(main, 0x1018, 0xD65F03C0)
    loop = {
        "backedge_target": hex(start),
        "backedge_site": hex(backedge),
        "counter_register": "x22",
        "stride": 1,
        "update_site": hex(start),
        "update_kind": "SELF_ADD_IMMEDIATE",
        "origin_chain": [
            {"kind": "ZERO_REGISTER", "register": "xzr"},
            {"site": "0x1000", "kind": "MOV_REGISTER",
             "source_register": "xzr", "destination_register": "x22"},
        ],
    }
    section = {
        "site": hex(start),
        "window_end_exclusive": hex(end),
        "window_sha256": hashlib.sha256(bytes(main[start:end])).hexdigest(),
    }
    return bytes(main), loop, section


def synthetic_backedge_census():
    main, loop, section = make_register_bound_loop()
    row = analyze_widening(main, loop, section)
    edge = row["backedge_census"][0]
    assert edge["guard_candidate"] is True
    assert edge["window_local_guard_verified"] is True
    assert edge["bound_registers"] == ["x9"]
    assert edge["guard_semantics"] == "COUNTER_NOT_EQUAL_BOUND_BACKEDGE"
    assert edge["finite_loop_bound_verified"] is False

    main, loop, section = make_forward_exit_loop()
    row = analyze_widening(main, loop, section)
    edge = row["backedge_census"][0]
    assert edge["guard_kind"] == "COUNTER_FORWARD_EXIT_GUARD"
    assert edge["guard_semantics"] == "UNSIGNED_COUNTER_GE_BOUND_EXIT"
    assert edge["bound_registers"] == ["x8"]
    assert edge["window_local_guard_verified"] is True

    main, loop, section = make_forward_exit_loop(second_backedge=True)
    row = analyze_widening(main, loop, section)
    assert len(row["backedge_census"]) == 2
    conditional, unconditional = row["backedge_census"]
    assert conditional["backedge_site"] == "0x1014"
    assert conditional["window_local_guard_verified"] is True
    assert unconditional["backedge_site"] == "0x1020"
    assert unconditional["window_local_guard_verified"] is False
    assert unconditional["calls_branch_to_backedge"][0]["address"] == "0x1018"
    assert unconditional["bound_register_writes_branch_to_backedge"][0]["address"] == "0x101c"

    main, loop, section = make_forward_exit_loop(second_backedge=True, clobber_bound=True)
    row = analyze_widening(main, loop, section)
    edge = row["backedge_census"][0]
    assert edge["window_local_guard_verified"] is False
    assert edge["bound_register_writes_compare_to_branch"][0]["address"] == "0x1010"

    main, loop, section = make_forward_exit_loop(second_backedge=True, clobber_counter=True)
    row = analyze_widening(main, loop, section)
    edge = row["backedge_census"][0]
    assert edge["window_local_guard_verified"] is False
    assert edge["counter_writes_compare_to_branch"][0]["address"] == "0x1010"

    main, loop, section = make_forward_exit_loop(wrong_compare=True)
    row = analyze_widening(main, loop, section)
    assert row["backedge_census"][0]["guard_candidate"] is False


def _run_aarch64_fragment(text, start, stop_sites, registers, data_word=None):
    page = start & ~0xFFF
    if page + 0x1000 > len(text):
        raise ValueError("AArch64 code page lies outside pinned text")
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(page, 0x1000)
    uc.mem_write(page, text[page:page + 0x1000])
    if data_word is not None:
        data_base, offset, value = data_word
        uc.mem_map(data_base, 0x1000)
        uc.mem_write(data_base + offset, struct.pack("<I", value))
    for name, value in registers.items():
        uc.reg_write(getattr(ar, "UC_ARM64_REG_" + name), value)

    steps = 0
    def stop_at_target(uc, address, size, _user_data):
        nonlocal steps
        if steps and address in stop_sites:
            uc.emu_stop()
        steps += 1

    uc.hook_add(UC_HOOK_CODE, stop_at_target)
    uc.emu_start(start, 0xFFFFFFFFFFFFFFF0, count=32)
    pc = uc.reg_read(ar.UC_ARM64_REG_PC)
    if pc not in stop_sites:
        raise AssertionError("AArch64 fragment did not reach a declared stop site: " + hex(pc))
    return {
        "start": hex(start),
        "stop_pc": hex(pc),
        "instructions_executed": steps,
        "registers": {
            name: uc.reg_read(getattr(ar, "UC_ARM64_REG_" + name))
            for name in registers
        },
    }


def emulate_exact_control_fragments(main_bytes):
    segments, _memory = _read_image(main_bytes)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    text = segments[0][1]
    cases = []

    def add_case(name, result, expected_pc, expected_registers):
        assert result["stop_pc"] == hex(expected_pc), (name, result)
        for register, expected in expected_registers.items():
            assert result["registers"][register] == expected, (name, register, result)
        cases.append({"case": name, **result, "expected_stop_pc": hex(expected_pc)})

    x8_stops = {0xC14230, 0xC1427C}
    add_case(
        "x8_equal_bound_falls_through_to_exit",
        _run_aarch64_fragment(text, 0xC14240, x8_stops,
                              {"X8": 0, "X9": 0x1000, "X21": 1}),
        0xC1427C, {"X8": 1},
    )
    add_case(
        "x8_zero_bound_takes_not_equal_backedge",
        _run_aarch64_fragment(text, 0xC14240, x8_stops,
                              {"X8": 0, "X9": 0x1000, "X21": 0}),
        0xC14230, {"X8": 1},
    )
    add_case(
        "x8_larger_bound_takes_not_equal_backedge",
        _run_aarch64_fragment(text, 0xC14240, x8_stops,
                              {"X8": 0, "X9": 0x1000, "X21": 2}),
        0xC14230, {"X8": 1},
    )

    x22_guard_stops = {0xCD6684, 0xCD66A0}
    add_case(
        "x22_zero_bound_exits_after_increment",
        _run_aarch64_fragment(text, 0xCD6678, x22_guard_stops,
                              {"X22": 0, "W8": 0}),
        0xCD66A0, {"X22": 1},
    )
    add_case(
        "x22_one_bound_exits_at_equal_limit",
        _run_aarch64_fragment(text, 0xCD6678, x22_guard_stops,
                              {"X22": 0, "W8": 1}),
        0xCD66A0, {"X22": 1},
    )
    add_case(
        "x22_max_u32_bound_exits_without_wrap",
        _run_aarch64_fragment(text, 0xCD6678, x22_guard_stops,
                              {"X22": 0xFFFFFFFE, "W8": 0xFFFFFFFF}),
        0xCD66A0, {"X22": 0xFFFFFFFF},
    )
    add_case(
        "x22_below_bound_reaches_element_lookup",
        _run_aarch64_fragment(text, 0xCD6678, x22_guard_stops,
                              {"X22": 0, "W8": 2}),
        0xCD6684, {"X22": 1},
    )

    x22_backedge_stops = {0xCD6678, 0xCD6694}
    add_case(
        "x22_conditional_backedge_on_pointer_match",
        _run_aarch64_fragment(text, 0xCD668C, x22_backedge_stops,
                              {"X0": 0x1111, "X21": 0x1111}),
        0xCD6678, {},
    )
    add_case(
        "x22_mismatch_reaches_unfollowed_call",
        _run_aarch64_fragment(text, 0xCD668C, x22_backedge_stops,
                              {"X0": 0x1111, "X21": 0x2222}),
        0xCD6694, {},
    )

    data_base = 0x71000000
    add_case(
        "x22_post_call_continuation_reloads_bound_before_unconditional_backedge",
        _run_aarch64_fragment(
            text, 0xCD6698, {0xCD6678}, {"X19": data_base, "W8": 0},
            data_word=(data_base, 0x58, 0x12345678),
        ),
        0xCD6678, {"W8": 0x12345678},
    )
    return {
        "status": "PASS_EMULATED_AARCH64_CONTROL_FRAGMENTS_ONLY",
        "source": "unmodified decompressed text from SHA-pinned original main",
        "case_count": len(cases),
        "cases": cases,
        "call_targets_executed": False,
        "post_call_return_modeled": True,
        "function_extent_verified": False,
        "native_consumer_abi_verified": False,
        "uzuy_tested": False,
        "gameplay_tested": False,
    }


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
    main_bytes = main_path.read_bytes()
    parent_bytes = parent_path.read_bytes()
    synthetic_positive()
    synthetic_forward_exit_candidate()
    synthetic_negative_and_boundaries()
    synthetic_backedge_census()
    report = inspect(main_bytes, parent_bytes)
    assert report["summary"]["loop_windows"] == 3
    assert report["summary"]["updates_verified"] == 3
    assert report["summary"]["backedges_verified"] == 3
    assert report["summary"]["bound_candidates"] <= 3
    assert report["summary"]["unique_backedge_bound_candidates"] <= 2
    assert report["summary"]["forward_exit_candidates"] <= 3
    assert report["summary"]["direct_backedge_count"] == 4
    assert report["summary"]["unique_direct_backedge_count"] == 3
    assert report["summary"]["window_local_guard_verified_backedge_count"] == 3
    assert report["summary"]["unique_window_local_guard_verified_backedge_count"] == 2
    assert report["summary"]["unpreserved_guard_backedge_count"] == 1
    assert report["summary"]["finite_loop_bound_verified_count"] == 0
    assert all(value is False for value in report["limits"].values())

    x22_loop = next(row for row in report["loops"] if row["counter_register"] == "x22")
    x22_edges = x22_loop["backedge_census"]
    assert [row["backedge_site"] for row in x22_edges] == ["0xcd6690", "0xcd669c"]
    assert x22_edges[0]["window_local_guard_verified"] is True
    assert x22_edges[1]["window_local_guard_verified"] is False
    assert x22_edges[1]["calls_branch_to_backedge"][0]["address"] == "0xcd6694"
    assert x22_edges[1]["bound_register_writes_branch_to_backedge"][0]["address"] == "0xcd6698"

    emulation = emulate_exact_control_fragments(main_bytes)
    assert emulation["case_count"] == 10
    report["status"] = "STATIC_AND_EMULATED_AARCH64_CONTROL_FRAGMENTS_ONLY"
    report["emulation"] = emulation
    output.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    (output / "native_fileload_loop_control.json").write_bytes(payload)
    print(
        "PINNED_FILELOAD_LOOP_CONTROL_WITNESS_TEST_PASS",
        "synthetic_positive", 1,
        "negative_boundary_cases", 6,
        "synthetic_backedge_cases", 6,
        "exact_main_windows", report["summary"]["loop_windows"],
        "direct_backedges", report["summary"]["direct_backedge_count"],
        "unique_backedges", report["summary"]["unique_direct_backedge_count"],
        "guarded_backedges", report["summary"]["window_local_guard_verified_backedge_count"],
        "unpreserved_backedges", report["summary"]["unpreserved_guard_backedge_count"],
        "emulated_cases", emulation["case_count"],
        "STATIC_AND_AARCH64_FRAGMENT_EMULATION_ONLY_NO_UZUY",
    )
    print("emulation_report_bytes", len(payload))
    print("emulation_report_sha256", hashlib.sha256(payload).hexdigest())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--liveness-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.liveness_report, args.output)
