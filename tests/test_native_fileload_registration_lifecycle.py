"""Synthetic bounds tests plus exact original-main registration lifecycle trace."""
import argparse
import json
import struct
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_registration_lifecycle import (
    decode_plt_thunk,
    inspect,
    read_c_string,
    _one_relative_target,
    require_direct_branch,
    trace_bounded_window,
    _classify_record_extent,
    _signed_divide_by_24_magic,
    MAGIC_DIVISOR_24,
)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def put_word(data, offset, word):
    struct.pack_into("<I", data, offset, word)


def encode_bl(site, target):
    delta = target - site
    if (delta & 3) or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError("Synthetic BL target is out of range")
    return 0x94000000 | ((delta >> 2) & 0x03FFFFFF)


def synthetic_capacity_math():
    assert MAGIC_DIVISOR_24 == 0x2AAAAAAAAAAAAAAB
    for value in (
        -(1 << 63), -1000, -49, -48, -47, -25, -24, -23, -1,
        0, 1, 23, 24, 25, 47, 48, 49, 1000, (1 << 63) - 1,
    ):
        expected = (abs(value) // 24) * (-1 if value < 0 else 1)
        assert _signed_divide_by_24_magic(value) == expected
    for value in (-(1 << 63) - 1, 1 << 63, True, 1.5, None):
        expect_reject(lambda value=value: _signed_divide_by_24_magic(value),
                      "out-of-domain divide-by-24 input")


def synthetic_record_extent():
    fields = [
        {"site": "0x304", "register": "x8", "offset": 0, "width": 8},
        {"site": "0x304", "register": "x1", "offset": 8, "width": 8},
        {"site": "0x308", "register": "x2", "offset": 16, "width": 8},
    ]
    split = _classify_record_extent(
        0x1000, 24, fields,
        [("data", 0x1000, 0x1004), ("bss", 0x1004, 0x1100)],
    )
    assert split["image_region"] == "crosses_image_region_boundary"
    assert split["region_spans"] == [
        {"region": "data", "start": "0x1000", "end_exclusive": "0x1004", "bytes": 4},
        {"region": "bss", "start": "0x1004", "end_exclusive": "0x1018", "bytes": 20},
    ]
    assert [row["image_region"] for row in split["field_writes"]] == [
        "crosses_image_region_boundary", "bss", "bss"
    ]
    assert split["fields_cover_record_exactly"] is True
    assert split["runtime_pointer_value_verified"] is False

    in_data = _classify_record_extent(
        0x1010, 24, fields,
        [("data", 0x1000, 0x1100), ("bss", 0x1100, 0x1200)],
    )
    assert in_data["image_region"] == "data"
    in_bss = _classify_record_extent(
        0x1100, 24, fields,
        [("data", 0x1000, 0x1100), ("bss", 0x1100, 0x1200)],
    )
    assert in_bss["image_region"] == "bss"

    expect_reject(
        lambda: _classify_record_extent(
            0x1000, 24, fields,
            [("data", 0x1000, 0x1004), ("bss", 0x1008, 0x1100)],
        ), "record image gap",
    )
    expect_reject(
        lambda: _classify_record_extent(
            0x10F0, 24, fields,
            [("data", 0x1000, 0x1100), ("bss", 0x1100, 0x1104)],
        ), "record past mapped image",
    )
    expect_reject(
        lambda: _classify_record_extent(
            0x1000, 24,
            [fields[0], {**fields[1], "offset": 16}, fields[2]],
            [("data", 0x1000, 0x1004), ("bss", 0x1004, 0x1100)],
        ), "record field gap",
    )
    expect_reject(
        lambda: _classify_record_extent(
            0x1000, 24,
            [fields[0], {**fields[1], "offset": 4}, fields[2]],
            [("data", 0x1000, 0x1004), ("bss", 0x1004, 0x1100)],
        ), "record field overlap",
    )
    return {"positive": 3, "negative": 4, "boundary": 1}


def synthetic_regressions():
    synthetic_capacity_math()
    record_extent_cases = synthetic_record_extent()
    assert record_extent_cases == {"positive": 3, "negative": 4, "boundary": 1}
    text = bytearray(0x30)
    put_word(text, 0x10, 0xD503201F)
    put_word(text, 0x14, 0xD65F03C0)
    cfg = trace_bounded_window(bytes(text), 0x10, 0x10)
    assert cfg["reachable_decoded_words"] == 2
    assert cfg["return_sites"] == ["0x14"]
    assert cfg["bounded_window_not_function_extent"] is True
    expect_reject(lambda: trace_bounded_window(bytes(text), 0x12, 0x10),
                  "unaligned window")
    expect_reject(lambda: trace_bounded_window(bytes(text), 0x10, 0),
                  "empty window")
    expect_reject(lambda: trace_bounded_window(bytes(text), 0x10, 0x40),
                  "window beyond text")
    expect_reject(lambda: trace_bounded_window("not bytes", 0x10, 0x10),
                  "non-bytes text")

    # The original four-word AArch64 PLT pattern must be structurally complete.
    plt = struct.pack("<4I", 0xD0007270, 0xF9477E11,
                      0x913BE210, 0xD61F0220)
    decoded = decode_plt_thunk(plt, 0)
    assert decoded["got_slot"] > 0
    bad_plt = bytearray(plt)
    put_word(bad_plt, 12, 0xD65F03C0)
    expect_reject(lambda: decode_plt_thunk(bytes(bad_plt), 0),
                  "PLT without BR X17")
    expect_reject(lambda: decode_plt_thunk(plt, 2),
                  "unaligned PLT")
    expect_reject(lambda: decode_plt_thunk(plt, 4),
                  "PLT beyond text")

    assert _one_relative_target({
        "relocations": [{
            "type_name": "R_AARCH64_RELATIVE",
            "symbol_index": 0,
            "addend": 0x1234,
        }]
    }) == 0x1234
    expect_reject(lambda: _one_relative_target({
        "relocations": [{
            "type_name": "R_AARCH64_JUMP_SLOT",
            "symbol_index": 0,
            "addend": 0x1234,
        }]
    }), "wrong relative relocation type")
    expect_reject(lambda: _one_relative_target({
        "relocations": [
            {"type_name": "R_AARCH64_RELATIVE", "symbol_index": 0, "addend": 1},
            {"type_name": "R_AARCH64_RELATIVE", "symbol_index": 0, "addend": 2},
        ]
    }), "ambiguous relative relocation")

    branch_text = bytearray(0x20)
    put_word(branch_text, 0, encode_bl(0, 0x10))
    require_direct_branch(bytes(branch_text), 0, "BL", 0x10)
    expect_reject(lambda: require_direct_branch(
        bytes(branch_text), 0, "B", 0x10), "wrong branch kind")
    expect_reject(lambda: require_direct_branch(
        bytes(branch_text), 0, "BL", 0x14), "wrong branch target")

    raw = bytearray(b"\x00hello\x00tail")
    assert read_c_string(raw, 1, 1, 7) == b"hello"
    expect_reject(lambda: read_c_string(raw, 1, 1, 6),
                  "missing terminator before region end")
    expect_reject(lambda: read_c_string(raw, 8, 1, 7),
                  "string address outside region")
    expect_reject(lambda: read_c_string(raw, 1, 1, 7, 0),
                  "zero string budget")


def run(main, output):
    synthetic_regressions()
    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256

    helper = report["registration_helper"]
    assert helper["target"] == "0x290"
    assert helper["record_layout"]["stride_bytes"] == 24
    extent = helper["record_layout"]["static_record_extent"]
    assert extent["start"] == "0x2161230"
    assert extent["end_exclusive"] == "0x2161248"
    assert extent["image_region"] == "crosses_image_region_boundary"
    assert extent["region_spans"] == [
        {"region": "data", "start": "0x2161230", "end_exclusive": "0x2161234", "bytes": 4},
        {"region": "bss", "start": "0x2161234", "end_exclusive": "0x2161248", "bytes": 20},
    ]
    assert extent["fields_cover_record_exactly"] is True
    assert extent["field_writes"][0]["image_region"] == "crosses_image_region_boundary"
    assert extent["field_writes"][1]["image_region"] == "bss"
    assert extent["field_writes"][2]["image_region"] == "bss"
    assert extent["runtime_pointer_value_verified"] is False
    assert extent["store_invocation_or_table_population_verified"] is False
    capacity = helper["record_layout"]["capacity_protocol"]
    assert capacity["base_relocation_addend"] == "0x2161230"
    assert capacity["limit_relocation_addend"] == "0x2161230"
    assert capacity["relocation_addends_equal"] is True
    assert capacity["divide_by_24_magic"] == "0x2aaaaaaaaaaaaaab"
    assert capacity["capacity_from_relocation_addend_delta_only"] == 0
    assert capacity["preflight_guard"] == {
        "counter_load_site": "0x2a8",
        "capacity_compare_site": "0x2d0",
        "branch_site": "0x2d4",
        "condition": "unsigned_greater_or_equal",
        "target": "0x30c",
        "failure_value_set_at": "0x294",
        "failure_value_preserved_to_return": True,
        "success_zero_set_at": "0x300",
        "branch_skips_success_zero": True,
        "return_site": "0x30c",
    }
    assert capacity["signed_64_bit_domain_verified"] is True
    assert capacity["divide_instruction_sites"] == [
        "0x2b0", "0x2b8", "0x2bc", "0x2c0", "0x2c4", "0x2c8", "0x2cc"
    ]
    assert capacity["atomic_reservation"]["load_exclusive_site"] == "0x2e0"
    assert capacity["atomic_reservation"]["store_exclusive_site"] == "0x2e8"
    assert capacity["post_reservation_guard"]["target"] == "0x310"
    assert capacity["record_address_formula"] == "base_pointer + reserved_index * 24"
    assert capacity["if_runtime_pointer_values_remain_equal"] == {
        "difference": 0,
        "capacity": 0,
        "preflight_branch_taken_for_any_unsigned_counter": True,
        "atomic_reservation_reached": False,
        "record_stores_reached": False,
    }
    assert capacity["runtime_pointer_values_verified"] is False
    assert capacity["pointer_cell_writer_census_complete"] is False
    assert capacity["actual_registration_invocation_verified"] is False
    assert helper["record_layout"]["field_writes"] == [
        {"site": "0x304", "register": "x8", "offset": 0, "width": 8},
        {"site": "0x304", "register": "x1", "offset": 8, "width": 8},
        {"site": "0x308", "register": "x2", "offset": 0x10, "width": 8},
    ]
    assert helper["argument_candidates"]["field_0_code_pointer"]["target"] == "0x116b888"
    assert helper["argument_candidates"]["field_1_object_pointer"]["value"] == "0x43717e0"
    assert helper["argument_candidates"]["field_2_context_pointer"]["value"] == "0x1eb3000"
    assert helper["record_layout"]["relocated_base_target"] == "0x2161230"
    assert helper["record_layout"]["relocated_limit_target"] == "0x2161230"

    guard = report["guard_protocol"]
    assert guard["acquire_import"]["symbol"] == "__cxa_guard_acquire"
    assert guard["release_import"]["symbol"] == "__cxa_guard_release"
    assert guard["guard_runtime_state_verified"] is False

    cleanup = report["registered_code_pointer_target"]
    assert cleanup["address"] == "0x116b888"
    assert cleanup["window"]["window_bytes"] == 0x100
    assert cleanup["window"]["window_sha256"] == (
        "877fcd30e1fb00f75bf143dfb499419122edb72acf95677b73219ee7f0a809ec"
    )
    assert cleanup["cleanup_observations"]["slot_base"] == "0x4371800"
    assert cleanup["cleanup_observations"]["slot_count"] == 64
    assert cleanup["cleanup_observations"]["per_slot_direct_call"] == "0x116b390"
    assert cleanup["cleanup_observations"]["clear_covered_bytes"] == 0x200
    assert cleanup["cleanup_observations"]["clear_store_offsets"] == [
        "0x1e0", "0x1c0", "0x1a0", "0x180",
        "0x160", "0x140", "0x120", "0x100",
        "0xe0", "0xc0", "0xa0", "0x80",
        "0x60", "0x40", "0x20", "0x0",
    ]

    alternate = report["alternate_tail_import"]
    assert alternate["branch_site"] == "0x116d830"
    assert alternate["plt"] == "0x12f49b0"
    assert alternate["symbol"]["name"] == "_ZN2nn3mem17StandardAllocator4FreeEPv"
    assert alternate["resolved_import_role"] == "nn::mem::StandardAllocator::Free(void*)"
    assert alternate["relocation"]["type_name"] == "R_AARCH64_JUMP_SLOT"
    assert alternate["allocator_receiver_cell"]["address"] == "0x215d2e8"
    assert alternate["allocator_receiver_target"] == "0x4371a00"
    assert alternate["argument_register_flow"]["alternate_path_source"] == "x19"
    assert alternate["argument_register_flow"]["copy_site"] == "0x116d824"
    assert alternate["argument_register_flow"]["copy_encoding"] == "mov x1, x0"
    assert alternate["argument_register_flow"]["argument_value_type_verified"] is False

    error = report["index_error_path"]
    assert error["callsite"] == "0x116b864"
    assert error["target"] == "0x12155a0"
    assert error["literal_address"] == "0x1ae9d22"
    assert error["literal_bytes_hex"]
    assert error["literal_text"] == "BlockManager::GetBlock break\n"
    assert error["target_window"]["window_bytes"] == 0x100

    for key, value in report["limits"].items():
        assert value is False, (key, value)

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_registration_lifecycle.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_REGISTRATION_LIFECYCLE_PASS",
        "helper_stride", helper["record_layout"]["stride_bytes"],
        "cleanup_slots", cleanup["cleanup_observations"]["slot_count"],
        "alternate_symbol", alternate["symbol"]["name"],
        "record_regions", extent["region_spans"][0]["bytes"],
        extent["region_spans"][1]["bytes"],
        "NO_STORE_INVOCATION_NO_DESTRUCTOR_NO_ABI_NO_UZUY_CLAIM",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
