"""Conditional AAPCS64 callee-saved contract for two FileLoad PLT imports.

This supplements, but does not upgrade, the exact-main X19 proof. It proves
only that X19 is callee-saved if the named imports resolve to AAPCS64-conforming
implementations. Runtime binding and implementation bodies remain unverified.
"""
import hashlib
import json
from pathlib import Path

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_dispatch_x19 import inspect as inspect_dispatch_x19
from .native_fileload_imports import inspect as inspect_imports

PROFILE_PATH = Path(__file__).resolve().parents[2] / "profiles" / "aapcs64_callee_saved_contract.json"
EXPECTED_IMPORTS = {
    "fileload_nested_import_0x116b7e0": {
        "callsite": "0x116b7e0", "plt": "0x12f3690", "got_slot": "0x2141ef8",
        "symbol": "__cxa_guard_acquire",
        "plt_words_le": ["707200d0", "117e47f9", "10e23b91", "20021fd6"],
    },
    "fileload_nested_import_0x116b818": {
        "callsite": "0x116b818", "plt": "0x12f36a0", "got_slot": "0x2141f00",
        "symbol": "__cxa_guard_release",
        "plt_words_le": ["707200d0", "118247f9", "10023c91", "20021fd6"],
    },
}


def _validate_profile(profile):
    if not isinstance(profile, dict):
        raise ValueError("AAPCS64 source profile must be an object")
    fixed = {
        "status": "SOURCE_PINNED_AAPCS64_REGISTER_CONTRACT",
        "source_repo": "ARM-software/abi-aa",
        "source_commit": "9f9e067e6c6a5d3c5c8326756500cdbd940b8ff7",
        "source_blob_sha1": "ab395cd999a2708b32cdcf69a743eae0db2a5b7e",
        "source_path": "aapcs64/aapcs64.rst",
        "section": "General-purpose registers",
        "definition_line": 425,
        "register_contract_line": 873,
    }
    for key, value in fixed.items():
        if profile.get(key) != value:
            raise ValueError("AAPCS64 source pin changed: " + key)
    excerpt = profile.get("register_contract_excerpt")
    if not isinstance(excerpt, str):
        raise ValueError("AAPCS64 register-contract excerpt is missing")
    digest = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
    if digest != profile.get("register_contract_excerpt_sha256"):
        raise ValueError("AAPCS64 register-contract excerpt hash mismatch")
    if digest != "10e6c7fd5d99a9bc12d604483b8567579c409a13293a95470d419d3ec49e8600":
        raise ValueError("AAPCS64 register-contract excerpt is not the pinned text")
    if profile.get("callee_saved_x_registers") != list(range(19, 30)):
        raise ValueError("AAPCS64 callee-saved X-register set changed")
    if profile.get("callee_saved_sp") is not True or profile.get("x19_64bit_preserved") is not True:
        raise ValueError("AAPCS64 X19/SP preservation contract changed")
    return profile


def load_profile():
    return _validate_profile(json.loads(PROFILE_PATH.read_text(encoding="utf-8")))


def _require_imports(import_report):
    if not isinstance(import_report, dict) or import_report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("FileLoad import report is not for the pinned main")
    imports = import_report.get("imports")
    if not isinstance(imports, dict):
        raise ValueError("FileLoad import report is missing imports")
    rows = []
    for role, expected in EXPECTED_IMPORTS.items():
        row = imports.get(role)
        if not isinstance(row, dict):
            raise ValueError("Missing pinned guard import: " + role)
        for key in ("callsite", "plt", "got_slot"):
            if row.get(key) != expected[key]:
                raise ValueError("Pinned guard import %s changed at %s" % (role, key))
        if row.get("callsite_kind") != "BL":
            raise ValueError("Guard import is no longer reached by BL: " + role)
        if row.get("resolution") != "DYNAMIC_SYMBOL_NAME_RESOLVED":
            raise ValueError("Guard import symbol is not relocation-resolved: " + role)
        if row.get("plt_words_le") != expected["plt_words_le"]:
            raise ValueError("Guard import PLT bytes changed: " + role)
        if row.get("plt_add_and_ldr_address_agree") is not True or row.get("branches_through_x17") is not True:
            raise ValueError("Guard import PLT address/branch proof changed: " + role)
        relocation = row.get("relocation")
        if not isinstance(relocation, dict) or relocation.get("type_name") != "R_AARCH64_JUMP_SLOT":
            raise ValueError("Guard import relocation type changed: " + role)
        if relocation.get("slot") != expected["got_slot"]:
            raise ValueError("Guard import relocation slot changed: " + role)
        symbol = row.get("symbol")
        if not isinstance(symbol, dict) or symbol.get("name") != expected["symbol"]:
            raise ValueError("Guard import symbol name changed: " + role)
        rows.append({
            "role": role, "callsite": expected["callsite"], "plt": expected["plt"],
            "got_slot": expected["got_slot"], "symbol": expected["symbol"],
            "relocation_type": relocation["type_name"],
            "plt_words_le": list(expected["plt_words_le"]),
            "dynamic_symbol_name_resolved": True,
            "x19_preserved_if_aapcs64_conforming": True,
            "runtime_binding_verified": False,
            "implementation_body_verified": False,
            "memory_side_effects_verified": False,
        })
    return rows


