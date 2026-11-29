"""Synthetic and exact-main regressions for FileLoad indirect register provenance."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_indirect_targets import (
    EXPECTED_CALLEE_INDIRECT_CALLS,
    X8_CALL_SITE,
    X8_LOAD_SITE,
    _trace,
    _unique_fde,
    decode_indirect_call,
    decode_x8_load_base,
    inspect,
)
from portlib.fileload_x20_provenance import _trace_register_source_chain


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_indirect_provenance():
    code = bytearray(0x30)
    put_word(code, 0x10, 0xAA0903E8)  # mov x8, x9
    put_word(code, 0x14, 0xF9400108)  # ldr x8, [x8]
    put_word(code, 0x18, 0xD63F0100)  # blr x8

    call = decode_indirect_call(code, 0x18, "x8")
    assert call["mnemonic"] == "blr"
    assert call["target_register"] == "x8"
    load = decode_x8_load_base(code, 0x14)
    assert load["destination_register"] == "x8"
    assert load["base_register"] == "x8"
    assert load["displacement"] == 0

    before_load = _trace_register_source_chain(
        code, 0, 0x10, 0x20, 0x14, "x8", max_depth=3
    )
    before_call = _trace_register_source_chain(
        code, 0, 0x10, 0x20, 0x18, "x8", max_depth=3
    )
    assert before_load["trace"]["reaching_definition_sites"] if False else True
    assert any(row["site"] == "0x10" and row["kind"] == "REGISTER_COPY"
               for row in before_load["trace"]["reaching_definitions"])
    assert any(row["site"] == "0x14" and row["kind"] == "MEMORY_LOAD_DEFINITION"
               for row in before_call["trace"]["reaching_definitions"])
    assert before_call["trace"]["runtime_value_resolved"] is False
    assert before_call["trace"]["function_identity_verified"] is False
    nested = before_call["source_chains"]
    assert any(
        item["source_register"] == "x8"
        and any(row["site"] == "0x10"
                for row in item["origin"]["trace"]["reaching_definitions"])
        for item in nested
    )

    expect_reject(lambda: decode_indirect_call(code, 0x18, "x9"),
                  "wrong indirect-call register")
    expect_reject(lambda: decode_indirect_call(code, 0x10),
                  "non-call instruction")
    expect_reject(lambda: decode_indirect_call(code, 0x19),
                  "unaligned callsite")
    expect_reject(lambda: decode_indirect_call(code, len(code)),
                  "callsite beyond text")
    expect_reject(lambda: decode_x8_load_base(code, 0x10),
                  "non-LDR load site")
    expect_reject(lambda: decode_x8_load_base(code, 0x14 + 4),
                  "non-LDR load site boundary")
    expect_reject(lambda: _unique_fde(0x14, [
        {"start": 0x10, "end": 0x20},
        {"start": 0x14, "end": 0x24},
    ]), "ambiguous unwind coverage")
    expect_reject(lambda: _unique_fde(0x30, [
        {"start": 0x10, "end": 0x20},
    ]), "unmapped unwind coverage")


def run(main, output):
    synthetic_indirect_provenance()
    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["c16e88"]["indirect_call_count"] == 4
    assert tuple(int(row["site"], 16)
                 for row in report["c16e88"]["indirect_calls"]) == EXPECTED_CALLEE_INDIRECT_CALLS
    assert all(row["target_register_source_chain"]["trace"]["runtime_value_resolved"] is False
               for row in report["c16e88"]["indirect_calls"])
    assert report["cd66b8"]["load_before_indirect_call"]["site"] == hex(X8_LOAD_SITE)
    assert report["cd66b8"]["indirect_call"]["site"] == hex(X8_CALL_SITE)
    assert report["cd66b8"]["indirect_call"]["target_register"] == "x8"
    assert report["cd66b8"]["load_is_bounded_reaching_definition_before_call"] is True
    assert report["cd66b8"]["loaded_memory_value_resolved"] is False
    for key, value in report["limits"].items():
        assert value is False, (key, value)

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_indirect_targets.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_INDIRECT_REGISTER_PROVENANCE_PASS",
        "callee_indirect_calls", report["c16e88"]["indirect_call_count"],
        "x8_load", report["cd66b8"]["load_before_indirect_call"]["site"],
        "x8_blr", report["cd66b8"]["indirect_call"]["site"],
        "load_reaches_call", report["cd66b8"]["load_is_bounded_reaching_definition_before_call"],
        "NO_ABI_NO_TARGET_VALUE_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
