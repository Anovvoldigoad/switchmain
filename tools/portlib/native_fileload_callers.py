"""Read-only per-callsite register and unwind trace for FileLoad's 0x116b82c target."""
import hashlib

from .fileload_x20_provenance import _trace_register_source_chain
from .native_cpk_graph import MAIN_SHA256
from .native_fileload_call_target import _cfi_for_pc
from .native_fileload_table_access import scan_direct_b_bl_inbound
from .native_fileload_unwind import discover_metadata
from .nso_profile import segments

CALL_TARGET = 0x116B82C
EXPECTED_DIRECT_BL_COUNT = 26
CALLER_REGISTERS = ("x0", "x1", "x8")


def _hex(value):
    return "0x%x" % value


def map_caller_fdes(callers, fdes):
    """Map each raw direct-BL candidate to exactly zero, one, or many FDE ranges."""
    if not isinstance(callers, list) or not isinstance(fdes, list):
        raise ValueError("Caller and FDE inventories must be lists")
    mapped = []
    for caller in callers:
        if not isinstance(caller, dict) or not isinstance(caller.get("site"), str):
            raise ValueError("Malformed direct-BL candidate")
        try:
            site = int(caller["site"], 16)
        except ValueError as exc:
            raise ValueError("Malformed direct-BL site address") from exc
        if site < 0 or site & 3:
            raise ValueError("Direct-BL site must be nonnegative and aligned")
        matches = [
            fde for fde in fdes
            if fde["start"] <= site < fde["end"]
        ]
        row = dict(caller)
        if len(matches) == 1:
            fde = matches[0]
            row.update({
                "mapping_status": "UNIQUE_FDE_COVERAGE",
                "fde_coverage": {
                    "start": _hex(fde["start"]),
                    "end_exclusive": _hex(fde["end"]),
                    "fde_offset": _hex(fde["fde_offset"]),
                    "cie_offset": _hex(fde["cie_offset"]),
                    "fde_sha256": fde["fde_sha256"],
                    "range_is_unwind_coverage_not_function_identity": True,
                    "function_entry_or_extent_verified": False,
                },
                "matching_fde_count": 1,
            })
        else:
            row.update({
                "mapping_status": "UNMAPPED" if not matches else "AMBIGUOUS",
                "matching_fde_count": len(matches),
                "function_entry_or_extent_verified": False,
            })
        mapped.append(row)
    return mapped


