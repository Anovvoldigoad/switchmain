"""Synthetic and exact-main regressions for the FileLoad direct callee."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_call_target import (
    CALLSITE, CALL_TARGET, MAX_FDE_TAIL_BYTES,
    analyze_bounded_callee, inspect,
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


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_positive_and_boundaries():
    code = bytearray(0x80)
    put_word(code, 0x00, encode_bl(0x00, 0x20))
    put_word(code, 0x20, 0xA9BF7BFD)  # STP X29,X30,[SP,#-0x10]!
    put_word(code, 0x24, 0xAA0103E0)  # MOV X0,X1
    put_word(code, 0x28, encode_bl(0x28, 0x60))  # opaque nested call
    put_word(code, 0x2C, 0xAA1F03E0)  # MOV X0,XZR
    put_word(code, 0x30, 0xA8C17BFD)  # LDP X29,X30,[SP],#0x10
    put_word(code, 0x34, 0xD65F03C0)  # RET

    report = analyze_bounded_callee(code, 0x00, 0x20, 0x20, 0x40)
    assert report["callsite"]["branch_kind"] == "BL"
    assert report["callsite"]["target"] == "0x20"
    assert report["fde_coverage"]["tail_start"] == "0x20"
    assert report["fde_coverage"]["fde_range_is_unwind_coverage_not_function_identity"] is True
    assert report["reachable_return_sites"] == ["0x34"]
    assert report["bounded_cfg"]["direct_calls_not_walked"] == [
        {"site": "0x28", "target": "0x60"}
    ]
    assert report["control_flow_complete_within_bounded_tail"] is True
    assert len(report["stack_memory_operands"]) == 2
    assert {row["direction"] for row in report["stack_memory_operands"]} == {"read", "write"}
    x0 = report["architectural_x0_at_returns"][0]["architectural_x0_reaching_definitions"]["trace"]
    assert x0["reaching_definitions"][0]["site"] == "0x2c"
    assert x0["reaching_definitions"][0]["mnemonic"] == "mov"
    assert report["architectural_x0_at_returns"][0]["value_or_return_semantics_resolved"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False

    expect_reject(
        lambda: analyze_bounded_callee(code, 0x00, 0x24, 0x20, 0x40),
        "wrong direct BL target",
    )
    expect_reject(
        lambda: analyze_bounded_callee(code, 0x01, 0x20, 0x20, 0x40),
        "unaligned callsite",
    )
    expect_reject(
        lambda: analyze_bounded_callee(code, 0x00, 0x20, 0x24, 0x40),
        "target outside FDE coverage",
    )
    expect_reject(
        lambda: analyze_bounded_callee(code, 0x00, 0x20, 0x20, 0x84),
        "FDE end outside text",
    )
    expect_reject(
        lambda: analyze_bounded_callee(
            bytearray(MAX_FDE_TAIL_BYTES + 0x40),
            0x00, 0x20, 0x20, 0x20 + MAX_FDE_TAIL_BYTES + 4,
        ),
        "FDE tail exceeds bound",
    )


def synthetic_indirect_call_barrier():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_bl(0x00, 0x20))
    put_word(code, 0x20, 0xD63F0120)  # BLR X9
    put_word(code, 0x24, 0xD65F03C0)  # RET
    report = analyze_bounded_callee(code, 0x00, 0x20, 0x20, 0x30)
    assert report["bounded_cfg"]["unresolved_indirect_call_sites"] == ["0x20"]
    assert report["control_flow_complete_within_bounded_tail"] is False
    x0 = report["architectural_x0_at_returns"][0]["architectural_x0_reaching_definitions"]["trace"]
    assert x0["status"] == "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    assert x0["call_barrier_sites"] == ["0x20"]


def run(main, output):
    synthetic_positive_and_boundaries()
    synthetic_indirect_call_barrier()

    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["analysis"]["callsite"]["address"] == hex(CALLSITE)
    assert report["analysis"]["callsite"]["branch_kind"] == "BL"
    assert report["analysis"]["callsite"]["target"] == hex(CALL_TARGET)
    assert report["analysis"]["call_target"] == hex(CALL_TARGET)
    assert report["callee_fde"]["range_is_unwind_coverage_not_function_identity"] is True
    assert report["analysis"]["fde_coverage"]["function_entry_or_extent_verified"] is False
    assert report["analysis"]["direct_B_BL_inbound_count"] >= 1
    assert any(row["site"] == hex(CALLSITE)
               and row["kind"] == "BL"
               for row in report["analysis"]["direct_B_BL_inbound"])
    assert len(report["analysis"]["architectural_x0_at_returns"]) == len(
        report["analysis"]["reachable_return_sites"]
    )
    assert report["limits"]["callee_function_identity_verified"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["ownership_lifecycle_verified"] is False
    assert report["limits"]["archive_precedence_verified"] is False
    assert report["limits"]["native_hook_added"] is False

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_call_target.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    stack_count = len(report["analysis"]["stack_memory_operands"])
    print(
        "PINNED_FILELOAD_CALL_TARGET_PASS",
        "target", report["analysis"]["call_target"],
        "fde", report["callee_fde"]["start"], report["callee_fde"]["end_exclusive"],
        "reachable", report["analysis"]["bounded_cfg"]["reachable_decoded_words"],
        "returns", len(report["analysis"]["reachable_return_sites"]),
        "direct_calls", len(report["analysis"]["bounded_cfg"]["direct_calls_not_walked"]),
        "stack_ops", stack_count,
        "cfg_complete", report["analysis"]["control_flow_complete_within_bounded_tail"],
        "NO_FUNCTION_ID_NO_ABI_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
