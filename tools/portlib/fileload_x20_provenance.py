"""Bounded X20 reaching-definition evidence for pinned Switch v1.70 FileLoad callers.

FDE ranges are used only as unwind-coverage windows. The analysis starts with an
unknown X20 value, follows only in-window direct control flow, and treats every
call as an opaque X20 clobber. It does not infer function identity or ABI.
"""
from collections import deque
import hashlib

from capstone import CS_ARCH_ARM64, CS_GRP_CALL, CS_GRP_JUMP, CS_MODE_ARM, Cs
from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

from .native_fileload_unwind import inspect as inspect_unwind
from .nso_profile import segments

MAX_WINDOW_BYTES = 0x1000
MAX_STATE_DEFINITIONS = 256
TABLE_PATH_CALLS = {"0x116b8a4", "0x116b928"}
X20_MEMORY_SOURCE_SITES = {
    "0xb93d4", "0xbb298", "0xbc06c", "0x45b690", "0x1194114",
}
CALL_MNEMONICS = {"bl", "blr", "blraa", "blrab", "blraaz", "blrabz"}
INDIRECT_JUMPS = {"br", "braa", "brab", "braaz", "brabz"}
TERMINATORS = {"ret", "retaa", "retab", "eret", "drps"}
CONDITIONAL_BRANCHES = {"cbz", "cbnz", "tbz", "tbnz"}


def _reg_name(ins, register_id):
    name = ins.reg_name(register_id).lower()
    if name == "w20":
        return "x20"
    return name


def _canonical_gpr_name(name):
    name = str(name).lower()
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


def _read_register_names(ins):
    try:
        reads, _writes = ins.regs_access()
    except Exception:
        return None
    return sorted({
        name for register_id in reads
        if (name := _canonical_gpr_name(ins.reg_name(register_id))) is not None
        and name != "xzr"
    })


def _memory_operand_rows(ins):
    rows = []
    for index, operand in enumerate(ins.operands):
        if operand.type != ARM64_OP_MEM:
            continue
        base = (ins.reg_name(operand.mem.base)
                if operand.mem.base else None)
        index_name = (ins.reg_name(operand.mem.index)
                      if operand.mem.index else None)
        rows.append({
            "operand_index": index,
            "base": _canonical_gpr_name(base) if base else None,
            "index": _canonical_gpr_name(index_name) if index_name else None,
            "displacement": int(operand.mem.disp),
        })
    return rows


def _operand_shape(ins, operand):
    if operand.type == ARM64_OP_REG:
        return {"kind": "register", "name": _reg_name(ins, operand.reg)}
    if operand.type == ARM64_OP_IMM:
        return {"kind": "immediate", "value": int(operand.imm)}
    if operand.type == ARM64_OP_MEM:
        return {
            "kind": "memory",
            "base": _reg_name(ins, operand.mem.base) if operand.mem.base else None,
            "index": _reg_name(ins, operand.mem.index) if operand.mem.index else None,
            "displacement": int(operand.mem.disp),
        }
    return {"kind": "other", "type": int(operand.type)}


def _x20_definition(ins, pc, word):
    operands = [_operand_shape(ins, operand) for operand in ins.operands]
    mnemonic = ins.mnemonic.lower()
    kind = "EXPLICIT_WRITE_VALUE_UNRESOLVED"
    constant = None
    if mnemonic == "mov" and len(operands) >= 2:
        source = operands[1]
        if source.get("kind") == "register" and source.get("name") in ("xzr", "wzr"):
            kind = "ZERO_REGISTER_COPY"
            constant = 0
        elif source.get("kind") == "immediate":
            kind = "IMMEDIATE_COPY_VALUE_REQUIRES_ARCHITECTURAL_DECODE"
    elif mnemonic == "adrp":
        kind = "PC_RELATIVE_PAGE_DEFINITION"
    elif mnemonic.startswith(("ldr", "ldp", "ldur", "ldnp")):
        kind = "MEMORY_LOAD_DEFINITION"
    elif mnemonic in ("add", "sub", "adds", "subs"):
        kind = "ARITHMETIC_DEFINITION"

    return {
        "token": "DEF@" + hex(pc),
        "site": hex(pc),
        "word_le": word.hex(),
        "mnemonic": mnemonic,
        "operands": ins.op_str,
        "operand_shape": operands,
        "read_registers": _read_register_names(ins),
        "memory_operands": _memory_operand_rows(ins),
        "kind": kind,
        "known_constant_at_definition": constant,
        "runtime_value_verified": False,
    }


def _immediate_target(ins, index):
    if index < len(ins.operands) and ins.operands[index].type == ARM64_OP_IMM:
        return int(ins.operands[index].imm)
    return None


