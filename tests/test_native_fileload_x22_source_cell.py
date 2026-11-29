"""Synthetic relocation/boundary regressions and pinned-main X22/X20 probe."""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from portlib.native_fileload_x22_source_cell import (
    SOURCE_ADRP_PC,
    SOURCE_CELL,
    SOURCE_REGISTER,
    SOURCE_X20_DISPLACEMENT,
    SOURCE_X20_REGISTER,
    decode_ldr64,
    derive_field_cell,
    derive_source_cell,
    inspect,
    probe_cell,
)
from portlib.native_cpk_graph import MAIN_SHA256


def encode_adrp(pc, register, page):
    delta = (page - (pc & ~0xFFF)) // 0x1000
    if delta < -(1 << 20) or delta >= (1 << 20):
        raise ValueError("ADRP page delta out of range")
    immediate = delta & 0x1FFFFF
    return (
        0x90000000
        | ((immediate & 3) << 29)
        | ((immediate >> 2) << 5)
        | register
    )


def encode_ldr64(target, base, displacement):
    if displacement < 0 or displacement % 8 or displacement // 8 > 0xFFF:
        raise ValueError("Invalid unsigned LDR displacement")
    return (
        0xF9400000
        | ((displacement // 8) << 10)
        | (base << 5)
        | target
    )


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_address_decode():
    adrp = encode_adrp(SOURCE_ADRP_PC, SOURCE_REGISTER, 0x2143000)
    ldr = encode_ldr64(SOURCE_REGISTER, SOURCE_REGISTER, 0x488)
    assert derive_source_cell(SOURCE_ADRP_PC, adrp, ldr) == SOURCE_CELL

    expect_reject(
        lambda: derive_source_cell(
            SOURCE_ADRP_PC,
            encode_adrp(SOURCE_ADRP_PC, 21, 0x2143000),
            encode_ldr64(22, 21, 0x488),
        ),
        "wrong ADRP/LDR base register",
    )
    expect_reject(
        lambda: derive_source_cell(
            SOURCE_ADRP_PC,
            adrp,
            encode_ldr64(21, 22, 0x488),
        ),
        "wrong LDR destination register",
    )
    expect_reject(
        lambda: derive_source_cell(
            SOURCE_ADRP_PC,
            adrp,
            0xB9400000 | ((0x488 // 4) << 10) | (22 << 5) | 22,
        ),
        "32-bit LDR opcode",
    )
    expect_reject(
        lambda: derive_source_cell(SOURCE_ADRP_PC + 2, adrp, ldr),
        "unaligned ADRP site",
    )


def synthetic_x20_load_decode():
    word = encode_ldr64(
        SOURCE_X20_REGISTER, SOURCE_REGISTER, SOURCE_X20_DISPLACEMENT
    )
    assert decode_ldr64(word) == (
        SOURCE_X20_REGISTER, SOURCE_REGISTER, SOURCE_X20_DISPLACEMENT
    )
    expect_reject(
        lambda: decode_ldr64(
            0xB9400000 | ((SOURCE_X20_DISPLACEMENT // 4) << 10)
            | (SOURCE_REGISTER << 5) | SOURCE_X20_REGISTER
        ),
        "32-bit X20 load",
    )
    expect_reject(
        lambda: decode_ldr64(0xFFFFFFFF),
        "invalid LDR opcode",
    )
    expect_reject(
        lambda: derive_field_cell(0x21A5710, 0x6DA9),
        "unaligned derived field",
    )
    expect_reject(
        lambda: derive_field_cell(-8, 8),
        "negative link-time addend",
    )
    expect_reject(
        lambda: derive_field_cell(0xFFFFFFFFFFFFFFFF, 8),
        "64-bit address overflow",
    )
    assert derive_field_cell(0x21A5710, 0x6DA8) == 0x21AC4B8


def synthetic_cell_probe():
    regions = [("data", 0, 0x100)]
    memory = bytearray(0x100)
    struct.pack_into("<Q", memory, 0x20, 0x80)
    plain = probe_cell(memory, {}, 0x20, regions)
    assert plain["region"] == "data"
    assert plain["raw_u64"] == "0x80"
    assert plain["relocation_status"] == "none"

    relocated = bytearray(0x100)
    struct.pack_into("<Q", relocated, 0x20, 0x2161230)
    struct.pack_into("<QQq", relocated, 0x80, 0x20, 1027, 0x2161230)
    tags = {7: 0x80, 8: 24, 9: 24}
    row = probe_cell(relocated, tags, 0x20, regions)
    assert row["relocation_status"] == "one_record"
    assert len(row["relocations"]) == 1
    assert row["relocations"][0]["type_name"] == "R_AARCH64_RELATIVE"
    assert row["relocations"][0]["symbol_index"] == 0
    assert row["relocations"][0]["addend"] == 0x2161230

    ambiguous = bytearray(0xC0)
    struct.pack_into("<Q", ambiguous, 0x20, 0)
    struct.pack_into("<QQq", ambiguous, 0x80, 0x20, 1027, 0x2161230)
    struct.pack_into("<QQq", ambiguous, 0x98, 0x20, 1027, 0x2161230)
    row = probe_cell(ambiguous, {7: 0x80, 8: 48, 9: 24}, 0x20,
                     [("data", 0, 0xC0)])
    assert row["relocation_status"] == "ambiguous_multiple_records"
    assert len(row["relocations"]) == 2

    expect_reject(
        lambda: probe_cell(memory, {}, 0x21, regions),
        "unaligned pointer cell",
    )
    end_cell = probe_cell(memory, {}, 0xF8, regions)
    assert end_cell["region"] == "data"
    assert end_cell["raw_u64"] == "0x0"
    expect_reject(
        lambda: probe_cell(memory, {}, 0xF9, regions),
        "cell crossing exclusive image end",
    )
    expect_reject(
        lambda: probe_cell(memory, {7: 0x80}, 0x20, regions),
        "incomplete DT_RELA pair",
    )
    expect_reject(
        lambda: probe_cell(memory, {23: 0x80}, 0x20, regions),
        "incomplete DT_JMPREL pair",
    )


def run(main, output):
    synthetic_address_decode()
    synthetic_x20_load_decode()
    synthetic_cell_probe()

    report = inspect(main.read_bytes())
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_x22_source_cell.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["source"]["computed_cell"] == "0x2143488"
    assert report["x22_source_cell"]["address"] == "0x2143488"
    assert report["x22_source_cell"]["region"] == "data"
    assert report["x22_source_cell"]["raw_bytes_hex"] == "0000000000000000"
    assert report["x22_source_cell"]["raw_bytes_sha256"] == (
        "af5570f5a1810b7af78caf4bc70a660f0df51e42baf91d4de5b2328de0e83dfc"
    )
    assert report["x22_source_cell"]["relocation_status"] == "one_record"
    source_relocation = report["x22_source_cell"]["relocations"][0]
    assert source_relocation["type_name"] == "R_AARCH64_RELATIVE"
    assert source_relocation["symbol_index"] == 0
    assert source_relocation["addend"] == 0x21A5710
    assert report["x20_derived_field"]["derived_link_time_cell"] == "0x21ac4b8"
    assert report["x20_derived_field"]["cell"]["region"] == "bss"
    assert report["x20_derived_field"]["cell"]["raw_bytes_hex"] == "0000000000000000"
    assert report["x20_derived_field"]["cell"]["relocation_status"] == "none"
    census = report["bss_field_access_census"]
    assert census["target_cell"] == "0x21ac4b8"
    assert census["cross_page_pointer_aliasing_enabled"] is True
    assert census["cross_page_provenance_scan_complete"] is False
    assert census["field_page_direct_scan_complete"] is True
    assert census["selected_page_cfg_complete"] is False
    cross_scan = census["cross_page_provenance_scan"]
    assert cross_scan["cross_page_pointer_aliasing_enabled"] is True
    assert cross_scan["reference_budget"] == 32768
    assert cross_scan["per_page_reference_budget"] == 4096
    assert cross_scan["pointer_alias_trace_complete"] is False
    field_scan = census["field_page_direct_scan"]
    assert field_scan["reference_budget"] == 32768
    assert field_scan["per_page_reference_budget"] == 4096
    source_page_sample = next(
        row for row in cross_scan["pages_sampled"]
        if row["page"] == "0x2143000"
    )
    assert source_page_sample["selected_reference_count"] == 4096
    assert source_page_sample["forced_reference_count"] == 1
    assert source_page_sample["required_reference_sites"] == [{
        "site": "0x45b684", "destination_register": "x22"
    }]
    assert report["pinned_x20_read_reproduced"] is True
    assert "0x45b690" in census["direct_read_sites"]
    assert any(
        row["value"] == 0x21A5710
        and row["source"].endswith("R_AARCH64_RELATIVE")
        for row in census["x22_source_pointer_cell_entries"]
    )
    assert "0x45b690" in census["direct_read_sites"]
    assert census["complete_global_writer_census"] is False
    assert report["limits"]["runtime_relocated_value_verified"] is False
    assert report["limits"]["object_identity_verified"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["ownership_lifecycle_verified"] is False
    assert report["limits"]["uzuy_runtime_tested"] is False

    derived = report["x20_derived_field"]["cell"]
    census = report["bss_field_access_census"]
    addends = ",".join(derived["relocation_addends"]) or "none"
    print(
        "PINNED_FILELOAD_X22_X20_BSS_FIELD_TRACE_PASS",
        "x22_cell", report["x22_source_cell"]["address"],
        "x22_region", report["x22_source_cell"]["region"],
        "x22_raw", report["x22_source_cell"]["raw_u64"],
        "x22_rela_addend", report["x20_derived_field"]["link_time_base_addend"],
        "x22_addend_region", report["x20_derived_field"]["link_time_base_addend_region"],
        "x20_cell", report["x20_derived_field"]["derived_link_time_cell"],
        "x20_region", derived["region"],
        "x20_raw", derived["raw_u64"],
        "x20_bytes", derived["raw_bytes_hex"],
        "x20_relocation", derived["relocation_status"],
        "x20_addends", addends,
        "field_reads", census["direct_read_count"],
        "field_writes", census["direct_write_count"],
        "field_read_sites", ",".join(census["direct_read_sites"]),
        "field_write_sites", ",".join(census["direct_write_sites"]),
        "cross_page_trace_complete", census["cross_page_provenance_scan_complete"],
        "field_page_scan_complete", census["field_page_direct_scan_complete"],
        "NO_GLOBAL_WRITER_CENSUS_NO_RUNTIME_VALUE_NO_OBJECT_IDENTITY_NO_ABI_NO_OWNER_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
