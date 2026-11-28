"""Synthetic dispatch regressions and pinned-main FileLoad BR X2 trace."""
import argparse
import json
import struct
from pathlib import Path

from portlib.fileload_x20_provenance import _trace_register_source_chain
from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_br_x2_source import (
    DISPATCH_BRANCH_PC, DISPATCH_COVERAGE_END,
    HELPER_CALL_TARGET, decode_dispatch_pair, inspect,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_ldr_x2_x8(displacement=0x58):
    if displacement < 0 or displacement % 8 or displacement // 8 > 0xFFF:
        raise ValueError("Invalid LDR displacement")
    return 0xF9400000 | ((displacement // 8) << 10) | (8 << 5) | 2


def encode_br(register=2):
    return 0xD61F0000 | (register << 5)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_dispatch_pair():
    code = bytearray(0x30)
    put_word(code, 0x00, 0xAA0103E8)  # MOV X8, X1
    put_word(code, 0x04, encode_ldr_x2_x8())
    put_word(code, 0x08, encode_br())
    pair = decode_dispatch_pair(code, 0x04, 0x08)
    assert pair["base_register"] == "x8"
    assert pair["target_register"] == "x2"
    assert pair["displacement"] == "0x58"
    assert pair["access_size_bytes"] == 8
    assert pair["loaded_target_value_resolved"] is False
    trace = _trace_register_source_chain(code, 0, 0, 0x0C, 0x08, "x2", max_depth=2)
    target_load = [row for row in trace["trace"]["reaching_definitions"]
                   if row.get("site") == "0x4"]
    assert len(target_load) == 1
    assert target_load[0]["kind"] == "MEMORY_LOAD_DEFINITION"
    assert target_load[0]["memory_operands"][0]["base"] == "x8"
    x8 = next(row["origin"] for row in trace["source_chains"]
              if row["definition_site"] == "0x4" and row["source_register"] == "x8")
    assert x8["trace"]["reaching_definitions"][0]["site"] == "0x0"
    assert x8["trace"]["register_value_resolved"] is False


def synthetic_opaque_call_barrier():
    code = bytearray(0x30)
    put_word(code, 0x00, 0xAA0103E8)  # MOV X8, X1
    put_word(code, 0x04, 0xD63F0120)  # BLR X9
    put_word(code, 0x08, encode_ldr_x2_x8())
    put_word(code, 0x0C, encode_br())
    trace = _trace_register_source_chain(code, 0, 0, 0x10, 0x0C, "x2", max_depth=2)
    x8 = next(row["origin"] for row in trace["source_chains"]
              if row["definition_site"] == "0x8" and row["source_register"] == "x8")
    assert x8["trace"]["call_barrier_sites"] == ["0x4"]
    assert x8["trace"]["reaching_definitions"][0]["kind"] == (
        "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION"
    )
    assert x8["trace"]["register_value_resolved"] is False


def synthetic_rejections():
    code = bytearray(0x20)
    put_word(code, 0x00, 0xAA0103E8)
    put_word(code, 0x04, encode_ldr_x2_x8())
    put_word(code, 0x08, encode_br())
    expect_reject(lambda: decode_dispatch_pair(code, 0x05, 0x08), "unaligned LDR site")
    expect_reject(lambda: decode_dispatch_pair(code, 0x04, 0x20), "branch outside text")
    wrong_offset = bytearray(code)
    put_word(wrong_offset, 0x04, encode_ldr_x2_x8(0x50))
    expect_reject(lambda: decode_dispatch_pair(wrong_offset, 0x04, 0x08),
                  "wrong memory displacement")
    wrong_base = bytearray(code)
    put_word(wrong_base, 0x04, 0xF9400000 | ((0x58 // 8) << 10) | (9 << 5) | 2)
    expect_reject(lambda: decode_dispatch_pair(wrong_base, 0x04, 0x08),
                  "wrong memory base register")
    wrong_width = bytearray(code)
    put_word(wrong_width, 0x04, 0xB9400000 | ((0x58 // 4) << 10) | (8 << 5) | 2)
    expect_reject(lambda: decode_dispatch_pair(wrong_width, 0x04, 0x08),
                  "32-bit W2 load")
    wrong_target = bytearray(code)
    put_word(wrong_target, 0x08, encode_br(3))
    expect_reject(lambda: decode_dispatch_pair(wrong_target, 0x04, 0x08),
                  "wrong BR register")
    expect_reject(lambda: decode_dispatch_pair(code, 0x04, 0x08, displacement=-8),
                  "negative displacement")


def run(main, output):
    synthetic_dispatch_pair()
    synthetic_opaque_call_barrier()
    synthetic_rejections()
    raw = main.read_bytes()
    report = inspect(raw)
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_br_x2_source.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    dispatch = report["dispatch"]
    assert dispatch["load_site"] == "0x116b3c4"
    assert dispatch["load_word_le"] == "022d40f9"
    assert dispatch["load_operands"] == "x2, [x8, #0x58]"
    assert dispatch["branch_site"] == hex(DISPATCH_BRANCH_PC) == "0x116b3d0"
    assert dispatch["branch_word_le"] == "40001fd6"
    assert dispatch["branch_operands"] == "x2"
    assert dispatch["base_register"] == "x8"
    assert dispatch["target_register"] == "x2"
    assert dispatch["displacement"] == "0x58"
    assert dispatch["access_size_bytes"] == 8
    assert report["scope"]["coverage_start"] == hex(HELPER_CALL_TARGET)
    assert report["scope"]["coverage_end_exclusive"] == hex(DISPATCH_COVERAGE_END)
    assert report["scope"]["coverage_start_is_function_entry"] is False
    assert report["scope"]["callee_saved_register_abi_assumed"] is False
    assert report["scope"]["loaded_memory_values_resolved"] is False
    x8 = report["x8_address_base_source"]["trace"]
    assert x8["register"] == "x8"
    assert x8["query_pc"] == dispatch["load_site"]
    assert x8["window_start"] == hex(HELPER_CALL_TARGET)
    assert x8["status"] == "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    assert x8["window_cfg_complete"] is False
    x8_defs = x8["reaching_definitions"]
    assert len(x8_defs) == 1
    assert x8_defs[0]["site"] == "0x116b3bc"
    assert x8_defs[0]["word_le"] == "080040f9"
    assert x8_defs[0]["operands"] == "x8, [x0]"
    assert x8_defs[0]["memory_operands"][0]["base"] == "x0"
    x0_trace = report["x8_address_base_source"]["source_chains"][0]["origin"]["trace"]
    assert x0_trace["status"] == "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    assert x0_trace["reaching_definitions"][0]["site"] == "0x116b3b0"
    assert x0_trace["reaching_definitions"][0]["operands"] == "#0x116b82c"
    assert x8["call_barrier_sites"] == ["0x116b39c", "0x116b3a4", "0x116b3b0"]
    edges = report["bounded_dispatch_register_trace"]["trace"]["out_of_window_edges"]
    assert [(edge["site"], edge["target"]) for edge in edges] == [
        ("0x116b3b4", "0x116b3d4"),
        ("0x116b3b8", "0x116b3e0"),
    ]
    for key in ("br_x2_target_resolved", "native_consumer_abi_verified",
                "ownership_lifecycle_verified", "archive_precedence_verified",
                "uzuy_runtime_tested", "native_hook_added"):
        assert report["limits"][key] is False
    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")
    sites = [row.get("site", "unknown") for row in x8["reaching_definitions"]]
    print("PINNED_FILELOAD_BR_X2_SOURCE_PASS",
          "load", dispatch["load_site"], "branch", dispatch["branch_site"],
          "x8_status", x8["status"], "x8_defs", ",".join(sites) or "none",
          "x8_cfg_complete", report["scope"]["x8_trace_cfg_complete_within_window"],
          "NO_BR_TARGET_NO_ABI_NO_OWNER_NO_LIFECYCLE_NO_ARCHIVE_PRECEDENCE_NO_UZUY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
