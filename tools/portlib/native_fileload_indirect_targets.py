"""Bounded, read-only provenance for FileLoad indirect dispatch registers.

FDE ranges are unwind-coverage windows only. This analyzer never assumes a
callee-saved register, function identity, callback contract, or runtime value.
"""
import hashlib
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_GRP_CALL, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_MEM, ARM64_OP_REG

from .fileload_x20_provenance import _trace_register_source_chain
from .native_cpk_graph import MAIN_SHA256, direct_branch
from .native_fileload_registration_target import analyze_window
from .native_fileload_unwind import discover_metadata
from .nso_profile import segments

CALLEE_CALLSITE = 0xC1413C
CALLEE_TARGET = 0xC16E88
EXPECTED_CALLEE_INDIRECT_CALLS = (0xC16F48, 0xC16F6C, 0xC16F90, 0xC16FC4)
X8_LOAD_SITE = 0xCD66B4
X8_CALL_SITE = 0xCD66B8
X8_LOAD_WORD = 0xF9400108


def _hex(value):
    return "0x%x" % value


def _canonical_gpr(name):
    if not isinstance(name, str):
        return None
    name = name.lower()
    if name in ("fp", "x29"):
        return "x29"
    if name in ("lr", "x30"):
        return "x30"
    if name in ("sp", "wsp"):
        return "sp"
    if name in ("xzr", "wzr"):
        return "xzr"
    if len(name) > 1 and name[0] in ("x", "w") and name[1:].isdigit():
        number = int(name[1:])
        if 0 <= number <= 30:
            return "x" + str(number)
    return None


def _decode_one(text, site):
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    if type(site) is not int or site < 0 or site & 3 or site + 4 > len(text):
        raise ValueError("Instruction site is outside aligned text")
    raw = bytes(text[site:site + 4])
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    rows = list(decoder.disasm(raw, site))
    if len(rows) != 1 or rows[0].size != 4:
        raise ValueError("Instruction is not one complete AArch64 word at " + _hex(site))
    return rows[0], raw


def decode_indirect_call(text, site, expected_register=None):
    ins, raw = _decode_one(text, site)
    if not ins.group(CS_GRP_CALL) or ins.mnemonic.lower() == "bl":
        raise ValueError("Instruction is not an indirect call at " + _hex(site))
    if not ins.operands or ins.operands[0].type != ARM64_OP_REG:
        raise ValueError("Indirect call has no explicit target GPR at " + _hex(site))
    register = _canonical_gpr(ins.reg_name(ins.operands[0].reg))
    if register is None or register in ("sp", "xzr"):
        raise ValueError("Indirect call target is not a general-purpose register")
    if expected_register is not None and register != expected_register:
        raise ValueError("Indirect call target register changed at " + _hex(site))
    return {
        "site": _hex(site),
        "word_le": raw.hex(),
        "mnemonic": ins.mnemonic.lower(),
        "operands": ins.op_str,
        "target_register": register,
        "read_registers": sorted({
            name for rid in ins.regs_access()[0]
            if (name := _canonical_gpr(ins.reg_name(rid))) is not None
        }),
        "call_instruction_bytes_verified": True,
        "target_value_resolved": False,
        "runtime_target_resolved": False,
    }


