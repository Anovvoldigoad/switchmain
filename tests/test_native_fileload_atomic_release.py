"""Synthetic, exact-main and Unicorn ARM64 regressions for atomic-release evidence."""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X8, UC_ARM64_REG_X9,
    UC_ARM64_REG_X10, UC_ARM64_REG_X11, UC_ARM64_REG_X30,
)
from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_atomic_release import (
    CALL_TARGET, EXPECTED_INSTRUCTIONS, FDE_END, MAIN_BYTES,
    RELEASE_BYTES, inspect, validate_instruction_window,
    validate_parent_fragment,
)
from portlib.nso_profile import segments

OBJECT_BASE = 0x71000000
VTABLE_BASE = OBJECT_BASE + 0x100
DISPATCH_STUB = 0x72000000
RETURN_STUB = 0x73000000
RETURN_PC = FDE_END - 4


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_code_window():
    return b"".join(bytes.fromhex(row[1]) for row in EXPECTED_INSTRUCTIONS)


def emulate_release_fragment(code_window, initial_count, object_base=OBJECT_BASE,
                             dispatch_target=DISPATCH_STUB):
    validate_instruction_window(code_window, CALL_TARGET)
    if type(initial_count) is not int or not 0 <= initial_count <= 0xFFFFFFFF:
        raise ValueError("Initial 32-bit counter is outside the supported range")
    if type(object_base) is not int or object_base <= 0 or (object_base & 0xF):
        raise ValueError("Synthetic object base must be nonzero and 16-byte aligned")
    if type(dispatch_target) is not int or dispatch_target <= 0 or (dispatch_target & 3):
        raise ValueError("Synthetic dispatch target must be nonzero and word aligned")
    code_page, object_page, stub_page = (
        CALL_TARGET & ~0xFFF, object_base & ~0xFFF, dispatch_target & ~0xFFF
    )
    if len({code_page, object_page, stub_page}) != 3:
        raise ValueError("Synthetic code, object and dispatch pages must not overlap")
    page = bytearray(0x1000)
    offset = CALL_TARGET - code_page
    page[offset:offset + len(code_window)] = bytes(code_window)
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(code_page, 0x1000)
    uc.mem_write(code_page, bytes(page))
    uc.mem_map(object_page, 0x1000)
    uc.mem_map(stub_page, 0x1000)
    uc.mem_write(object_base, struct.pack("<Q", VTABLE_BASE))
    uc.mem_write(object_base + 8, struct.pack("<I", initial_count))
    uc.mem_write(VTABLE_BASE + 8, struct.pack("<Q", dispatch_target))
    uc.reg_write(UC_ARM64_REG_X0, object_base)
    uc.reg_write(UC_ARM64_REG_X30, RETURN_STUB)
    state = {"stop_pc": None, "steps": 0, "ldaxr_attempts": 0, "stlxr_attempts": 0, "compare_w8": None}

    def on_code(emulator, address, size, user_data):
        user_data["steps"] += 1
        if address == CALL_TARGET + 0x18:
            user_data["compare_w8"] = emulator.reg_read(UC_ARM64_REG_X8) & 0xFFFFFFFF
        if address == CALL_TARGET + 4:
            user_data["ldaxr_attempts"] += 1
        elif address == CALL_TARGET + 12:
            user_data["stlxr_attempts"] += 1
        if address in (RETURN_PC, dispatch_target):
            user_data["stop_pc"] = address
            emulator.emu_stop()

    uc.hook_add(UC_HOOK_CODE, on_code, state)
    try:
        uc.emu_start(CALL_TARGET, max(RETURN_STUB, dispatch_target) + 0x1000, count=64)
    except UcError as exc:
        raise ValueError("Unicorn could not execute the pinned AArch64 fragment") from exc
    if state["stop_pc"] is None:
        raise ValueError("AArch64 fragment did not reach a bounded return/dispatch stop")
    final_count = struct.unpack("<I", bytes(uc.mem_read(object_base + 8, 4)))[0]
    return {
        "initial_count": initial_count, "final_count": final_count,
        "stop_pc": hex(state["stop_pc"]),
        "dispatch_target": hex(dispatch_target) if state["stop_pc"] == dispatch_target else None,
        "registers": {
            "x1": uc.reg_read(UC_ARM64_REG_X1), "x8": uc.reg_read(UC_ARM64_REG_X8),
            "x9": uc.reg_read(UC_ARM64_REG_X9), "x10": uc.reg_read(UC_ARM64_REG_X10),
            "x11": uc.reg_read(UC_ARM64_REG_X11),
        },
        "compare_w8": state["compare_w8"],
        "ldaxr_attempts": state["ldaxr_attempts"],
        "stlxr_attempts": state["stlxr_attempts"],
        "executed_instructions": state["steps"],
        "memory_is_synthetic": True, "callee_or_dispatch_target_executed": False,
    }


