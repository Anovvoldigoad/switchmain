"""Conditional Switch RELA-capacity model for the pinned FileLoad helper.

This is a reference-loader model, not proof of the game's actual NSO loader or
runtime pointer values. It can conditionally discharge one static X19 stack
alias blocker; it never authorizes a runtime hook.
"""
import hashlib
from pathlib import Path

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_capacity_cells import (
    BASE_CELL,
    LIMIT_CELL,
    one_relative_addend,
)
from .native_fileload_registration_lifecycle import (
    _instruction_map,
    _regions,
    require_direct_branch,
    trace_bounded_window,
)
from .native_fileload_x22_source_cell import probe_cell
from .native_fileopen_import import _read_image, _tags

UINT64_MAX = (1 << 64) - 1
INT64_MIN = -(1 << 63)
INT64_MAX = (1 << 63) - 1
RECORD_STRIDE_BYTES = 24
EXPECTED_ADDEND = 0x2161230

DISPATCH_SOURCE_BLOB_SHA1 = "5203ef7156fe3356650f261951ccefb4833e6a74"
DISPATCH_TEST_BLOB_SHA1 = "724d2aa4d43672550d96ebe58b62caf8d30a7022"

REFERENCE_LOADER = {
    "repository": "Atmosphere-NX/Atmosphere",
    "commit": "3e8915011e1de89f595462d929c1cc3294470896",
    "implementation_path": "libraries/libmesosphere/source/init/kern_init_elf.cpp",
    "implementation_blob_sha1": "a9ef3666dce8c4c403dac2882264796ef63e9f94",
    "implementation_formula": "*target_address = base_address + rela.GetAddend()",
    "relocation_enum_path": "libraries/libmesosphere/include/mesosphere/init/kern_init_elf.hpp",
    "relocation_enum_blob_sha1": "ba6eb228cb7794810455ebb0db16b5b54653a5ab",
    "relocation_number": 0x403,
    "arm64_loader_entry_path": "mesosphere/kernel_ldr/source/arch/arm64/start.s",
    "arm64_loader_entry_blob_sha1": "27a31472180b8fe8acaf4eb0d8bd735b6b0b7cd9",
    "scope": "Switch kernel-loader reference implementation; not the game's NSO loader",
    "target_game_loader_match_verified": False,
}

PRIOR_DISPATCH_CI = {
    "run_id": 46344751096,
    "job_id": 141604343900,
    "head_sha": "00649a73b00f2be816a7101705492556b5cc51d2",
    "source_blob_sha1": DISPATCH_SOURCE_BLOB_SHA1,
    "test_blob_sha1": DISPATCH_TEST_BLOB_SHA1,
    "conclusion": "success",
    "raw_job_log_inspected": True,
    "marker": (
        "PINNED_FILELOAD_DISPATCH_X19_PARTIAL_PROOF_PASS "
        "x19_proven 2 x19_unresolved 1 x1_entry_x0_proven False "
        "x20_second_callee_preserved True NO_BR_TARGET_NO_ABI_NO_OWNER_NO_LIFECYCLE_NO_UZUY"
    ),
    "overall_x1_entry_x0_proven": False,
}


def _require_int(value, name, low, high):
    if (not isinstance(value, int) or isinstance(value, bool)
            or value < low or value > high):
        raise ValueError(name + " is outside its supported integer domain")
    return value


def relocate_relative(load_base, addend):
    """Apply the AArch64 RELATIVE reference equation with checked 64-bit bounds."""
    _require_int(load_base, "load base", 0, UINT64_MAX)
    _require_int(addend, "signed RELA addend", INT64_MIN, INT64_MAX)
    relocated = load_base + addend
    if relocated < 0 or relocated > UINT64_MAX:
        raise ValueError("RELATIVE relocation result overflows u64")
    return relocated


def capacity_from_pointers(base_pointer, limit_pointer, stride=RECORD_STRIDE_BYTES):
    """Reproduce signed truncation toward zero of (limit - base) / stride."""
    _require_int(base_pointer, "base pointer", 0, UINT64_MAX)
    _require_int(limit_pointer, "limit pointer", 0, UINT64_MAX)
    _require_int(stride, "record stride", 1, INT64_MAX)
    difference = limit_pointer - base_pointer
    _require_int(difference, "signed pointer difference", INT64_MIN, INT64_MAX)
    quotient = abs(difference) // stride
    return -quotient if difference < 0 else quotient


def preflight_taken(counter, signed_capacity):
    """Model the helper's unsigned B.HS comparison after signed capacity math."""
    _require_int(counter, "atomic counter", 0, UINT64_MAX)
    _require_int(signed_capacity, "signed capacity", INT64_MIN, INT64_MAX)
    unsigned_capacity = signed_capacity & UINT64_MAX
    return counter >= unsigned_capacity