def decode_x8_load_base(text, site):
    ins, raw = _decode_one(text, site)
    if ins.mnemonic.lower() != "ldr" or len(ins.operands) < 2:
        raise ValueError("Pinned X8 source is not an LDR at " + _hex(site))
    destination, memory = ins.operands[0], ins.operands[1]
    if destination.type != ARM64_OP_REG or memory.type != ARM64_OP_MEM:
        raise ValueError("Pinned X8 LDR operand shape changed at " + _hex(site))
    destination_register = _canonical_gpr(ins.reg_name(destination.reg))
    base_register = _canonical_gpr(ins.reg_name(memory.mem.base))
    index_register = (_canonical_gpr(ins.reg_name(memory.mem.index))
                      if memory.mem.index else None)
    displacement = int(memory.mem.disp)
    word = struct.unpack("<I", raw)[0]
    if (word != X8_LOAD_WORD or destination_register != "x8"
            or base_register != "x8" or index_register is not None
            or displacement != 0):
        raise ValueError("Pinned LDR X8,[X8] source instruction changed")
    return {
        "site": _hex(site),
        "word_le": raw.hex(),
        "mnemonic": ins.mnemonic.lower(),
        "operands": ins.op_str,
        "destination_register": destination_register,
        "base_register": base_register,
        "index_register": index_register,
        "displacement": displacement,
        "loaded_memory_value_resolved": False,
    }


def _unique_fde(address, fdes):
    if type(address) is not int or address < 0 or address & 3:
        raise ValueError("FDE query address must be a nonnegative aligned integer")
    if not isinstance(fdes, list):
        raise ValueError("FDE inventory must be a list")
    matches = [row for row in fdes
               if isinstance(row, dict)
               and type(row.get("start")) is int
               and type(row.get("end")) is int
               and row["start"] <= address < row["end"]]
    if len(matches) != 1:
        raise ValueError("Expected one unique unwind-coverage FDE at " + _hex(address))
    row = matches[0]
    return {
        "start": row["start"],
        "end": row["end"],
        "fde_offset": row.get("fde_offset"),
        "cie_offset": row.get("cie_offset"),
        "fde_sha256": row.get("fde_sha256"),
        "unique_unwind_coverage": True,
        "function_identity_or_extent_verified": False,
    }


def _trace(text, fde, site, register):
    return _trace_register_source_chain(
        text, 0, fde["start"], fde["end"], site, register, max_depth=3
    )


def _trace_summary(source_chain):
    trace = source_chain["trace"]
    return {
        "status": trace.get("status"),
        "reaching_definition_sites": sorted({
            row.get("site") for row in trace.get("reaching_definitions", [])
            if isinstance(row.get("site"), str)
        }),
        "reaching_definition_kinds": sorted({
            row.get("kind", "UNKNOWN")
            for row in trace.get("reaching_definitions", [])
        }),
        "call_barrier_sites": trace.get("call_barrier_sites", []),
        "out_of_window_edges": trace.get("out_of_window_edges", []),
        "unresolved_control_flow": trace.get("unresolved_control_flow", []),
        "decode_gaps": trace.get("decode_gaps", []),
        "window_sha256": trace.get("window_sha256"),
        "runtime_value_resolved": False,
        "function_level_reaching_definition_proven": False,
    }


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")

    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned original main text segment layout changed")
    text_va, text, _stored = rows[0]
    if text_va != 0:
        raise ValueError("Pinned original main text virtual address changed")

    metadata = discover_metadata(rows)
    fdes = metadata["fde_records"]

    caller_word = struct.unpack_from("<I", text, CALLEE_CALLSITE)[0]
    if direct_branch(caller_word, CALLEE_CALLSITE) != ("BL", CALLEE_TARGET):
        raise ValueError("Pinned direct call into 0xc16e88 changed")
    callee_fde = _unique_fde(CALLEE_TARGET, fdes)
    if callee_fde["start"] != CALLEE_TARGET or callee_fde["end"] != 0xC16FE8:
        raise ValueError("Pinned 0xc16e88 unwind-coverage bounds changed")

    cfg = analyze_window(
        text, CALLEE_TARGET, callee_fde["end"], max_reached=4096
    )
    observed_calls = tuple(int(value, 16)
                           for value in cfg["unresolved_indirect_call_sites"])
    if observed_calls != EXPECTED_CALLEE_INDIRECT_CALLS:
        raise ValueError("Bounded 0xc16e88 indirect-call inventory changed")

    inner_calls = []
    for site in EXPECTED_CALLEE_INDIRECT_CALLS:
        decoded = decode_indirect_call(text, site)
        site_fde = _unique_fde(site, fdes)
        if (site_fde["start"], site_fde["end"]) != (
                callee_fde["start"], callee_fde["end"]):
            raise ValueError("Indirect callsite left the pinned callee unwind window")
        source_chain = _trace(text, site_fde, site, decoded["target_register"])
        inner_calls.append({
            **decoded,
            "fde_coverage": {
                "start": _hex(site_fde["start"]),
                "end_exclusive": _hex(site_fde["end"]),
                "range_is_function_identity": False,
            },
            "target_register_source_chain": source_chain,
            "target_register_summary": _trace_summary(source_chain),
            "callsite_reachable_from_bounded_target_window": True,
            "function_level_reaching_definition_proven": False,
        })

    x8_fde = _unique_fde(X8_CALL_SITE, fdes)
    load_fde = _unique_fde(X8_LOAD_SITE, fdes)
    if (x8_fde["start"], x8_fde["end"]) != (load_fde["start"], load_fde["end"]):
        raise ValueError("X8 load and indirect call do not share one unwind-coverage range")
    x8_load = decode_x8_load_base(text, X8_LOAD_SITE)
    x8_call = decode_indirect_call(text, X8_CALL_SITE, "x8")
    x8_before_load = _trace(text, x8_fde, X8_LOAD_SITE, x8_load["base_register"])
    x8_before_call = _trace(text, x8_fde, X8_CALL_SITE, x8_call["target_register"])
    load_reaches_call = any(
        row.get("site") == _hex(X8_LOAD_SITE)
        and row.get("kind") == "MEMORY_LOAD_DEFINITION"
        for row in x8_before_call["trace"]["reaching_definitions"]
    )
    if not load_reaches_call:
        raise ValueError("LDR X8,[X8] is not a bounded reaching definition before BLR X8")

    return {
        "status": "PINNED_FILELOAD_INDIRECT_REGISTER_PROVENANCE_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(nso),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "c16e88": {
            "caller_callsite": {
                "site": _hex(CALLEE_CALLSITE),
                "word_le": text[CALLEE_CALLSITE:CALLEE_CALLSITE + 4].hex(),
                "kind": "BL",
                "target": _hex(CALLEE_TARGET),
            },
            "fde_coverage": {
                "start": _hex(callee_fde["start"]),
                "end_exclusive": _hex(callee_fde["end"]),
                "fde_sha256": callee_fde["fde_sha256"],
                "range_is_function_identity": False,
            },
            "bounded_cfg": cfg,
            "indirect_call_count": len(inner_calls),
            "indirect_calls": inner_calls,
            "all_target_register_values_unresolved": True,
            "function_identity_or_extent_verified": False,
            "control_flow_complete_within_fde": False,
        },
        "cd66b8": {
            "fde_coverage": {
                "start": _hex(x8_fde["start"]),
                "end_exclusive": _hex(x8_fde["end"]),
                "fde_sha256": x8_fde["fde_sha256"],
                "range_is_function_identity": False,
            },
            "load_before_indirect_call": x8_load,
            "indirect_call": x8_call,
            "x8_before_load_source_chain": x8_before_load,
            "x8_before_load_summary": _trace_summary(x8_before_load),
            "x8_before_call_source_chain": x8_before_call,
            "x8_before_call_summary": _trace_summary(x8_before_call),
            "load_is_bounded_reaching_definition_before_call": True,
            "loaded_memory_value_resolved": False,
            "branch_target_resolved": False,
            "object_identity_verified": False,
        },
        "limits": {
            "function_identity_or_extent_verified": False,
            "native_consumer_abi_verified": False,
            "argument_semantics_verified": False,
            "object_type_verified": False,
            "callback_identity_or_invocation_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "emulated_arm64_analyzer_test": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "native_hook_added": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }
