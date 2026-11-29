"""Synthetic regressions and pinned-main FileLoad table CFG evidence."""
import argparse
import json
import struct
import sys
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_table_access import TABLE_END, TABLE_PAGE, TABLE_START
from portlib.native_fileload_table_cfg import (
    collect_static_pointer_cells,
    inspect,
    scan_address_pages_cfg,
    _summarize_counted_slot_loop,
    _window_live_in_registers,
    _detect_backedge_induction,
    MAX_REFERENCES,
    MAX_REFERENCES_PER_PAGE,
    summarize_table_write_footprints,
    _bounded_branch_slice,
    _summarize_target_page_out_of_window_edges,
    _summarize_target_page_pointer_state_second_hop,
    _summarize_pointer_page_budget_edge_followups,
    _bounded_branch_state_slice,
    _trace_reference_cfg,
    MAX_BRANCH_SLICE_INSTRUCTIONS,
)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def put_word(data, offset, word):
    struct.pack_into("<I", data, offset, word)


def encode_adrp(pc, register, page):
    delta = (page - (pc & ~0xFFF)) >> 12
    if not -(1 << 20) <= delta < (1 << 20):
        raise ValueError("Synthetic ADRP page delta is out of range")
    imm21 = delta & 0x1FFFFF
    return (0x90000000 | ((imm21 & 3) << 29)
            | (((imm21 >> 2) & 0x7FFFF) << 5) | register)


def encode_add(rd, rn, immediate):
    if not 0 <= immediate <= 0xFFF:
        raise ValueError("Synthetic ADD immediate is out of range")
    return 0x91000000 | (immediate << 10) | (rn << 5) | rd


def encode_add_register(rd, rn, rm):
    return 0x8B000000 | (rm << 16) | (rn << 5) | rd


def encode_ldr64(rt, rn, displacement):
    if displacement < 0 or displacement % 8 or displacement // 8 > 0xFFF:
        raise ValueError("Synthetic LDR displacement is out of range")
    return 0xF9400000 | ((displacement // 8) << 10) | (rn << 5) | rt


def encode_str64(rt, rn, displacement):
    if displacement < 0 or displacement % 8 or displacement // 8 > 0xFFF:
        raise ValueError("Synthetic STR displacement is out of range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def encode_branch(pc, target, link=False):
    delta = target - pc
    if delta % 4:
        raise ValueError("Synthetic branch target is not aligned")
    immediate = delta // 4
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("Synthetic branch target is out of range")
    return (0x94000000 if link else 0x14000000) | (immediate & 0x03FFFFFF)


def encode_b_cond(pc, target, condition=0):
    delta = target - pc
    if delta % 4 or not 0 <= condition <= 15:
        raise ValueError("Synthetic conditional branch parameters are invalid")
    immediate = delta // 4
    if not -(1 << 18) <= immediate < (1 << 18):
        raise ValueError("Synthetic conditional branch target is out of range")
    return 0x54000000 | ((immediate & 0x7FFFF) << 5) | condition


def encode_cbz(pc, target, register=0, nonzero=False, width64=True):
    delta = target - pc
    if delta % 4 or not 0 <= register <= 31:
        raise ValueError("Synthetic CBZ parameters are invalid")
    immediate = delta // 4
    if not -(1 << 18) <= immediate < (1 << 18):
        raise ValueError("Synthetic CBZ target is out of range")
    opcode = 0xB4000000 if width64 else 0x34000000
    if nonzero:
        opcode |= 1 << 24
    return opcode | ((immediate & 0x7FFFF) << 5) | register


def synthetic_branch_path_write():
    code = bytearray(0x80)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, encode_branch(0x0C, 0x70))
    put_word(code, 0x20, encode_str64(0, 8, 0x10))
    report = scan_address_pages_cfg(bytes(code), {TABLE_PAGE}, {}, window_bytes=0x40)
    writes = [row for row in report["direct_accesses"]
              if row["site"] == "0x20" and row["direction"] == "write"]
    assert len(writes) == 1
    assert writes[0]["effective_address"] == hex(TABLE_START + 0x10)
    assert writes[0]["branch_path_witnesses"] == [["0x8"]]
    assert report["branch_path_table_writes"] == writes
    assert report["bounded_in_window_cfg_complete"] is True

    no_branch_target = bytearray(0x80)
    put_word(no_branch_target, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(no_branch_target, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(no_branch_target, 0x08, encode_b_cond(0x08, 0x80))
    report = scan_address_pages_cfg(
        bytes(no_branch_target), {TABLE_PAGE}, {}, window_bytes=0x40
    )
    assert report["direct_accesses"] == []
    assert any(row["target"] == "0x80" for row in report["out_of_window_edges"])


def synthetic_equivalent_branch_histories_merge():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, 0xD503201F)  # NOP on the fallthrough path.
    put_word(code, 0x10, encode_branch(0x10, 0x20))
    put_word(code, 0x20, encode_str64(0, 8, 0x10))
    report = scan_address_pages_cfg(bytes(code), {TABLE_PAGE}, {}, window_bytes=0x40)
    writes = [row for row in report["direct_accesses"]
              if row["site"] == "0x20" and row["direction"] == "write"]
    assert len(writes) == 1
    assert writes[0]["effective_address"] == hex(TABLE_START + 0x10)
    assert len(writes[0]["branch_path_witnesses"]) == 1
    assert writes[0]["branch_path_witnesses"][0] in (
        ["0x8"], ["0x10"]
    )
    assert report["equivalent_branch_histories_merged"] >= 1
    assert report["branch_path_witnesses_exhaustive"] is False
    assert report["bounded_in_window_cfg_complete"] is True


def synthetic_distinct_register_states_do_not_merge():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x1C))
    put_word(code, 0x0C, encode_add(8, 8, 0x10))
    put_word(code, 0x10, encode_branch(0x10, 0x28))
    put_word(code, 0x1C, encode_add(8, 8, 0x20))
    put_word(code, 0x20, encode_branch(0x20, 0x28))
    put_word(code, 0x28, encode_str64(0, 8, 0))
    report = scan_address_pages_cfg(bytes(code), {TABLE_PAGE}, {}, window_bytes=0x30)
    writes = [row for row in report["direct_accesses"]
              if row["site"] == "0x28" and row["direction"] == "write"]
    assert {row["effective_address"] for row in writes} == {
        hex(TABLE_START + 0x10), hex(TABLE_START + 0x20)
    }
    assert len(writes) == 2
    # Other dead-register joins in this window may be merged; the two live
    # X8 addresses above must remain distinct regardless of those joins.
    assert report["bounded_in_window_cfg_complete"] is True


def synthetic_dead_register_states_merge():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, encode_adrp(0x0C, 9, 0x5000))
    put_word(code, 0x10, encode_branch(0x10, 0x28))
    put_word(code, 0x20, encode_adrp(0x20, 9, 0x6000))
    put_word(code, 0x24, encode_branch(0x24, 0x28))
    put_word(code, 0x28, encode_str64(0, 8, 0x10))

    report = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {}, window_bytes=0x30, max_states=8
    )
    assert report["state_budget_exceeded"] is False
    assert report["liveness_state_merges"] >= 1
    assert report["equivalent_branch_histories_merged"] >= 1
    assert report["liveness_pruned_register_count"] > 0
    assert report["branch_path_witnesses_exhaustive"] is False
    assert report["bounded_in_window_cfg_complete"] is True
    writes = [
        row for row in report["direct_accesses"]
        if row["site"] == "0x28" and row["direction"] == "write"
    ]
    assert len(writes) == 1
    assert writes[0]["effective_address"] == hex(TABLE_START + 0x10)


def synthetic_live_register_states_do_not_merge():
    code = bytearray(0x60)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, 0xAA1F03E9)  # mov x9, xzr
    put_word(code, 0x10, encode_add(9, 9, 0x10))
    put_word(code, 0x14, encode_branch(0x14, 0x28))
    put_word(code, 0x20, 0xAA1F03E9)  # mov x9, xzr
    put_word(code, 0x24, encode_add(9, 9, 0x20))
    put_word(code, 0x28, encode_add_register(10, 8, 9))
    put_word(code, 0x2C, encode_str64(0, 10, 0))

    report = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {}, window_bytes=0x30, max_states=32
    )
    writes = [
        row for row in report["direct_accesses"]
        if row["site"] == "0x2c" and row["direction"] == "write"
    ]
    assert {row["effective_address"] for row in writes} == {
        hex(TABLE_START + 0x10), hex(TABLE_START + 0x20)
    }
    assert len(writes) == 2


def synthetic_liveness_call_barrier_and_branch_union():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_b_cond(0x04, 0x20))
    put_word(code, 0x08, 0xD503201F)  # NOP
    put_word(code, 0x0C, encode_branch(0x0C, 0x24))
    put_word(code, 0x20, encode_add_register(10, 8, 9))
    put_word(code, 0x24, 0xD65F03C0)  # RET

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    live = _window_live_in_registers(decoder, bytes(code), 4, len(code))
    assert "x9" in live[0x04]  # one conditional successor consumes X9

    call_code = bytearray(0x30)
    put_word(call_code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(call_code, 0x04, 0xD63F0100)  # blr x8
    put_word(call_code, 0x08, encode_str64(0, 9, 0))
    live_after_call = _window_live_in_registers(
        decoder, bytes(call_code), 4, len(call_code)
    )
    assert "x8" in live_after_call[0x04]
    assert "x9" not in live_after_call[0x04]


def synthetic_call_barrier():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_branch(0x08, 0x70, link=True))
    put_word(code, 0x0C, encode_str64(0, 8, 0x10))
    report = scan_address_pages_cfg(bytes(code), {TABLE_PAGE}, {}, window_bytes=0x30)
    assert report["direct_accesses"] == []
    assert report["call_barriers"] == [
        {"site": "0x8", "kind": "call", "target": "0x70"}
    ]


def synthetic_static_pointer_cells():
    memory = bytearray(0x6000)
    text_data = bytearray(0x100)
    struct.pack_into("<Q", text_data, 0x80, TABLE_PAGE + 0x7D8)
    memory[0:0x100] = text_data
    data = bytearray(0x100)
    struct.pack_into("<Q", data, 0x80, TABLE_PAGE + 0x7D8)
    struct.pack_into("<Q", memory, 0x200, 0x5090)
    struct.pack_into("<Q", memory, 0x208, 1027)
    struct.pack_into("<q", memory, 0x210, TABLE_PAGE + 0x800)
    struct.pack_into("<Q", memory, 0x218, 0x50A0)
    struct.pack_into("<Q", memory, 0x220, 1027)
    struct.pack_into("<q", memory, 0x228, TABLE_PAGE + 0x1000)
    memory[0x5000:0x5100] = data
    cells = collect_static_pointer_cells(
        [(0x0000, bytes(text_data), 0x0000), (0x5000, bytes(data), 0x5000)],
        memory,
        {7: 0x200, 8: 48, 9: 24},
    )
    assert 0x0080 not in cells  # Executable text words are not pointer-cell candidates.
    assert cells[0x5080] == [
        {"value": TABLE_PAGE + 0x7D8, "source": "FILE_BACKED_LITERAL"}
    ]
    assert cells[0x5090] == [
        {"value": TABLE_PAGE + 0x800, "source": "DT_RELA:R_AARCH64_RELATIVE"}
    ]
    assert 0x50A0 not in cells  # Exact target-page end is excluded.
    assert 0x5200 not in cells  # BSS bytes are not treated as file-backed literals.

    expect_reject(lambda: collect_static_pointer_cells(
        [(0x0000, bytes(text_data), 0x0000), (0x5000, bytes(data), 0x5000)], memory, {7: 0x200, 8: 48, 9: 16}
    ), "invalid RELA entry size")
    expect_reject(lambda: collect_static_pointer_cells(
        [(0x0000, bytes(text_data), 0x0000), (0x5000, bytes(data), 0x5000)], memory, {7: 0x5FF0, 8: 24, 9: 24}
    ), "out-of-bounds RELA table")
    expect_reject(lambda: collect_static_pointer_cells(
        [(0x0000, bytes(text_data), 0x0000), (0x5000, bytes(data), 0x5000)], memory, {7: 0x200}
    ), "incomplete RELA tag pair")