def trace_caller_registers(text, base_address, callsite, fde):
    """Trace X0/X1/X8 before one BL, bounded to its unique FDE coverage."""
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("AArch64 text must be bytes-like")
    if any(type(value) is not int for value in (base_address, callsite)):
        raise ValueError("Text base and callsite must be integers")
    if (base_address < 0 or callsite < base_address
            or callsite & 3 or callsite + 4 > base_address + len(text)):
        raise ValueError("Callsite is unaligned or outside supplied text")
    if not isinstance(fde, dict):
        raise ValueError("A unique FDE record is required")
    start, end = fde.get("start"), fde.get("end")
    if (type(start) is not int or type(end) is not int
            or start < base_address or start & 3 or end & 3
            or end <= start or end - base_address > len(text)):
        raise ValueError("Invalid FDE coverage range")
    if not (start <= callsite and callsite + 4 <= end):
        raise ValueError("The unique FDE does not cover the full BL word")

    call_offset = callsite - base_address
    call_word = bytes(text[call_offset:call_offset + 4])
    traces = {}
    for register in CALLER_REGISTERS:
        root = _trace_register_source_chain(
            text, base_address, start, end, callsite, register, max_depth=2
        )
        trace = root["trace"]
        traces[register] = {
            "source_chain": root,
            "summary": {
                "status": trace["status"],
                "reaching_definition_kinds": sorted({
                    row.get("kind", "UNKNOWN")
                    for row in trace["reaching_definitions"]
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
        "callsite": _hex(callsite),
        "callsite_word_le": call_word.hex(),
        "callsite_word_sha256": hashlib.sha256(call_word).hexdigest(),
        "query_is_before_bl_execution": True,
        "registers": traces,
        "callee_saved_register_abi_assumed": False,
        "FDE_is_function_identity": False,
    }


def analyze_callers(text, text_va, callers, fdes, segment_data,
                    segment_va, text_size):
    mapped = map_caller_fdes(callers, fdes)
    contexts = []
    for row in mapped:
        context = dict(row)
        if row["mapping_status"] != "UNIQUE_FDE_COVERAGE":
            context["trace_status"] = "NOT_TRACED_NO_UNIQUE_FDE"
            contexts.append(context)
            continue
        fde = next(
            item for item in fdes
            if _hex(item["start"]) == row["fde_coverage"]["start"]
            and _hex(item["end"]) == row["fde_coverage"]["end_exclusive"]
            and _hex(item["fde_offset"]) == row["fde_coverage"]["fde_offset"]
        )
        callsite = int(row["site"], 16)
        context["callsite_cfi"] = _cfi_for_pc(
            segment_data, segment_va, text_va, text_size, fdes, callsite
        )
        try:
            context["register_context"] = trace_caller_registers(
                text, text_va, callsite, fde
            )
            context["trace_status"] = "TRACED_BOUNDED"
        except ValueError as exc:
            context["trace_status"] = "TRACE_REJECTED"
            context["trace_error"] = str(exc)
        contexts.append(context)
    return contexts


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
    direct = scan_direct_b_bl_inbound(text, CALL_TARGET)
    direct_bl = [row for row in direct if row["kind"] == "BL"]
    direct_b = [row for row in direct if row["kind"] == "B"]
    if len(direct_bl) != EXPECTED_DIRECT_BL_COUNT:
        raise ValueError(
            "Pinned direct BL inbound count changed: expected %d, got %d"
            % (EXPECTED_DIRECT_BL_COUNT, len(direct_bl))
        )
    segment_index = selected["segment_index"]
    segment_va, segment_data, _stored = rows[segment_index]
    contexts = analyze_callers(
        text, text_va, direct_bl, fdes, segment_data, segment_va, len(text)
    )
    unique = [row for row in contexts
              if row["mapping_status"] == "UNIQUE_FDE_COVERAGE"]
    unmapped = [row for row in contexts if row["mapping_status"] == "UNMAPPED"]
    ambiguous = [row for row in contexts if row["mapping_status"] == "AMBIGUOUS"]
    traced = [row for row in contexts if row.get("trace_status") == "TRACED_BOUNDED"]
    cfi_decoded = [
        row for row in unique
        if row.get("callsite_cfi", {}).get("status") == "DECODED_CFI_STATE"
    ]
    return {
        "status": "PINNED_FILELOAD_DIRECT_CALLER_CONTEXTS_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(nso),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "metadata_status": metadata["status"],
        "selected_cfi_source": {
            key: value for key, value in selected.items() if key != "fdes"
        },
        "call_target": _hex(CALL_TARGET),
        "direct_bl_inbound_count": len(direct_bl),
        "direct_b_inbound_count": len(direct_b),
        "summary": {
            "unique_fde_count": len(unique),
            "unmapped_count": len(unmapped),
            "ambiguous_count": len(ambiguous),
            "bounded_register_trace_count": len(traced),
            "decoded_callsite_cfi_count": len(cfi_decoded),
            "all_direct_bl_candidates_have_unique_fde": len(unique) == len(contexts),
            "all_unique_fde_candidates_traced": len(traced) == len(unique),
            "registers_traced": list(CALLER_REGISTERS),
        },
        "caller_contexts": contexts,
        "scope": {
            "direct_branch_inventory_is_aligned_word_scan_not_reachability": True,
            "FDE_ranges_are_unwind_coverage_not_function_identity": True,
            "register_traces_are_bounded_may_reaching_definitions": True,
            "calls_are_opaque_register_clobber_barriers": True,
            "callee_saved_register_abi_assumed": False,
            "external_inbound_edges_scanned": False,
            "indirect_inbound_edges_resolved": False,
            "runtime_register_values_resolved": False,
            "loaded_memory_values_resolved": False,
        },
        "limits": {
            "callee_function_identity_verified": False,
            "caller_function_identity_or_extent_verified": False,
            "caller_reachability_verified": False,
            "argument_semantics_verified": False,
            "native_consumer_abi_verified": False,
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


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_callers.py")
