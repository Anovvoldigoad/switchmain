"""Read-only bounded trace of FileLoad's opaque direct callee on pinned main."""
import hashlib

from .fileload_x20_provenance import _trace_register_source_chain
from .native_cpk_graph import MAIN_SHA256, direct_branch
from .native_fileload_registration_target import analyze_window
from .native_fileload_table_access import scan_direct_b_bl_inbound
from .native_fileload_unwind import decode_cfi_state, discover_metadata
from .nso_profile import segments

CALLSITE = 0x116B3B0
CALL_TARGET = 0x116B82C
MAX_FDE_TAIL_BYTES = 0x10000
MAX_REACHED = 4096
MAX_RETURN_SITES = 64


def _hex(value):
    return "0x%x" % value


def _canonical_register(name):
    if name in ("fp", "x29"):
        return "x29"
    if name in ("lr", "x30"):
        return "x30"
    if name in ("sp", "wsp"):
        return "sp"
    if isinstance(name, str) and len(name) > 1 and name[0] == "w" and name[1:].isdigit():
        return "x" + name[1:]
    return name


def analyze_bounded_callee(text, callsite, target, fde_start, fde_end):
    """Trace only the exact BL target to the end of its unique FDE coverage."""
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    if any(type(value) is not int for value in
           (callsite, target, fde_start, fde_end)):
        raise ValueError("Call and FDE addresses must be integers")
    if any(value < 0 or value & 3 for value in
           (callsite, target, fde_start, fde_end)):
        raise ValueError("Call and FDE addresses must be nonnegative and aligned")
    if callsite + 4 > len(text) or fde_end > len(text):
        raise ValueError("Callsite or FDE coverage leaves executable text")
    if not fde_start <= target < fde_end:
        raise ValueError("Call target is outside the selected FDE coverage")
    tail_bytes = fde_end - target
    if tail_bytes <= 0 or tail_bytes > MAX_FDE_TAIL_BYTES:
        raise ValueError("Call-target FDE tail exceeds the analysis bound")

    word = int.from_bytes(text[callsite:callsite + 4], "little")
    branch = direct_branch(word, callsite)
    if branch != ("BL", target):
        raise ValueError("Pinned callsite is not the expected direct BL target")

    window = analyze_window(text, target, fde_end, max_reached=MAX_REACHED)
    return_sites = window["return_sites"]
    if len(return_sites) > MAX_RETURN_SITES:
        raise ValueError("Reachable return-site count exceeds the analysis bound")

    x0_at_returns = []
    for site in return_sites:
        trace = _trace_register_source_chain(
            text, 0, target, fde_end, int(site, 16), "x0", max_depth=1
        )
        x0_at_returns.append({
            "ret_site": site,
            "architectural_x0_reaching_definitions": trace,
            "value_or_return_semantics_resolved": False,
        })

    stack_memory = [
        {"pc": row["pc"], **operand}
        for row in window["memory_operands"]
        if operand.get("base_register") == "sp"
    ]
    register_write_sites = {}
    for row in window["decoded_reachable_instructions"]:
        for register in row["written_registers"]:
            canonical = _canonical_register(register)
            register_write_sites.setdefault(canonical, []).append(row["pc"])

    control_flow_complete = not any((
        window["reached_undecodable_words"],
        window["unresolved_indirect_call_sites"],
        window["indirect_terminators"],
        window["out_of_window_or_unknown_edges"],
    ))
    inbound = scan_direct_b_bl_inbound(text, target)
    return {
        "status": "PINNED_FILELOAD_DIRECT_CALLEE_BOUNDED_CFG_STATIC_ONLY",
        "callsite": {
            "address": _hex(callsite),
            "word_le": text[callsite:callsite + 4].hex(),
            "branch_kind": branch[0],
            "target": _hex(branch[1]),
        },
        "call_target": _hex(target),
        "direct_B_BL_inbound": inbound,
        "direct_B_BL_inbound_count": len(inbound),
        "fde_coverage": {
            "start": _hex(fde_start),
            "end_exclusive": _hex(fde_end),
            "tail_start": _hex(target),
            "tail_bytes": tail_bytes,
            "target_equals_fde_start": target == fde_start,
            "fde_range_is_unwind_coverage_not_function_identity": True,
            "function_entry_or_extent_verified": False,
        },
        "bounded_cfg": window,
        "control_flow_complete_within_bounded_tail": control_flow_complete,
        "direct_call_targets_are_opaque": True,
        "indirect_call_targets_are_unresolved": True,
        "memory_operands": window["memory_operands"],
        "stack_memory_operands": stack_memory,
        "register_write_sites": {
            key: sorted(set(value))
            for key, value in sorted(register_write_sites.items())
        },
        "reachable_return_sites": return_sites,
        "architectural_x0_at_returns": x0_at_returns,
        "loaded_values_or_side_effect_semantics_resolved": False,
        "limits": {
            "callee_function_identity_verified": False,
            "callee_function_extent_verified": False,
            "BR_X2_target_resolved": False,
            "object_type_verified": False,
            "callback_identity_or_invocation_verified": False,
            "native_consumer_abi_verified": False,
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


def _cfi_for_pc(segment_data, segment_va, text_va, text_size, fdes, pc):
    matches = [fde for fde in fdes if fde["start"] <= pc < fde["end"]]
    if len(matches) != 1:
        return {
            "pc": _hex(pc),
            "status": "UNMAPPED" if not matches else "AMBIGUOUS",
            "matching_fde_count": len(matches),
            "function_identity_verified": False,
        }
    try:
        state = decode_cfi_state(
            segment_data, segment_va, text_va, text_size, matches[0], pc
        )
    except ValueError as exc:
        return {
            "pc": _hex(pc),
            "status": "UNSUPPORTED_CFI_PROGRAM",
            "error": str(exc),
            "function_identity_verified": False,
        }
    return {
        "pc": _hex(pc),
        "status": state["status"],
        "fde_start": state["fde_start"],
        "fde_end_exclusive": state["fde_end_exclusive"],
        "fde_sha256": state["fde_sha256"],
        "cfa": state["cfa"],
        "return_address_register": state["return_register"],
        "sp_relative_recovery": state["sp_relative_recovery"],
        "cfi_is_static_unwind_metadata_not_runtime_register_capture": True,
        "function_identity_verified": False,
    }


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")

    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    text_va, text, _stored = rows[0]
    metadata = discover_metadata(rows)
    selected = metadata.get("selected")
    if selected is None:
        raise ValueError("Pinned main has no unique selected CFI metadata source")

    fdes = metadata["fde_records"]
    target_matches = [
        fde for fde in fdes if fde["start"] <= CALL_TARGET < fde["end"]
    ]
    if len(target_matches) != 1:
        raise ValueError("FileLoad direct callee lacks unique FDE coverage")
    target_fde = target_matches[0]
    analysis = analyze_bounded_callee(
        text, CALLSITE, CALL_TARGET, target_fde["start"], target_fde["end"]
    )

    segment_index = selected["segment_index"]
    segment_va, segment_data, _stored = rows[segment_index]
    callsite_cfi = _cfi_for_pc(
        segment_data, segment_va, text_va, len(text), fdes, CALLSITE
    )
    target_cfi = _cfi_for_pc(
        segment_data, segment_va, text_va, len(text), fdes, CALL_TARGET
    )
    return_cfi = [
        _cfi_for_pc(
            segment_data, segment_va, text_va, len(text), fdes,
            int(site, 16)
        )
        for site in analysis["reachable_return_sites"]
    ]

    return {
        "status": "PINNED_FILELOAD_DIRECT_CALLEE_CFI_CFG_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(nso),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "metadata_status": metadata["status"],
        "selected_cfi_source": {
            key: value for key, value in selected.items() if key != "fdes"
        },
        "callee_fde": {
            "start": _hex(target_fde["start"]),
            "end_exclusive": _hex(target_fde["end"]),
            "range_bytes": target_fde["range"],
            "fde_sha256": target_fde["fde_sha256"],
            "range_is_unwind_coverage_not_function_identity": True,
        },
        "callsite_cfi": callsite_cfi,
        "target_cfi": target_cfi,
        "return_site_cfi": return_cfi,
        "analysis": analysis,
        "limits": analysis["limits"],
    }


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_call_target.py")