def _successors(ins, pc, window_start, query_pc):
    mnemonic = ins.mnemonic.lower()
    fallthrough = pc + 4
    edges = []
    unresolved = []
    out_of_window = []

    is_call = mnemonic in CALL_MNEMONICS or ins.group(CS_GRP_CALL)
    if is_call:
        return ([fallthrough] if fallthrough <= query_pc else []), {
            "call": True, "indirect_jump": False, "unknown_control_flow": False,
            "edges": edges, "out_of_window": out_of_window,
            "unresolved": unresolved,
        }

    if mnemonic in TERMINATORS:
        return [], {
            "call": False, "indirect_jump": False, "unknown_control_flow": False,
            "edges": edges, "out_of_window": out_of_window,
            "unresolved": unresolved,
        }

    if mnemonic in INDIRECT_JUMPS:
        unresolved.append({"site": hex(pc), "kind": "INDIRECT_TERMINAL_BRANCH",
                           "mnemonic": mnemonic})
        return [], {
            "call": False, "indirect_jump": True, "unknown_control_flow": False,
            "edges": edges, "out_of_window": out_of_window,
            "unresolved": unresolved,
        }

    target = None
    conditional = False
    if mnemonic == "b":
        target = _immediate_target(ins, 0)
    elif mnemonic.startswith("b.") or mnemonic in CONDITIONAL_BRANCHES:
        conditional = True
        target = _immediate_target(ins, len(ins.operands) - 1)

    if mnemonic == "b" or conditional:
        if target is None:
            unresolved.append({"site": hex(pc), "kind": "MISSING_DIRECT_TARGET",
                               "mnemonic": mnemonic})
            successors = [fallthrough] if fallthrough <= query_pc else []
        else:
            if window_start <= target <= query_pc:
                edges.append({"site": hex(pc), "target": hex(target),
                              "kind": "CONDITIONAL" if conditional else "UNCONDITIONAL"})
                successors = [target]
            else:
                out_of_window.append({"site": hex(pc), "target": hex(target),
                                      "kind": "CONDITIONAL" if conditional else "UNCONDITIONAL"})
                successors = []
            if conditional and fallthrough <= query_pc:
                successors.append(fallthrough)
        return sorted(set(successors)), {
            "call": False, "indirect_jump": False, "unknown_control_flow": False,
            "edges": edges, "out_of_window": out_of_window,
            "unresolved": unresolved,
        }

    if ins.group(CS_GRP_JUMP):
        unresolved.append({"site": hex(pc), "kind": "UNCLASSIFIED_BRANCH",
                           "mnemonic": mnemonic, "operands": ins.op_str})
        return ([fallthrough] if fallthrough <= query_pc else []), {
            "call": False, "indirect_jump": False, "unknown_control_flow": True,
            "edges": edges, "out_of_window": out_of_window,
            "unresolved": unresolved,
        }

    return ([fallthrough] if fallthrough <= query_pc else []), {
        "call": False, "indirect_jump": False, "unknown_control_flow": False,
        "edges": edges, "out_of_window": out_of_window,
        "unresolved": unresolved,
    }