def synthetic_memory_loaded_alias():
    code = bytearray(0x40)
    pointer_page = 0x5000
    put_word(code, 0x00, encode_adrp(0x00, 9, pointer_page))
    put_word(code, 0x04, encode_add(9, 9, 0x80))
    put_word(code, 0x08, encode_ldr64(8, 9, 0))
    put_word(code, 0x0C, encode_str64(0, 8, 0x10))
    cells = {
        0x5080: [{
            "value": TABLE_START,
            "source": "SYNTHETIC_R_AARCH64_RELATIVE",
        }]
    }
    report = scan_address_pages_cfg(
        bytes(code), {pointer_page}, cells, window_bytes=0x30
    )
    assert len(report["memory_loaded_aliases"]) == 1
    alias = report["memory_loaded_aliases"][0]
    assert alias["cell_address"] == "0x5080"
    assert alias["loaded_value"] == hex(TABLE_START)

    fp_code = bytearray(0x40)
    put_word(fp_code, 0x00, encode_adrp(0x00, 9, pointer_page))
    put_word(fp_code, 0x04, encode_add(9, 9, 0x80))
    put_word(fp_code, 0x08, encode_ldr64(29, 9, 0))
    put_word(fp_code, 0x0C, encode_str64(0, 29, 0x10))
    fp_report = scan_address_pages_cfg(
        bytes(fp_code), {pointer_page}, cells, window_bytes=0x30
    )
    assert len(fp_report["memory_loaded_aliases"]) == 1
    assert fp_report["memory_loaded_aliases"][0]["destination_register"] == "x29"
    assert fp_report["direct_accesses"][0]["effective_address"] == hex(TABLE_START + 0x10)

    zero_code = bytearray(0x40)
    put_word(zero_code, 0x00, encode_adrp(0x00, 9, pointer_page))
    put_word(zero_code, 0x04, encode_add(9, 9, 0x80))
    put_word(zero_code, 0x08, encode_ldr64(31, 9, 0))
    zero_report = scan_address_pages_cfg(
        bytes(zero_code), {pointer_page}, cells, window_bytes=0x30
    )
    assert zero_report["memory_loaded_aliases"] == []
    assert zero_report["ambiguous_pointer_loads"][0]["destination_register"] == "xzr"
    assert zero_report["ambiguous_pointer_loads"][0]["reason"] == (
        "unsupported_destination_register"
    )
    writes = [row for row in report["direct_accesses"]
              if row["site"] == "0xc" and row["direction"] == "write"]
    assert len(writes) == 1
    assert writes[0]["effective_address"] == hex(TABLE_START + 0x10)
    assert any(step["kind"] == "STATIC_POINTER_LOAD"
               for step in writes[0]["origin_candidates"][0]["origin_chain"])

    absent = scan_address_pages_cfg(
        bytes(code), {pointer_page}, {}, window_bytes=0x30
    )
    assert absent["direct_accesses"] == []

    ambiguous = scan_address_pages_cfg(
        bytes(code), {pointer_page}, {
            0x5080: [
                {"value": TABLE_START, "source": "A"},
                {"value": TABLE_START + 8, "source": "B"},
            ]
        }, window_bytes=0x30
    )
    assert ambiguous["direct_accesses"] == []
    assert len(ambiguous["ambiguous_pointer_loads"]) == 1

    end_pointer = scan_address_pages_cfg(
        bytes(code), {pointer_page}, {
            0x5080: [{"value": TABLE_PAGE + 0x1000, "source": "END"}]
        }, window_bytes=0x30
    )
    assert end_pointer["direct_accesses"] == []


def synthetic_cross_page_pointer_alias():
    code = bytearray(0x40)
    source_page = 0x2143000
    object_page = 0x21A5000
    field_page = 0x21AC000
    object_base = 0x21A5710
    field = 0x21AC4B8
    put_word(code, 0x00, encode_adrp(0x00, 9, source_page))
    put_word(code, 0x04, encode_add(9, 9, 0x488))
    put_word(code, 0x08, encode_ldr64(22, 9, 0))
    put_word(code, 0x0C, encode_ldr64(20, 22, 0x6DA8))
    cells = {
        0x2143488: [{
            "value": object_base,
            "source": "DT_RELA:R_AARCH64_RELATIVE",
        }]
    }
    pages = {source_page, object_page, field_page}

    same_page_only = scan_address_pages_cfg(
        bytes(code), pages, cells, target_start=field, target_end=field + 8,
        window_bytes=0x30,
    )
    assert same_page_only["direct_accesses"] == []
    assert len(same_page_only["ambiguous_pointer_loads"]) == 1
    assert same_page_only["cross_page_pointer_aliasing_enabled"] is False

    cross_page = scan_address_pages_cfg(
        bytes(code), pages, cells, target_start=field, target_end=field + 8,
        window_bytes=0x30, pointer_value_pages=pages,
    )
    assert cross_page["cross_page_pointer_aliasing_enabled"] is True
    assert cross_page["pointer_value_pages"] == [
        hex(source_page), hex(object_page), hex(field_page)
    ]
    assert len(cross_page["memory_loaded_aliases"]) == 1
    alias = cross_page["memory_loaded_aliases"][0]
    assert alias["cell_address"] == "0x2143488"
    assert alias["loaded_value"] == hex(object_base)
    reads = [
        row for row in cross_page["direct_accesses"]
        if row["site"] == "0xc" and row["direction"] == "read"
    ]
    assert len(reads) == 1
    assert reads[0]["effective_address"] == hex(field)
    assert any(
        step["kind"] == "STATIC_POINTER_LOAD"
        for step in reads[0]["origin_chain"]
    )

    outside = scan_address_pages_cfg(
        bytes(code), pages, {
            0x2143488: [{
                "value": 0x21B5710,
                "source": "OUTSIDE_SELECTED_PAGES",
            }]
        },
        target_start=field, target_end=field + 8,
        window_bytes=0x30, pointer_value_pages=pages,
    )
    assert outside["direct_accesses"] == []
    assert len(outside["ambiguous_pointer_loads"]) == 1
    expect_reject(
        lambda: scan_address_pages_cfg(
            bytes(code), pages, cells, target_start=field,
            target_end=field + 8, window_bytes=0x30,
            pointer_value_pages={source_page, object_page, 0x3000000},
        ),
        "pointer-value page outside selected page set",
    )
    expect_reject(
        lambda: scan_address_pages_cfg(
            bytes(code), pages, cells, target_start=field,
            target_end=field + 8, window_bytes=0x30,
            pointer_value_pages={source_page, object_page, field_page + 1},
        ),
        "unaligned pointer-value page",
    )


def synthetic_counted_slot_loop():
    site = 0x116BF54
    base_address = site - 8
    data = bytearray(0x40)
    words = [
        (-8, "f4031faa"),  # mov x20, xzr
        (-4, "1f2003d5"),  # nop; no counter write between init and ADRP
        (0, "359001d0"),   # adrp x21, #0x4371000
        (4, "b5621f91"),   # add x21, x21, #0x7d8
        (8, "04000014"),   # b site+0x18
        (12, "94220091"),  # add x20, x20, #8
        (16, "9f0208f1"),  # cmp x20, #0x200
        (20, "20010054"),  # b.eq site+0x38
        (24, "a802148b"),  # add x8, x21, x20
        (28, "001540f9"),  # ldr x0, [x8, #0x28]
        (32, "60ffffb4"),  # cbz x0, update
        (36, "080040f9"),  # ldr x8, [x0]
        (40, "083140f9"),  # ldr x8, [x8, #0x60]
        (44, "00013fd6"),  # blr x8
        (48, "1300138b"),  # add x19, x0, x19
        (52, "f6ffff17"),  # b update
    ]

    def build(dispatch_word="083140f9"):
        result = bytearray(data)
        for offset, word in words:
            if offset == 40:
                word = dispatch_word
            result[offset - (base_address - site):offset - (base_address - site) + 4] = bytes.fromhex(word)
        return result

    positive = build()
    summary = _summarize_counted_slot_loop(
        bytes(positive), site, base_address
    )
    assert summary["state"] == (
        "PROVEN_STATIC_LOOP_STRUCTURE_CONDITIONAL_ON_X20_PRESERVATION"
    )
    assert summary["counter"]["iteration_count_if_preserved"] == 64
    assert summary["table_read"]["base"] == hex(TABLE_START)
    assert summary["table_read"]["end_exclusive_if_counter_preserved"] == hex(TABLE_END)
    assert summary["indirect_dispatch"]["callee_preserves_x20_verified"] is False

    second_dispatch = build("083540f9")
    assert _summarize_counted_slot_loop(
        bytes(second_dispatch), site, base_address
    )["indirect_dispatch"]["target_load_offset"] == 0x68

    bad_stride = bytearray(positive)
    bad_stride[20:24] = struct.pack("<I", encode_add(20, 20, 16))
    expect_reject(lambda: _summarize_counted_slot_loop(
        bytes(bad_stride), site, base_address
    ), "non-eight-byte loop stride")

    bad_limit = bytearray(positive)
    bad_limit[24:28] = bytes(4)
    expect_reject(lambda: _summarize_counted_slot_loop(
        bytes(bad_limit), site, base_address
    ), "non-table loop bound")

    bad_read = bytearray(positive)
    bad_read[36:40] = struct.pack("<I", encode_str64(0, 8, 0x28))
    expect_reject(lambda: _summarize_counted_slot_loop(
        bytes(bad_read), site, base_address
    ), "table write instead of read")

    bad_dispatch = bytearray(positive)
    bad_dispatch[48:52] = bytes.fromhex("083940f9")
    expect_reject(lambda: _summarize_counted_slot_loop(
        bytes(bad_dispatch), site, base_address
    ), "unrecognized dispatch offset")

    bad_init = bytearray(positive)
    bad_init[0:4] = bytes(4)
    expect_reject(lambda: _summarize_counted_slot_loop(
        bytes(bad_init), site, base_address
    ), "unknown initial counter value")

    bad_pre_init = bytearray(positive)
    bad_pre_init[4:8] = bytes.fromhex("f40313aa")
    expect_reject(lambda: _summarize_counted_slot_loop(
        bytes(bad_pre_init), site, base_address
    ), "counter overwritten after initialization")


def synthetic_loop_induction_widening():
    site = 0x100
    code = bytearray(0x240)

    def word(value):
        return int.from_bytes(bytes.fromhex(value), "little")

    put_word(code, site - 8, word("f4031faa"))  # mov x20, xzr
    put_word(code, site - 4, word("1f2003d5"))  # nop
    put_word(code, site, encode_adrp(site, 21, TABLE_PAGE))
    put_word(code, site + 4, word("b5621f91"))  # add x21, x21, #0x7d8
    put_word(code, site + 8, encode_branch(site + 8, site + 0x18))
    put_word(code, site + 0x0C, word("94220091"))  # add x20, x20, #8
    put_word(code, site + 0x10, word("9f0208f1"))  # cmp x20, #0x200
    put_word(code, site + 0x14, encode_b_cond(site + 0x14, site + 0x38))
    put_word(code, site + 0x18, word("a802148b"))  # add x8, x21, x20
    put_word(code, site + 0x1C, word("001540f9"))  # ldr x0, [x8, #0x28]
    put_word(code, site + 0x20, encode_cbz(site + 0x20, site + 0x0C))
    put_word(code, site + 0x24, word("080040f9"))  # ldr x8, [x0]
    put_word(code, site + 0x28, word("083140f9"))  # ldr x8, [x8, #0x60]
    put_word(code, site + 0x2C, word("00013fd6"))  # blr x8
    put_word(code, site + 0x30, word("1300138b"))  # add x19, x0, x19
    put_word(code, site + 0x34, encode_branch(site + 0x34, site + 0x0C))

    report = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {}, window_bytes=0x100
    )
    assert report["target_page_cfg_complete"] is True
    assert report["target_page_state_budget_exceeded"] is False
    assert report["loop_widening_reference_count"] == 1
    reference = report["page_references"][0]
    assert reference["loop_widening"]["applied"] is True
    assert reference["loop_widening"]["callee_preserves_counter_verified"] is False
    assert reference["loop_widening"]["call_barrier_remains_opaque"] is True
    assert reference["branch_path_witnesses_exhaustive"] is False
    read = next(row for row in report["indexed_access_candidates"]
                if row["site"] == hex(site + 0x1C))
    assert read["direction"] == "read"
    assert read["base_plus_displacement"] == hex(TABLE_START)
    assert read["width_bytes"] == 8
    assert read["dynamic_index_terms"][0]["register"] == "x20"
    assert read["dynamic_index_terms"][0]["extension"] == "LOOP_INDUCTION"
    assert read["dynamic_index_terms"][0]["stride"] == 8
    assert read["dynamic_index_terms"][0]["limit"] == 0x200
    assert any(row["site"] == hex(site + 0x2C) for row in report["call_barriers"])

    bad_stride = bytearray(code)
    put_word(bad_stride, site + 0x0C, encode_add(20, 20, 16))
    rejected = scan_address_pages_cfg(
        bytes(bad_stride), {TABLE_PAGE}, {}, window_bytes=0x100
    )
    assert rejected["loop_widening_reference_count"] == 0
    assert not any(
        term.get("extension") == "LOOP_INDUCTION"
        for row in rejected["indexed_access_candidates"]
        for term in row["dynamic_index_terms"]
    )


