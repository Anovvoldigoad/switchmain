"""Static X19 argument-provenance proof for the pinned FileLoad BR X2 path.

This module proves only register preservation across bounded direct-callee
windows. It does not identify the BR X2 target, an object type, callback ABI,
ownership, lifetime, or permission to install a hook.
"""
import hashlib

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_call_targets import prove_register_preservation
from .native_fileload_imports import inspect as inspect_fileload_imports
from .nso_profile import segments

HELPER_ENTRY = 0x116B390
DISPATCH_BRANCH = 0x116B3D0
X1_COPY = 0x116B3C0
X19_INPUT_COPY = 0x116B398
X19_RESTORE_NORMAL = 0x116B3C8
X19_RESTORE_ALTERNATE = 0x116B3D4
X20_SECOND_CALL = 0x116D380

DIRECT_CALLS = (
    (0x116B39C, 0x116B7B0),
    (0x116B3A4, 0x116D380),
    (0x116B3B0, 0x116B82C),
)

EXPECTED_WORDS = {
    0x116B390: ("fe0f1ef8", "str", "x30, [sp, #-0x20]!"),
    0x116B394: ("f44f01a9", "stp", "x20, x19, [sp, #0x10]"),
    0x116B398: ("f30300aa", "mov", "x19, x0"),
    0x116B39C: ("05010094", "bl", "#0x116b7b0"),
    0x116B3A0: ("f40300aa", "mov", "x20, x0"),
    0x116B3A4: ("f7070094", "bl", "#0x116d380"),
    0x116B3A8: ("e103002a", "mov", "w1, w0"),
    0x116B3AC: ("e00314aa", "mov", "x0, x20"),
    0x116B3B0: ("1f010094", "bl", "#0x116b82c"),
    0x116B3B4: ("130100b4", "cbz", "x19, #0x116b3d4"),
    0x116B3B8: ("400100b4", "cbz", "x0, #0x116b3e0"),
    0x116B3BC: ("080040f9", "ldr", "x8, [x0]"),
    0x116B3C0: ("e10313aa", "mov", "x1, x19"),
    0x116B3C4: ("022d40f9", "ldr", "x2, [x8, #0x58]"),
    0x116B3C8: ("f44f41a9", "ldp", "x20, x19, [sp, #0x10]"),
    0x116B3CC: ("fe0742f8", "ldr", "x30, [sp], #0x20"),
    0x116B3D0: ("40001fd6", "br", "x2"),
    0x116B3D4: ("f44f41a9", "ldp", "x20, x19, [sp, #0x10]"),
    0x116B3D8: ("fe0742f8", "ldr", "x30, [sp], #0x20"),
}


def _decode_one(text, pc):
    if (not isinstance(text, (bytes, bytearray, memoryview))
            or not isinstance(pc, int) or pc < 0 or (pc & 3)
            or pc + 4 > len(text)):
        raise ValueError("Instruction address is unaligned or outside text")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    rows = list(decoder.disasm(bytes(text[pc:pc + 4]), pc, count=1))
    if len(rows) != 1 or rows[0].size != 4:
        raise ValueError("Pinned FileLoad instruction did not decode as one word")
    return {
        "site": hex(pc),
        "word_le": bytes(text[pc:pc + 4]).hex(),
        "mnemonic": rows[0].mnemonic.lower(),
        "operands": rows[0].op_str.lower(),
    }


def _verify_words(text):
    result = {}
    for pc, expected in EXPECTED_WORDS.items():
        row = _decode_one(text, pc)
        observed = (row["word_le"], row["mnemonic"], row["operands"])
        if observed != expected:
            raise ValueError(
                "Pinned FileLoad instruction changed at %s: %r" %
                (hex(pc), observed)
            )
        result[hex(pc)] = row
    return result