def trace_x20_reaching_definitions(text, base_address, coverage_start,
                                   coverage_end, query_pc,
                                   max_window_bytes=MAX_WINDOW_BYTES):
    """Compute X20 may-reaching definitions inside a bounded coverage window.

    The entry state is unknown. FDE coverage is not treated as a function entry.
    External/indirect entries are not resolved, so this can never prove a
    function-level reaching definition or a runtime X20 value.
    """
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    if any(type(value) is not int for value in
           (base_address, coverage_start, coverage_end, query_pc, max_window_bytes)):
        raise ValueError("Addresses and window bound must be integers")
    if (base_address < 0 or coverage_start < base_address
            or coverage_end <= coverage_start or query_pc < coverage_start
            or query_pc >= coverage_end or max_window_bytes <= 0
            or max_window_bytes & 3):
        raise ValueError("Invalid coverage range or query bound")
    if ((coverage_start - base_address) & 3 or (coverage_end - base_address) & 3
            or (query_pc - base_address) & 3):
        raise ValueError("AArch64 coverage/query addresses must be word-aligned")
    if coverage_end - base_address > len(text):
        raise ValueError("Coverage range leaves supplied text bytes")

    window_start = max(coverage_start, query_pc - max_window_bytes)
    window_start -= (window_start - base_address) & 3
    if window_start < coverage_start:
        window_start = coverage_start
    if window_start > query_pc:
        raise ValueError("Computed window begins after query PC")

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    instructions = {}
    decode_gaps = []
    for pc in range(window_start, query_pc, 4):
        offset = pc - base_address
        raw = bytes(text[offset:offset + 4])
        decoded = list(decoder.disasm(raw, pc))
        instructions[pc] = decoded[0] if len(decoded) == 1 and decoded[0].size == 4 else None
        if instructions[pc] is None:
            decode_gaps.append({"site": hex(pc), "word_le": raw.hex()})

    definitions = {}
    entry_token = "ENTRY_UNKNOWN@" + hex(window_start)
    definitions[entry_token] = {
        "token": entry_token,
        "kind": "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY",
        "site": hex(window_start),
    }
    in_states = {window_start: {entry_token}}
    queue = deque([window_start])
    queued = {window_start}
    out_of_window_edges = []
    unresolved_control_flow = []
    call_barriers = []
    non_writing_compare_sites = []
    state_budget_exceeded = False
    register_effect_unknown = []

    while queue:
        pc = queue.popleft()
        queued.discard(pc)
        if pc == query_pc:
            continue
        ins = instructions.get(pc)
        state = set(in_states[pc])

        if ins is None:
            token = "DECODE_GAP@" + hex(pc)
            definitions[token] = {
                "token": token, "kind": "UNDECODABLE_WORD_X20_EFFECT_UNKNOWN",
                "site": hex(pc),
            }
            out_state = {token}
            successors = [pc + 4] if pc + 4 <= query_pc else []
        else:
            successors, flow = _successors(ins, pc, window_start, query_pc)
            out_of_window_edges.extend(flow["out_of_window"])
            unresolved_control_flow.extend(flow["unresolved"])
            if flow["call"]:
                token = "OPAQUE_CALL@" + hex(pc)
                definitions[token] = {
                    "token": token,
                    "kind": "OPAQUE_CALL_X20_CLOBBER_NO_ABI_ASSUMPTION",
                    "site": hex(pc),
                    "mnemonic": ins.mnemonic.lower(),
                    "operands": ins.op_str,
                }
                call_barriers.append(hex(pc))
                out_state = {token}
            else:
                if ins.mnemonic.lower() == "cmp":
                    # AArch64 CMP aliases update NZCV only; X20 is a source, not a destination.
                    if any(
                        operand.type == ARM64_OP_REG
                        and _reg_name(ins, operand.reg) == "x20"
                        for operand in ins.operands
                    ):
                        non_writing_compare_sites.append(hex(pc))
                    writes_x20 = False
                else:
                    try:
                        _reads, writes = ins.regs_access()
                        writes_x20 = any(
                            _reg_name(ins, register_id) == "x20"
                            for register_id in writes
                        )
                    except Exception:
                        writes_x20 = None
                if writes_x20 is None:
                    token = "REGISTER_EFFECT_UNKNOWN@" + hex(pc)
                    definitions[token] = {
                        "token": token,
                        "kind": "REGISTER_EFFECT_UNAVAILABLE_X20_CLOBBER",
                        "site": hex(pc),
                        "mnemonic": ins.mnemonic.lower(),
                    }
                    register_effect_unknown.append(hex(pc))
                    out_state = {token}
                elif writes_x20:
                    offset = pc - base_address
                    word = bytes(text[offset:offset + 4])
                    definition = _x20_definition(ins, pc, word)
                    definitions[definition["token"]] = definition
                    out_state = {definition["token"]}
                else:
                    out_state = state
                if flow["unknown_control_flow"]:
                    token = "UNKNOWN_CONTROL_FLOW@" + hex(pc)
                    definitions[token] = {
                        "token": token,
                        "kind": "UNCLASSIFIED_CONTROL_FLOW_PATH",
                        "site": hex(pc),
                    }
                    out_state.add(token)

        for successor in successors:
            if successor < window_start or successor > query_pc:
                out_of_window_edges.append({
                    "site": hex(pc), "target": hex(successor),
                    "kind": "SUCCESSOR_OUTSIDE_BOUNDED_WINDOW",
                })
                continue
            previous = in_states.get(successor)
            merged = set(out_state) if previous is None else previous | out_state
            if len(merged) > MAX_STATE_DEFINITIONS:
                merged = {"STATE_BUDGET_EXCEEDED"}
                definitions["STATE_BUDGET_EXCEEDED"] = {
                    "token": "STATE_BUDGET_EXCEEDED",
                    "kind": "REACHING_DEFINITION_SET_BUDGET_EXCEEDED",
                }
                state_budget_exceeded = True
            if previous != merged:
                in_states[successor] = merged
                if successor not in queued:
                    queue.append(successor)
                    queued.add(successor)

    reaching = sorted(in_states.get(query_pc, set()))
    details = [definitions[token] for token in reaching if token in definitions]
    explicit = [row for row in details if row["kind"] not in {
        "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY",
        "OPAQUE_CALL_X20_CLOBBER_NO_ABI_ASSUMPTION",
        "UNDECODABLE_WORD_X20_EFFECT_UNKNOWN",
        "REGISTER_EFFECT_UNAVAILABLE_X20_CLOBBER",
        "UNCLASSIFIED_CONTROL_FLOW_PATH",
        "REACHING_DEFINITION_SET_BUDGET_EXCEEDED",
    }]
    unknown = [row for row in details if row not in explicit]

    if not reaching:
        status = "NO_PATH_FROM_BOUNDED_COVERAGE_WINDOW_START"
    elif state_budget_exceeded:
        status = "REACHING_DEFINITION_STATE_BUDGET_EXCEEDED"
    elif len(explicit) == 1 and not unknown:
        status = "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    elif len(explicit) > 1 and not unknown:
        status = "MULTIPLE_EXPLICIT_DEFINITIONS_WITHIN_BOUNDED_WINDOW"
    elif explicit and unknown:
        status = "EXPLICIT_AND_UNKNOWN_PATHS_MERGE"
    elif any(row["kind"] == "OPAQUE_CALL_X20_CLOBBER_NO_ABI_ASSUMPTION"
             for row in details):
        status = "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    elif any(row["kind"] == "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY"
             for row in details):
        status = "X20_REMAINS_UNKNOWN_FROM_WINDOW_ENTRY"
    else:
        status = "X20_EFFECT_OR_CONTROL_FLOW_UNRESOLVED"

    offset_start = window_start - base_address
    offset_end = query_pc - base_address
    return {
        "status": status,
        "query_pc": hex(query_pc),
        "coverage_range": [hex(coverage_start), hex(coverage_end)],
        "coverage_range_is_function_identity": False,
        "window_start": hex(window_start),
        "window_end_exclusive": hex(query_pc),
        "window_bytes": query_pc - window_start,
        "window_truncated_before_coverage_start": window_start > coverage_start,
        "window_sha256": hashlib.sha256(bytes(text[offset_start:offset_end])).hexdigest(),
        "reaching_definition_tokens": reaching,
        "reaching_definitions": details,
        "explicit_definition_count": len(explicit),
        "unknown_path_count": len(unknown),
        "must_have_one_explicit_definition_within_window": (
            len(explicit) == 1 and not unknown
        ),
        "x20_runtime_value_resolved": False,
        "call_barrier_sites": sorted(set(call_barriers)),
        "non_writing_compare_sites": sorted(set(non_writing_compare_sites)),
        "out_of_window_edges": [
            {"site": site, "target": target, "kind": kind}
            for site, target, kind in sorted(
                {(row["site"], row["target"], row["kind"]) for row in out_of_window_edges}
            )
        ],
        "unresolved_control_flow": unresolved_control_flow,
        "decode_gaps": decode_gaps,
        "register_effect_unknown_sites": sorted(set(register_effect_unknown)),
        "window_cfg_complete": not (
            decode_gaps or out_of_window_edges or unresolved_control_flow
            or register_effect_unknown or state_budget_exceeded
        ),
        "external_inbound_edges_scanned": False,
        "indirect_inbound_edges_resolved": False,
        "complete_function_level_reaching_definition_proven": False,
    }


