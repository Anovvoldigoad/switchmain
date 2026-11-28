"""Bounded static trace of FileLoad's nested direct callee and dispatch edges."""
import hashlib
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_IMM
from .fileload_x20_provenance import _trace_register_source_chain
from .native_cpk_graph import MAIN_SHA256, direct_branch
from .native_fileload_call_target import _cfi_for_pc
from .native_fileload_registration_target import analyze_window
from .native_fileload_table_access import scan_direct_b_bl_inbound
from .native_fileload_unwind import discover_metadata
from .nso_profile import segments

CALLSITE, CALL_TARGET = 0x116B864, 0x12155A0
CORRIDOR_START, CORRIDOR_END = 0x116B390, 0x116B3F0
BRANCH_SITES = (0x116B3B4, 0x116B3B8)
MAX_FDE_TAIL_BYTES, MAX_REACHED = 0x10000, 4096


def _hex(value):
    return "0x%x" % value


def _decode(text, pc):
    if not isinstance(text, (bytes, bytearray, memoryview)) or type(pc) is not int:
        raise ValueError("Invalid text or instruction address")
    if pc < 0 or (pc & 3) or pc + 4 > len(text):
        raise ValueError("Unaligned instruction or instruction outside text")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    rows = list(decoder.disasm(bytes(text[pc:pc + 4]), pc, count=1))
    if len(rows) != 1 or rows[0].size != 4:
        raise ValueError("Instruction did not decode as one AArch64 word")
    return rows[0]


def decode_conditional_edge(text, pc):
    ins = _decode(text, pc)
    mnemonic = ins.mnemonic.lower()
    if not (mnemonic.startswith("b.") or mnemonic in {"cbz", "cbnz", "tbz", "tbnz"}):
        raise ValueError("Expected conditional branch at " + _hex(pc))
    immediates = [op.imm for op in ins.operands if op.type == ARM64_OP_IMM]
    if not immediates:
        raise ValueError("Conditional branch has no immediate target")
    target, fallthrough = immediates[-1], pc + 4
    if (type(target) is not int or target < 0 or (target & 3)
            or target + 4 > len(text) or fallthrough + 4 > len(text)):
        raise ValueError("Conditional successor leaves aligned text")
    target_ins, fallthrough_ins = _decode(text, target), _decode(text, fallthrough)
    kind = ("NZCV_CONDITION" if mnemonic.startswith("b.") else
            "REGISTER_ZERO_TEST" if mnemonic in {"cbz", "cbnz"} else
            "REGISTER_BIT_TEST")
    predicate_registers = [ins.reg_name(ins.operands[0].reg).lower()] if mnemonic in {"cbz", "cbnz", "tbz", "tbnz"} else []
    reads, writes = ins.regs_access()
    material = bytes(text[pc:pc + 4]) + bytes(text[target:target + 4]) + bytes(text[fallthrough:fallthrough + 4])
    return {
        "site": _hex(pc), "word_le": bytes(text[pc:pc + 4]).hex(),
        "mnemonic": mnemonic, "operands": ins.op_str,
        "predicate_kind": kind, "predicate_registers": predicate_registers,
        "predicate": mnemonic[2:] if mnemonic.startswith("b.") else mnemonic,
        "registers_read": sorted({ins.reg_name(r).lower() for r in reads}),
        "registers_written": sorted({ins.reg_name(r).lower() for r in writes}),
        "target": _hex(target), "fallthrough": _hex(fallthrough),
        "target_first_instruction": {
            "word_le": bytes(text[target:target + 4]).hex(),
            "mnemonic": target_ins.mnemonic.lower(), "operands": target_ins.op_str,
        },
        "fallthrough_first_instruction": {
            "word_le": bytes(text[fallthrough:fallthrough + 4]).hex(),
            "mnemonic": fallthrough_ins.mnemonic.lower(), "operands": fallthrough_ins.op_str,
        },
        "branch_and_successor_words_sha256": hashlib.sha256(material).hexdigest(),
        "predicate_evaluated": False, "nzcv_provenance_resolved": False,
        "runtime_path_feasibility_resolved": False,
    }


def _reachable(graph, start, lo, hi):
    rows = {int(row["pc"], 16): row for row in graph["decoded_reachable_instructions"]}
    pending, reached = [start], set()
    while pending:
        pc = pending.pop()
        if pc in reached or pc not in rows:
            continue
        reached.add(pc)
        for edge in rows[pc]["successors"]:
            target = edge.get("target")
            if target is not None and lo <= int(target, 16) < hi:
                pending.append(int(target, 16))
    return reached


def analyze_corridor(text, start=CORRIDOR_START, end=CORRIDOR_END, sites=BRANCH_SITES,
                     register_trace_range=None):
    if (type(start) is not int or type(end) is not int or start < 0
            or end > len(text) or end <= start or (start & 3) or (end & 3)):
        raise ValueError("Invalid aligned corridor")
    graph = analyze_window(text, start, end, max_reached=256)
    rows = {int(row["pc"], 16): row for row in graph["decoded_reachable_instructions"]}
    edges = []
    for site in sites:
        edge = decode_conditional_edge(text, site)
        row = rows.get(site)
        if row is None:
            raise ValueError("Conditional branch is not reachable from corridor start")
        observed = {item.get("target") for item in row["successors"]}
        if edge["target"] not in observed or edge["fallthrough"] not in observed:
            raise ValueError("Decoded branch successors disagree with bounded CFG")
        a, b = int(edge["target"], 16), int(edge["fallthrough"], 16)
        edge["target_path_reachable_nodes"] = [_hex(x) for x in sorted(_reachable(graph, a, start, end))]
        edge["fallthrough_path_reachable_nodes"] = [_hex(x) for x in sorted(_reachable(graph, b, start, end))]
        edge["common_bounded_path_joins"] = sorted(
            set(edge["target_path_reachable_nodes"]) & set(edge["fallthrough_path_reachable_nodes"]),
            key=lambda x: int(x, 16),
        )
        edge["join_is_only_syntactic_within_window"] = True
        edge["predicate_register_traces"] = {}
        if register_trace_range is not None:
            lo, hi = register_trace_range
            for register in edge["predicate_registers"]:
                edge["predicate_register_traces"][register] = _trace_register_source_chain(
                    text, 0, lo, hi, site, register, max_depth=2
                )
        edges.append(edge)
    result = {
        "window": graph, "conditional_edges": edges,
        "both_successors_traced": len(edges) == len(sites),
        "path_join_analysis_bounded": True,
        "branch_predicates_evaluated": False,
        "branch_flags_provenance_resolved": False,
        "function_extent_verified": False,
        "control_flow_complete_within_fde_tail": not any((
            graph["reached_undecodable_words"], graph["unresolved_indirect_call_sites"],
            graph["indirect_terminators"], graph["out_of_window_or_unknown_edges"])),
    }
    if register_trace_range is not None:
        lo, hi = register_trace_range
        result["dispatch_register_traces"] = {
            "x2_at_br": _trace_register_source_chain(text, 0, lo, hi, 0x116B3D0, "x2", max_depth=2),
            "x8_at_ldr": _trace_register_source_chain(text, 0, lo, hi, 0x116B3C4, "x8", max_depth=2),
        }
    return result

def analyze_nested_target(text, callsite, target, fde_start, fde_end):
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    addresses = (callsite, target, fde_start, fde_end)
    if any(type(x) is not int or x < 0 or (x & 3) for x in addresses):
        raise ValueError("Call/FDE addresses must be nonnegative aligned integers")
    if callsite + 4 > len(text) or fde_end > len(text) or not fde_start <= target < fde_end:
        raise ValueError("Callsite or target is outside executable/FDE bounds")
    tail = fde_end - target
    if tail <= 0 or tail > MAX_FDE_TAIL_BYTES:
        raise ValueError("Nested FDE tail exceeds analysis bound")
    branch = direct_branch(int.from_bytes(text[callsite:callsite + 4], "little"), callsite)
    if branch != ("BL", target):
        raise ValueError("Nested callsite is not the expected direct BL")
    graph = analyze_window(text, target, fde_end, max_reached=MAX_REACHED)
    returns = graph["return_sites"]
    if len(returns) > 64:
        raise ValueError("Nested return-site count exceeds bound")
    x0_returns = [{
        "ret_site": site,
        "trace": _trace_register_source_chain(text, 0, target, fde_end, int(site, 16), "x0", max_depth=1),
        "value_or_return_semantics_resolved": False,
    } for site in returns]
    return {
        "status": "PINNED_FILELOAD_NESTED_DIRECT_CALLEE_BOUNDED_CFG_STATIC_ONLY",
        "callsite": {"address": _hex(callsite), "word_le": bytes(text[callsite:callsite + 4]).hex(),
                     "branch_kind": branch[0], "target": _hex(branch[1])},
        "call_target": _hex(target),
        "direct_B_BL_inbound": scan_direct_b_bl_inbound(text, target),
        "fde_coverage": {"start": _hex(fde_start), "end_exclusive": _hex(fde_end),
                         "tail_start": _hex(target), "tail_bytes": tail,
                         "range_is_unwind_coverage_not_function_identity": True,
                         "function_entry_or_extent_verified": False},
        "bounded_cfg": graph,
        "control_flow_complete_within_bounded_tail": not any((
            graph["reached_undecodable_words"], graph["unresolved_indirect_call_sites"],
            graph["indirect_terminators"], graph["out_of_window_or_unknown_edges"])),
        "direct_call_targets_are_opaque": True,
        "indirect_call_targets_are_unresolved": True,
        "stack_memory_operands": [x for x in graph["memory_operands"] if x.get("base_register") == "sp"],
        "reachable_return_sites": returns, "architectural_x0_at_returns": x0_returns,
        "limits": {"function_identity_verified": False, "function_extent_verified": False,
                   "native_consumer_abi_verified": False, "ownership_lifecycle_verified": False,
                   "lock_unlock_semantics_verified": False, "async_completion_verified": False,
                   "rollback_unbind_destructor_verified": False, "archive_precedence_verified": False,
                   "emulated_arm64_analyzer_test": False, "uzuy_runtime_tested": False,
                   "gameplay_tested": False, "native_hook_added": False,
                   "full_moddingapi": False, "ready_for_gameplay_test": False, "emulator_tested": False},
    }


def inspect(nso):
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    text_va, text, _ = rows[0]
    metadata = discover_metadata(rows)
    selected = metadata.get("selected")
    if selected is None:
        raise ValueError("Pinned main has no selected CFI metadata source")
    fdes = metadata["fde_records"]
    caller = [x for x in fdes if x["start"] <= CALLSITE < x["end"]]
    target = [x for x in fdes if x["start"] <= CALL_TARGET < x["end"]]
    if len(caller) != 1 or len(target) != 1:
        raise ValueError("Nested caller or target lacks unique FDE coverage")
    nested = analyze_nested_target(text, CALLSITE, CALL_TARGET, target[0]["start"], target[0]["end"])
    segment_va, segment_data, _ = rows[selected["segment_index"]]
    nested["callsite_cfi"] = _cfi_for_pc(segment_data, segment_va, text_va, len(text), fdes, CALLSITE)
    nested["target_cfi"] = _cfi_for_pc(segment_data, segment_va, text_va, len(text), fdes, CALL_TARGET)
    nested["return_site_cfi"] = [
        _cfi_for_pc(segment_data, segment_va, text_va, len(text), fdes, int(site, 16))
        for site in nested["reachable_return_sites"]
    ]
    nested["caller_fde"] = {
        "start": _hex(caller[0]["start"]), "end_exclusive": _hex(caller[0]["end"]),
        "fde_sha256": caller[0]["fde_sha256"],
        "range_is_unwind_coverage_not_function_identity": True,
    }
    nested["nested_callsite_registers"] = {
        reg: _trace_register_source_chain(text, 0, caller[0]["start"], caller[0]["end"],
                                          CALLSITE, reg, max_depth=2)
        for reg in ("x0", "x1", "x8")
    }
    corridor_fdes = [x for x in fdes if x["start"] <= CORRIDOR_START < x["end"]]
    if (len(corridor_fdes) != 1 or corridor_fdes[0]["start"] != CORRIDOR_START
            or corridor_fdes[0]["end"] != CORRIDOR_END):
        raise ValueError("Dispatch corridor lacks expected unique FDE coverage")
    corridor = analyze_corridor(text, CORRIDOR_START, CORRIDOR_END, BRANCH_SITES,
                                (corridor_fdes[0]["start"], corridor_fdes[0]["end"]))
    corridor["fde_coverage"] = {
        "start": _hex(corridor_fdes[0]["start"]),
        "end_exclusive": _hex(corridor_fdes[0]["end"]),
        "fde_sha256": corridor_fdes[0]["fde_sha256"],
        "range_is_unwind_coverage_not_function_identity": True,
    }
    return {
        "status": "PINNED_FILELOAD_NESTED_CALLEE_AND_CONDITIONAL_EDGES_STATIC_ONLY",
        "original_main_sha256": digest, "original_main_bytes": len(nso),
        "text_sha256": hashlib.sha256(text).hexdigest(), "metadata_status": metadata["status"],
        "nested_callee": nested, "dispatch_corridor": corridor,
        "limits": {"function_identity_or_extent_verified": False,
                   "runtime_register_values_resolved": False,
                   "condition_flags_provenance_resolved": False,
                   "branch_predicates_evaluated": False, "object_type_verified": False,
                   "callback_identity_or_invocation_verified": False,
                   "native_consumer_abi_verified": False, "ownership_lifecycle_verified": False,
                   "lock_unlock_semantics_verified": False, "async_completion_verified": False,
                   "rollback_unbind_destructor_verified": False, "archive_precedence_verified": False,
                   "emulated_arm64_analyzer_test": False, "uzuy_runtime_tested": False,
                   "gameplay_tested": False, "native_hook_added": False,
                   "full_moddingapi": False, "ready_for_gameplay_test": False, "emulator_tested": False},
    }


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_nested_call.py")
