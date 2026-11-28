"""Synthetic and exact-main regressions for all FileLoad direct-BL callers."""
import argparse
import json
import struct
from collections import Counter
from pathlib import Path

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_callers import (
    CALL_TARGET, CALLER_REGISTERS, EXPECTED_DIRECT_BL_COUNT,
    inspect, map_caller_fdes, trace_caller_registers,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_bl(site, target):
    delta = target - site
    if delta & 3:
        raise ValueError("Branch target must be word aligned")
    immediate = delta >> 2
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("Branch target is outside AArch64 BL range")
    return 0x94000000 | (immediate & 0x03FFFFFF)


def encode_bcond(site, target, condition=0):
    delta = target - site
    if delta & 3:
        raise ValueError("Conditional branch target must be word aligned")
    immediate = delta >> 2
    if not -(1 << 18) <= immediate < (1 << 18):
        raise ValueError("Conditional branch target is outside AArch64 B.cond range")
    return 0x54000000 | ((immediate & 0x7FFFF) << 5) | condition


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_fde_mapping():
    callers = [
        {"site": "0x10", "kind": "BL", "target": "0x80", "word_le": "00000094"},
        {"site": "0x30", "kind": "BL", "target": "0x80", "word_le": "00000094"},
        {"site": "0x50", "kind": "BL", "target": "0x80", "word_le": "00000094"},
    ]
    fdes = [
        {"start": 0x00, "end": 0x20, "fde_offset": 1, "cie_offset": 0, "fde_sha256": "a"},
        {"start": 0x20, "end": 0x40, "fde_offset": 2, "cie_offset": 0, "fde_sha256": "b"},
        {"start": 0x28, "end": 0x38, "fde_offset": 3, "cie_offset": 0, "fde_sha256": "c"},
    ]
    mapped = map_caller_fdes(callers, fdes)
    assert [row["mapping_status"] for row in mapped] == [
        "UNIQUE_FDE_COVERAGE", "AMBIGUOUS", "UNMAPPED"
    ]
    assert mapped[0]["fde_coverage"]["range_is_unwind_coverage_not_function_identity"] is True
    assert mapped[1]["matching_fde_count"] == 2
    assert mapped[2]["matching_fde_count"] == 0
    expect_reject(
        lambda: map_caller_fdes([{"site": "0x11", "kind": "BL"}], fdes),
        "unaligned direct-BL site",
    )


def synthetic_register_sources():
    code = bytearray(0x100)
    put_word(code, 0x40, 0xAA0103E0)  # MOV X0, X1
    put_word(code, 0x44, 0xAA0203E1)  # MOV X1, X2
    put_word(code, 0x48, 0xAA0303E8)  # MOV X8, X3
    put_word(code, 0x4C, encode_bl(0x4C, 0x80))
    fde = {"start": 0x40, "end": 0x50}
    result = trace_caller_registers(code, 0, 0x4C, fde)
    assert set(result["registers"]) == set(CALLER_REGISTERS)
    expected = {"x0": "0x40", "x1": "0x44", "x8": "0x48"}
    for register, site in expected.items():
        row = result["registers"][register]
        trace = row["source_chain"]["trace"]
        assert trace["reaching_definitions"][0]["site"] == site
        assert row["summary"]["runtime_register_value_resolved"] is False
        assert row["summary"]["window_sha256"]
    assert result["query_is_before_bl_execution"] is True
    assert result["callee_saved_register_abi_assumed"] is False


def synthetic_opaque_call_and_branch_gaps():
    code = bytearray(0x100)
    put_word(code, 0x40, 0xD63F0120)  # BLR X9; opaque call clobber
    put_word(code, 0x44, 0xAA0203E1)  # MOV X1, X2
    put_word(code, 0x48, 0xAA0303E8)  # MOV X8, X3
    put_word(code, 0x4C, encode_bl(0x4C, 0x80))
    fde = {"start": 0x40, "end": 0x50}
    result = trace_caller_registers(code, 0, 0x4C, fde)
    x0 = result["registers"]["x0"]["summary"]
    assert x0["call_barrier_sites"] == ["0x40"]
    assert "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION" in (
        x0["reaching_definition_kinds"]
    )

    branch = bytearray(0x100)
    put_word(branch, 0x40, encode_bcond(0x40, 0x80))
    put_word(branch, 0x44, 0xAA0103E0)  # fallthrough still reaches query
    put_word(branch, 0x48, 0xAA0203E1)
    put_word(branch, 0x4C, encode_bl(0x4C, 0x80))
    branched = trace_caller_registers(branch, 0, 0x4C, fde)
    x0_branch = branched["registers"]["x0"]["summary"]
    assert x0_branch["out_of_window_edges"] == [
        {"site": "0x40", "target": "0x80", "kind": "CONDITIONAL"}
    ]
    assert x0_branch["window_cfg_complete"] is False


def synthetic_rejections():
    code = bytearray(0x100)
    put_word(code, 0x40, 0xAA0103E0)
    put_word(code, 0x4C, encode_bl(0x4C, 0x80))
    fde = {"start": 0x40, "end": 0x50}
    expect_reject(
        lambda: trace_caller_registers(code, 0, 0x4D, fde),
        "unaligned caller BL",
    )
    expect_reject(
        lambda: trace_caller_registers(code, 0, 0x50, fde),
        "callsite at FDE end",
    )
    expect_reject(
        lambda: trace_caller_registers(code, 0, 0x4C, {"start": 0x40, "end": 0x48}),
        "FDE not covering full callsite",
    )
    expect_reject(
        lambda: trace_caller_registers(code, 0, 0x4C, {"start": 0x40, "end": 0x104}),
        "FDE beyond text",
    )


def run(main, output):
    synthetic_fde_mapping()
    synthetic_register_sources()
    synthetic_opaque_call_and_branch_gaps()
    synthetic_rejections()

    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["call_target"] == hex(CALL_TARGET)
    assert report["direct_bl_inbound_count"] == EXPECTED_DIRECT_BL_COUNT == 26
    assert len(report["caller_contexts"]) == 26
    assert report["summary"]["unique_fde_count"] == 26
    assert report["summary"]["unmapped_count"] == 0
    assert report["summary"]["ambiguous_count"] == 0
    assert report["summary"]["bounded_register_trace_count"] == 26
    assert report["summary"]["decoded_callsite_cfi_count"] == 26
    assert report["summary"]["all_direct_bl_candidates_have_unique_fde"] is True
    assert report["summary"]["all_unique_fde_candidates_traced"] is True
    expected_statuses = {
        "x0": Counter({
            "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW": 19,
            "OPAQUE_CALL_BARRIER_REACHES_QUERY": 7,
        }),
        "x1": Counter({"UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW": 26}),
        "x8": Counter({"OPAQUE_CALL_BARRIER_REACHES_QUERY": 26}),
    }
    for register, expected in expected_statuses.items():
        actual = Counter(
            row["register_context"]["registers"][register]["summary"]["status"]
            for row in report["caller_contexts"]
        )
        assert actual == expected
        assert sum(
            len(row["register_context"]["registers"][register]["summary"]["decode_gaps"])
            for row in report["caller_contexts"]
        ) == 0
        assert sum(
            len(row["register_context"]["registers"][register]["summary"]["out_of_window_edges"])
            for row in report["caller_contexts"]
        ) == 1
    x1_kinds = Counter(
        kind
        for row in report["caller_contexts"]
        for kind in row["register_context"]["registers"]["x1"]["summary"]["reaching_definition_kinds"]
    )
    assert x1_kinds == Counter({
        "REGISTER_COPY": 19,
        "IMMEDIATE_COPY_VALUE_REQUIRES_ARCHITECTURAL_DECODE": 5,
        "MEMORY_LOAD_DEFINITION": 2,
    })
    assert Counter(
        row["callsite_cfi"]["cfa"]["offset"] for row in report["caller_contexts"]
    ) == Counter({32: 17, 48: 8, 144: 1})
    for row in report["caller_contexts"]:
        if row["mapping_status"] == "UNIQUE_FDE_COVERAGE":
            assert row["fde_coverage"]["range_is_unwind_coverage_not_function_identity"] is True
            if row["trace_status"] == "TRACED_BOUNDED":
                assert set(row["register_context"]["registers"]) == set(CALLER_REGISTERS)
                assert row["register_context"]["callee_saved_register_abi_assumed"] is False
            assert row["callsite_cfi"]["function_identity_verified"] is False
            assert row["callsite_cfi"]["status"] == "DECODED_CFI_STATE"
            assert row["callsite_cfi"]["fde_start"] == row["fde_coverage"]["start"]
            assert row["callsite_cfi"]["fde_end_exclusive"] == row["fde_coverage"]["end_exclusive"]
        else:
            assert row["trace_status"] == "NOT_TRACED_NO_UNIQUE_FDE"
    assert report["scope"]["direct_branch_inventory_is_aligned_word_scan_not_reachability"] is True
    assert report["scope"]["callee_saved_register_abi_assumed"] is False
    for key in (
        "caller_reachability_verified", "argument_semantics_verified",
        "native_consumer_abi_verified", "ownership_lifecycle_verified",
        "lock_unlock_semantics_verified", "async_completion_verified",
        "rollback_unbind_destructor_verified", "archive_precedence_verified",
        "uzuy_runtime_tested", "native_hook_added",
    ):
        assert report["limits"][key] is False

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_callers.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_CALLER_CONTEXTS_PASS",
        "direct_bl", report["direct_bl_inbound_count"],
        "unique_fde", report["summary"]["unique_fde_count"],
        "unmapped", report["summary"]["unmapped_count"],
        "ambiguous", report["summary"]["ambiguous_count"],
        "traced", report["summary"]["bounded_register_trace_count"],
        "cfi", report["summary"]["decoded_callsite_cfi_count"],
        "NO_REACHABILITY_NO_FUNCTION_ID_NO_ABI_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