def trace_register_reaching_definitions(
        text, base_address, coverage_start, coverage_end, query_pc,
        register_name, max_window_bytes=MAX_WINDOW_BYTES):
    """Trace one GPR's bounded may-reaching definitions before query_pc.

    Calls clobber the selected register without a callee-saved assumption.
    CMP is flag-only and never defines a GPR. FDE coverage is not a function
    entry; external inbound edges and runtime values remain unresolved.
    """
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    if not isinstance(register_name, str):
        raise ValueError("Register name must be a string")
    target_register = _canonical_gpr_name(register_name)
    if target_register is None or target_register == "xzr":
        raise ValueError("Unsupported target GPR")
    if any(type(value) is not int for value in
           (base_address, coverage_start, coverage_end, query_pc, max_window_bytes)):
        raise ValueError("Addresses and window bound must be integers")
    if (base_address < 0 or coverage_start < base_address
            or coverage_end <= coverage_start or query_pc < coverage_start
            or query_pc >= coverage_end or max_window_bytes <= 0
            or max_window_bytes & 3):
        raise ValueError("Invalid coverage range or query bound")
    if ((coverage_start - base_address) & 3 or (coverage_end - base_address) & 3
            or (query_pc - base_address) & 3):
        raise ValueError("AArch64 coverage/query addresses must be word-aligned")
    if coverage_end - base_address > len(text):
        raise ValueError("Coverage range leaves supplied text bytes")

    window_start = max(coverage_start, query_pc - max_window_bytes)
    window_start -= (window_start - base_address) & 3
    if window_start < coverage_start:
        window_start = coverage_start
    if window_start > query_pc:
        raise ValueError("Computed window begins after query PC")

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    instructions = {}
    decode_gaps = []
    for pc in range(window_start, query_pc, 4):
        offset = pc - base_address
        raw = bytes(text[offset:offset + 4])
        decoded = list(decoder.disasm(raw, pc))
        instructions[pc] = decoded[0] if len(decoded) == 1 and decoded[0].size == 4 else None
        if instructions[pc] is None:
            decode_gaps.append({"site": hex(pc), "word_le": raw.hex()})

    definitions = {}
    entry_token = "ENTRY_UNKNOWN@" + hex(window_start)
    definitions[entry_token] = {
        "token": entry_token,
        "kind": "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY",
        "site": hex(window_start),
        "register": target_register,
    }
    in_states = {window_start: {entry_token}}
    queue = deque([window_start])
    queued = {window_start}
    out_of_window_edges = []
    unresolved_control_flow = []
    call_barriers = []
    non_writing_compare_sites = []
    register_effect_unknown = []
    state_budget_exceeded = False

    while queue:
        pc = queue.popleft()
        queued.discard(pc)
        if pc == query_pc:
            continue
        ins = instructions.get(pc)
        state = set(in_states[pc])

        if ins is None:
            token = "DECODE_GAP@" + hex(pc)
            definitions[token] = {
                "token": token,
                "kind": "UNDECODABLE_WORD_REGISTER_EFFECT_UNKNOWN",
                "site": hex(pc),
                "register": target_register,
            }
            out_state = {token}
            successors = [pc + 4] if pc + 4 <= query_pc else []
        else:
            successors, flow = _successors(ins, pc, window_start, query_pc)
            out_of_window_edges.extend(flow["out_of_window"])
            unresolved_control_flow.extend(flow["unresolved"])
            if flow["call"]:
                token = "OPAQUE_CALL@" + hex(pc)
                definitions[token] = {
                    "token": token,
                    "kind": "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION",
                    "site": hex(pc),
                    "register": target_register,
                    "mnemonic": ins.mnemonic.lower(),
                    "operands": ins.op_str,
                    "read_registers": [],
                    "memory_operands": [],
                }
                call_barriers.append(hex(pc))
                out_state = {token}
            else:
                if ins.mnemonic.lower() == "cmp":
                    if any(
                        operand.type == ARM64_OP_REG
                        and _canonical_gpr_name(ins.reg_name(operand.reg)) == target_register
                        for operand in ins.operands
                    ):
                        non_writing_compare_sites.append(hex(pc))
                    writes_target = False
                else:
                    try:
                        _reads, writes = ins.regs_access()
                        writes_target = any(
                            _canonical_gpr_name(ins.reg_name(register_id)) == target_register
                            for register_id in writes
                        )
                    except Exception:
                        writes_target = None

                if writes_target is None:
                    token = "REGISTER_EFFECT_UNKNOWN@" + hex(pc)
                    definitions[token] = {
                        "token": token,
                        "kind": "REGISTER_EFFECT_UNAVAILABLE_CLOBBER",
                        "site": hex(pc),
                        "register": target_register,
                        "mnemonic": ins.mnemonic.lower(),
                        "read_registers": None,
                        "memory_operands": _memory_operand_rows(ins),
                    }
                    register_effect_unknown.append(hex(pc))
                    out_state = {token}
                elif writes_target:
                    offset = pc - base_address
                    word = bytes(text[offset:offset + 4])
                    operands = [_operand_shape(ins, operand) for operand in ins.operands]
                    mnemonic = ins.mnemonic.lower()
                    kind = "EXPLICIT_REGISTER_WRITE_VALUE_UNRESOLVED"
                    if mnemonic == "mov" and len(operands) >= 2:
                        if operands[1].get("kind") == "register":
                            kind = "REGISTER_COPY"
                        elif operands[1].get("kind") == "immediate":
                            kind = "IMMEDIATE_COPY_VALUE_REQUIRES_ARCHITECTURAL_DECODE"
                    elif mnemonic == "adrp":
                        kind = "PC_RELATIVE_PAGE_DEFINITION"
                    elif mnemonic.startswith(("ldr", "ldp", "ldur", "ldnp")):
                        kind = "MEMORY_LOAD_DEFINITION"
                    elif mnemonic in ("add", "sub", "adds", "subs"):
                        kind = "ARITHMETIC_DEFINITION"
                    read_registers = _read_register_names(ins)
                    definition = {
                        "token": "DEF@" + hex(pc),
                        "site": hex(pc),
                        "word_le": word.hex(),
                        "register": target_register,
                        "mnemonic": mnemonic,
                        "operands": ins.op_str,
                        "operand_shape": operands,
                        "read_registers": read_registers,
                        "register_reads_complete": read_registers is not None,
                        "memory_operands": _memory_operand_rows(ins),
                        "kind": kind,
                        "runtime_value_verified": False,
                    }
                    definitions[definition["token"]] = definition
                    out_state = {definition["token"]}
                else:
                    out_state = state

                if flow["unknown_control_flow"]:
                    token = "UNKNOWN_CONTROL_FLOW@" + hex(pc)
                    definitions[token] = {
                        "token": token,
                        "kind": "UNCLASSIFIED_CONTROL_FLOW_PATH",
                        "site": hex(pc),
                        "register": target_register,
                    }
                    out_state.add(token)

        for successor in successors:
            if successor < window_start or successor > query_pc:
                out_of_window_edges.append({
                    "site": hex(pc), "target": hex(successor),
                    "kind": "SUCCESSOR_OUTSIDE_BOUNDED_WINDOW",
                })
                continue
            previous = in_states.get(successor)
            merged = set(out_state) if previous is None else previous | out_state
            if len(merged) > MAX_STATE_DEFINITIONS:
                merged = {"STATE_BUDGET_EXCEEDED"}
                definitions["STATE_BUDGET_EXCEEDED"] = {
                    "token": "STATE_BUDGET_EXCEEDED",
                    "kind": "REACHING_DEFINITION_SET_BUDGET_EXCEEDED",
                    "register": target_register,
                }
                state_budget_exceeded = True
            if previous != merged:
                in_states[successor] = merged
                if successor not in queued:
                    queue.append(successor)
                    queued.add(successor)

    reaching = sorted(in_states.get(query_pc, set()))
    details = [definitions[token] for token in reaching if token in definitions]
    unknown_kinds = {
        "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY",
        "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION",
        "UNDECODABLE_WORD_REGISTER_EFFECT_UNKNOWN",
        "REGISTER_EFFECT_UNAVAILABLE_CLOBBER",
        "UNCLASSIFIED_CONTROL_FLOW_PATH",
        "REACHING_DEFINITION_SET_BUDGET_EXCEEDED",
    }
    explicit = [row for row in details if row["kind"] not in unknown_kinds]
    unknown = [row for row in details if row["kind"] in unknown_kinds]

    if not reaching:
        status = "NO_PATH_FROM_BOUNDED_COVERAGE_WINDOW_START"
    elif state_budget_exceeded:
        status = "REACHING_DEFINITION_STATE_BUDGET_EXCEEDED"
    elif len(explicit) == 1 and not unknown:
        status = "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    elif len(explicit) > 1 and not unknown:
        status = "MULTIPLE_EXPLICIT_DEFINITIONS_WITHIN_BOUNDED_WINDOW"
    elif explicit and unknown:
        status = "EXPLICIT_AND_UNKNOWN_PATHS_MERGE"
    elif any(row["kind"] == "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION"
             for row in details):
        status = "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    elif any(row["kind"] == "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY"
             for row in details):
        status = "REGISTER_REMAINS_UNKNOWN_FROM_BOUNDED_WINDOW_ENTRY"
    else:
        status = "REGISTER_EFFECT_OR_CONTROL_FLOW_UNRESOLVED"

    offset_start = window_start - base_address
    offset_end = query_pc - base_address
    return {
        "status": status,
        "register": target_register,
        "query_pc": hex(query_pc),
        "coverage_range": [hex(coverage_start), hex(coverage_end)],
        "coverage_range_is_function_identity": False,
        "window_start": hex(window_start),
        "window_end_exclusive": hex(query_pc),
        "window_bytes": query_pc - window_start,
        "window_truncated_before_coverage_start": window_start > coverage_start,
        "window_sha256": hashlib.sha256(bytes(text[offset_start:offset_end])).hexdigest(),
        "reaching_definition_tokens": reaching,
        "reaching_definitions": details,
        "explicit_definition_count": len(explicit),
        "unknown_path_count": len(unknown),
        "call_barrier_sites": sorted(set(call_barriers)),
        "non_writing_compare_sites": sorted(set(non_writing_compare_sites)),
        "out_of_window_edges": [
            {"site": site, "target": target, "kind": kind}
            for site, target, kind in sorted({
                (row["site"], row["target"], row["kind"])
                for row in out_of_window_edges
            })
        ],
        "unresolved_control_flow": unresolved_control_flow,
        "decode_gaps": decode_gaps,
        "register_effect_unknown_sites": sorted(set(register_effect_unknown)),
        "window_cfg_complete": not (
            decode_gaps or out_of_window_edges or unresolved_control_flow
            or register_effect_unknown or state_budget_exceeded
        ),
        "register_value_resolved": False,
        "numeric_value_proven": False,
        "external_inbound_edges_scanned": False,
        "indirect_inbound_edges_resolved": False,
        "function_identity_verified": False,
        "complete_function_level_reaching_definition_proven": False,
    }