def synthetic_unknown_bound_backedge_widening():
    pointer_page = 0x5000
    target_start = 0x5080
    target_end = 0x5090

    def build(call_barrier=False, second_counter=False, non_self_update=False,
              preheader_skips_update=False):
        code = bytearray(0x40)
        put_word(code, 0x00, encode_adrp(0x00, 8, pointer_page))
        put_word(code, 0x04, 0xAA1F03E9)  # mov x9, xzr
        if second_counter:
            put_word(code, 0x08, 0xAA1F03EB)  # mov x11, xzr
            put_word(code, 0x0C, encode_add_register(10, 8, 9))
            put_word(code, 0x10, encode_add_register(10, 10, 11))
            put_word(code, 0x14, encode_ldr64(0, 10, 0x80))
            put_word(code, 0x18, encode_add(9, 9, 8))
            put_word(code, 0x1C, encode_add(11, 11, 4))
            put_word(code, 0x20, encode_branch(0x20, 0x0C))
        elif preheader_skips_update:
            put_word(code, 0x08, encode_branch(0x08, 0x10))
            put_word(code, 0x0C, encode_add(9, 9, 8))
            put_word(code, 0x10, encode_add_register(10, 8, 9))
            put_word(code, 0x14, encode_ldr64(0, 10, 0x80))
            put_word(code, 0x18, encode_branch(0x18, 0x0C))
        else:
            put_word(code, 0x08, encode_add_register(10, 8, 9))
            put_word(code, 0x0C, encode_ldr64(0, 10, 0x80))
            if non_self_update:
                put_word(code, 0x10, encode_add(11, 9, 8))
                put_word(code, 0x14, encode_branch(0x14, 0x08))
            elif call_barrier:
                put_word(code, 0x10, encode_add(9, 9, 8))
                put_word(code, 0x14, 0xD63F0180)  # blr x12
                put_word(code, 0x18, encode_branch(0x18, 0x08))
            else:
                put_word(code, 0x10, encode_add(9, 9, 8))
                put_word(code, 0x14, encode_branch(0x14, 0x08))
        return bytes(code)

    positive = scan_address_pages_cfg(
        build(), {pointer_page}, {}, window_bytes=0x30, max_states=64,
        target_start=target_start, target_end=target_end,
    )
    assert positive["state_budget_exceeded"] is False
    assert positive["dynamic_loop_widening_reference_count"] == 1
    assert positive["dynamic_loop_widening_count"] == 1
    reference = positive["page_references"][0]
    widening = reference["dynamic_loop_widenings"][0]
    assert widening["counter_register"] == "x9"
    assert widening["base_value_at_first_observed_header"] == 0
    assert widening["preheader_value_verified"] is False
    assert widening["stride"] == 8
    assert widening["bound_verified"] is False
    assert widening["call_preservation_verified"] is False
    assert reference["branch_path_witnesses_exhaustive"] is False
    assert reference["bounded_in_window_cfg_complete"] is False
    indexed = [row for row in positive["indexed_access_candidates"]
               if row["site"] == "0xc"]
    assert len(indexed) == 1
    assert indexed[0]["base_plus_displacement"] == hex(target_start)
    assert indexed[0]["dynamic_index_terms"][0]["extension"] == (
        "LOOP_INDUCTION_UNKNOWN_BOUND"
    )
    assert indexed[0]["effective_address_resolved"] is False

    call_barrier = scan_address_pages_cfg(
        build(call_barrier=True), {pointer_page}, {}, window_bytes=0x30,
        max_states=32, target_start=target_start, target_end=target_end,
    )
    assert call_barrier["dynamic_loop_widening_count"] == 0

    multiple = scan_address_pages_cfg(
        build(second_counter=True), {pointer_page}, {}, window_bytes=0x40,
        max_states=32, target_start=target_start, target_end=target_end,
    )
    assert multiple["dynamic_loop_widening_count"] == 2
    multiple_terms = next(
        row for row in multiple["indexed_access_candidates"]
        if row["site"] == "0x14"
    )["dynamic_index_terms"]
    assert {row["register"] for row in multiple_terms} == {"x9", "x11"}
    assert all(row["extension"] == "LOOP_INDUCTION_UNKNOWN_BOUND"
               for row in multiple_terms)

    preheader = scan_address_pages_cfg(
        build(preheader_skips_update=True), {pointer_page}, {},
        window_bytes=0x30, max_states=16,
        target_start=target_start, target_end=target_end,
    )
    assert preheader["dynamic_loop_widening_count"] == 1
    assert preheader["page_references"][0]["dynamic_loop_widenings"][0][
        "first_state_source"
    ] == "FIRST_OBSERVED_STATE_AT_TARGET_PC"

    non_self = scan_address_pages_cfg(
        build(non_self_update=True), {pointer_page}, {}, window_bytes=0x30,
        max_states=32, target_start=target_start, target_end=target_end,
    )
    assert non_self["dynamic_loop_widening_count"] == 0



def synthetic_copy_back_loop_induction_widening():
    pointer_page = 0x5000
    target_start = 0x5080
    target_end = 0x5090

    header_chain = [
        {"kind": "ZERO_REGISTER", "register": "xzr"},
        {"site": "0x4", "kind": "MOV_REGISTER",
         "source_register": "xzr", "destination_register": "x9"},
    ]
    add_step = {
        "site": "0x10", "kind": "ADD_IMMEDIATE",
        "source_register": "x9", "destination_register": "x11",
        "immediate": 8,
    }
    move_step = {
        "site": "0x14", "kind": "MOV_REGISTER",
        "source_register": "x11", "destination_register": "x9",
    }
    direct = _detect_backedge_induction(
        {"x9": {"address": 0, "dynamic_terms": [], "chain": header_chain}},
        {
            "x9": {"address": 8, "dynamic_terms": [],
                   "chain": header_chain + [add_step, move_step]},
            "x11": {"address": 8, "dynamic_terms": [],
                    "chain": header_chain + [add_step]},
        },
        0x08, 0x18,
    )
    assert len(direct) == 1
    assert direct[0]["update_kind"] == "COPY_BACK_ADD_IMMEDIATE"

    def build(unrelated_source=False, call_barrier=False, out_of_window=False):
        code = bytearray(0x50)
        put_word(code, 0x00, encode_adrp(0x00, 8, pointer_page))
        put_word(code, 0x04, 0xAA1F03E9)  # mov x9, xzr
        put_word(code, 0x08, encode_add_register(10, 8, 9))
        put_word(code, 0x0C, encode_ldr64(0, 10, 0x80))
        source = 8 if unrelated_source else 9
        put_word(code, 0x10, encode_add(11, source, 8))
        cursor = 0x14
        if call_barrier:
            put_word(code, cursor, 0xD63F0180)  # blr x12
            cursor += 4
        put_word(code, cursor, 0xAA0B03E9)  # mov x9, x11
        cursor += 4
        target = 0x34 if out_of_window else 0x08
        put_word(code, cursor, encode_branch(cursor, target))
        return bytes(code)

    positive = scan_address_pages_cfg(
        build(), {pointer_page}, {}, window_bytes=0x30, max_states=64,
        target_start=target_start, target_end=target_end,
    )
    assert positive["state_budget_exceeded"] is False
    assert positive["dynamic_loop_widening_reference_count"] == 1
    assert positive["dynamic_loop_widening_count"] == 1
    reference = positive["page_references"][0]
    widening = reference["dynamic_loop_widenings"][0]
    assert widening["counter_register"] == "x9"
    assert widening["update_site"] == "0x10"
    assert widening["update_kind"] == "COPY_BACK_ADD_IMMEDIATE"
    assert widening["stride"] == 8
    assert widening["bound_verified"] is False
    assert widening["preheader_value_verified"] is False
    assert widening["call_preservation_verified"] is False
    assert reference["branch_path_witnesses_exhaustive"] is False
    indexed = next(
        row for row in positive["indexed_access_candidates"]
        if row["site"] == "0xc"
    )
    assert indexed["base_plus_displacement"] == hex(target_start)
    assert indexed["effective_address_resolved"] is False
    assert indexed["dynamic_index_terms"][0]["extension"] == (
        "LOOP_INDUCTION_UNKNOWN_BOUND"
    )

    unrelated = scan_address_pages_cfg(
        build(unrelated_source=True), {pointer_page}, {},
        window_bytes=0x30, max_states=12,
        target_start=target_start, target_end=target_end,
    )
    assert unrelated["dynamic_loop_widening_count"] == 0

    call_barrier = scan_address_pages_cfg(
        build(call_barrier=True), {pointer_page}, {},
        window_bytes=0x30, max_states=12,
        target_start=target_start, target_end=target_end,
    )
    assert call_barrier["dynamic_loop_widening_count"] == 0

    outside = scan_address_pages_cfg(
        build(out_of_window=True), {pointer_page}, {},
        window_bytes=0x30, max_states=12,
        target_start=target_start, target_end=target_end,
    )
    assert outside["dynamic_loop_widening_count"] == 0
    assert any(row["target"] == "0x34" for row in outside["out_of_window_edges"])

def synthetic_derived_register_widening():
    pointer_page = 0x5000
    target_start = 0x5080
    target_end = 0x5090

    def build(unrelated_new_register=False):
        code = bytearray(0x50)
        put_word(code, 0x00, encode_adrp(0x00, 8, pointer_page))
        put_word(code, 0x04, 0xAA1F03E9)  # mov x9, xzr
        put_word(code, 0x08, encode_add_register(10, 8, 9))  # preheader X10
        put_word(code, 0x0C, encode_add_register(10, 8, 9))  # loop-header X10
        put_word(code, 0x10, encode_ldr64(0, 10, 0x80))
        put_word(code, 0x14, encode_add(9, 9, 8))
        put_word(code, 0x18, encode_add_register(10, 8, 9))
        if unrelated_new_register:
            put_word(code, 0x1C, encode_add_register(11, 8, 8))
            put_word(code, 0x20, encode_branch(0x20, 0x0C))
        else:
            put_word(code, 0x1C, encode_branch(0x1C, 0x0C))
        return bytes(code)

    positive = scan_address_pages_cfg(
        build(), {pointer_page}, {}, window_bytes=0x40, max_states=32,
        target_start=target_start, target_end=target_end,
    )
    assert positive["dynamic_loop_widening_count"] == 1
    widening = positive["page_references"][0]["dynamic_loop_widenings"][0]
    assert widening["counter_register"] == "x9"
    assert len(widening["derived_registers"]) == 1
    derived = widening["derived_registers"][0]
    assert derived["register"] == "x10"
    assert derived["depends_on_counters"] == ["x9"]
    assert derived["runtime_value_verified"] is False
    assert derived["effective_address_resolved"] is False
    assert any(
        step.get("kind") == "ADD_REGISTER"
        and step.get("right_source") == "x9"
        for step in derived["origin_chain"]
    )
    indexed = [
        row for row in positive["indexed_access_candidates"]
        if row["site"] == "0x10"
    ]
    assert len(indexed) == 1
    assert indexed[0]["effective_address_resolved"] is False
    assert indexed[0]["dynamic_index_terms"][0]["register"] == "x9"
    assert indexed[0]["dynamic_index_terms"][0]["extension"] == (
        "LOOP_INDUCTION_UNKNOWN_BOUND"
    )

    unrelated = scan_address_pages_cfg(
        build(unrelated_new_register=True), {pointer_page}, {},
        window_bytes=0x40, max_states=32,
        target_start=target_start, target_end=target_end,
    )
    assert unrelated["dynamic_loop_widening_count"] == 0