def synthetic_positive_and_boundary_cases():
    code = synthetic_code_window()
    proof = validate_instruction_window(code)
    assert proof["bytes"] == RELEASE_BYTES and len(proof["instruction_words"]) == 12
    more_than_one = emulate_release_fragment(code, 2)
    assert more_than_one["final_count"] == 1 and more_than_one["stop_pc"] == hex(RETURN_PC)
    assert more_than_one["compare_w8"] == 2
    assert more_than_one["registers"]["x8"] == 2
    assert more_than_one["registers"]["x10"] == 1
    assert more_than_one["registers"]["x11"] == 0
    assert more_than_one["ldaxr_attempts"] == 1 and more_than_one["stlxr_attempts"] == 1
    last_candidate = emulate_release_fragment(code, 1)
    assert last_candidate["final_count"] == 0 and last_candidate["stop_pc"] == hex(DISPATCH_STUB)
    assert last_candidate["compare_w8"] == 1
    assert last_candidate["registers"]["x8"] == VTABLE_BASE
    assert last_candidate["registers"]["x1"] == DISPATCH_STUB
    zero_boundary = emulate_release_fragment(code, 0)
    assert zero_boundary["final_count"] == 0xFFFFFFFF
    assert zero_boundary["compare_w8"] == 0
    assert zero_boundary["stop_pc"] == hex(RETURN_PC)


def synthetic_negative_and_fixture_cases(fragment_bytes):
    code = synthetic_code_window()
    mutated = bytearray(code)
    mutated[0] ^= 1
    expect_reject(lambda: validate_instruction_window(bytes(mutated)), "mutated instruction")
    expect_reject(lambda: validate_instruction_window(code[:-4]), "short instruction window")
    expect_reject(lambda: validate_instruction_window(code, CALL_TARGET + 1), "unaligned target")
    expect_reject(lambda: emulate_release_fragment(code, -1), "negative counter")
    expect_reject(lambda: emulate_release_fragment(code, 0x100000000), "counter overflow")
    expect_reject(lambda: emulate_release_fragment(code, 1, object_base=0), "null synthetic object")
    expect_reject(lambda: emulate_release_fragment(code, 1, dispatch_target=DISPATCH_STUB + 2),
                   "unaligned dispatch target")
    expect_reject(lambda: validate_parent_fragment(fragment_bytes[:-1] + b"X"),
                   "tampered parent evidence fragment")


def run_exact(main_path, fragment_path, output):
    main, fragment = main_path.read_bytes(), fragment_path.read_bytes()
    assert len(main) == MAIN_BYTES and hashlib.sha256(main).hexdigest() == MAIN_SHA256
    validate_parent_fragment(fragment)
    synthetic_positive_and_boundary_cases()
    synthetic_negative_and_fixture_cases(fragment)
    report = inspect(main, fragment)
    text = segments(main)[0][1]
    code = text[CALL_TARGET:CALL_TARGET + RELEASE_BYTES]
    emulation = [
        {"case": "pre_decrement_value_two_returns", **emulate_release_fragment(code, 2)},
        {"case": "pre_decrement_value_one_dispatches", **emulate_release_fragment(code, 1)},
        {"case": "zero_counter_wrap_boundary_returns", **emulate_release_fragment(code, 0)},
    ]
    assert emulation[0]["final_count"] == 1 and emulation[0]["stop_pc"] == hex(RETURN_PC)
    assert emulation[1]["final_count"] == 0 and emulation[1]["stop_pc"] == hex(DISPATCH_STUB)
    assert emulation[2]["final_count"] == 0xFFFFFFFF and emulation[2]["stop_pc"] == hex(RETURN_PC)
    report["emulation"] = {
        "status": "EMULATED_AARCH64_FRAGMENT_ONLY",
        "source": "exact instruction bytes from the SHA-pinned original main",
        "cases": emulation, "synthetic_memory": True, "runtime_pointer_values": False,
        "call_targets_executed": False, "engine_abi_verified": False,
        "uzuy_tested": False, "gameplay_tested": False,
    }
    report["limits"]["emulated_arm64_fragment_test"] = True
    report["status"] = "STATIC_AND_EMULATED_AARCH64_RELEASE_CANDIDATE_ONLY"
    output.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    (output / "native_fileload_atomic_release.json").write_bytes(payload)
    print(
        "PINNED_FILELOAD_ATOMIC_RELEASE_CANDIDATE_PASS",
        "target", hex(CALL_TARGET), "atomic_width_bytes", 4, "object_offset", 8,
        "reachable_words", len(EXPECTED_INSTRUCTIONS), "emulated_cases", len(emulation),
        "dispatch_only_when_old_value_one",
        "STATIC_AND_EMULATED_AARCH64_FRAGMENT_ONLY_NO_FUNCTION_ID_NO_ABI_NO_OWNER_NO_DESTRUCTOR_NO_UZUY",
    )
    print("report_bytes", len(payload))
    print("report_sha256", hashlib.sha256(payload).hexdigest())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-fragment", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_fragment, args.output)