def _trace_register_source_chain(
        text, base_address, coverage_start, coverage_end, query_pc,
        register_name, depth=0, max_depth=2, visited=None):
    target_register = _canonical_gpr_name(register_name)
    if target_register is None or target_register == "xzr":
        raise ValueError("Unsupported source register")
    seen = set(visited or ())
    key = (query_pc, target_register)
    if key in seen:
        return {
            "register": target_register,
            "query_pc": hex(query_pc),
            "cycle_guarded": True,
            "source_chains": [],
        }
    seen.add(key)
    trace = trace_register_reaching_definitions(
        text, base_address, coverage_start, coverage_end, query_pc,
        target_register
    )
    node = {
        "register": target_register,
        "query_pc": hex(query_pc),
        "trace": trace,
        "source_chains": [],
        "recursion_depth": depth,
        "max_recursion_depth": max_depth,
    }
    if depth >= max_depth:
        return node

    blocked = {
        "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY",
        "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION",
        "UNDECODABLE_WORD_REGISTER_EFFECT_UNKNOWN",
        "REGISTER_EFFECT_UNAVAILABLE_CLOBBER",
        "UNCLASSIFIED_CONTROL_FLOW_PATH",
        "REACHING_DEFINITION_SET_BUDGET_EXCEEDED",
    }
    for definition in trace["reaching_definitions"]:
        if definition["kind"] in blocked:
            continue
        for source_register in definition.get("read_registers") or []:
            if source_register in ("xzr", target_register):
                continue
            node["source_chains"].append({
                "definition_site": definition["site"],
                "source_register": source_register,
                "origin": _trace_register_source_chain(
                    text, base_address, coverage_start, coverage_end,
                    int(definition["site"], 16), source_register,
                    depth + 1, max_depth, seen
                ),
            })
    return node