def synthetic_pointer_page_budget_fail_closed():
    code = bytearray(0x40)
    pointer_page = 0x5000
    put_word(code, 0x00, encode_adrp(0x00, 8, pointer_page))
    put_word(code, 0x04, encode_b_cond(0x04, 0x20))
    put_word(code, 0x08, 0xD65F03C0)
    put_word(code, 0x20, 0xD65F03C0)
    report = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE, pointer_page}, {},
        window_bytes=0x30, max_states=1
    )
    reference = next(
        row for row in report["page_references"]
        if row["target_page"] == hex(pointer_page)
    )
    assert reference["state_budget_exceeded"] is True
    assert reference["bounded_in_window_cfg_complete"] is False
    assert report["pointer_alias_trace_complete"] is False
    assert report["page_reference_count"] == 1
    assert report["page_references"] == [reference]
    assert report["reference_budget_exceeded"] is False



def synthetic_pointer_page_sampling():
    code = bytearray(0x80)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    for index, pc in enumerate((0x04, 0x08, 0x0C, 0x10, 0x14)):
        put_word(code, pc, encode_adrp(pc, 9 + index, 0x5000))
    for index, pc in enumerate((0x18, 0x1C, 0x20)):
        put_word(code, pc, encode_adrp(pc, 14 + index, 0x6000))
    put_word(code, 0x7C, 0xD65F03C0)

    args = {
        "window_bytes": 0x30,
        "max_states": 32,
        "max_references": 5,
        "max_references_per_page": 2,
    }
    first = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE, 0x5000, 0x6000}, {}, **args
    )
    second = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE, 0x5000, 0x6000}, {}, **args
    )
    assert first["candidate_reference_count"] == 9
    assert first["page_reference_count"] == 5
    assert first["pages_skipped"] == []
    assert [row["page"] for row in first["pages_sampled"]] == [
        "0x5000", "0x6000",
    ]
    assert [row["selected_reference_count"] for row in first["pages_sampled"]] == [2, 2]
    assert [row["omitted_reference_count"] for row in first["pages_sampled"]] == [3, 1]
    assert [row["selected_candidate_sites_sha256"] for row in first["pages_sampled"]] == [
        row["selected_candidate_sites_sha256"] for row in second["pages_sampled"]
    ]
    selected_sites = [
        row["site"] for row in first["page_references"]
        if row["target_page"] != hex(TABLE_PAGE)
    ]
    assert selected_sites == ["0x4", "0x14", "0x18", "0x20"]
    assert first["reference_budget_exceeded"] is True
    assert first["pointer_alias_trace_complete"] is False

    exhaustive = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE, 0x5000, 0x6000}, {},
        window_bytes=0x30, max_states=32,
        max_references=9, max_references_per_page=8,
    )
    assert exhaustive["candidate_reference_count"] == 9
    assert exhaustive["page_reference_count"] == 9
    assert exhaustive["pages_sampled"] == []
    assert exhaustive["pages_skipped"] == []
    assert exhaustive["reference_budget_exceeded"] is False
    assert exhaustive["pointer_alias_trace_complete"] is True
    assert first["branch_path_witnesses_exhaustive"] is False

    anchored_code = bytearray(0x40)
    for index, pc in enumerate((0x00, 0x04, 0x08, 0x0C, 0x10, 0x14)):
        put_word(anchored_code, pc, encode_adrp(pc, 8 + index, 0x5000))
    anchored = scan_address_pages_cfg(
        bytes(anchored_code), {TABLE_PAGE, 0x5000}, {},
        window_bytes=0x20, max_states=16, max_references=4,
        max_references_per_page=3,
        required_reference_sites={(0x10, 12)},
    )
    anchor_sample = next(
        row for row in anchored["pages_sampled"] if row["page"] == "0x5000"
    )
    assert anchor_sample["selection_method"] == (
        "EVENLY_SPACED_WITH_REQUIRED_ANCHORS"
    )
    assert anchor_sample["required_reference_sites"] == [{
        "site": "0x10", "destination_register": "x12"
    }]
    assert anchor_sample["forced_reference_count"] == 1
    assert anchor_sample["selected_reference_count"] == 3
    assert [row["site"] for row in anchored["page_references"]] == [
        "0x0", "0x10", "0x14"
    ]
    assert anchored["reference_budget_exceeded"] is True
    assert anchored["pointer_alias_trace_complete"] is False
    expect_reject(
        lambda: scan_address_pages_cfg(
            bytes(anchored_code), {TABLE_PAGE, 0x5000}, {},
            window_bytes=0x20, max_states=16, max_references=4,
            max_references_per_page=3,
            required_reference_sites={(0x10, 11)},
        ),
        "required ADRP anchor with wrong destination register",
    )
    expect_reject(
        lambda: scan_address_pages_cfg(
            bytes(anchored_code), {TABLE_PAGE, 0x5000}, {},
            required_reference_sites={(0x3C, 31)},
        ),
        "invalid required ADRP anchor register and site",
    )

    exact_cap = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE, 0x5000, 0x6000}, {},
        window_bytes=0x30, max_states=32, max_references=9,
        max_references_per_page=5,
    )
    assert exact_cap["page_reference_count"] == 9
    assert exact_cap["pages_sampled"] == []
    assert exact_cap["pages_skipped"] == []
    assert exact_cap["reference_budget_exceeded"] is False


def synthetic_limits():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(code, 0x04, encode_add(8, 8, TABLE_START - TABLE_PAGE))
    put_word(code, 0x08, encode_b_cond(0x08, 0x20))
    put_word(code, 0x0C, encode_str64(0, 8, 0x10))
    put_word(code, 0x20, encode_str64(0, 8, 0x18))
    limited = scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {}, window_bytes=0x30, max_states=1
    )
    assert limited["state_budget_exceeded"] is True
    assert limited["bounded_in_window_cfg_complete"] is False
    assert limited["page_references"][0]["state_budget_exceeded"] is True

    budget_code = bytearray(0x40)
    put_word(budget_code, 0x00, encode_adrp(0x00, 8, TABLE_PAGE))
    put_word(budget_code, 0x04, encode_adrp(0x04, 9, 0x5000))
    put_word(budget_code, 0x08, encode_adrp(0x08, 10, 0x5000))
    budgeted = scan_address_pages_cfg(
        bytes(budget_code), {TABLE_PAGE, 0x5000}, {},
        window_bytes=0x30, max_references=1
    )
    assert budgeted["target_page_cfg_complete"] is True
    assert budgeted["reference_budget_exceeded"] is True
    assert budgeted["pages_skipped"] == [{
        "page": "0x5000",
        "candidate_reference_count": 2,
        "remaining_reference_budget": 0,
        "reason": "reference_budget_exceeded",
    }]

    expect_reject(lambda: scan_address_pages_cfg(bytes(code), set(), {}),
                  "empty page set")
    expect_reject(lambda: scan_address_pages_cfg(bytes(code), {TABLE_PAGE + 1}, {}),
                  "unaligned page")
    expect_reject(lambda: scan_address_pages_cfg(bytes(code), {TABLE_PAGE}, {},
                                                 max_states=0),
                  "zero CFG state budget")
    expect_reject(lambda: scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {}, max_references=MAX_REFERENCES + 1
    ), "reference budget above hard cap")
    expect_reject(lambda: scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {},
        max_references_per_page=MAX_REFERENCES_PER_PAGE + 1
    ), "per-page reference budget above hard cap")
    expect_reject(lambda: scan_address_pages_cfg(
        bytes(code), {TABLE_PAGE}, {}, max_references_per_page=0
    ), "zero per-page reference budget")




def synthetic_bounded_branch_slices():
    code = bytearray(0x40)
    put_word(code, 0x00, 0xD503201F)  # NOP
    put_word(code, 0x04, encode_b_cond(0x04, 0x20))
    put_word(code, 0x08, encode_branch(0x08, 0x30))
    put_word(code, 0x20, encode_branch(0x20, 0x30))
    put_word(code, 0x30, 0xD65F03C0)  # RET
    split = _bounded_branch_slice(bytes(code), 0x00, window_bytes=0x40)
    assert split["bounded_slice_complete"] is True
    assert split["decoded_instruction_count"] == 5
    assert split["basic_block_count"] == 4
    assert split["branch_counts"]["conditional"] == 1
    assert split["branch_counts"]["unconditional"] == 2
    assert split["branch_counts"]["return_or_indirect_terminators"] == 1
    assert split["loop_backedges"] == []
    assert split["register_state_propagated"] is False
    assert split["function_extent_verified"] is False

    call_code = bytearray(0x30)
    put_word(call_code, 0x00, encode_branch(0x00, 0x20, link=True))
    put_word(call_code, 0x04, 0xD65F03C0)
    put_word(call_code, 0x20, 0xD65F03C0)
    call_slice = _bounded_branch_slice(bytes(call_code), 0x00, window_bytes=0x30)
    assert call_slice["bounded_slice_complete"] is True
    assert call_slice["branch_counts"]["direct_calls"] == 1
    assert call_slice["call_barriers"] == [
        {"site": "0x0", "kind": "call", "target": "0x20"}
    ]
    assert {row["site"] for row in call_slice["instruction_rows"]} == {
        "0x0", "0x4",
    }
    assert "0x20" not in {row["site"] for row in call_slice["instruction_rows"]}
    assert call_slice["call_targets_followed"] is False

    loop_code = bytearray(0x10)
    put_word(loop_code, 0x00, encode_b_cond(0x00, 0x00))
    put_word(loop_code, 0x04, 0xD503201F)
    put_word(loop_code, 0x08, 0xD65F03C0)
    loop_slice = _bounded_branch_slice(bytes(loop_code), 0x00, window_bytes=0x10)
    assert loop_slice["bounded_slice_complete"] is True
    assert loop_slice["loop_backedges"] == [
        {"from": "0x0", "kind": "conditional", "target": "0x0"}
    ]

    boundary_code = bytearray(8)
    put_word(boundary_code, 0x00, encode_branch(0x00, 0x08))
    boundary_slice = _bounded_branch_slice(bytes(boundary_code), 0x00, window_bytes=8)
    assert boundary_slice["bounded_slice_complete"] is True
    assert boundary_slice["out_of_window_edges"] == [
        {"from": "0x0", "kind": "unconditional", "target": "0x8"}
    ]

    budget_code = bytearray(0x0C)
    put_word(budget_code, 0x00, 0xD503201F)
    put_word(budget_code, 0x04, 0xD503201F)
    put_word(budget_code, 0x08, 0xD65F03C0)
    budget_slice = _bounded_branch_slice(
        bytes(budget_code), 0x00, window_bytes=0x0C, max_instructions=1
    )
    assert budget_slice["instruction_budget_exceeded"] is True
    assert budget_slice["bounded_slice_complete"] is False
    assert budget_slice["decoded_instruction_count"] == 1

    edge_text = bytearray(0x80)
    put_word(edge_text, 0x20, 0xD65F03C0)
    put_word(edge_text, 0x40, 0xD65F03C0)
    edge_refs = [
        {
            "site": "0x0",
            "out_of_window_edges": [
                {"from": "0x116b100", "kind": "conditional", "target": "0x20"},
                {"from": "0x30", "kind": "unconditional", "target": "0x20"},
            ],
        },
        {
            "site": "0x10",
            "out_of_window_edges": [
                {"from": "0x14", "kind": "conditional", "target": "0x40"},
            ],
        },
    ]
    context = _summarize_target_page_out_of_window_edges(
        bytes(edge_text), edge_refs, window_bytes=0x20
    )
    assert context["edge_count"] == 3
    assert context["unique_target_count"] == 2
    assert context["sliced_target_count"] == 2
    assert context["priority_edge_count"] == 1
    assert context["priority_targets"] == ["0x20"]
    assert context["context_complete"] is True
    assert context["register_state_propagated"] is False

    expect_reject(
        lambda: _bounded_branch_slice(bytes(code), 1),
        "misaligned branch-slice start",
    )
    expect_reject(
        lambda: _bounded_branch_slice(bytes(code), 0, window_bytes=6),
        "unaligned branch-slice window",
    )
    expect_reject(
        lambda: _bounded_branch_slice(bytes(code), 0, max_instructions=0),
        "zero branch-slice instruction budget",
    )
    expect_reject(
        lambda: _bounded_branch_slice(
            bytes(code), 0, max_instructions=MAX_BRANCH_SLICE_INSTRUCTIONS + 1
        ),
        "branch-slice instruction budget above hard cap",
    )
    expect_reject(
        lambda: _bounded_branch_slice(bytes(code), len(code)),
        "branch-slice start at end of text",
    )
    bad_edges = [{
        "site": "0x0",
        "out_of_window_edges": [
            {"from": "0x4", "kind": "conditional", "target": "not-hex"},
        ],
    }]
    expect_reject(
        lambda: _summarize_target_page_out_of_window_edges(bytes(edge_text), bad_edges),
        "malformed out-of-window edge target",
    )


