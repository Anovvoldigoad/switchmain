"""Synthetic regressions and exact pinned-main FileLoad X19 argument proof."""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_call_targets import prove_register_preservation
from portlib.native_fileload_dispatch_x19 import inspect


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_bl(site, target):
    delta = target - site
    if (delta & 3) or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError("Synthetic BL target is out of range")
    return 0x94000000 | ((delta >> 2) & 0x03FFFFFF)


def synthetic_register_preservation():
    code = bytearray(0x400)
    put_word(code, 0x00, 0xA9BF4FFE)  # STP X30,X19,[SP,#-0x10]!
    put_word(code, 0x04, 0xAA0003F3)  # MOV X19,X0
    put_word(code, 0x08, encode_bl(0x08, 0x40))
    put_word(code, 0x0C, 0xA8C14FFE)  # LDP X30,X19,[SP],#0x10
    put_word(code, 0x10, 0xD65F03C0)  # RET
    put_word(code, 0x40, 0xD65F03C0)  # nested leaf RET
    good = prove_register_preservation(bytes(code), 0, "x19")
    assert good["preserved"] is True, good
    assert good["reason"] == "STACK_SLOT_RESTORED_ALL_RETURN_PATHS"

    missing_restore = bytearray(code)
    put_word(missing_restore, 0x0C, 0xD65F03C0)  # RET without restoring X19
    bad = prove_register_preservation(bytes(missing_restore), 0, "x19")
    assert bad["preserved"] is False

    indirect = bytearray(code)
    put_word(indirect, 0x08, 0xD63F0120)  # BLR X9 is an unresolved barrier
    blocked = prove_register_preservation(bytes(indirect), 0, "x19")
    assert blocked["preserved"] is False

    out_of_range = prove_register_preservation(bytes(code), 0x1000, "x19")
    assert out_of_range["preserved"] is False
    assert out_of_range["reason"] == "BOUNDED_WINDOW_OUT_OF_RANGE"


def run(main, output):
    synthetic_register_preservation()
    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["instructions"]["0x116b398"]["word_le"] == "f30300aa"
    assert report["instructions"]["0x116b3c0"]["operands"] == "x1, x19"
    assert report["instructions"]["0x116b3d0"]["word_le"] == "40001fd6"
    assert len(report["direct_call_x19_preservation"]) == 3
    assert all(row["proof"]["preserved"] is True
               for row in report["direct_call_x19_preservation"]), (
        report["direct_call_x19_preservation"]
    )
    assert report["second_callee_x20_preservation"]["preserved"] is True
    assert report["argument_sources"]["indirect_branch_x1"]["source_proven"] is True
    assert report["argument_sources"]["indirect_branch_x1"]["source"] == "helper-entry X0"
    assert report["argument_sources"]["third_direct_call_x0"]["preserved_across_second_direct_call"] is True
    assert report["scope"]["callee_windows_are_function_extents"] is False
    assert report["scope"]["platform_or_cross_os_calling_convention_assumed"] is False
    for key, value in report["limits"].items():
        assert value is False, (key, value)

    mutated = bytearray(raw)
    mutated[0] ^= 1
    try:
        inspect(bytes(mutated))
    except ValueError as exc:
        assert "SHA256" in str(exc)
    else:
        raise AssertionError("Accepted a mutated original-main image")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_dispatch_x19.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_DISPATCH_X19_PASS",
        "x19_callees", len(report["direct_call_x19_preservation"]),
        "x1_entry_x0_proven", report["argument_sources"]["indirect_branch_x1"]["source_proven"],
        "x20_second_callee_preserved", report["argument_sources"]["third_direct_call_x0"]["preserved_across_second_direct_call"],
        "NO_BR_TARGET_NO_ABI_NO_OWNER_NO_LIFECYCLE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