def evaluate_relative_capacity(load_base, base_addend, limit_addend,
                               stride=RECORD_STRIDE_BYTES):
    base_pointer = relocate_relative(load_base, base_addend)
    limit_pointer = relocate_relative(load_base, limit_addend)
    capacity = capacity_from_pointers(base_pointer, limit_pointer, stride)
    return {
        "load_base": hex(load_base),
        "base_pointer": hex(base_pointer),
        "limit_pointer": hex(limit_pointer),
        "difference": limit_pointer - base_pointer,
        "signed_capacity": capacity,
        "unsigned_capacity": hex(capacity & UINT64_MAX),
        "preflight_for_counter_0": preflight_taken(0, capacity),
        "preflight_for_counter_1": preflight_taken(1, capacity),
        "preflight_for_counter_u64_max": preflight_taken(UINT64_MAX, capacity),
    }


def git_blob_sha1(path):
    raw = Path(path).read_bytes()
    header = b"blob " + str(len(raw)).encode("ascii") + b"\0"
    return hashlib.sha1(header + raw).hexdigest()


def inspect(nso, repo_root=None):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw = bytes(nso)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")

    rows, memory = _read_image(raw)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO segment layout changed")
    tags = _tags(memory)
    if tags.get(7) is None or tags.get(8) is None or tags.get(9) != 24:
        raise ValueError("Pinned DT_RELA/DT_RELASZ/DT_RELAENT metadata changed")
    regions = _regions(raw, rows)

    base = probe_cell(memory, tags, BASE_CELL, regions)
    limit = probe_cell(memory, tags, LIMIT_CELL, regions)
    if (base.get("address") != hex(BASE_CELL)
            or limit.get("address") != hex(LIMIT_CELL)
            or base.get("region") != "data"
            or limit.get("region") != "data"):
        raise ValueError("Pinned FileLoad pointer-cell locations changed")
    if (base.get("raw_u64") != "0x0" or limit.get("raw_u64") != "0x0"
            or base.get("relocation_status") != "one_record"
            or limit.get("relocation_status") != "one_record"):
        raise ValueError("Pinned FileLoad pointer-cell raw/relocation state changed")

    base_addend = one_relative_addend(base)
    limit_addend = one_relative_addend(limit)
    for cell in (base, limit):
        row = cell["relocations"][0]
        if (row.get("table") != "DT_RELA"
                or row.get("type_number") != 1027
                or row.get("symbol_index") != 0):
            raise ValueError("FileLoad cell is not one symbol-zero DT_RELA R_AARCH64_RELATIVE")
    if base_addend != EXPECTED_ADDEND or limit_addend != EXPECTED_ADDEND:
        raise ValueError("Pinned FileLoad RELATIVE addend changed")

    require_direct_branch(rows[0][1], 0x116B810, "BL", 0x290)
    helper = trace_bounded_window(rows[0][1], 0x290, 0x88)
    helper_rows = _instruction_map(helper)
    expected = {
        0x290: ("mov", "x8, x0"),
        0x2A4: ("ldr", "x9, [x9, #0x460]"),
        0x2A8: ("ldr", "x11, [x10, #0xd8]"),
        0x2B0: ("mov", "x12, #-0x5555555555555556"),
        0x2B4: ("ldr", "x10, [x10, #0x468]"),
        0x2B8: ("movk", "x12, #0xaaab"),
        0x2BC: ("movk", "x12, #0x2aaa, lsl #48"),
        0x2C0: ("sub", "x10, x10, x9"),
        0x2C4: ("smulh", "x10, x10, x12"),
        0x2C8: ("asr", "x12, x10, #2"),
        0x2CC: ("add", "x10, x12, x10, lsr #63"),
        0x2D0: ("cmp", "x11, x10"),
        0x2D4: ("b.hs", "#0x30c"),
        0x2E0: ("ldaxr", "x11, [x12]"),
        0x2E8: ("stlxr", "w14, x13, [x12]"),
        0x2F8: ("mov", "w10, #0x18"),
        0x2FC: ("madd", "x9, x11, x10, x9"),
        0x304: ("stp", "x8, x1, [x9]"),
        0x308: ("str", "x2, [x9, #0x10]"),
        0x30C: ("ret", ""),
    }
    for address, (mnemonic, operands) in expected.items():
        row = helper_rows.get(hex(address))
        if row is None or row.get("mnemonic") != mnemonic or row.get("operands") != operands:
            raise ValueError("Pinned registration-helper instruction changed at " + hex(address))
    if helper.get("return_sites") != ["0x30c", "0x314"]:
        raise ValueError("Pinned registration-helper return inventory changed")

    branch = helper_rows["0x2d4"]
    expected_successors = [
        {"kind": "conditional", "target": "0x30c", "inside_analysis_window": True},
        {"kind": "fallthrough", "target": "0x2d8", "inside_analysis_window": True},
    ]
    if branch.get("successors") != expected_successors:
        raise ValueError("Pinned preflight branch successors changed")
    if (helper_rows["0x30c"].get("mnemonic") != "ret"
            or branch.get("mnemonic") != "b.hs"):
        raise ValueError("Preflight taken path no longer returns directly")
    helper_x19_writes = [
        row["pc"] for row in helper["decoded_reachable_instructions"]
        if "x19" in row.get("written_registers", [])
    ]
    if helper_x19_writes:
        raise ValueError("Registration helper directly writes X19")

    load_bases = [0, 0x1000, 0x10000000, 0x7FFF00000000, 0x7FFFFFFF0000]
    modeled = [
        evaluate_relative_capacity(load_base, base_addend, limit_addend)
        for load_base in load_bases
    ]
    if any(row["base_pointer"] != row["limit_pointer"]
           or row["signed_capacity"] != 0
           or not row["preflight_for_counter_0"]
           or not row["preflight_for_counter_1"]
           or not row["preflight_for_counter_u64_max"]
           for row in modeled):
        raise ValueError("Equal RELATIVE addends did not produce zero capacity in the reference model")

    dispatch_hashes = None
    if repo_root is not None:
        root = Path(repo_root)
        dispatch_hashes = {
            "source": git_blob_sha1(root / "tools/portlib/native_fileload_dispatch_x19.py"),
            "test": git_blob_sha1(root / "tests/test_native_fileload_dispatch_x19.py"),
        }
        if (dispatch_hashes["source"] != DISPATCH_SOURCE_BLOB_SHA1
                or dispatch_hashes["test"] != DISPATCH_TEST_BLOB_SHA1):
            raise ValueError("Prior dispatch-X19 source/test blobs no longer match the successful CI run")

    return {
        "status": "CONDITIONAL_FILELOAD_RELA_CAPACITY_STATIC_MODEL",
        "original_main_sha256": digest,
        "original_main_bytes": len(raw),
        "cells": {
            "base": {
                "address": base["address"],
                "region": base["region"],
                "raw_u64": base["raw_u64"],
                "relocation": base["relocations"][0],
            },
            "limit": {
                "address": limit["address"],
                "region": limit["region"],
                "raw_u64": limit["raw_u64"],
                "relocation": limit["relocations"][0],
            },
            "addends_equal": base_addend == limit_addend,
            "shared_addend": hex(base_addend),
            "runtime_pointer_values_verified": False,
        },
        "helper": {
            "call_site": "0x116b810",
            "entry": "0x290",
            "window_sha256": hashlib.sha256(rows[0][1][0x290:0x318]).hexdigest(),
            "record_stride_bytes": RECORD_STRIDE_BYTES,
            "capacity_formula": "signed_trunc_toward_zero((limit_pointer - base_pointer) / 24)",
            "preflight": {
                "compare_site": "0x2d0",
                "branch_site": "0x2d4",
                "condition": "unsigned_greater_or_equal",
                "taken_target": "0x30c",
                "taken_path": ["0x2d4", "0x30c"],
                "return_site": "0x30c",
            },
            "bypassed_writes": [
                {"site": "0x2e8", "kind": "atomic_store_exclusive", "bytes": 8},
                {"site": "0x304", "kind": "record_stp", "bytes": 16},
                {"site": "0x308", "kind": "record_str", "bytes": 8},
            ],
            "helper_direct_x19_register_writes": len(helper_x19_writes),
            "taken_preflight_bypasses_all_three_write_sites": True,
        },
        "reference_loader_model": {
            **REFERENCE_LOADER,
            "formula": "relocated_pointer = common_load_base + signed_addend",
            "load_base_samples": [hex(value) for value in load_bases],
            "modeled_results": modeled,
            "all_samples_produce_equal_base_and_limit": True,
            "capacity_zero_for_all_samples": True,
            "preflight_taken_for_all_u64_counters": True,
        },
        "conditional_x19_effect": {
            "prior_unresolved_nested_call": "0x116b810 -> 0x290",
            "prior_unknown_memory_write_sites": ["0x2e8", "0x304", "0x308"],
            "those_writes_bypassed_if_reference_model_and_no_runtime_cell_mutation": True,
            "helper_stack_alias_blocker": "CONDITIONALLY_DISCHARGED",
            "remaining_nested_calls": [
                {
                    "site": "0x116b7e0",
                    "symbol": "__cxa_guard_acquire",
                    "status": "UNRESOLVED_NO_REACHABLE_RETURN",
                },
                {
                    "site": "0x116b818",
                    "symbol": "__cxa_guard_release",
                    "status": "UNRESOLVED_NO_REACHABLE_RETURN",
                },
            ],
            "overall_x19_preservation_proven": False,
            "x1_helper_entry_x0_proven": False,
        },
        "prior_dispatch_x19_ci": {
            **PRIOR_DISPATCH_CI,
            "current_source_test_blob_sha1": dispatch_hashes,
        },
        "limits": {
            "target_game_loader_semantics_verified": False,
            "runtime_pointer_values_verified": False,
            "runtime_cell_mutation_excluded": False,
            "complete_global_writer_census": False,
            "br_x2_target_resolved": False,
            "object_type_verified": False,
            "callback_identity_verified": False,
            "native_consumer_abi_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "native_hook_added": False,
            "original_main_modified": False,
            "emulated_arm64_tested": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }
