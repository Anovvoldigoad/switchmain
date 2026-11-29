"""Read-only analysis of exact FileLoad call barriers and direct targets.

FDE records are used only as unwind-coverage bounds. No ABI, function identity,
runtime register value, object type, ownership, or lifecycle is inferred.
"""
import hashlib
import json

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_REG

from .fileload_x20_provenance import _trace_register_source_chain
from .native_cpk_graph import MAIN_SHA256, direct_branch
from .native_fileload_call_target import (
    MAX_FDE_TAIL_BYTES,
    _cfi_for_pc,
    analyze_bounded_callee,
)
from .native_fileload_registration_target import analyze_window
from .native_fileload_unwind import discover_metadata
from .nso_profile import segments

CALLSITE_REGISTERS = tuple("x%d" % index for index in range(9))
INDIRECT_CALL_MNEMONICS = {"blr", "blraa", "blrab", "blraaz", "blrabz"}
TARGET_WINDOW_BYTES = 0x100
TARGET_WINDOW_INSTRUCTIONS = 256

EXPECTED_CALLSITES = {
    "0xc1413c": ("call", "0xc16e88"),
    "0xc1415c": ("call", "0x12f37d0"),
    "0xcd6694": ("call", "0xd53ed8"),
    "0xcd66b8": ("indirect_call_unresolved", None),
}


def _hex(value):
    return "0x%x" % value


def _canonical_gpr(name):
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


def decode_callsite(text, site, kind, expected_target):
    """Decode one exact call instruction and verify its reported edge."""
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    if type(site) is not int or site < 0 or (site & 3) or site + 4 > len(text):
        raise ValueError("Callsite must be aligned and inside executable text")
    if kind not in ("call", "indirect_call_unresolved"):
        raise ValueError("Unsupported call-barrier kind")
    word_bytes = bytes(text[site:site + 4])
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    rows = list(decoder.disasm(word_bytes, site, count=1))
    if len(rows) != 1 or rows[0].size != 4:
        raise ValueError("Callsite word did not decode as one AArch64 instruction")
    ins = rows[0]
    mnemonic = ins.mnemonic.lower()
    try:
        reads, writes = ins.regs_access()
    except Exception as exc:
        raise ValueError("Callsite register effects are not decodable") from exc
    read_names = sorted({
        name for register_id in reads
        if (name := _canonical_gpr(ins.reg_name(register_id))) is not None
    })
    write_names = sorted({
        name for register_id in writes
        if (name := _canonical_gpr(ins.reg_name(register_id))) is not None
    })

    if kind == "call":
        branch = direct_branch(int.from_bytes(word_bytes, "little"), site)
        if mnemonic != "bl" or branch != ("BL", expected_target):
            raise ValueError("Direct callsite bytes disagree with the reported BL edge")
        if expected_target is None:
            raise ValueError("Direct BL edge is missing its expected target")
        return {
            "site": _hex(site),
            "word_le": word_bytes.hex(),
            "word_sha256": hashlib.sha256(word_bytes).hexdigest(),
            "mnemonic": mnemonic,
            "operands": ins.op_str,
            "branch_kind": "BL",
            "direct_target": _hex(branch[1]),
            "target_register": None,
            "authentication_modifier_register": None,
            "register_reads": read_names,
            "register_writes": write_names,
            "target_value_resolved_from_instruction": True,
        }

    if mnemonic not in INDIRECT_CALL_MNEMONICS or expected_target is not None:
        raise ValueError("Indirect callsite bytes disagree with the reported edge")
    register_operands = [
        _canonical_gpr(ins.reg_name(operand.reg))
        for operand in ins.operands if operand.type == ARM64_OP_REG
    ]
    if not register_operands or register_operands[0] is None:
        raise ValueError("Indirect call has no supported target-register operand")
    return {
        "site": _hex(site),
        "word_le": word_bytes.hex(),
        "word_sha256": hashlib.sha256(word_bytes).hexdigest(),
        "mnemonic": mnemonic,
        "operands": ins.op_str,
        "branch_kind": "INDIRECT_CALL",
        "direct_target": None,
        "target_register": register_operands[0],
        "authentication_modifier_register": (
            register_operands[1] if len(register_operands) > 1 else None
        ),
        "register_reads": read_names,
        "register_writes": write_names,
        "target_value_resolved_from_instruction": False,
    }