def synthetic_bounded_branch_state_slices():
    edge_text = bytearray(0x80)
    put_word(edge_text, 0x00, encode_adrp(0x00, 8, 0x1000))
    put_word(edge_text, 0x04, encode_branch(0x04, 0x20))
    put_word(edge_text, 0x20, encode_str64(0, 8, 8))
    put_word(edge_text, 0x24, 0xD65F03C0)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    traced = _trace_reference_cfg(
        bytes(edge_text), 0x00, 0x1000, 8, {},
        0x1000, 0x1020, 0x08, 32, decoder,
    )
    reference = traced["reference"]
    assert reference["out_of_window_edges"] == [
        {"from": "0x4", "kind": "unconditional", "target": "0x20"}
    ]
    assert len(reference["out_of_window_edge_states"]) == 1
    seed = reference["out_of_window_edge_states"][0]
    assert seed["register_state"]["x8"]["address"] == 0x1000
    assert seed["register_state"]["x8"]["chain"][0]["kind"] == "ADRP"
    context = _summarize_target_page_out_of_window_edges(
        bytes(edge_text), [reference], window_bytes=0x20,
        target_start=0x1000, target_end=0x1020,
    )
    assert context["edge_state_variant_count"] == 1
    assert context["state_capture_missing_edge_count"] == 0
    assert context["stateful_slice_count"] == 1
    assert context["register_state_propagated"] is True
    assert context["stateful_direct_table_write_candidate_count"] == 1
    write = context["stateful_direct_table_write_candidates"][0]
    assert write["site"] == "0x20"
    assert write["effective_address"] == "0x1008"
    assert write["width_bytes"] == 8
    assert write["origin_chain"][0]["kind"] == "ADRP"
    assert context["stateful_window_slices_complete"] is True

    dynamic_seed = {
        "x8": {
            "address": 0x1000,
            "dynamic_terms": [{"register": "w1", "extension": "UXTW", "scale": 8}],
            "chain": [{"site": "0x0", "kind": "ADRP", "page": "0x1000"}],
        }
    }
    dynamic = _bounded_branch_state_slice(
        bytes(edge_text), 0x20, dynamic_seed,
        target_start=0x1000, target_end=0x1020,
    )
    assert dynamic["direct_table_write_candidates"] == []
    assert len(dynamic["indexed_table_access_candidates"]) == 1

    pointer_text = bytearray(0x80)
    put_word(pointer_text, 0x20, encode_ldr64(8, 9, 0x10))
    put_word(pointer_text, 0x24, encode_str64(0, 8, 8))
    put_word(pointer_text, 0x28, 0xD65F03C0)
    pointer_seed = {
        "x9": {
            "address": 0x2000, "dynamic_terms": [],
            "chain": [{"site": "0x0", "kind": "ADRP", "page": "0x2000"}],
        }
    }
    pointer = _bounded_branch_state_slice(
        bytes(pointer_text), 0x20, pointer_seed,
        target_start=0x1000, target_end=0x1020,
        pointer_cells={0x2010: [{"value": 0x1000, "source": "RELA"}]},
        pointer_value_pages={0x1000},
    )
    assert pointer["memory_loaded_aliases"][0]["loaded_value"] == "0x1000"
    assert pointer["direct_table_write_candidates"][0]["effective_address"] == "0x1008"

    ambiguous = _bounded_branch_state_slice(
        bytes(pointer_text), 0x20, pointer_seed,
        target_start=0x1000, target_end=0x1020,
        pointer_cells={0x2010: [
            {"value": 0x1000, "source": "RELA_A"},
            {"value": 0x2000, "source": "RELA_B"},
        ]},
        pointer_value_pages={0x1000},
    )
    assert ambiguous["memory_loaded_aliases"] == []
    assert ambiguous["direct_table_write_candidates"] == []
    assert ambiguous["ambiguous_pointer_loads"][0]["reason"] == "multiple_static_values"

    call_text = bytearray(0x80)
    put_word(call_text, 0x20, encode_branch(0x20, 0x40, link=True))
    put_word(call_text, 0x24, encode_str64(0, 8, 8))
    put_word(call_text, 0x40, 0xD65F03C0)
    call = _bounded_branch_state_slice(
        bytes(call_text), 0x20, pointer_seed,
        target_start=0x1000, target_end=0x1020,
    )
    assert len(call["call_barriers"]) == 1
    assert call["direct_table_write_candidates"] == []

    empty_seed = _bounded_branch_state_slice(
        bytes(edge_text), 0x24, {}, target_start=0x1000, target_end=0x1020,
    )
    assert empty_seed["register_state_propagated"] is False
    expect_reject(
        lambda: _bounded_branch_state_slice(
            bytes(edge_text), 0x20, {"x99": {"address": 0, "dynamic_terms": [], "chain": []}},
        ),
        "unknown register in edge state",
    )
    expect_reject(
        lambda: _bounded_branch_state_slice(
            bytes(edge_text), 0x20, {"x8": {"address": True, "dynamic_terms": [], "chain": []}},
        ),
        "boolean register address",
    )
    budget = _bounded_branch_state_slice(
        bytes(edge_text), 0x20,
        {"x8": {"address": 0x1000, "dynamic_terms": [], "chain": []}},
        target_start=0x1000, target_end=0x1020, max_states=1,
    )
    assert budget["instruction_budget_exceeded"] is True
    assert budget["bounded_slice_complete"] is False




def synthetic_pointer_state_second_hop():
    code = bytearray(0x80)
    put_word(code, 0x20, encode_add(8, 8, 8))
    put_word(code, 0x24, encode_str64(0, 8, 0))
    put_word(code, 0x28, 0xD65F03C0)
    seed = {
        "x8": {
            "address": 0x1000, "dynamic_terms": [],
            "chain": [{"site": "0x0", "kind": "ADRP", "page": "0x1000"}],
        }
    }
    source_edge = {
        "source_reference_site": "0x10", "from": "0x14",
        "kind": "conditional", "target": "0x20",
    }
    edge = {
        "from": "0x18", "kind": "unconditional", "target": "0x20",
        "branch_sites": ["0x18"], "register_state": seed,
    }
    parents = [
        {
            "target": "0x0", "source_edges": [source_edge],
            "slice": {"bounded_slice_complete": True, "out_of_window_edges": [edge]},
        },
        {
            "target": "0x4", "source_edges": [{**source_edge, "source_reference_site": "0x24"}],
            "slice": {"bounded_slice_complete": True, "out_of_window_edges": [edge]},
        },
    ]
    report = _summarize_target_page_pointer_state_second_hop(
        bytes(code), {"stateful_target_slices": parents},
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000},
    )
    assert report["observed_first_hop_edge_count"] == 2
    assert report["pointer_page_state_edge_count"] == 2
    assert report["unique_seed_count"] == 1
    assert report["selected_seed_count"] == 1
    assert report["stateful_slice_complete_count"] == 1
    assert report["direct_table_write_candidate_count"] == 1
    write = report["direct_table_write_candidates"][0]
    assert write["effective_address"] == "0x1008"
    assert write["origin_chain"][0]["kind"] == "ADRP"
    assert len(write["source_edges"]) == 2
    assert report["selected_seed_windows_complete"] is True
    assert report["selected_seed_paths_exhaustive"] is True

    wrong_page = dict(seed)
    wrong_page["x8"] = {**seed["x8"], "address": 0x2000}
    ignored = _summarize_target_page_pointer_state_second_hop(
        bytes(code), {"stateful_target_slices": [{
            "target": "0x0", "source_edges": [],
            "slice": {"bounded_slice_complete": True, "out_of_window_edges": [{
                **edge, "register_state": wrong_page,
            }]},
        }]},
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000},
    )
    assert ignored["pointer_page_state_edge_count"] == 0
    assert ignored["stateful_slice_count"] == 0
    assert ignored["selected_seed_windows_complete"] is False

    call_code = bytearray(0x80)
    put_word(call_code, 0x20, encode_branch(0x20, 0x40, link=True))
    put_word(call_code, 0x24, encode_str64(0, 8, 0))
    put_word(call_code, 0x40, 0xD65F03C0)
    call_report = _summarize_target_page_pointer_state_second_hop(
        bytes(call_code), {"stateful_target_slices": [{
            "target": "0x0", "source_edges": [source_edge],
            "slice": {"bounded_slice_complete": True, "out_of_window_edges": [edge]},
        }]},
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000},
    )
    assert call_report["direct_table_write_candidate_count"] == 0
    assert call_report["call_barrier_count"] == 1
    assert call_report["selected_seed_paths_exhaustive"] is False

    invalid = _summarize_target_page_pointer_state_second_hop(
        bytes(code), {"stateful_target_slices": [{
            "target": "0x0", "source_edges": [],
            "slice": {"bounded_slice_complete": True, "out_of_window_edges": [{
                **edge, "target": "0x21",
            }]},
        }]},
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000},
    )
    assert invalid["invalid_target_count"] == 1
    assert invalid["stateful_slice_count"] == 0
    assert invalid["selected_seed_windows_complete"] is False

    expect_reject(
        lambda: _summarize_target_page_pointer_state_second_hop(
            bytes(code), {"stateful_target_slices": []}, max_seeds=0,
        ),
        "zero second-hop seed budget",
    )
    expect_reject(
        lambda: _summarize_target_page_pointer_state_second_hop(
            bytes(code), {"stateful_target_slices": [{
                "target": "0x0", "source_edges": [],
                "slice": {"bounded_slice_complete": True, "out_of_window_edges": [{
                    **edge, "register_state": {"x99": seed["x8"]},
                }]},
            }]},
        ),
        "unknown second-hop register",
    )




def synthetic_pointer_state_third_hop():
    code = bytearray(0x80)
    put_word(code, 0x20, encode_add(8, 8, 8))
    put_word(code, 0x24, encode_str64(0, 8, 0))
    put_word(code, 0x28, 0xD65F03C0)
    seed = {
        "x8": {
            "address": 0x1000, "dynamic_terms": [],
            "chain": [{"site": "0x0", "kind": "ADRP", "page": "0x1000"}],
        }
    }
    edge = {
        "from": "0x18", "kind": "unconditional", "target": "0x20",
        "branch_sites": ["0x18"], "register_state": seed,
    }
    parent = {
        "target": "0x10",
        "source_edges": [{"from": "0x0c", "target": "0x10"}],
        "slice": {"bounded_slice_complete": True, "out_of_window_edges": [edge]},
    }
    report = _summarize_target_page_pointer_state_second_hop(
        bytes(code), {"stateful_target_slices": [parent]},
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000}, hop_number=3,
    )
    assert report["status"] == "BOUNDED_POINTER_STATE_THIRD_HOP_STATIC_ONLY"
    assert report["hop_number"] == 3
    assert report["direct_table_write_candidate_count"] == 1
    assert report["direct_table_write_candidates"][0]["source_edges"][0]["parent_hop_number"] == 2
    expect_reject(
        lambda: _summarize_target_page_pointer_state_second_hop(
            bytes(code), {"stateful_target_slices": [parent]}, hop_number=1,
        ),
        "invalid pointer-state hop number",
    )



