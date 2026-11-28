"""Pinned-main read-only trace for the FileLoad BR X2 dispatch source."""
import hashlib
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from capstone.arm64_const import ARM64_OP_MEM, ARM64_OP_REG
from .native_cpk_graph import MAIN_SHA256
from .fileload_x20_provenance import _trace_register_source_chain
from .native_fileopen_import import _read_image

HELPER_CALL_TARGET = 0x116B390
DISPATCH_BRANCH_PC = 0x116B3D0
DISPATCH_COVERAGE_END = DISPATCH_BRANCH_PC + 4
DISPATCH_BASE_REGISTER = "x8"
DISPATCH_TARGET_REGISTER = "x2"
DISPATCH_DISPLACEMENT = 0x58


def _decode_one(text, pc):
    if (not isinstance(text, (bytes, bytearray, memoryview))
            or not isinstance(pc, int) or pc < 0 or (pc & 3)
            or pc + 4 > len(text)):
        raise ValueError("Instruction address is unaligned or outside text")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    rows = list(decoder.disasm(bytes(text[pc:pc + 4]), pc, count=1))
    if len(rows) != 1 or rows[0].size != 4:
        raise ValueError("Pinned dispatch instruction did not decode as one word")
    return rows[0]


def decode_dispatch_pair(text, load_pc, branch_pc, base_register="x8",
                         target_register="x2", displacement=0x58):
    if (not isinstance(base_register, str) or not isinstance(target_register, str)
            or not isinstance(displacement, int) or displacement < 0):
        raise ValueError("Invalid dispatch register or displacement")
    load = _decode_one(text, load_pc)
    branch = _decode_one(text, branch_pc)
    if load.mnemonic.lower() != "ldr" or len(load.operands) != 2:
        raise ValueError("Expected one 64-bit register-indirect LDR at %s; got %s %s" % (hex(load_pc), load.mnemonic, load.op_str))
    destination, memory = load.operands
    if (destination.type != ARM64_OP_REG
            or load.reg_name(destination.reg).lower() != target_register
            or memory.type != ARM64_OP_MEM
            or load.reg_name(memory.mem.base).lower() != base_register
            or memory.mem.index != 0
            or memory.mem.disp != displacement):
        raise ValueError("LDR destination/base/displacement/width changed")
    if (branch.mnemonic.lower() != "br" or len(branch.operands) != 1
            or branch.operands[0].type != ARM64_OP_REG
            or branch.reg_name(branch.operands[0].reg).lower() != target_register):
        raise ValueError("Expected BR through %s at %s; got %s %s" % (target_register, hex(branch_pc), branch.mnemonic, branch.op_str))
    return {
        "load_site": hex(load_pc),
        "load_word_le": bytes(text[load_pc:load_pc + 4]).hex(),
        "load_mnemonic": load.mnemonic.lower(),
        "load_operands": load.op_str,
        "target_register": target_register,
        "base_register": base_register,
        "displacement": hex(displacement),
        "access_size_bytes": 8,
        "branch_site": hex(branch_pc),
        "branch_word_le": bytes(text[branch_pc:branch_pc + 4]).hex(),
        "branch_mnemonic": branch.mnemonic.lower(),
        "branch_operands": branch.op_str,
        "load_branch_bytes_sha256": hashlib.sha256(
            bytes(text[load_pc:branch_pc + 4])
        ).hexdigest(),
        "loaded_target_value_resolved": False,
    }


def _find_x8_source(dispatch_trace, load_pc):
    for row in dispatch_trace.get("source_chains", []):
        if (row.get("definition_site") == hex(load_pc)
                and row.get("source_register") == DISPATCH_BASE_REGISTER):
            return row["origin"]
    raise ValueError("The X2 load does not expose its X8 address-base dependency")


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    rows, _memory = _read_image(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Original NSO text segment layout changed")
    text = rows[0][1]
    if DISPATCH_COVERAGE_END > len(text):
        raise ValueError("Pinned dispatch window is outside original text")
    # The call-target window is bounded evidence, not a proven function extent.
    dispatch_trace = _trace_register_source_chain(
        text, 0, HELPER_CALL_TARGET, DISPATCH_COVERAGE_END,
        DISPATCH_BRANCH_PC, DISPATCH_TARGET_REGISTER, max_depth=2,
    )
    target_definitions = dispatch_trace["trace"]["reaching_definitions"]
    load_definitions = [
        row for row in target_definitions
        if row.get("kind") == "MEMORY_LOAD_DEFINITION"
        and row.get("mnemonic") == "ldr"
        and any(
            memory.get("base") == DISPATCH_BASE_REGISTER
            and memory.get("displacement") == DISPATCH_DISPLACEMENT
            for memory in row.get("memory_operands", [])
        )
    ]
    if len(load_definitions) != 1:
        raise ValueError("Expected one reaching LDR X2,[X8,#0x58] before BR X2")
    load_pc = int(load_definitions[0]["site"], 16)
    dispatch = decode_dispatch_pair(
        text, load_pc, DISPATCH_BRANCH_PC,
        DISPATCH_BASE_REGISTER, DISPATCH_TARGET_REGISTER, DISPATCH_DISPLACEMENT,
    )
    x8_source = _find_x8_source(dispatch_trace, load_pc)
    x8_trace = x8_source["trace"]
    return {
        "status": "PINNED_FILELOAD_BR_X2_SOURCE_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(nso),
        "dispatch": dispatch,
        "bounded_dispatch_register_trace": dispatch_trace,
        "x8_address_base_source": x8_source,
        "scope": {
            "coverage_start": hex(HELPER_CALL_TARGET),
            "coverage_end_exclusive": hex(DISPATCH_COVERAGE_END),
            "coverage_start_is_function_entry": False,
            "coverage_range_is_function_identity": False,
            "x8_trace_window_start": x8_trace["trace"]["window_start"],
            "x8_trace_window_end_exclusive": x8_trace["trace"]["window_end_exclusive"],
            "x8_trace_cfg_complete_within_window": x8_trace["trace"]["window_cfg_complete"],
            "calls_are_opaque_register_clobber_barriers": True,
            "callee_saved_register_abi_assumed": False,
            "external_inbound_edges_scanned": False,
            "indirect_inbound_edges_resolved": False,
            "loaded_memory_values_resolved": False,
            "runtime_register_values_resolved": False,
        },
        "limits": {
            "br_x2_target_resolved": False,
            "function_identity_or_extent_verified": False,
            "object_type_verified": False,
            "callback_identity_verified": False,
            "native_consumer_abi_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_behavior_verified": False,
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


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_br_x2_source.py")