def _collect_memory_source_loads(text, text_va, callers):
    contexts = {}
    for caller in callers:
        trace = caller.get("x20_reaching_definitions")
        coverage = caller.get("fde_coverage_range")
        if trace is None or coverage is None:
            continue
        coverage_start, coverage_end = (int(value, 16) for value in coverage)
        for definition in trace["reaching_definitions"]:
            site = definition.get("site")
            if (site not in X20_MEMORY_SOURCE_SITES
                    or definition.get("kind") != "MEMORY_LOAD_DEFINITION"):
                continue
            key = (site, coverage_start, coverage_end)
            row = contexts.setdefault(key, {
                "site": site,
                "word_le": definition["word_le"],
                "mnemonic": definition["mnemonic"],
                "operands": definition["operands"],
                "memory_operands": definition.get("memory_operands", []),
                "call_sites": set(),
                "coverage_range": [hex(coverage_start), hex(coverage_end)],
            })
            row["call_sites"].add(caller["call_site"])

    result = []
    for key in sorted(contexts, key=lambda item: (int(item[0], 16), item[1], item[2])):
        row = contexts[key]
        memory_operands = []
        for operand in row["memory_operands"]:
            register_origins = {}
            for role in ("base", "index"):
                register_name = operand.get(role)
                if register_name is None or register_name == "xzr":
                    continue
                register_origins[role] = _trace_register_source_chain(
                    text, text_va, key[1], key[2], int(row["site"], 16),
                    register_name
                )
            memory_operands.append({
                **operand,
                "register_origins": register_origins,
            })
        result.append({
            "site": row["site"],
            "word_le": row["word_le"],
            "mnemonic": row["mnemonic"],
            "operands": row["operands"],
            "coverage_range": row["coverage_range"],
            "call_sites": sorted(row["call_sites"]),
            "memory_operands": memory_operands,
            "loaded_value_resolved": False,
            "object_identity_verified": False,
        })

    observed_sites = {row["site"] for row in result}
    if not X20_MEMORY_SOURCE_SITES.issubset(observed_sites):
        missing = sorted(X20_MEMORY_SOURCE_SITES - observed_sites)
        raise ValueError("Pinned X20 memory-source sites changed: " + ", ".join(missing))
    return result