def synthetic_callsite_address_state():
    code = bytearray(0x100)
    put_word(code, 0x20, 0x94000010)  # BL 0x60; callee is not followed
    put_word(code, 0x24, 0xD65F03C0)  # RET
    initial = {
        "x0": {
            "address": 0x1000, "dynamic_terms": [],
            "chain": [{"site": "0x10", "kind": "SYNTHETIC_ARGUMENT_POINTER"}],
        },
        "x19": {
            "address": 0x2000, "dynamic_terms": [],
            "chain": [{"site": "0x14", "kind": "SYNTHETIC_PRESERVED_POINTER"}],
        },
    }
    report = _bounded_branch_state_slice(
        bytes(code), 0x20, initial,
        target_start=0x1000, target_end=0x1020,
        window_bytes=0x20, max_states=8,
    )
    assert len(report["call_barriers"]) == 1
    call = report["call_barriers"][0]
    assert call["site"] == "0x20"
    assert call["target"] == "0x60"
    assert call["caller_address_state"]["x0"]["address"] == 0x1000
    assert call["caller_address_state"]["x19"]["address"] == 0x2000
    assert isinstance(call["register_reads"], list)
    assert isinstance(call["register_writes"], list)
    assert report["call_targets_followed"] is False
    assert report["function_extent_verified"] is False


def synthetic_pointer_page_budget_edge_followups():
    code = bytearray(0x100)
    put_word(code, 0x40, encode_str64(0, 8, 0))
    put_word(code, 0x44, 0xD65F03C0)  # RET
    register_state = {
        "x8": {
            "address": 0x1000, "dynamic_terms": [],
            "chain": [{"site": "0x0", "kind": "SYNTHETIC_POINTER_SEED"}],
        }
    }
    edge = {
        "from": "0x3c", "kind": "unconditional", "target": "0x40",
        "branch_sites": ["0x3c"], "register_state": register_state,
    }
    parent = {
        "source_reference_site": "0x10", "target_page": "0x1000",
        "original_reachable_state_count": 256,
        "original_state_budget_exceeded": True,
        "slice": {"bounded_slice_complete": False, "out_of_window_edges": [edge]},
    }
    report = _summarize_pointer_page_budget_edge_followups(
        bytes(code), [parent], target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000}, window_bytes=0x20, max_states=8,
    )
    assert report["status"] == "BOUNDED_POINTER_PAGE_BUDGET_EDGE_FOLLOWUPS_STATIC_ONLY"
    assert report["observed_parent_edge_count"] == 1
    assert report["unique_seed_count"] == 1
    assert report["selected_seed_count"] == 1
    assert report["selected_parent_incomplete_slice_count"] == 1
    assert report["stateful_slice_complete_count"] == 1
    assert report["direct_table_write_candidate_count"] == 1
    assert report["direct_table_write_candidates"][0]["site"] == "0x40"
    assert report["selected_seed_windows_complete"] is True
    assert report["selected_seed_paths_exhaustive"] is False
    assert report["call_targets_followed"] is False
    assert report["function_extents_verified"] is False

    duplicate_parent = dict(parent)
    duplicate_parent["source_reference_site"] = "0x20"
    duplicate = _summarize_pointer_page_budget_edge_followups(
        bytes(code), [parent, duplicate_parent],
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000}, window_bytes=0x20, max_states=8,
    )
    assert duplicate["unique_seed_count"] == 1
    assert duplicate["selected_parent_incomplete_slice_count"] == 2
    assert len(duplicate["stateful_slices"][0]["source_edges"]) == 2

    bad_parent = dict(parent)
    bad_parent["slice"] = {
        "bounded_slice_complete": False,
        "out_of_window_edges": [
            {**edge, "target": None}, {**edge, "target": "0x41"},
        ],
    }
    bad = _summarize_pointer_page_budget_edge_followups(
        bytes(code), [bad_parent], target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000}, window_bytes=0x20, max_states=8,
    )
    assert bad["missing_target_edge_count"] == 1
    assert bad["invalid_target_count"] == 1
    assert bad["stateful_slice_count"] == 0
    assert bad["selected_seed_windows_complete"] is False

    budget_code = bytearray(0x100)
    put_word(budget_code, 0x40, 0xD65F03C0)
    put_word(budget_code, 0x60, 0xD65F03C0)
    budget_parent = dict(parent)
    budget_parent["slice"] = {
        "bounded_slice_complete": False,
        "out_of_window_edges": [
            {**edge, "target": "0x40"},
            {**edge, "from": "0x50", "target": "0x60",
             "branch_sites": ["0x50"]},
        ],
    }
    limited = _summarize_pointer_page_budget_edge_followups(
        bytes(budget_code), [budget_parent],
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000}, window_bytes=0x20,
        max_states=8, max_seeds=1,
    )
    assert limited["unique_seed_count"] == 2
    assert limited["selected_seed_count"] == 1
    assert limited["seed_budget_exceeded"] is True
    assert limited["selected_seed_paths_exhaustive"] is False

    zero_seed_parent = dict(parent)
    zero_seed_parent["slice"] = {
        "bounded_slice_complete": False,
        "out_of_window_edges": [{
            **edge,
            "register_state": {
                "xzr": {
                    "address": 0, "dynamic_terms": [],
                    "chain": [{"kind": "ZERO_REGISTER", "register": "xzr"}],
                }
            },
        }],
    }
    zero_seed = _summarize_pointer_page_budget_edge_followups(
        bytes(code), [zero_seed_parent],
        target_start=0x1000, target_end=0x1020,
        pointer_value_pages={0x1000}, window_bytes=0x20, max_states=8,
    )
    assert zero_seed["stateful_slice_count"] == 1
    assert zero_seed["stateful_slices"][0]["slice"]["seed_register_count"] == 0
    assert zero_seed["stateful_slices"][0]["slice"]["register_state_propagated"] is False

    expect_reject(
        lambda: _summarize_pointer_page_budget_edge_followups(
            bytes(code), [parent], max_seeds=0,
        ),
        "zero pointer-page follow-up seed budget",
    )
    malformed_parent = dict(parent)
    malformed_parent["slice"] = {
        "bounded_slice_complete": False,
        "out_of_window_edges": [{**edge, "register_state": []}],
    }
    expect_reject(
        lambda: _summarize_pointer_page_budget_edge_followups(
            bytes(code), [malformed_parent],
        ),
        "malformed pointer-page follow-up register state",
    )


def synthetic_table_write_footprints():
    def build():
        return {
            "target_page_reference_budget_complete": True,
            "target_page_cfg_complete": True,
            "page_candidate_counts": [
                {"page": "0x1000", "candidate_reference_count": 1},
            ],
            "page_references": [{
                "target_page": "0x1000",
                "site": "0x80",
                "state_budget_exceeded": False,
                "out_of_window_edges": [],
                "undecodable_words": [],
                "dynamic_loop_widenings": [],
            }],
            "direct_accesses": [
                {"site": "0x40", "direction": "write",
                 "effective_address": "0x1010", "width_bytes": 16,
                 "branch_path_witnesses": [["0x30"]]},
                {"site": "0x44", "direction": "write",
                 "effective_address": "0x1000", "width_bytes": 16,
                 "branch_path_witnesses": [["0x30"]]},
                {"site": "0x48", "direction": "write",
                 "effective_address": "0x1010", "width_bytes": 16,
                 "branch_path_witnesses": [["0x50"]]},
                {"site": "0x4c", "direction": "write",
                 "effective_address": "0x1000", "width_bytes": 16,
                 "branch_path_witnesses": [["0x50"]]},
                {"site": "0x54", "direction": "read",
                 "effective_address": "0x1000", "width_bytes": 8,
                 "branch_path_witnesses": []},
            ],
            "indexed_access_candidates": [{
                "site": "0x58", "direction": "read",
                "base_plus_displacement": "0x1000", "width_bytes": 8,
                "dynamic_index_terms": [{"register": "w1", "scale": 8}],
                "effective_address_resolved": False,
            }],
            "pages_sampled": [],
            "pages_skipped": [],
            "pointer_alias_trace_complete": False,
            "dynamic_loop_widening_reference_count": 1,
            "dynamic_loop_widening_count": 2,
        }

    positive = summarize_table_write_footprints(build(), 0x1000, 0x1020)
    assert positive["bounded_direct_write_sweeps_exact"] is True
    assert positive["direct_table_write_count"] == 4
    assert positive["direct_table_read_count"] == 1
    assert positive["indexed_table_read_candidate_count"] == 1
    assert positive["indexed_table_write_candidate_count"] == 0
    assert len(positive["direct_table_write_sweeps"]) == 2
    assert all(row["exact_cover"] for row in positive["direct_table_write_sweeps"])
    assert all(row["written_bytes"] == 32
               and row["unique_covered_bytes"] == 32
               and row["overlap_bytes"] == 0
               and row["gap_ranges"] == []
               for row in positive["direct_table_write_sweeps"])
    assert positive["complete_global_writer_census"] is False

    gap = build()
    gap["direct_accesses"] = [
        row for row in gap["direct_accesses"]
        if not (row["site"] == "0x40")
    ]
    gap_result = summarize_table_write_footprints(gap, 0x1000, 0x1020)
    gap_sweep = next(row for row in gap_result["direct_table_write_sweeps"]
                     if row["branch_path_witness"] == ["0x30"])
    assert gap_sweep["exact_cover"] is False
    assert gap_sweep["gap_ranges"] == [
        {"start": "0x1010", "end_exclusive": "0x1020"}
    ]

    overlap = build()
    overlap["direct_accesses"].append({
        "site": "0x60", "direction": "write",
        "effective_address": "0x1008", "width_bytes": 16,
        "branch_path_witnesses": [["0x30"]],
    })
    overlap_result = summarize_table_write_footprints(
        overlap, 0x1000, 0x1020
    )
    overlap_sweep = next(row for row in overlap_result["direct_table_write_sweeps"]
                         if row["branch_path_witness"] == ["0x30"])
    assert overlap_sweep["exact_cover"] is False
    assert overlap_sweep["overlap_bytes"] > 0

    partial = build()
    partial["direct_accesses"][1]["effective_address"] = "0xff8"
    partial_result = summarize_table_write_footprints(
        partial, 0x1000, 0x1020
    )
    partial_sweep = next(row for row in partial_result["direct_table_write_sweeps"]
                         if row["branch_path_witness"] == ["0x30"])
    assert partial_sweep["exact_cover"] is False
    assert partial_sweep["out_of_range_write_sites"] == ["0x44"]

    indexed_write = build()
    indexed_write["indexed_access_candidates"][0]["direction"] = "write"
    indexed_write_result = summarize_table_write_footprints(
        indexed_write, 0x1000, 0x1020
    )
    assert indexed_write_result["indexed_table_write_candidate_count"] == 1
    assert indexed_write_result["complete_target_page_direct_writer_census"] is False

    out_of_window = build()
    out_of_window["page_references"][0]["out_of_window_edges"] = [
        {"from": "0x90", "kind": "conditional", "target": "0x2000"}
    ]
    out_result = summarize_table_write_footprints(
        out_of_window, 0x1000, 0x1020
    )
    assert out_result["target_page_out_of_window_edge_count"] == 1
    assert out_result["complete_target_page_direct_writer_census"] is False

    state_budget = build()
    state_budget["page_references"][0]["state_budget_exceeded"] = True
    budget_result = summarize_table_write_footprints(
        state_budget, 0x1000, 0x1020
    )
    assert budget_result["target_page_state_budget_reference_count"] == 1
    assert budget_result["complete_target_page_direct_writer_census"] is False

    bad_width = build()
    bad_width["direct_accesses"][0]["width_bytes"] = 0
    expect_reject(lambda: summarize_table_write_footprints(
        bad_width, 0x1000, 0x1020
    ), "zero-width direct write")
    bad_direction = build()
    bad_direction["direct_accesses"][0]["direction"] = "execute"
    expect_reject(lambda: summarize_table_write_footprints(
        bad_direction, 0x1000, 0x1020
    ), "unknown direct access direction")
    expect_reject(lambda: summarize_table_write_footprints(
        build(), 0x1001, 0x1020
    ), "unaligned table start")
    expect_reject(lambda: summarize_table_write_footprints(
        build(), 0x1000, 0x1000
    ), "empty table range")