def map_fde_coverage(address, fdes):
    """Map an address to zero, one, or multiple unwind-coverage records."""
    if type(address) is not int or address < 0 or (address & 3):
        raise ValueError("FDE query address must be nonnegative and aligned")
    if not isinstance(fdes, list):
        raise ValueError("FDE inventory must be a list")
    matches = [
        row for row in fdes
        if type(row.get("start")) is int and type(row.get("end")) is int
        and row["start"] <= address < row["end"]
    ]
    if len(matches) != 1:
        return {
            "status": "UNMAPPED" if not matches else "AMBIGUOUS",
            "matching_fde_count": len(matches),
            "function_identity_verified": False,
        }
    row = matches[0]
    return {
        "status": "UNIQUE_FDE_COVERAGE",
        "matching_fde_count": 1,
        "fde": row,
        "fde_coverage": {
            "start": _hex(row["start"]),
            "end_exclusive": _hex(row["end"]),
            "fde_offset": _hex(row["fde_offset"]),
            "cie_offset": _hex(row["cie_offset"]),
            "fde_sha256": row["fde_sha256"],
            "range_is_unwind_coverage_not_function_identity": True,
            "function_identity_or_extent_verified": False,
        },
        "function_identity_verified": False,
    }


def group_call_barriers(rows, stateful_slices=None):
    """Deduplicate CFG observations and restore parent lineage from their seed slices."""
    if not isinstance(rows, list):
        raise ValueError("Call-barrier rows must be a list")
    if stateful_slices is not None and not isinstance(stateful_slices, list):
        raise ValueError("Call-barrier stateful slices must be a list")
    lineage = {}
    for item in stateful_slices or []:
        if (not isinstance(item, dict) or not isinstance(item.get("target"), str)
                or not isinstance(item.get("source_edges"), list)
                or not isinstance(item.get("slice"), dict)
                or not isinstance(item["slice"].get("call_barriers"), list)):
            raise ValueError("Malformed call-barrier parent slice")
        for call in item["slice"]["call_barriers"]:
            if not isinstance(call, dict):
                raise ValueError("Malformed call-barrier parent observation")
            key = (item["target"], call.get("site"), call.get("kind"), call.get("target"))
            lineage.setdefault(key, [])
            for edge in item["source_edges"]:
                if edge not in lineage[key]:
                    lineage[key].append(edge)
    groups = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("site"), str)
                or not isinstance(row.get("kind"), str)
                or row.get("kind") not in ("call", "indirect_call_unresolved")
                or not isinstance(row.get("caller_address_state"), dict)
                or not isinstance(row.get("register_reads"), list)
                or not isinstance(row.get("register_writes"), list)
                or (row.get("source_edges") is not None
                    and not isinstance(row.get("source_edges"), list))):
            raise ValueError("Malformed call-barrier row")
        try:
            site = int(row["site"], 16)
            target = None if row.get("target") is None else int(row["target"], 16)
        except (TypeError, ValueError) as exc:
            raise ValueError("Malformed call-barrier address") from exc
        if site < 0 or (site & 3) or (target is not None and (target < 0 or (target & 3))):
            raise ValueError("Call-barrier addresses must be aligned")
        followup = row.get("followup_target")
        source_edges = row.get("source_edges")
        if source_edges is None:
            source_edges = lineage.get((followup, row["site"], row["kind"], row.get("target")), [])
        if not isinstance(source_edges, list):
            raise ValueError("Call-barrier source lineage is malformed")
        state = row["caller_address_state"]
        state_hash = hashlib.sha256(
            json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        key = (row["site"], row["kind"], row.get("target"))
        group = groups.setdefault(key, {
            "site": row["site"],
            "kind": row["kind"],
            "target": row.get("target"),
            "state_variants": {},
            "source_edges": [],
            "followup_targets": set(),
            "register_reads": set(),
            "register_writes": set(),
            "observation_count": 0,
        })
        group["observation_count"] += 1
        group["state_variants"].setdefault(state_hash, state)
        for edge in source_edges:
            if not isinstance(edge, dict):
                raise ValueError("Call-barrier source edge is malformed")
            if edge not in group["source_edges"]:
                group["source_edges"].append(edge)
        if followup is not None:
            if not isinstance(followup, str):
                raise ValueError("Call-barrier follow-up target is malformed")
            group["followup_targets"].add(followup)
        group["register_reads"].update(
            value for value in row["register_reads"] if isinstance(value, str)
        )
        group["register_writes"].update(
            value for value in row["register_writes"] if isinstance(value, str)
        )

    result = []
    for key in sorted(groups, key=lambda item: (int(item[0], 16), item[1], item[2] or "")):
        row = groups[key]
        result.append({
            "site": row["site"],
            "kind": row["kind"],
            "target": row["target"],
            "observation_count": row["observation_count"],
            "caller_address_state_variant_count": len(row["state_variants"]),
            "caller_address_state_variants": [
                {"sha256": digest, "state": state}
                for digest, state in sorted(row["state_variants"].items())
            ],
            "source_edges": row["source_edges"],
            "followup_targets": sorted(row["followup_targets"]),
            "register_reads": sorted(row["register_reads"]),
            "register_writes": sorted(row["register_writes"]),
        })
    return {"observation_count": len(rows), "unique_callsite_count": len(result),
            "callsite_lineage_complete": all(row["source_edges"] for row in result),
            "call_sites": result}


def _trace_callsite_registers(text, callsite, fde, target_register=None):
    registers = list(CALLSITE_REGISTERS)
    if target_register is not None and target_register not in registers:
        registers.append(target_register)
    traces = {}
    for register in registers:
        root = _trace_register_source_chain(
            text, 0, fde["start"], fde["end"], callsite, register, max_depth=2
        )
        trace = root["trace"]
        traces[register] = {
            "source_chain": root,
            "summary": {
                "status": trace.get("status"),
                "reaching_definition_kinds": sorted({
                    row.get("kind", "UNKNOWN")
                    for row in trace.get("reaching_definitions", [])
                }),
                "reaching_definition_sites": sorted({
                    row.get("site") for row in trace.get("reaching_definitions", [])
                    if isinstance(row.get("site"), str)
                }),
                "call_barrier_sites": trace.get("call_barrier_sites", []),
                "out_of_window_edges": trace.get("out_of_window_edges", []),
                "unresolved_control_flow": trace.get("unresolved_control_flow", []),
                "decode_gaps": trace.get("decode_gaps", []),
                "register_effect_unknown_sites": trace.get(
                    "register_effect_unknown_sites", []
                ),
                "window_cfg_complete": trace.get("window_cfg_complete", False),
                "window_start": trace.get("window_start"),
                "window_end_exclusive": trace.get("window_end_exclusive"),
                "window_sha256": trace.get("window_sha256"),
                "runtime_register_value_resolved": False,
                "function_level_reaching_definition_proven": False,
            },
        }
    return {
        "query_is_before_call_instruction": True,
        "registers_traced": registers,
        "register_context": traces,
        "callee_saved_register_abi_assumed": False,
        "argument_semantics_assumed": False,
        "FDE_is_function_identity": False,
    }


def _analyze_direct_target(text, callsite, target, fdes):
    mapping = map_fde_coverage(target, fdes)
    if mapping["status"] == "UNIQUE_FDE_COVERAGE":
        fde = mapping["fde"]
        try:
            analysis = analyze_bounded_callee(
                text, callsite, target, fde["start"], fde["end"]
            )
            return {
                "status": "UNIQUE_FDE_BOUNDED_CFG_STATIC_ONLY",
                "fde_mapping": mapping,
                "analysis_mode": "UNWIND_COVERAGE_TAIL",
                "analysis": analysis,
                "function_identity_or_extent_verified": False,
            }
        except ValueError as exc:
            fallback_reason = str(exc)
    else:
        fallback_reason = mapping["status"]

    window_end = min(len(text), target + TARGET_WINDOW_BYTES)
    window_end &= ~3
    if target < 0 or (target & 3) or window_end <= target:
        raise ValueError("Direct target has no valid bounded text window")
    bounded = analyze_window(
        text, target, window_end, max_reached=TARGET_WINDOW_INSTRUCTIONS
    )
    return {
        "status": "FIXED_WINDOW_CFG_STATIC_ONLY_NO_UNIQUE_FDE_TRACE",
        "fde_mapping": mapping,
        "analysis_mode": "FIXED_0x100_BYTE_TARGET_WINDOW",
        "fallback_reason": fallback_reason,
        "window_start": _hex(target),
        "window_end_exclusive": _hex(window_end),
        "window_sha256": hashlib.sha256(bytes(text[target:window_end])).hexdigest(),
        "analysis": bounded,
        "function_identity_or_extent_verified": False,
    }


def inspect(nso, table_report):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    if not isinstance(table_report, dict):
        raise ValueError("Pinned table-CFG report must be an object")
    if (table_report.get("original_main_sha256") != MAIN_SHA256
            or table_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"):
        raise ValueError("Table-CFG report is not bound to the exact original main")
    followups = table_report.get("pointer_page_budget_edge_followups")
    if not isinstance(followups, dict):
        raise ValueError("Pointer-page call-barrier inventory is missing")
    inventory = group_call_barriers(
        followups.get("call_barriers"), followups.get("stateful_slices")
    )
    actual = {
        row["site"]: (row["kind"], row["target"])
        for row in inventory["call_sites"]
    }
    if actual != EXPECTED_CALLSITES:
        raise ValueError("Pinned call-barrier site/target inventory changed")
    if inventory["observation_count"] != 33 or inventory["unique_callsite_count"] != 4:
        raise ValueError("Pinned call-barrier observation cardinality changed")

    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    text_va, text, _stored = rows[0]
    metadata = discover_metadata(rows)
    selected = metadata.get("selected")
    if selected is None:
        raise ValueError("Pinned main has no unique selected CFI metadata source")
    fdes = metadata["fde_records"]
    segment_va, segment_data, _stored = rows[selected["segment_index"]]

    contexts = []
    for item in inventory["call_sites"]:
        site = int(item["site"], 16)
        target = None if item["target"] is None else int(item["target"], 16)
        decoded = decode_callsite(text, site, item["kind"], target)
        caller_mapping = map_fde_coverage(site, fdes)
        context = {
            "site": item["site"],
            "kind": item["kind"],
            "reported_target": item["target"],
            "decoded_callsite": decoded,
            "observation_count": item["observation_count"],
            "caller_address_state_variant_count": item[
                "caller_address_state_variant_count"
            ],
            "caller_address_state_variants": item["caller_address_state_variants"],
            "source_edges": item["source_edges"],
            "followup_targets": item["followup_targets"],
            "caller_fde_mapping": {
                key: value for key, value in caller_mapping.items() if key != "fde"
            },
            "callsite_reachability_verified": False,
        }
        if caller_mapping["status"] == "UNIQUE_FDE_COVERAGE":
            fde = caller_mapping["fde"]
            context["callsite_cfi"] = _cfi_for_pc(
                segment_data, segment_va, text_va, len(text), fdes, site
            )
            try:
                context["caller_register_trace"] = _trace_callsite_registers(
                    text, site, fde, decoded["target_register"]
                )
                context["caller_register_trace_status"] = "TRACED_BOUNDED"
            except ValueError as exc:
                context["caller_register_trace_status"] = "TRACE_REJECTED"
                context["caller_register_trace_error"] = str(exc)
        else:
            context["caller_register_trace_status"] = "NOT_TRACED_NO_UNIQUE_FDE"

        if decoded["branch_kind"] == "BL":
            context["direct_callee"] = _analyze_direct_target(
                text, site, target, fdes
            )
        else:
            target_register = decoded["target_register"]
            candidates = []
            for variant in item["caller_address_state_variants"]:
                state = variant["state"]
                if target_register in state:
                    candidates.append({
                        "state_sha256": variant["sha256"],
                        "address_expression": state[target_register],
                    })
            context["indirect_target"] = {
                "target_register": target_register,
                "caller_address_state_candidates": candidates,
                "target_value_resolved": False,
                "loaded_memory_value_resolved": False,
                "branch_target_inferred": False,
            }
        contexts.append(context)

    caller_unique = sum(
        row["caller_fde_mapping"]["status"] == "UNIQUE_FDE_COVERAGE"
        for row in contexts
    )
    caller_traced = sum(
        row.get("caller_register_trace_status") == "TRACED_BOUNDED"
        for row in contexts
    )
    direct = [row for row in contexts if row["kind"] == "call"]
    direct_unique = sum(
        row["direct_callee"]["fde_mapping"]["status"] == "UNIQUE_FDE_COVERAGE"
        for row in direct
    )
    direct_fde_traced = sum(
        row["direct_callee"]["analysis_mode"] == "UNWIND_COVERAGE_TAIL"
        for row in direct
    )
    indirect = [row for row in contexts if row["kind"] == "indirect_call_unresolved"]
    return {
        "status": "PINNED_FILELOAD_CALL_BARRIER_TARGETS_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(nso),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "table_cfg_report_sha256": hashlib.sha256(
            json.dumps(table_report, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "metadata_status": metadata["status"],
        "selected_cfi_source": {
            key: value for key, value in selected.items() if key != "fdes"
        },
        "inventory": {
            "observation_count": inventory["observation_count"],
            "unique_callsite_count": inventory["unique_callsite_count"],
            "direct_callsite_count": len(direct),
            "indirect_callsite_count": len(indirect),
            "expected_sites_verified_against_instruction_bytes": True,
            "callsite_lineage_complete": inventory["callsite_lineage_complete"],
        },
        "summary": {
            "caller_unique_fde_count": caller_unique,
            "caller_register_trace_count": caller_traced,
            "direct_target_count": len(direct),
            "direct_target_unique_fde_count": direct_unique,
            "direct_target_fde_bounded_cfg_count": direct_fde_traced,
            "indirect_target_register_trace_available": bool(
                indirect and indirect[0].get("caller_register_trace_status") == "TRACED_BOUNDED"
            ),
        },
        "call_sites": contexts,
        "analysis_scope": {
            "callsite_bytes_verified": True,
            "direct_bl_targets_decoded_from_original_bytes": True,
            "indirect_call_register_operands_decoded": True,
            "caller_gpr_sources_bounded_to_unique_fde_coverage": True,
            "direct_targets_bounded_to_unique_fde_or_fixed_window": True,
            "FDE_ranges_are_unwind_coverage_not_function_identity": True,
            "fixed_windows_are_not_function_extents": True,
            "caller_register_values_are_runtime_values": False,
            "stack_argument_semantics_resolved": False,
            "indirect_target_value_resolved": False,
            "indirect_target_memory_load_resolved": False,
            "callsite_reachability_verified": False,
            "function_identity_or_extent_verified": False,
            "callee_saved_register_abi_assumed": False,
        },
        "limits": {
            "native_consumer_abi_verified": False,
            "argument_semantics_verified": False,
            "stack_argument_semantics_verified": False,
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