def _summarize_x19_preservation(rows, import_report):
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError("X19 preservation rows must be a non-empty sequence")
    imports = import_report.get("imports") if isinstance(import_report, dict) else None
    if not isinstance(imports, dict):
        raise ValueError("PLT import report is missing its imports map")

    def dynamic_symbol_name(site, target):
        for item in imports.values():
            if not isinstance(item, dict) or item.get("callsite") != site:
                continue
            if (item.get("plt") != target
                    or item.get("resolution") != "DYNAMIC_SYMBOL_NAME_RESOLVED"):
                return None
            symbol = item.get("symbol")
            name = symbol.get("name") if isinstance(symbol, dict) else None
            return name if isinstance(name, str) and name else None
        return None

    per_call = []
    blockers = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("proof"), dict):
            raise ValueError("Malformed X19 preservation row")
        proof = row["proof"]
        stack = proof.get("stack_restore_analysis")
        stack = stack if isinstance(stack, dict) else {}
        nested = stack.get("nested_call_proofs", [])
        nested_rows = []
        for child in nested:
            if not isinstance(child, dict):
                raise ValueError("Malformed nested-call proof")
            site = child.get("site")
            target = child.get("target")
            symbol_name = dynamic_symbol_name(site, target)
            nested_rows.append({
                "site": site,
                "target": target,
                "preserved": child.get("preserved") is True,
                "reason": child.get("reason"),
                "dynamic_symbol_name": symbol_name,
                "symbol_name_source": (
                    "original DT_JMPREL relocation"
                    if symbol_name else None
                ),
                "runtime_binding_verified": False,
                "unknown_memory_write_count": child.get(
                    "unknown_memory_write_count", 0
                ),
                "unknown_memory_writes_while_saved": child.get(
                    "unknown_memory_writes_while_saved", []
                ),
                "unresolved_control_flow_edges": child.get(
                    "child_unresolved_control_flow_edges", []
                ),
            })

        preserved = proof.get("preserved") is True
        item = {
            "call_site": row.get("call_site"),
            "target": row.get("target"),
            "preserved": preserved,
            "reason": proof.get("reason"),
            "local_restore_on_all_returns": stack.get(
                "local_restore_on_all_returns"
            ),
            "nested_call_stack_effects_proven": stack.get(
                "nested_call_stack_effects_proven"
            ),
            "nested_calls": nested_rows,
        }
        per_call.append(item)
        if not preserved:
            blockers.append(item)

    proven = sum(1 for item in per_call if item["preserved"])
    unresolved = len(per_call) - proven
    complete = unresolved == 0
    return {
        "status": "COMPLETE" if complete else "PARTIAL_UNRESOLVED",
        "required": len(per_call),
        "proven": proven,
        "unresolved": unresolved,
        "complete": complete,
        "proven_call_sites": [
            item["call_site"] for item in per_call if item["preserved"]
        ],
        "unresolved_call_sites": [
            item["call_site"] for item in per_call if not item["preserved"]
        ],
        "per_call": per_call,
        "blockers": blockers,
    }


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw = bytes(nso)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")

    rows = segments(raw)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text-segment layout changed")
    text = rows[0][1]
    instructions = _verify_words(text)

    cache = {}
    x19_preservation = []
    for call_site, target in DIRECT_CALLS:
        proof = prove_register_preservation(text, target, "x19", cache)
        x19_preservation.append({
            "call_site": hex(call_site),
            "target": hex(target),
            "proof": proof,
        })

    x20_second_callee = prove_register_preservation(
        text, X20_SECOND_CALL, "x20", cache
    )
    import_report = inspect_fileload_imports(raw)
    x19_summary = _summarize_x19_preservation(
        x19_preservation, import_report
    )
    x19_all_preserved = x19_summary["complete"]
    x20_preserved = x20_second_callee.get("preserved") is True

    return {
        "status": (
            "PINNED_FILELOAD_DISPATCH_X19_STATIC_ONLY"
            if x19_all_preserved else
            "PINNED_FILELOAD_DISPATCH_X19_PARTIAL_STATIC_ONLY"
        ),
        "original_main_sha256": digest,
        "original_main_bytes": len(raw),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "dispatch_window_sha256": hashlib.sha256(
            bytes(text[HELPER_ENTRY:DISPATCH_BRANCH + 4])
        ).hexdigest(),
        "instructions": instructions,
        "direct_call_x19_preservation": x19_preservation,
        "x19_preservation_summary": x19_summary,
        "second_callee_x20_preservation": x20_second_callee,
        "argument_sources": {
            "helper_entry_x0_to_x19": {
                "site": hex(X19_INPUT_COPY),
                "instruction": "MOV X19,X0",
                "source": "helper-entry X0",
                "value_type_verified": False,
            },
            "third_direct_call_x0": {
                "source": "X20 after first direct call",
                "transfer_site": "0x116b3a0",
                "preserved_across_second_direct_call": x20_preserved,
                "semantic_value_resolved": False,
            },
            "third_direct_call_x1": {
                "source": "W0 returned by second direct call",
                "transfer_site": "0x116b3a8",
                "semantic_value_resolved": False,
            },
            "indirect_branch_x1": {
                "site": hex(X1_COPY),
                "instruction": "MOV X1,X19",
                "source": "helper-entry X0" if x19_all_preserved else "unresolved X19",
                "source_proven": x19_all_preserved,
                "preservation_summary": x19_summary["status"],
                "unresolved_call_sites": x19_summary["unresolved_call_sites"],
                "callee_preservation_targets": [
                    hex(target) for _site, target in DIRECT_CALLS
                ],
            },
        },
        "stack_observations": {
            "entry_sp_adjustment": -0x20,
            "saved_x20_x19_site": "0x116b394",
            "saved_pair_offset": 0x10,
            "normal_restore_site": hex(X19_RESTORE_NORMAL),
            "alternate_restore_site": hex(X19_RESTORE_ALTERNATE),
            "link_register_restore_site": "0x116b3cc",
            "local_stack_pattern_is_function_extent_proof": False,
        },
        "scope": {
            "callee_window_bytes": 0x200,
            "callee_windows_are_function_extents": False,
            "register_preservation_uses_direct_machine_code_and_stack_alias_checks": True,
            "indirect_calls_fail_closed": True,
            "out_of_window_edges_fail_closed": True,
            "platform_or_cross_os_calling_convention_assumed": False,
            "nested_plt_symbols_are_relocation_metadata_only": True,
            "runtime_import_binding_verified": False,
            "runtime_register_values_resolved": False,
            "loaded_x2_target_value_resolved": False,
            "callback_or_vtable_identity_inferred": False,
        },
        "limits": {
            "br_x2_target_resolved": False,
            "x1_from_helper_entry_x0_proven": x19_all_preserved,
            "function_identity_or_extent_verified": False,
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
            "original_main_modified": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_dispatch_x19.py")