def _require_dispatch(dispatch_report):
    if not isinstance(dispatch_report, dict) or dispatch_report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("FileLoad dispatch report is not for the pinned main")
    summary = dispatch_report.get("x19_preservation_summary")
    if not isinstance(summary, dict) or (
        summary.get("required") != 3 or summary.get("proven") != 2
        or summary.get("unresolved") != 1 or summary.get("complete") is not False
    ):
        raise ValueError("FileLoad X19 baseline changed; re-evaluate this supplement")
    rows = dispatch_report.get("direct_call_x19_preservation")
    if not isinstance(rows, list):
        raise ValueError("FileLoad direct-call proof rows are missing")
    first = next((row for row in rows if isinstance(row, dict)
                  and row.get("call_site") == "0x116b39c"
                  and row.get("target") == "0x116b7b0"), None)
    if first is None or not isinstance(first.get("proof"), dict):
        raise ValueError("Pinned first FileLoad X19 callee proof is missing")
    stack = first["proof"].get("stack_restore_analysis")
    if not isinstance(stack, dict) or stack.get("local_restore_on_all_returns") is not True:
        raise ValueError("First FileLoad callee local X19 restore is not proven")
    nested = stack.get("nested_call_proofs")
    if not isinstance(nested, list):
        raise ValueError("First FileLoad callee nested-call proofs are missing")
    by_site = {row.get("site"): row for row in nested if isinstance(row, dict)}
    for site, target in (("0x116b7e0", "0x12f3690"), ("0x116b818", "0x12f36a0")):
        row = by_site.get(site)
        if not isinstance(row, dict) or row.get("target") != target:
            raise ValueError("Guard PLT nested-call witness changed at " + site)
        if row.get("preserved") is not False or row.get("unknown_memory_write_count", 0) != 0:
            raise ValueError("Machine-code-only guard call classification changed at " + site)
    helper = by_site.get("0x116b810")
    if (not isinstance(helper, dict) or helper.get("target") != "0x290"
            or helper.get("preserved") is not False
            or helper.get("reason") != "UNKNOWN_MEMORY_ALIAS_STORE"
            or helper.get("unknown_memory_write_count") != 3):
        raise ValueError("The unresolved 0x290 alias barrier changed; re-audit it")
    x20 = dispatch_report.get("second_callee_x20_preservation")
    if not isinstance(x20, dict) or x20.get("preserved") is not True:
        raise ValueError("Existing X20 preservation proof changed")
    x1 = dispatch_report.get("argument_sources", {}).get("indirect_branch_x1", {})
    if not isinstance(x1, dict) or x1.get("source_proven") is not False:
        raise ValueError("X1 provenance was promoted without a new proof")
    limits = dispatch_report.get("limits", {})
    if not isinstance(limits, dict) or limits.get("native_consumer_abi_verified") is not False:
        raise ValueError("Native consumer ABI flag must remain false")
    return {"helper_0x290": helper, "x19_summary": summary, "x20_preserved": True}


def summarize(import_report, dispatch_report, profile=None):
    profile = _validate_profile(load_profile() if profile is None else profile)
    imports = _require_imports(import_report)
    dispatch = _require_dispatch(dispatch_report)
    return {
        "status": "CONDITIONAL_AAPCS64_CALLEE_SAVED_CONTRACT_ONLY",
        "scope": "Static ABI-contract supplement for two relocation-resolved FileLoad guard imports; no runtime import binding or consumer ABI.",
        "original_main_sha256": MAIN_SHA256,
        "aapcs64_source": {
            "repository": profile["source_repo"], "commit": profile["source_commit"],
            "blob_sha1": profile["source_blob_sha1"], "path": profile["source_path"],
            "section": profile["section"], "register_contract_line": profile["register_contract_line"],
            "register_contract_excerpt_sha256": profile["register_contract_excerpt_sha256"],
            "callee_saved_x_registers": list(profile["callee_saved_x_registers"]),
            "callee_saved_sp": True, "x19_64bit_preserved": True,
        },
        "conditional_imports": imports,
        "dispatch_context": {
            "first_callee": "0x116b7b0",
            "first_callee_local_restore_on_all_returns": True,
            "guard_imports_conditionally_covered": 2,
            "x19_machine_code_summary": {
                "required": dispatch["x19_summary"]["required"],
                "proven": dispatch["x19_summary"]["proven"],
                "unresolved": dispatch["x19_summary"]["unresolved"],
                "complete": False,
            },
            "remaining_unresolved_call": {
                "site": "0x116b810", "target": "0x290",
                "reason": dispatch["helper_0x290"]["reason"],
                "unknown_memory_write_count": 3,
                "conditional_rela_capacity_evidence": "handoff/evidence_fileload_rela_capacity_model_20261130.md; Atmosphere reference equation only, target loader unverified",
            },
            "x20_second_callee_preserved": dispatch["x20_preserved"],
            "x1_from_helper_entry_x0_proven": False,
        },
        "limits": {
            "runtime_import_binding_verified": False,
            "guard_implementation_body_verified": False,
            "target_game_loader_verified": False,
            "x19_overall_preserved": False,
            "x1_from_helper_entry_x0_proven": False,
            "br_x2_target_resolved": False,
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


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw = bytes(nso)
    if hashlib.sha256(raw).hexdigest() != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    return summarize(inspect_imports(raw), inspect_dispatch_x19(raw))
