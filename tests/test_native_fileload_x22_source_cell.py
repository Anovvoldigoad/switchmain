"""Synthetic relocation/boundary regressions and pinned-main X22 cell probe."""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from portlib.native_fileload_x22_source_cell import (
    SOURCE_ADRP_PC,
    SOURCE_CELL,
    SOURCE_REGISTER,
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
    synthetic_cell_probe()

    report = inspect(main.read_bytes())
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["source"]["computed_cell"] == "0x2143488"
    assert report["cell"]["address"] == "0x2143488"
    assert report["cell"]["region"] not in (
        "outside_main_image", "crosses_image_region_boundary"
    )
    raw = bytes.fromhex(report["cell"]["raw_bytes_hex"])
    assert len(raw) == 8
    assert hashlib.sha256(raw).hexdigest() == report["cell"]["raw_bytes_sha256"]
    assert report["limits"]["runtime_relocated_value_verified"] is False
    assert report["limits"]["object_identity_verified"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["ownership_lifecycle_verified"] is False
    assert report["limits"]["uzuy_runtime_tested"] is False

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_x22_source_cell.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    addends = ",".join(report["cell"]["relocation_addends"]) or "none"
    print(
        "PINNED_FILELOAD_X22_SOURCE_CELL_PASS",
        "cell", report["cell"]["address"],
        "region", report["cell"]["region"],
        "raw", report["cell"]["raw_u64"],
        "bytes", report["cell"]["raw_bytes_hex"],
        "relocation", report["cell"]["relocation_status"],
        "addends", addends,
        "raw_matches_registration_base",
        report["cell"]["raw_value_matches_registration_record_base_candidate"],
        "relocation_matches_registration_base",
        report["cell"]["relocation_addend_matches_registration_record_base_candidate"],
        "NO_RUNTIME_VALUE_NO_OBJECT_IDENTITY_NO_ABI_NO_OWNER_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