def _saved_x20_slot(cfi):
    recovery = cfi.get("sp_relative_recovery", {})
    if recovery.get("status") != "SP_RELATIVE_RECOVERY_AVAILABLE":
        return None
    return next((row for row in recovery.get("stack_slots", [])
                 if row.get("register") == "x20"), None)


def inspect(nso):
    unwind = inspect_unwind(nso)
    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned Switch text segment layout changed")
    text_va, text, _stored = rows[0]

    callers = []
    for row in unwind["caller_cfi_states"]:
        item = {
            "call_site": row["call_site"],
            "branch_kind": row["branch_kind"],
            "cfi_status": row["status"],
            "fde_range_is_coverage_only": True,
        }
        if row["status"] != "DECODED_CFI_STATE":
            item["fde_coverage_range"] = None
            item["x20_reaching_definitions"] = None
            item["saved_caller_x20_slot"] = None
            callers.append(item)
            continue

        cfi = row["cfi"]
        coverage_start = int(row["fde_start"], 16)
        coverage_end = int(row["fde_end_exclusive"], 16)
        site = int(row["call_site"], 16)
        item["fde_coverage_range"] = [hex(coverage_start), hex(coverage_end)]
        item["saved_caller_x20_slot"] = _saved_x20_slot(cfi)
        item["x20_cfi_rule"] = cfi["register_rules"].get("20", {"kind": "unspecified"})
        item["x20_reaching_definitions"] = trace_x20_reaching_definitions(
            text, text_va, coverage_start, coverage_end, site
        )
        callers.append(item)

    status_counts = {}
    saved_slot_count = 0
    for row in callers:
        trace = row["x20_reaching_definitions"]
        status = trace["status"] if trace is not None else row["cfi_status"]
        status_counts[status] = status_counts.get(status, 0) + 1
        if row["saved_caller_x20_slot"] is not None:
            saved_slot_count += 1

    table_paths = [row for row in callers if row["call_site"] in TABLE_PATH_CALLS]
    if {row["call_site"] for row in table_paths} != TABLE_PATH_CALLS:
        raise ValueError("Pinned table-path helper callsites are missing from caller census")

    memory_source_loads = _collect_memory_source_loads(text, text_va, callers)
    source_register_trace_count = sum(
        len(operand["register_origins"])
        for load in memory_source_loads
        for operand in load["memory_operands"]
    )
    return {
        "status": "PINNED_FILELOAD_X20_MEMORY_SOURCE_REGISTER_STATIC_ONLY",
        "original_main_sha256": unwind["original_main_sha256"],
        "original_main_bytes": unwind["original_main_bytes"],
        "text_sha256": unwind["text_sha256"],
        "caller_count": len(callers),
        "saved_caller_x20_slot_count": saved_slot_count,
        "x20_reaching_definition_status_counts": dict(sorted(status_counts.items())),
        "table_path_callers": table_paths,
        "memory_source_load_count": len(memory_source_loads),
        "memory_source_register_trace_count": source_register_trace_count,
        "memory_source_chain_max_depth": 2,
        "memory_source_loads": memory_source_loads,
        "callers": callers,
        "analysis_scope": {
            "FDE_ranges_are_unwind_coverage_only": True,
            "bounded_window_entry_x20_is_unknown": True,
            "in_window_direct_conditional_and_unconditional_edges_followed": True,
            "out_of_window_edges_recorded_not_followed": True,
            "all_calls_are_opaque_register_clobber_barriers": True,
            "CMP_is_flag_only_and_never_a_GPR_definition": True,
            "source_register_chains_are_bounded_to_two_edges": True,
            "AAPCS64_or_cross_os_callee_saved_register_assumption": False,
            "external_direct_inbound_edges_scanned": False,
            "indirect_inbound_edges_resolved": False,
            "loaded_memory_values_resolved": False,
            "current_x20_runtime_value_resolved": False,
        },
        "limits": {
            "function_identity_verified": False,
            "function_extent_verified": False,
            "br_x2_target_resolved": False,
            "callback_identity_verified": False,
            "object_type_verified": False,
            "memory_source_register_values_resolved": False,
            "loaded_memory_values_resolved": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_async_rollback_unbind_destructor_verified": False,
            "native_consumer_abi_verified": False,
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
    raise SystemExit("Use tests/test_fileload_x20_provenance.py")

