"""Exact-main static proof for a FileLoad-reachable C++ guard/initializer path.

This deliberately stops at static unwind/CFG evidence. It does not infer a
Switch engine ABI, object type, runtime binding, ownership or lifecycle.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from .native_cpk_cfg import _edges
from .native_cpk_graph import MAIN_SHA256, direct_branch
from .native_fileload_call_target import analyze_bounded_callee
from .native_fileload_unwind import decode_cfi_state, discover_metadata
from .nso_profile import segments

MAIN_BYTES = 27701509
THIRD_HOP_REPORT_BYTES = 333510
THIRD_HOP_REPORT_SHA256 = "aa5dc3c207beaa933e33bc6c4e4a7c2ac4b04d1d05035f414a80fd9f4861ca25"
IMPORT_REPORT_BYTES = 532712
IMPORT_REPORT_SHA256 = "80cf529b59fecc6ae7dc9e9153ec03ee51b0051f33275b11ecc2e8d530893efe"

THIRD_HOP_STATUS = "PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_STATIC_ONLY"
IMPORT_STATUS = "SHA_PINNED_FILELOAD_PLT_GOT_IMPORT_EVIDENCE_ONLY"
THIRD_HOP_PARENT_SHA256 = "0d157c67195b4fe421ef2e2584c2c288b00f052ac9e707c47dbcfa275569e898"
THIRD_HOP_TABLE_SHA256 = "b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367"

GUARD_WINDOW_START = 0x117D210
GUARD_WINDOW_END = 0x117D25C
ACQUIRE_CALLSITE = 0x117D218
INITIALIZER_CALLSITE = 0x117D240
RELEASE_CALLSITE = 0x117D258
ACQUIRE_PLT = 0x12F3690
RELEASE_PLT = 0x12F36A0
INITIALIZER_TARGET = 0x12154D0
GUARD_ADDRESS = 0x4371D98
TABLE_RANGE = (0x4371800, 0x4371A00)


def _sha256(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def _hex(value):
    return hex(value)


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be a hexadecimal string")
    try:
        parsed = int(value, 16)
    except ValueError as exc:
        raise ValueError(label + " is malformed") from exc
    if parsed < 0:
        raise ValueError(label + " cannot be negative")
    return parsed


def _known_address(state, register):
    if not isinstance(state, dict):
        return None
    row = state.get(register)
    if not isinstance(row, dict):
        return None
    value = row.get("address")
    return value if type(value) is int and value >= 0 else None


def _find_call_rows(report, site, target):
    matches = []
    for group in report.get("edge_groups", []):
        if not isinstance(group, dict) or group.get("target") != _hex(GUARD_WINDOW_START):
            continue
        slice_row = group.get("slice")
        if not isinstance(slice_row, dict):
            continue
        for row in slice_row.get("call_barriers", []):
            if not isinstance(row, dict) or row.get("site") != _hex(site):
                continue
            if row.get("target") != _hex(target):
                raise ValueError("Pinned guard callsite target differs from expected PLT/direct target")
            matches.append(row)
    if len(matches) != 2:
        raise ValueError("Expected two authenticated target-page observations for guard callsite")
    states = [row.get("caller_address_state") for row in matches]
    if not all(isinstance(state, dict) for state in states):
        raise ValueError("Guard callsite lacks caller register-state evidence")
    canonical = json.dumps(states[0], sort_keys=True, separators=(",", ":"))
    if any(json.dumps(state, sort_keys=True, separators=(",", ":")) != canonical
           for state in states[1:]):
        raise ValueError("Duplicate guard callsite observations disagree on register state")
    return matches


def validate_parent_call_context(report):
    if not isinstance(report, dict):
        raise ValueError("Third-hop report must be an object")
    if report.get("status") != THIRD_HOP_STATUS:
        raise ValueError("Unexpected third-hop report status")
    if report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("Third-hop report is not bound to pinned original main")
    if report.get("original_main_bytes") != MAIN_BYTES:
        raise ValueError("Third-hop original-main byte count changed")
    if report.get("parent_report_sha256") != THIRD_HOP_PARENT_SHA256:
        raise ValueError("Third-hop parent report lineage changed")
    if report.get("parent_table_report_sha256") != THIRD_HOP_TABLE_SHA256:
        raise ValueError("Third-hop table report lineage changed")
    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("Third-hop summary is missing")
    expected_summary = {
        "source_edge_count": 75,
        "unique_signature_count": 18,
        "complete_group_count": 18,
        "budget_exhausted_group_count": 0,
        "call_barrier_count": 64,
        "out_of_window_edge_count": 47,
    }
    for key, expected in expected_summary.items():
        if summary.get(key) != expected:
            raise ValueError("Third-hop summary changed: " + key)

    acquire = _find_call_rows(report, ACQUIRE_CALLSITE, ACQUIRE_PLT)
    initializer = _find_call_rows(report, INITIALIZER_CALLSITE, INITIALIZER_TARGET)
    release = _find_call_rows(report, RELEASE_CALLSITE, RELEASE_PLT)

    acquire_state = acquire[0]["caller_address_state"]
    initializer_state = initializer[0]["caller_address_state"]
    release_state = release[0]["caller_address_state"]

    if _known_address(acquire_state, "x0") != GUARD_ADDRESS:
        raise ValueError("Guard-acquire X0 address differs from pinned BSS guard")
    if _known_address(initializer_state, "x27") != GUARD_ADDRESS:
        raise ValueError("Initializer caller X27 does not carry the pinned guard address")
    initializer_argument = _known_address(initializer_state, "x0")
    if initializer_argument is None:
        raise ValueError("Initializer X0 argument is not statically resolved")
    if _known_address(release_state, "x0") is not None:
        raise ValueError("Release X0 unexpectedly resolved in parent trace; inspect new lineage")

    acquire_chain = acquire_state["x0"].get("chain")
    initializer_guard_chain = initializer_state["x27"].get("chain")
    if acquire_chain != [
        {"site": _hex(0x117D210), "kind": "ADRP", "page": _hex(0x4371000),
         "destination_register": "x0"},
        {"site": _hex(0x117D214), "kind": "ADD_IMMEDIATE",
         "source_register": "x0", "destination_register": "x0", "immediate": 3480},
    ]:
        raise ValueError("Acquire guard pointer chain changed")
    if initializer_guard_chain != [
        {"site": _hex(0x117D228), "kind": "ADRP", "page": _hex(0x4371000),
         "destination_register": "x27"},
        {"site": _hex(0x117D22C), "kind": "ADD_IMMEDIATE",
         "source_register": "x27", "destination_register": "x27", "immediate": 3480},
    ]:
        raise ValueError("Initializer guard-register chain changed")
    if initializer_state["x0"].get("chain") != [
        {"site": _hex(0x117D220), "kind": "ADRP", "page": _hex(0x1A9B000),
         "destination_register": "x23"},
        {"site": _hex(0x117D224), "kind": "ADD_IMMEDIATE",
         "source_register": "x23", "destination_register": "x23", "immediate": 3489},
        {"site": _hex(0x117D238), "kind": "MOV_REGISTER",
         "source_register": "x23", "destination_register": "x0"},
    ]:
        raise ValueError("Initializer X0 source chain changed")

    group_hashes = set()
    for group in report["edge_groups"]:
        if group.get("target") == _hex(GUARD_WINDOW_START):
            slice_row = group.get("slice") or {}
            digest = slice_row.get("window_sha256")
            if not isinstance(digest, str) or len(digest) != 64:
                raise ValueError("Guard window lacks an authenticated byte digest")
            group_hashes.add(digest)
    if len(group_hashes) != 1:
        raise ValueError("Target-page guard observations disagree on window bytes")

    return {
        "parent_report_sha256": THIRD_HOP_REPORT_SHA256,
        "parent_window_sha256": next(iter(group_hashes)),
        "parent_observation_count": {
            "guard_acquire": len(acquire),
            "initializer_call": len(initializer),
            "guard_release": len(release),
        },
        "guard_address": _hex(GUARD_ADDRESS),
        "initializer_target": _hex(INITIALIZER_TARGET),
        "initializer_x0": _hex(initializer_argument),
        "release_x0_known_in_parent_trace": False,
        "parent_branch_path_witnesses_exhaustive": False,
    }


def validate_import_report(report):
    if not isinstance(report, dict):
        raise ValueError("PLT import report must be an object")
    if report.get("status") != IMPORT_STATUS:
        raise ValueError("Unexpected PLT import report status")
    if report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("PLT import report is not bound to pinned original main")
    imports = report.get("imports")
    if not isinstance(imports, dict):
        raise ValueError("PLT import inventory is missing")
    expected = {
        "fileload_nested_import_0x116b7e0": (0x12F3690, 0x2141EF8, "__cxa_guard_acquire"),
        "fileload_nested_import_0x116b818": (0x12F36A0, 0x2141F00, "__cxa_guard_release"),
    }
    result = {}
    for key, (plt, got, name) in expected.items():
        row = imports.get(key)
        if not isinstance(row, dict):
            raise ValueError("Pinned guard import is missing: " + key)
        symbol = row.get("symbol")
        relocation = row.get("relocation")
        if (row.get("plt") != _hex(plt) or row.get("got_slot") != _hex(got)
                or not isinstance(symbol, dict) or symbol.get("name") != name
                or not isinstance(relocation, dict)
                or relocation.get("table") != "DT_JMPREL"
                or relocation.get("type_name") != "R_AARCH64_JUMP_SLOT"
                or relocation.get("symbol_index") != symbol.get("index")):
            raise ValueError("Pinned guard import relocation/symbol differs: " + key)
        result[name] = {
            "plt": _hex(plt),
            "got_slot": _hex(got),
            "symbol_index": symbol.get("index"),
            "relocation": row.get("relocation"),
            "symbol_name_is_dynamic_relocation_evidence_only": True,
        }
    return result


def _verify_bl(text, site, target):
    if type(site) is not int or type(target) is not int:
        raise ValueError("BL site and target must be integers")
    if site < 0 or site + 4 > len(text) or site & 3 or target & 3:
        raise ValueError("BL site/target is outside aligned executable text")
    edge = direct_branch(int.from_bytes(text[site:site + 4], "little"), site)
    if edge != ("BL", target):
        raise ValueError("Pinned callsite is not the expected direct BL")
    return {
        "site": _hex(site),
        "word_le": text[site:site + 4].hex(),
        "kind": edge[0],
        "target": _hex(edge[1]),
    }


def _bss_bounds(nso, rows):
    if len(nso) < 64 or len(rows) != 3:
        raise ValueError("Pinned NSO header/segment layout is incomplete")
    bss_size = struct.unpack_from("<I", nso, 60)[0]
    data_va, data, _stored = rows[2]
    start = data_va + len(data)
    end = start + bss_size
    if bss_size <= 0 or end <= start:
        raise ValueError("Pinned NSO BSS range is invalid")
    return start, end, bss_size


def _segment_for_address(rows, address):
    for index, (segment_va, data, _stored) in enumerate(rows):
        if segment_va <= address < segment_va + len(data):
            return {
                "segment_index": index,
                "segment_va": _hex(segment_va),
                "offset": _hex(address - segment_va),
                "available_bytes": len(data) - (address - segment_va),
            }
    return None


def _decode_window(text, start, end):
    if not (0 <= start < end <= len(text)) or start & 3 or end & 3:
        raise ValueError("Guard instruction window is out of bounds/alignment")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    rows = []
    for insn in decoder.disasm(text[start:end], start):
        rows.append({
            "pc": _hex(insn.address),
            "word_le": bytes(insn.bytes).hex(),
            "mnemonic": insn.mnemonic,
            "operands": insn.op_str,
        })
    if len(rows) != (end - start) // 4:
        raise ValueError("Guard window contains an undecodable instruction word")
    return rows


def _unique_fde(fdes, pc, label):
    matches = [row for row in fdes if row["start"] <= pc < row["end"]]
    if len(matches) != 1:
        raise ValueError(label + " lacks unique FDE unwind coverage")
    return matches[0]


def _cfi_at(rows, selected, fdes, text_va, text_size, pc):
    segment_index = selected["segment_index"]
    segment_va, segment_data, _stored = rows[segment_index]
    fde = _unique_fde(fdes, pc, "CFI query")
    try:
        state = decode_cfi_state(
            segment_data, segment_va, text_va, text_size, fde, pc
        )
    except ValueError as exc:
        return {
            "pc": _hex(pc),
            "status": "UNSUPPORTED_CFI_PROGRAM",
            "error": str(exc),
            "static_unwind_metadata_not_runtime_register_capture": True,
        }
    return {
        "pc": _hex(pc),
        "status": state["status"],
        "fde_start": state["fde_start"],
        "fde_end_exclusive": state["fde_end_exclusive"],
        "fde_sha256": state["fde_sha256"],
        "cfa": state["cfa"],
        "x27_rule": state["register_rules"].get("27", {"kind": "unspecified"}),
        "sp_relative_recovery": state["sp_relative_recovery"],
        "static_unwind_metadata_not_runtime_register_capture": True,
    }


def inspect(nso, third_hop_report_bytes, import_report_bytes):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    if len(nso) != MAIN_BYTES or _sha256(nso) != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main byte count/SHA256 mismatch")
    if (len(third_hop_report_bytes) != THIRD_HOP_REPORT_BYTES
            or _sha256(third_hop_report_bytes) != THIRD_HOP_REPORT_SHA256):
        raise ValueError("Third-hop parent report byte count/SHA256 mismatch")
    if (len(import_report_bytes) != IMPORT_REPORT_BYTES
            or _sha256(import_report_bytes) != IMPORT_REPORT_SHA256):
        raise ValueError("PLT import parent report byte count/SHA256 mismatch")

    third_hop_report = json.loads(bytes(third_hop_report_bytes))
    import_report = json.loads(bytes(import_report_bytes))
    parent_context = validate_parent_call_context(third_hop_report)
    imported_symbols = validate_import_report(import_report)

    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    text_va, text, _stored = rows[0]

    callsites = [
        _verify_bl(text, ACQUIRE_CALLSITE, ACQUIRE_PLT),
        _verify_bl(text, INITIALIZER_CALLSITE, INITIALIZER_TARGET),
        _verify_bl(text, RELEASE_CALLSITE, RELEASE_PLT),
    ]

    bss_start, bss_end, bss_size = _bss_bounds(nso, rows)
    if not bss_start <= GUARD_ADDRESS < bss_end:
        raise ValueError("Guard address is not inside the original NSO BSS range")
    if TABLE_RANGE[0] <= GUARD_ADDRESS < TABLE_RANGE[1]:
        raise ValueError("Guard address unexpectedly overlaps the FileLoad table range")

    initializer_argument = _parse_hex(parent_context["initializer_x0"], "Initializer X0")
    initializer_argument_segment = _segment_for_address(rows, initializer_argument)

    metadata = discover_metadata(rows)
    selected = metadata.get("selected")
    if selected is None:
        raise ValueError("Pinned main has no unique selected CFI metadata source")
    fdes = metadata["fde_records"]

    caller_fdes = {
        site: _unique_fde(fdes, site, "Guard caller")
        for site in (ACQUIRE_CALLSITE, INITIALIZER_CALLSITE, RELEASE_CALLSITE)
    }
    caller_ranges = {
        (row["start"], row["end"]) for row in caller_fdes.values()
    }
    caller_fde_coverage = {
        _hex(site): {
            "start": _hex(fde["start"]),
            "end_exclusive": _hex(fde["end"]),
            "fde_sha256": fde["fde_sha256"],
        }
        for site, fde in caller_fdes.items()
    }

    target_fde = _unique_fde(fdes, INITIALIZER_TARGET, "Guard initializer callee")
    callee = analyze_bounded_callee(
        text, INITIALIZER_CALLSITE, INITIALIZER_TARGET,
        target_fde["start"], target_fde["end"]
    )
    callee_return_cfi = [
        _cfi_at(rows, selected, fdes, text_va, len(text), int(site, 16))
        for site in callee["reachable_return_sites"]
    ]

    guard_window = _decode_window(text, GUARD_WINDOW_START, GUARD_WINDOW_END)
    release_movs = [
        row for row in guard_window
        if INITIALIZER_CALLSITE + 4 <= int(row["pc"], 16) < RELEASE_CALLSITE
        and row["mnemonic"] == "mov"
        and row["operands"].replace(" ", "").lower() == "x0,x27"
    ]
    decoded = {int(row["pc"], 16): row for row in guard_window}
    branch_after_acquire = decoded.get(ACQUIRE_CALLSITE + 4)
    branch_is_conditional_on_w0 = bool(
        branch_after_acquire
        and branch_after_acquire["mnemonic"] in ("cbz", "cbnz")
        and branch_after_acquire["operands"].lower().startswith("w0,")
    )
    branch_edges = []
    branch_target = None
    if branch_after_acquire is not None:
        branch_edges = _edges(
            int(branch_after_acquire["pc"], 16),
            branch_after_acquire["mnemonic"],
            branch_after_acquire["operands"],
        )
        branch_target = next(
            (target for kind, target in branch_edges if kind == "conditional"),
            None,
        )
    branch_target_after_release = (
        branch_target is not None and branch_target >= RELEASE_CALLSITE + 4
    )
    intervening_branches = [
        row for row in guard_window
        if ACQUIRE_CALLSITE + 8 <= int(row["pc"], 16) < RELEASE_CALLSITE
        and (row["mnemonic"] in ("b", "cbz", "cbnz", "tbz", "tbnz")
             or row["mnemonic"].startswith("b."))
    ]
    no_intervening_branch = not intervening_branches
    guarded_initializer_sequence_verified = bool(
        branch_is_conditional_on_w0 and branch_target_after_release
        and no_intervening_branch
    )

    callee_decoded = callee["bounded_cfg"].get("decoded_reachable_instructions", [])
    callee_calls = [
        row for row in callee_decoded
        if row.get("mnemonic", "").lower() in ("bl", "blr")
    ]
    callee_x27_writes = callee["register_write_sites"].get("x27", [])
    return_x27_same_value = bool(callee_return_cfi) and all(
        row.get("x27_rule", {}).get("kind") == "same_value"
        for row in callee_return_cfi
    )
    x27_preserved_without_opaque_calls = (
        not callee_calls and not callee_x27_writes and return_x27_same_value
    )
    release_argument_same_guard = bool(
        release_movs and x27_preserved_without_opaque_calls
    )

    return {
        "status": "PINNED_FILELOAD_GUARD_INITIALIZER_STATIC_ONLY",
        "original_main_sha256": _sha256(nso),
        "original_main_bytes": len(nso),
        "text_sha256": _sha256(text),
        "parent_evidence": {
            "third_hop_report_sha256": THIRD_HOP_REPORT_SHA256,
            "import_report_sha256": IMPORT_REPORT_SHA256,
            "context": parent_context,
        },
        "imports": imported_symbols,
        "call_sites": callsites,
        "guard": {
            "address": _hex(GUARD_ADDRESS),
            "storage": "NSO_BSS",
            "bss_start": _hex(bss_start),
            "bss_end_exclusive": _hex(bss_end),
            "bss_size": bss_size,
            "table_range": [_hex(TABLE_RANGE[0]), _hex(TABLE_RANGE[1])],
            "outside_fileload_table_range": True,
            "initializer_argument_segment": initializer_argument_segment,
        },
        "caller_fde_coverage": {
            "call_sites": caller_fde_coverage,
            "call_sites_share_coverage": len(caller_ranges) == 1,
            "function_identity_or_extent_verified": False,
        },
        "guard_window": {
            "start": _hex(GUARD_WINDOW_START),
            "end_exclusive": _hex(GUARD_WINDOW_END),
            "instructions": guard_window,
            "branch_after_acquire": branch_after_acquire,
            "branch_is_conditional_on_w0": branch_is_conditional_on_w0,
            "branch_edges": [
                {"kind": kind, "target": _hex(target) if target is not None else None}
                for kind, target in branch_edges
            ],
            "branch_target_after_release": branch_target_after_release,
            "no_intervening_branch_before_release": no_intervening_branch,
            "guarded_initializer_sequence_verified": guarded_initializer_sequence_verified,
            "initializer_and_release_are_in_window": True,
            "release_x0_mov_from_x27": release_movs,
        },
        "initializer_callee": {
            "callsite": _hex(INITIALIZER_CALLSITE),
            "target": _hex(INITIALIZER_TARGET),
            "fde_start": _hex(target_fde["start"]),
            "fde_end_exclusive": _hex(target_fde["end"]),
            "target_equals_fde_start": target_fde["start"] == INITIALIZER_TARGET,
            "fde_range_is_unwind_coverage_not_function_identity": True,
            "reachable_instruction_count": len(callee_decoded),
            "return_sites": callee["reachable_return_sites"],
            "stack_memory_operands": callee["stack_memory_operands"],
            "x0_at_returns": callee["architectural_x0_at_returns"],
            "callee_x27_write_sites": callee_x27_writes,
            "callee_call_count": len(callee_calls),
            "return_cfi": callee_return_cfi,
            "x27_preserved_without_opaque_calls": x27_preserved_without_opaque_calls,
            "control_flow_complete_within_bounded_fde_tail": callee["control_flow_complete_within_bounded_tail"],
            "direct_and_indirect_call_targets_remain_opaque": True,
        },
        "guard_pair": {
            "acquire_dynamic_symbol_name_observed": imported_symbols["__cxa_guard_acquire"]["symbol_name_is_dynamic_relocation_evidence_only"],
            "release_dynamic_symbol_name_observed": imported_symbols["__cxa_guard_release"]["symbol_name_is_dynamic_relocation_evidence_only"],
            "acquire_guard_address_resolved": True,
            "initializer_call_target_resolved": True,
            "release_call_present": True,
            "guarded_initializer_sequence_verified": guarded_initializer_sequence_verified,
            "release_argument_same_guard_proven": release_argument_same_guard,
            "release_argument_unresolved_if_false": not release_argument_same_guard,
        },
        "limits": {
            "dynamic_import_implementation_proven": False,
            "runtime_import_binding_verified": False,
            "guarded_object_type_verified": False,
            "initializer_function_identity_verified": False,
            "initializer_function_extent_verified": False,
            "native_consumer_abi_verified": False,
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


def write_report(report, output_dir):
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    path = out / "native_fileload_guard_initializer.json"
    path.write_bytes(payload)
    (out / "REPORT_SHA256.txt").write_text(
        _sha256(payload) + "  " + path.name + "\n", encoding="utf-8"
    )
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True)
    parser.add_argument("--third-hop-report", required=True)
    parser.add_argument("--import-report", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = inspect(
        Path(args.main).read_bytes(),
        Path(args.third_hop_report).read_bytes(),
        Path(args.import_report).read_bytes(),
    )
    path = write_report(report, args.output)
    print(
        "PINNED_FILELOAD_GUARD_INITIALIZER_PASS "
        "guard " + report["guard"]["address"] +
        " initializer " + report["initializer_callee"]["target"] +
        " returns " + str(len(report["initializer_callee"]["return_sites"])) +
        " release_same_guard " + str(report["guard_pair"]["release_argument_same_guard_proven"]) +
        " STATIC_ONLY"
    )
    print("report_bytes", path.stat().st_size, "report_sha256", _sha256(path.read_bytes()))


if __name__ == "__main__":
    main()