def run(main, output):
    synthetic_branch_path_write()
    synthetic_equivalent_branch_histories_merge()
    synthetic_distinct_register_states_do_not_merge()
    synthetic_dead_register_states_merge()
    synthetic_live_register_states_do_not_merge()
    synthetic_liveness_call_barrier_and_branch_union()
    synthetic_call_barrier()
    synthetic_static_pointer_cells()
    synthetic_memory_loaded_alias()
    synthetic_cross_page_pointer_alias()
    synthetic_counted_slot_loop()
    synthetic_loop_induction_widening()
    synthetic_unknown_bound_backedge_widening()
    synthetic_copy_back_loop_induction_widening()
    synthetic_derived_register_widening()
    synthetic_pointer_page_budget_fail_closed()
    synthetic_pointer_page_sampling()
    synthetic_limits()
    synthetic_table_write_footprints()
    synthetic_bounded_branch_slices()
    synthetic_bounded_branch_state_slices()
    synthetic_pointer_state_second_hop()
    synthetic_pointer_state_third_hop()
    synthetic_pointer_page_budget_edge_followups()
    synthetic_callsite_address_state()

    raw = main.read_bytes()
    report = inspect(raw)
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_table_cfg.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["table"]["base"] == hex(TABLE_START)
    assert report["table"]["end_exclusive"] == hex(TABLE_END)
    cfg = report["branch_cfg_scan"]
    direct = report["direct_table_write_footprints"]
    assert direct["status"] == "OBSERVED_DIRECT_TABLE_WRITE_SWEEPS_STATIC_ONLY"
    assert direct["table_range"] == {
        "base": hex(TABLE_START),
        "end_exclusive": hex(TABLE_END),
        "bytes": TABLE_END - TABLE_START,
    }
    assert direct["target_page_adrp_candidate_count"] == 89
    assert direct["target_page_adrp_reference_count"] == 89
    assert direct["target_page_adrp_reference_inventory_complete"] is True
    assert direct["target_page_cfg_complete"] is True
    assert direct["target_page_out_of_window_edge_count"] == 96
    assert direct["target_page_state_budget_reference_count"] == 0
    assert direct["target_page_undecodable_word_count"] == 0
    assert direct["global_state_budget_reference_count"] == 3
    assert direct["global_unknown_bound_loop_widening_reference_count"] == 1032
    assert direct["global_unknown_bound_loop_widening_count"] == 1432
    assert direct["global_copy_back_loop_widening_count"] == 5
    assert direct["direct_table_access_count"] == 34
    assert direct["direct_table_read_count"] == 2
    assert direct["direct_table_write_count"] == 32
    assert direct["direct_table_read_sites"] == ["0x116b8a0", "0x116b924"]
    assert direct["indexed_table_access_candidate_count"] == 9
    assert direct["indexed_table_read_candidate_count"] == 9
    assert direct["indexed_table_write_candidate_count"] == 0
    assert direct["bounded_direct_write_sweeps_exact"] is True
    assert len(direct["direct_table_write_sweeps"]) == 2
    assert {
        tuple(row["branch_path_witness"])
        for row in direct["direct_table_write_sweeps"]
    } == {("0x116b8b0",), ("0x116b934",)}
    for sweep in direct["direct_table_write_sweeps"]:
        assert sweep["witnessed_exact_cover"] is True
        assert sweep["write_count"] == 16
        assert len(sweep["write_intervals"]) == 16
        assert [int(row["start"], 16) for row in sweep["write_intervals"]] == list(
            range(TABLE_START, TABLE_END, 32)
        )
        assert all(row["end_exclusive"] == hex(int(row["start"], 16) + 32)
                   and row["width_bytes"] == 32
                   for row in sweep["write_intervals"])
        assert sweep["written_bytes"] == 512
        assert sweep["unique_covered_bytes"] == 512
        assert sweep["overlap_bytes"] == 0
        assert sweep["gap_ranges"] == []
        assert sweep["out_of_range_write_sites"] == []
        assert sweep["exact_cover"] is True
    assert direct["complete_target_page_direct_writer_census"] is False
    assert direct["complete_global_writer_census"] is False
    assert direct["pointer_alias_trace_complete"] is False
    assert "pointer_page_budget_followups_are_bounded_two_windows_only" in (
        direct["global_census_blockers"]
    )
    assert "pointer_page_state_budget_exhausted" in (
        direct["global_census_blockers"]
    )
    assert "unknown_bound_loop_widening_remains_symbolic" in (
        direct["global_census_blockers"]
    )
    assert cfg["target_page_reference_budget_complete"] is True
    assert cfg["target_page_state_budget_exceeded"] is False
    assert cfg["target_page_cfg_complete"] is True
    assert cfg["loop_widening_reference_count"] == 2
    copy_back_widenings = [
        (row["site"], widening)
        for row in cfg["page_references"]
        for widening in row.get("dynamic_loop_widenings", [])
        if widening.get("update_kind") == "COPY_BACK_ADD_IMMEDIATE"
    ]
    assert any(
        site == "0x3c1f0"
        and widening["counter_register"] == "x11"
        and widening["update_site"] == "0x3c298"
        and widening["stride"] == 0x1C
        for site, widening in copy_back_widenings
    )
    remaining_budget = [
        row for row in cfg["page_references"] if row["state_budget_exceeded"]
    ]
    assert "0x3c1f0" not in {row["site"] for row in remaining_budget}
    pointer_references = [
        row for row in cfg["page_references"]
        if row["target_page"] != hex(TABLE_PAGE)
    ]
    assert cfg["dynamic_loop_widening_reference_count"] >= 27
    assert cfg["dynamic_loop_widening_count"] >= 37
    assert cfg["state_budget_exceeded"] == bool(remaining_budget)
    assert cfg["candidate_reference_count"] == 61914
    assert cfg["page_reference_count"] == cfg["candidate_reference_count"]
    assert cfg["pages_skipped"] == []
    assert cfg["pages_sampled"] == []
    assert cfg["reference_budget"] == MAX_REFERENCES == 65536
    assert cfg["per_page_reference_budget"] == MAX_REFERENCES_PER_PAGE == 50000
    assert cfg["reference_budget_exceeded"] is False
    assert report["pointer_page_sampling"] == []
    assert report["analysis_scope"]["pointer_page_sampling_is_exhaustive"] is True
    assert report["analysis_scope"]["pointer_page_budget_edge_followups_sliced"] is True
    assert report["analysis_scope"]["pointer_page_budget_edge_followups_bounded_one_additional_window"] is True
    assert report["analysis_scope"]["pointer_page_budget_edge_followups_paths_exhaustive"] is False
    assert report["analysis_scope"]["pointer_page_budget_callsite_address_state_captured"] is True
    assert report["analysis_scope"]["all_candidate_references_selected"] is True
    assert report["analysis_scope"]["bounded_window_traces_complete"] is (
        cfg["bounded_in_window_cfg_complete"]
    )
    has_unknown_bound_loops = any(row["dynamic_loop_widenings"]
                                  for row in pointer_references)
    assert cfg["pointer_alias_trace_complete"] is (
        len(remaining_budget) == 0 and not has_unknown_bound_loops
    )
    assert len(cfg["memory_loaded_aliases"]) == 4485
    assert cfg["ambiguous_pointer_loads"] == []
    assert sum(row["destination_register"] == "x29"
               for row in cfg["memory_loaded_aliases"]) == 13
    direct_sites = {row["site"] for row in cfg["direct_accesses"]}
    assert {"0x116b8a0", "0x116b924"} <= direct_sites
    indexed_sites = {row["site"] for row in cfg["indexed_access_candidates"]}
    assert {
        "0x116b844", "0x116b9b0", "0x116ba2c", "0x116baf4",
        "0x116bbc0", "0x116bc88", "0x116bd54",
        "0x116bf70", "0x116bfc8",
    } <= indexed_sites
    loop_reads = {
        row["site"]: row for row in cfg["indexed_access_candidates"]
        if row["site"] in {"0x116bf70", "0x116bfc8"}
    }
    for row in loop_reads.values():
        assert row["direction"] == "read"
        assert row["base_plus_displacement"] == hex(TABLE_START)
        assert row["width_bytes"] == 8
        assert row["effective_address_resolved"] is False
        assert row["dynamic_index_terms"][0]["register"] == "x20"
        assert row["dynamic_index_terms"][0]["extension"] == "LOOP_INDUCTION"
        assert row["dynamic_index_terms"][0]["stride"] == 8
        assert row["dynamic_index_terms"][0]["limit"] == 0x200
    assert report["linear_baseline"]["all_baseline_witnesses_preserved"] is True
    loops = report["target_page_counted_slot_loops"]
    assert [row["site"] for row in loops] == [
        "0x116bf54", "0x116bfac",
    ]
    assert all(row["state"] == (
        "PROVEN_STATIC_LOOP_STRUCTURE_CONDITIONAL_ON_X20_PRESERVATION"
    ) for row in loops)
    assert [row["indirect_dispatch"]["target_load_offset"] for row in loops] == [
        0x60, 0x68,
    ]
    assert [row["loop_bytes_sha256"] for row in loops] == [
        "df7bdfbe579db712c6cb51a69ca69105acf2140a655759f462c2a6e896caa91b",
        "708f2801f32244ed5149582077bf1e4cc09c5a989c102dffd4b3445082a7b16e",
    ]
    for row in loops:
        assert row["counter"]["initial_value"] == 0
        assert row["counter"]["stride"] == 8
        assert row["counter"]["limit"] == 0x200
        assert row["counter"]["iteration_count_if_preserved"] == 64
        assert row["table_read"]["base"] == hex(TABLE_START)
        assert row["table_read"]["last_slot_if_counter_preserved"] == hex(TABLE_END - 8)
        assert row["table_read"]["end_exclusive_if_counter_preserved"] == hex(TABLE_END)
        assert row["indirect_dispatch"]["target_resolved"] is False
        assert row["indirect_dispatch"]["callee_preserves_x20_verified"] is False
        assert all(value is False for value in row["limits"].values())
    assert report["target_page_budget_reference_disassembly"] == []
    pointer_budget_disassembly = report["pointer_page_budget_reference_disassembly"]
    assert len(pointer_budget_disassembly) == len(remaining_budget)
    assert all(row["instruction_count"] == 64
               for row in pointer_budget_disassembly)
    edge_context = report["target_page_out_of_window_edge_context"]
    second_hop = report["target_page_pointer_state_second_hop"]
    third_hop = report["target_page_pointer_state_third_hop"]
    budget_followups = report["pointer_page_budget_edge_followups"]
    assert second_hop["status"] == "BOUNDED_POINTER_STATE_SECOND_HOP_STATIC_ONLY"
    assert second_hop["pointer_value_pages"] == [hex(TABLE_PAGE)]
    assert second_hop["pointer_page_state_edge_count"] == 24
    assert second_hop["unique_seed_count"] == 5
    assert second_hop["selected_seed_count"] == 5
    assert second_hop["stateful_slice_count"] == 5
    assert second_hop["invalid_target_count"] == 0
    assert second_hop["selected_parent_incomplete_slice_count"] == 0
    assert second_hop["direct_table_write_candidate_count"] == len(
        second_hop["direct_table_write_candidates"]
    )
    assert second_hop["direct_table_read_candidate_count"] == len(
        second_hop["direct_table_read_candidates"]
    )
    assert second_hop["indexed_table_access_candidate_count"] == len(
        second_hop["indexed_table_access_candidates"]
    )
    assert second_hop["memory_loaded_alias_count"] == len(
        second_hop["memory_loaded_aliases"]
    )
    assert second_hop["call_barrier_count"] == len(second_hop["call_barriers"])
    assert second_hop["next_hop_edge_count"] == len(second_hop["next_hop_edges"])
    assert all(row["pointer_page_registers"] for row in second_hop["stateful_slices"])
    assert all(row["slice"]["seed_register_count"] > 0
               for row in second_hop["stateful_slices"])
    assert second_hop["global_writer_census_complete"] is False
    assert third_hop["status"] == "BOUNDED_POINTER_STATE_THIRD_HOP_STATIC_ONLY"
    assert third_hop["pointer_value_pages"] == [hex(TABLE_PAGE)]
    assert third_hop["observed_parent_edge_count"] == 64
    assert third_hop["pointer_page_state_edge_count"] == 9
    assert third_hop["unique_seed_count"] == 6
    assert third_hop["selected_seed_count"] == 6
    assert third_hop["stateful_slice_count"] == 6
    assert third_hop["selected_parent_incomplete_slice_count"] == 1
    assert third_hop["invalid_target_count"] == 0
    assert third_hop["direct_table_write_candidate_count"] == len(third_hop["direct_table_write_candidates"])
    assert third_hop["direct_table_read_candidate_count"] == len(third_hop["direct_table_read_candidates"])
    assert third_hop["indexed_table_access_candidate_count"] == len(third_hop["indexed_table_access_candidates"])
    assert third_hop["call_barrier_count"] == len(third_hop["call_barriers"])
    assert third_hop["next_hop_edge_count"] == len(third_hop["next_hop_edges"])
    assert all(row["pointer_page_registers"] for row in third_hop["stateful_slices"])
    assert third_hop["selected_seed_paths_exhaustive"] is False
    assert budget_followups["status"] == "BOUNDED_POINTER_PAGE_BUDGET_EDGE_FOLLOWUPS_STATIC_ONLY"
    assert budget_followups["observed_parent_edge_count"] == 37
    assert budget_followups["unique_seed_count"] == 37
    assert budget_followups["selected_seed_count"] == 37
    assert budget_followups["selected_parent_incomplete_slice_count"] == 3
    assert budget_followups["missing_target_edge_count"] == 0
    assert budget_followups["invalid_target_count"] == 0
    assert budget_followups["stateful_slice_count"] == 37
    assert budget_followups["direct_table_write_candidate_count"] == len(
        budget_followups["direct_table_write_candidates"]
    )
    assert budget_followups["direct_table_read_candidate_count"] == len(
        budget_followups["direct_table_read_candidates"]
    )
    assert budget_followups["indexed_table_access_candidate_count"] == len(
        budget_followups["indexed_table_access_candidates"]
    )
    assert budget_followups["memory_loaded_alias_count"] == len(
        budget_followups["memory_loaded_aliases"]
    )
    assert budget_followups["call_barrier_count"] == len(
        budget_followups["call_barriers"]
    )
    assert all(
        isinstance(row["caller_address_state"], dict)
        and isinstance(row["register_reads"], list)
        and isinstance(row["register_writes"], list)
        for row in budget_followups["call_barriers"]
    )
    assert {
        (row["site"], row["target"]) for row in budget_followups["call_barriers"]
    } == {
        ("0xc1413c", "0xc16e88"),
        ("0xc1415c", "0x12f37d0"),
        ("0xcd6694", "0xd53ed8"),
        ("0xcd66b8", None),
    }
    assert budget_followups["next_hop_edge_count"] == len(
        budget_followups["next_hop_edges"]
    )
    assert budget_followups["selected_seed_paths_exhaustive"] is False
    assert all(
        row["slice"]["register_state_propagated"] is (
            row["slice"]["seed_register_count"] > 0
        )
        for row in budget_followups["stateful_slices"]
    )
    assert third_hop["global_writer_census_complete"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["ownership_lifecycle_verified"] is False
    assert report["limits"]["archive_precedence_verified"] is False
    assert report["limits"]["emulator_tested"] is False
    assert edge_context["edge_count"] == 96
    assert edge_context["unique_target_count"] == 58
    assert edge_context["sliced_target_count"] == 58
    assert edge_context["priority_edge_count"] == 8
    assert edge_context["priority_targets"] == ["0x116b7c4", "0x116d420"]
    assert edge_context["priority_anchor_sweep_paths"] == ["0x116b8b0", "0x116b934"]
    assert len(edge_context["priority_edges"]) == 8
    assert edge_context["register_state_propagated"] is True
    assert edge_context["edge_state_variant_count"] >= edge_context["edge_count"]
    assert edge_context["state_capture_missing_edge_count"] == 0
    assert edge_context["stateful_slice_count"] > 0
    assert edge_context["stateful_slice_complete_count"] <= edge_context["stateful_slice_count"]
    assert edge_context["stateful_window_slices_complete"] is (
        edge_context["stateful_slice_complete_count"] == edge_context["stateful_slice_count"]
        and edge_context["stateful_invalid_target_count"] == 0
    )
    assert edge_context["stateful_direct_table_write_candidate_count"] == len(
        edge_context["stateful_direct_table_write_candidates"]
    )
    assert edge_context["stateful_indexed_table_access_candidate_count"] == len(
        edge_context["stateful_indexed_table_access_candidates"]
    )
    assert edge_context["stateful_memory_loaded_alias_count"] == len(
        edge_context["stateful_memory_loaded_aliases"]
    )
    assert all(len(row["window_sha256"]) == 64
               for row in edge_context["target_slices"])
    assert len(report["pointer_page_budget_stateful_slices"]) == 3
    assert all(row["state_budget"] == 256
               and row["slice"]["reachable_state_count"] <= row["state_budget"]
               and row["slice"]["seed_register_count"] > 0
               for row in report["pointer_page_budget_stateful_slices"])
    assert all(row["register_state_propagated"] is False
               for row in edge_context["target_slices"])
    assert direct["target_page_out_of_window_edge_context"]["context_complete"] is (
        edge_context["context_complete"]
    )
    pointer_budget_slices = report["pointer_page_budget_basic_block_slices"]
    assert len(pointer_budget_slices) == 3
    assert {row["source_reference_site"] for row in pointer_budget_slices} == {
        "0xab42e8", "0xc14000", "0xcd6574",
    }
    assert all(row["original_state_budget_exceeded"] is True
               and row["slice"]["register_state_propagated"] is False
               and row["slice"]["function_extent_verified"] is False
               and row["slice"]["basic_blocks"]
               for row in pointer_budget_slices)
    budget_by_site = {
        row["source_reference_site"]: row["slice"]
        for row in pointer_budget_slices
    }
    assert ("0xab4368", "0xab42f4") in {
        (row["from"], row["target"])
        for row in budget_by_site["0xab42e8"]["loop_backedges"]
    }
    assert ("0xc140d0", "0xc14074") in {
        (row["from"], row["target"])
        for row in budget_by_site["0xc14000"]["loop_backedges"]
    }
    assert ("0xcd6668", "0xcd6584") in {
        (row["from"], row["target"])
        for row in budget_by_site["0xcd6574"]["loop_backedges"]
    }
    assert {
        (row["site"], row["target"])
        for row in budget_by_site["0xc14000"]["call_barriers"]
    } >= {("0xc14060", "0xc16e88")}
    assert {
        (row["site"], row["target"])
        for row in budget_by_site["0xcd6574"]["call_barriers"]
    } >= {("0xcd660c", "0x12f3720")}
    assert direct["complete_target_page_direct_writer_census"] is False
    assert direct["complete_global_writer_census"] is False
    assert "pointer_page_budget_followups_are_bounded_two_windows_only" in (
        direct["global_census_blockers"]
    )
    assert "pointer_page_state_budget_exhausted" in direct["global_census_blockers"]
    assert "pointer_page_state_budget_not_resolved_by_followups" in direct["global_census_blockers"]
    assert "pointer_page_budget_followups_are_bounded_two_windows_only" in (
        direct["global_census_blockers"]
    )
    disassembly = report["target_page_counted_loop_disassembly"]
    assert [row["site"] for row in disassembly] == [
        "0x116bf54", "0x116bfac",
    ]
    assert [row["window_sha256"] for row in disassembly] == [
        "35246d71f911eb9179aaf35adabd7a48c503f39edd46e51940d0ea96cffbd26e",
        "0cb0fe2184caaf35f15df9931b964ee00198761bb6884b83f37d839210d23d12",
    ]
    for row in disassembly:
        assert row["instruction_count"] == 64
        assert 0 < row["decoded_instruction_count"] <= 64
        assert all(len(item["word_le"]) == 8 for item in row["rows"])
        assert sum(not item["decoded"] for item in row["rows"]) == (
            64 - row["decoded_instruction_count"]
        )
        assert any(
            edge["kind"] in {"conditional", "unconditional"}
            for item in row["rows"] for edge in item["edges"]
        )
    read_sites = {
        item["site"]: item
        for row in disassembly for item in row["rows"]
    }
    assert read_sites["0x116bf70"]["mnemonic"] == "ldr"
    assert read_sites["0x116bf70"]["operands"] == "x0, [x8, #0x28]"
    assert read_sites["0x116bfc8"]["mnemonic"] == "ldr"
    assert read_sites["0x116bfc8"]["operands"] == "x0, [x8, #0x28]"
    assert report["static_pointer_cells"]["bss_or_heap_cells_without_relocations_scanned"] is False
    for key, value in report["limits"].items():
        assert value is False, (key, value)

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")

    print(
        "PINNED_FILELOAD_TABLE_POINTER_STATE_MULTI_HOP_PASS",
        "candidate_adrp_refs", cfg["candidate_reference_count"],
        "traced_adrp_refs", cfg["page_reference_count"],
        "sampled_pages", len(cfg["pages_sampled"]),
        "skipped_pages", len(cfg["pages_skipped"]),
        "adrp_refs", cfg["page_reference_count"],
        "direct_accesses", len(cfg["direct_accesses"]),
        "indexed_accesses", len(cfg["indexed_access_candidates"]),
        "branch_path_writes", len(cfg["branch_path_table_writes"]),
        "direct_table_write_sweeps", len(direct["direct_table_write_sweeps"]),
        "direct_sweep_bytes_each", TABLE_END - TABLE_START,
        "target_page_out_of_window_edges", direct["target_page_out_of_window_edge_count"],
        "edge_context_targets", edge_context["sliced_target_count"],
        "priority_edge_count", edge_context["priority_edge_count"],
        "pointer_budget_basic_block_slices", len(pointer_budget_slices),
        "pointer_budget_slices_complete", direct["pointer_page_budget_structure_slices"]["bounded_slices_complete"],
        "second_hop_pointer_edges", second_hop["pointer_page_state_edge_count"],
        "second_hop_unique_seeds", second_hop["unique_seed_count"],
        "second_hop_writes", second_hop["direct_table_write_candidate_count"],
        "second_hop_next_edges", second_hop["next_hop_edge_count"],
        "second_hop_paths_exhaustive", second_hop["selected_seed_paths_exhaustive"],
        "third_hop_pointer_edges", third_hop["pointer_page_state_edge_count"],
        "third_hop_unique_seeds", third_hop["unique_seed_count"],
        "third_hop_parent_incomplete", third_hop["selected_parent_incomplete_slice_count"],
        "third_hop_writes", third_hop["direct_table_write_candidate_count"],
        "third_hop_next_edges", third_hop["next_hop_edge_count"],
        "third_hop_paths_exhaustive", third_hop["selected_seed_paths_exhaustive"],
        "pointer_budget_followup_seeds", budget_followups["selected_seed_count"],
        "pointer_budget_followup_complete", budget_followups["stateful_slice_complete_count"],
        "pointer_budget_followup_writes", budget_followups["direct_table_write_candidate_count"],
        "pointer_budget_followup_reads", budget_followups["direct_table_read_candidate_count"],
        "pointer_budget_followup_next_edges", budget_followups["next_hop_edge_count"],
        "pointer_budget_followup_paths_exhaustive", budget_followups["selected_seed_paths_exhaustive"],
        "global_state_budget_refs", direct["global_state_budget_reference_count"],
        "static_pointer_cells", report["static_pointer_cells"]["candidate_cell_count"],
        "loaded_aliases", len(cfg["memory_loaded_aliases"]),
        "x29_aliases", sum(row["destination_register"] == "x29"
                           for row in cfg["memory_loaded_aliases"]),
        "ambiguous_pointer_loads", len(cfg["ambiguous_pointer_loads"]),
        "unknown_bound_loop_widening_refs", cfg["dynamic_loop_widening_reference_count"],
        "unknown_bound_loop_widenings", cfg["dynamic_loop_widening_count"],
        "copy_back_loop_widenings", len(copy_back_widenings),
        "remaining_state_budget", len(remaining_budget),
        "NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY_CLAIM",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
