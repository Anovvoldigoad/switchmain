"""Read-only bounded CFG and argument-source proof for the FileLoad release candidate."""
import argparse
import hashlib
import json
from collections import deque
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
from capstone.arm64_const import ARM64_OP_IMM
from .native_cpk_graph import MAIN_SHA256
from .native_fileload_atomic_release import (
    CALLSITE, CALL_TARGET, CALL_WORD_LE, MAIN_BYTES, validate_parent_fragment,
)
from .nso_profile import segments

ENTRY = 0xCD6368
CALLER_END = 0xCD6704
CALLER_FDE_SHA256 = "20f0434509294c615a4e5782733647c3763839e57717ac8faa0e22071cfee6ad"
WINDOW_BYTES = 0x100
MAX_WINDOW_BYTES = 0x400
EXPECTED_X0_DEF = 0xCD6688
EXPECTED_X0_WORD = "207976f8"
EXPECTED_X0_INSN = "ldr x0, [x9, x22, lsl #3]"
EXPECTED_X9_DEF = 0xCD6684
EXPECTED_X9_WORD = "692640f9"
EXPECTED_X9_INSN = "ldr x9, [x19, #0x48]"
EXPECTED_X22_DEF = 0xCD6670
EXPECTED_X22_WORD = "f6031faa"
EXPECTED_X22_INSN = "mov x22, xzr"
PARENT_SEED = 0xCD6674
PARENT_SEED_TARGET = 0xCD6684
CALLER_SAVED = {f"x{i}" for i in range(19)}
FLAG_ONLY_COMPARE_MNEMONICS = {"cmp", "cmn", "tst", "ccmp", "ccmn"}
CONDITIONAL_BRANCHES = {
    "b.eq", "b.ne", "b.cs", "b.hs", "b.cc", "b.lo", "b.mi", "b.pl",
    "b.vs", "b.vc", "b.hi", "b.ls", "b.ge", "b.lt", "b.gt", "b.le",
    "b.al", "b.nv", "cbz", "cbnz", "tbz", "tbnz",
}


def _hex(value):
    return f"0x{value:x}"


def _physical_register(name):
    name = name.lower()
    if name in {"wzr", "xzr"}:
        return "xzr"
    if name in {"wsp", "sp"}:
        return "sp"
    if name.startswith("w") and name[1:].isdigit():
        return "x" + name[1:]
    return name


def _decode_window(window, start):
    if not isinstance(window, (bytes, bytearray, memoryview)):
        raise ValueError("Caller window must be bytes-like")
    raw = bytes(window)
    if (len(raw) < 4 or len(raw) > MAX_WINDOW_BYTES or len(raw) % 4
            or type(start) is not int or start < 0 or start & 3):
        raise ValueError("Caller window must be aligned, complete and at most 0x400 bytes")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    decoded = list(decoder.disasm(raw, start))
    if len(decoded) * 4 != len(raw) or any(row.size != 4 for row in decoded):
        raise ValueError("Caller window contains an undecodable or partial AArch64 word")
    return raw, {row.address: row for row in decoded}


def _branch_target(insn):
    if insn.operands and insn.operands[-1].type == ARM64_OP_IMM:
        return int(insn.operands[-1].imm)
    return None


def _register_access(insn):
    try:
        reads, writes = insn.regs_access()
    except Exception as exc:
        raise ValueError("Capstone register access failed at " + _hex(insn.address)) from exc
    read_names = {_physical_register(insn.reg_name(reg)) for reg in reads}
    write_names = {_physical_register(insn.reg_name(reg)) for reg in writes}
    # CMP/CMN/TST/CCMP/CCMN update NZCV; their GPR operands are read-only.
    if insn.mnemonic.lower() in FLAG_ONLY_COMPARE_MNEMONICS:
        write_names = set()
    return read_names, write_names


def _row(insn, raw, start):
    offset = insn.address - start
    reads, writes = _register_access(insn)
    mnemonic = insn.mnemonic.lower()
    target = _branch_target(insn)
    is_branch = (
        mnemonic == "b" or mnemonic in CONDITIONAL_BRANCHES
        or mnemonic in {"bl", "blr"}
    )
    return {
        "address": _hex(insn.address),
        "word_le": raw[offset:offset + 4].hex(),
        "instruction": f"{mnemonic} {insn.op_str}".strip(),
        "register_reads": sorted(reads),
        "register_writes": sorted(writes),
        "branch_target": _hex(target) if is_branch and target is not None else None,
    }


def _successors(insn):
    pc = insn.address
    mnemonic = insn.mnemonic.lower()
    target = _branch_target(insn)
    if mnemonic in {"ret", "br", "eret", "drps"}:
        return []
    if mnemonic == "b":
        return [] if target is None else [target]
    if mnemonic in CONDITIONAL_BRANCHES:
        values = [pc + 4]
        if target is not None:
            values.insert(0, target)
        return values
    return [pc + 4]


def _state_record(state):
    kind, site, word, mnemonic, operands = state
    if kind == "entry_unknown":
        return {"kind": kind, "value_verified": False}
    if kind == "parent_seeded_constant":
        return {
            "kind": kind, "site": _hex(site), "seed_value": int(word),
            "source": "authenticated_parent_static_state", "runtime_value_verified": False,
        }
    return {
        "kind": kind,
        "site": _hex(site) if site is not None else None,
        "word_le": word,
        "instruction": f"{mnemonic} {operands}".strip() if mnemonic else None,
        "value_verified": False,
    }


def _trace_register_at_pc(by_pc, successor_map, start, end, target_pc, register, initial_state=None):
    entry_state = initial_state or ("entry_unknown", None, None, None, None)
    work = deque([(start, entry_state)])
    seen = set()
    at_target = set()
    while work:
        pc, state = work.popleft()
        key = (pc, state)
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > 4096:
            raise ValueError("Register provenance exceeded the 4096-state hard cap")
        if pc == target_pc:
            at_target.add(state)
            continue
        insn = by_pc[pc]
        mnemonic = insn.mnemonic.lower()
        if mnemonic in {"bl", "blr"}:
            next_state = (
                ("call_clobber", pc, insn.bytes.hex(), mnemonic, insn.op_str)
                if register in CALLER_SAVED else state
            )
        else:
            _reads, writes = _register_access(insn)
            if register in writes:
                next_state = (
                    "instruction_write", pc, insn.bytes.hex(), mnemonic, insn.op_str
                )
            else:
                next_state = state
        for successor in successor_map[pc]:
            if start <= successor < end:
                work.append((successor, next_state))
    if not at_target:
        raise ValueError("No bounded register-state witness at " + _hex(target_pc) + " for " + register)
    ordered = sorted(at_target, key=lambda row: (row[0], row[1] or -1, row[2] or ""))
    records = [_state_record(row) for row in ordered]
    unique = len(ordered) == 1
    result = {
        "register": register,
        "state_count_at_callsite": len(ordered),
        "states": records,
        "unique_bounded_source": unique and ordered[0][0] == "instruction_write",
        "runtime_value_verified": False,
    }
    if unique and ordered[0][0] == "instruction_write":
        result["definition_site"] = _hex(ordered[0][1])
        result["definition_word_le"] = ordered[0][2]
        result["definition_instruction"] = f"{ordered[0][3]} {ordered[0][4]}".strip()
    return result


def analyze_window(window, start, callsite, expected_target, expected_x0_def=None, initial_registers=None):
    raw, by_pc = _decode_window(window, start)
    end = start + len(raw)
    if type(callsite) is not int or callsite & 3 or not start <= callsite < end:
        raise ValueError("Callsite is unaligned or outside the caller window")
    if type(expected_target) is not int or expected_target <= 0 or expected_target & 3:
        raise ValueError("Expected direct-call target must be nonzero and aligned")
    call_insn = by_pc[callsite]
    if call_insn.mnemonic.lower() != "bl" or _branch_target(call_insn) != expected_target:
        raise ValueError("Pinned callsite is not the expected direct BL")

    successor_map = {}
    out_of_window = []
    calls = []
    indirect_terminators = []
    for pc, insn in by_pc.items():
        mnemonic = insn.mnemonic.lower()
        target = _branch_target(insn)
        if mnemonic in {"bl", "blr"}:
            calls.append({
                "site": _hex(pc),
                "kind": "direct_call" if mnemonic == "bl" else "indirect_call",
                "target": _hex(target) if target is not None else None,
                "followed": False,
            })
        if mnemonic in {"br", "ret", "eret", "drps"}:
            indirect_terminators.append({
                "site": _hex(pc), "kind": mnemonic,
                "target_register": insn.op_str if mnemonic == "br" else None,
            })
        successor_map[pc] = []
        for successor in _successors(insn):
            if start <= successor < end:
                successor_map[pc].append(successor)
            else:
                out_of_window.append({
                    "from": _hex(pc), "to": _hex(successor),
                    "kind": "branch_or_fallthrough", "followed": False,
                })

    predecessor = {start: None}
    queue = deque([start])
    reachable = set()
    while queue:
        pc = queue.popleft()
        if pc in reachable:
            continue
        reachable.add(pc)
        for successor in successor_map[pc]:
            if successor not in predecessor:
                predecessor[successor] = pc
                queue.append(successor)
    if callsite not in reachable:
        raise ValueError("Pinned release callsite is not syntactically reachable from the bounded seed")

    path_pcs = []
    cursor = callsite
    while cursor is not None:
        path_pcs.append(cursor)
        cursor = predecessor[cursor]
    path_pcs.reverse()
    path_rows = [_row(by_pc[pc], raw, start) for pc in path_pcs]
    prior_calls = [
        row["address"] for row in path_rows[:-1]
        if row["instruction"].split(" ", 1)[0] in {"bl", "blr"}
    ]
    branch_witnesses = [
        row for row in path_rows
        if row["instruction"].split(" ", 1)[0] == "b"
        or row["instruction"].split(" ", 1)[0] in CONDITIONAL_BRANCHES
    ]

    register_origins = {
        name: _trace_register_at_pc(
            by_pc, successor_map, start, end, callsite, name,
            (initial_registers or {}).get(name),
        )
        for name in ("x0", "x9", "x22")
    }
    register_origins_at_pointer_load = {}
    if expected_x0_def is not None:
        if expected_x0_def not in reachable:
            raise ValueError("Pinned X0 pointer-load instruction is not reachable")
        register_origins_at_pointer_load = {
            name: _trace_register_at_pc(
                by_pc, successor_map, start, end, expected_x0_def, name,
                (initial_registers or {}).get(name),
            )
            for name in ("x9", "x22")
        }
    x0 = register_origins["x0"]
    if not x0["unique_bounded_source"]:
        raise ValueError("X0 does not have one unique bounded definition at the release callsite")
    if expected_x0_def is not None and x0.get("definition_site") != _hex(expected_x0_def):
        raise ValueError("X0 definition site differs from the pinned parent witness: "
                         + str(x0.get("definition_site")))
    if (x0.get("definition_word_le") != EXPECTED_X0_WORD
            or x0.get("definition_instruction", "").lower() != EXPECTED_X0_INSN):
        raise ValueError("X0 source is not the pinned indexed 64-bit load")
    stack_rows = [
        _row(by_pc[pc], raw, start) for pc in reachable
        if "[sp" in by_pc[pc].op_str.lower() or "[wsp" in by_pc[pc].op_str.lower()
    ]
    return {
        "status": "PINNED_FILELOAD_ATOMIC_RELEASE_CALLER_CFG_STATIC_ONLY",
        "entry_seed": _hex(start),
        "entry_seed_is_function_entry": False,
        "window_end_exclusive": _hex(end),
        "window_bytes": len(raw),
        "window_sha256": hashlib.sha256(raw).hexdigest(),
        "reachable_instruction_count": len(reachable),
        "callsite": {
            "address": _hex(callsite),
            "word_le": call_insn.bytes.hex(),
            "target": _hex(expected_target),
            "syntactic_cfg_path_exists": True,
            "conditional_feasibility_verified": False,
            "path_witness": path_rows,
            "branch_witnesses": branch_witnesses,
            "prior_call_sites_on_witness": prior_calls,
            "witness_requires_prior_call_return": bool(prior_calls),
            "x0_source": x0,
            "x0_value_verified": False,
        },
        "register_origins": register_origins,
        "register_origins_at_pointer_load": register_origins_at_pointer_load,
        "reachable_call_barriers": [
            row for row in calls if int(row["site"], 16) in reachable
        ],
        "indirect_terminators": [
            row for row in indirect_terminators if int(row["site"], 16) in reachable
        ],
        "stack_relative_memory_instructions": stack_rows,
        "out_of_window_edges": sorted(
            out_of_window, key=lambda row: (int(row["from"], 16), int(row["to"], 16))
        ),
        "limits": {
            "caller_function_identity_verified": False,
            "caller_function_extent_verified": False,
            "conditional_feasibility_verified": False,
            "runtime_register_values_verified": False,
            "loaded_pointer_value_verified": False,
            "native_consumer_abi_verified": False,
            "object_type_verified": False,
            "ownership_lifecycle_verified": False,
            "callback_identity_or_invocation_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "native_hook_added": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }



def _validate_seed_fixture(seed):
    provenance = seed["provenance"]
    if (provenance["source_run_id"] != 46216566565
            or provenance["source_job_id"] != 141201927092
            or provenance["source_artifact_id"] != 15291739745
            or provenance["source_commit"] != "c9042ac17769bccd3339e6126ceadaa06b43f8af"
            or provenance["source_report_sha256"] != "600ae393b07ee547b95bb5a38e4ced81d6e954e217a05b9d330029798305bf8e"):
        raise ValueError("Parent seed-state provenance changed")
    if seed["callsite"] != _hex(CALLSITE):
        raise ValueError("Parent seed-state callsite changed")
    fde = seed["caller_fde_coverage"]
    if (fde["start"] != _hex(ENTRY) or fde["end_exclusive"] != _hex(CALLER_END)
            or fde["fde_sha256"] != CALLER_FDE_SHA256
            or fde["function_identity_or_extent_verified"] is not False):
        raise ValueError("Parent seed-state FDE coverage changed")
    edge = seed["source_edge"]
    if (edge["from"] != _hex(PARENT_SEED) or edge["target"] != _hex(PARENT_SEED_TARGET)
            or edge["kind"] != "unconditional" or edge["parent_slice_complete"] is not False
            or edge["parent_state_budget_exceeded"] is not True):
        raise ValueError("Parent source edge changed or was incorrectly promoted to complete")
    variants = seed["observed_state_variants"]
    if len(variants) != 2 or any(row["x22"] != 0 for row in variants):
        raise ValueError("Parent observed X22 state variants no longer both equal zero")
    if sorted(row["x23"] for row in variants) != [1, 2]:
        raise ValueError("Parent observed X23 variants changed")
    sources = seed["register_sources"]
    expected = {
        "x0": ("0xcd6688", "207976f8", EXPECTED_X0_INSN),
        "x9": ("0xcd6684", EXPECTED_X9_WORD, EXPECTED_X9_INSN),
        "x22": ("0xcd6670", EXPECTED_X22_WORD, EXPECTED_X22_INSN),
    }
    for name, (site, word, instruction) in expected.items():
        row = sources[name]
        if (row["site"] != site or row["word_le"] != word
                or row["instruction"].lower() != instruction):
            raise ValueError("Parent register source fixture changed for " + name)
    if any(seed["limits"].values()):
        raise ValueError("Parent seed fixture contains an unsafe positive limit")
    return seed


def _parent_observed_branch_path(text, seed):
    seed_end = CALLSITE + 4
    window = text[PARENT_SEED:seed_end]
    if len(window) != seed_end - PARENT_SEED:
        raise ValueError("Parent branch path window is truncated")
    report = analyze_window(window, PARENT_SEED, CALLSITE, CALL_TARGET, EXPECTED_X0_DEF)
    first = report["callsite"]["path_witness"][0]
    if first["address"] != _hex(PARENT_SEED) or first["branch_target"] != _hex(PARENT_SEED_TARGET):
        raise ValueError("Pinned parent edge no longer branches directly to the X9 load")
    if not first["instruction"].startswith("b "):
        raise ValueError("Pinned parent edge is not an unconditional B")
    x9 = report["register_origins_at_pointer_load"]["x9"]
    if (not x9["unique_bounded_source"] or x9.get("definition_site") != _hex(EXPECTED_X9_DEF)
            or x9.get("definition_word_le") != EXPECTED_X9_WORD
            or x9.get("definition_instruction", "").lower() != EXPECTED_X9_INSN):
        raise ValueError("Parent branch path does not reproduce the X9 base load")
    x22 = report["register_origins_at_pointer_load"]["x22"]
    if not x22["states"] or any(row["kind"] == "parent_seeded_constant" for row in x22["states"]):
        raise ValueError("Parent callsite observations were incorrectly injected as a path-entry X22 state")
    report["parent_observation"] = {
        "observed_x22_values": sorted(row["x22"] for row in seed["observed_state_variants"]),
        "scope": "two parent callsite snapshots",
        "used_as_path_entry_state": False,
        "path_entry_x22_value_verified": False,
    }
    return report

def inspect(main_bytes, parent_fragment_bytes, seed_fixture_bytes):
    main = bytes(main_bytes)
    digest = hashlib.sha256(main).hexdigest()
    if len(main) != MAIN_BYTES or digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")
    parent = validate_parent_fragment(parent_fragment_bytes)
    seed = _validate_seed_fixture(json.loads(bytes(seed_fixture_bytes)))
    caller_fde = parent["callsite"]["caller_fde_coverage"]
    if (int(caller_fde["start"], 16) != ENTRY
            or int(caller_fde["end_exclusive"], 16) != CALLER_END
            or caller_fde["fde_sha256"] != CALLER_FDE_SHA256
            or caller_fde["function_identity_or_extent_verified"] is not False):
        raise ValueError("Authenticated caller unwind-coverage bounds changed")
    image_segments = segments(main)
    if len(image_segments) != 3 or image_segments[0][0] != 0:
        raise ValueError("Pinned NSO text-segment layout changed")
    text = image_segments[0][1]
    if CALLER_END > len(text):
        raise ValueError("Pinned caller unwind-coverage range leaves the text segment")
    report = analyze_window(
        text[ENTRY:CALLER_END], ENTRY, CALLSITE, CALL_TARGET, EXPECTED_X0_DEF
    )
    if report["callsite"]["word_le"] != CALL_WORD_LE:
        raise ValueError("Original release callsite instruction word changed")
    parent_x0 = parent["callsite"]["caller_x0"]
    if (parent_x0.get("definition_site") != report["callsite"]["x0_source"]["definition_site"]
            or parent_x0.get("word_le") != report["callsite"]["x0_source"]["definition_word_le"]
            or parent_x0.get("instruction") != report["callsite"]["x0_source"]["definition_instruction"]):
        raise ValueError("Caller X0 provenance differs from the authenticated parent fragment")
    seed_report = _parent_observed_branch_path(text, seed)
    if seed_report["callsite"]["word_le"] != CALL_WORD_LE:
        raise ValueError("Parent-observed branch callsite word differs from the original-main witness")
    report["parent_observed_branch_path"] = seed_report
    report["parent_observed_state_variants"] = seed["observed_state_variants"]
    report["global_may_cfg_x22_state_count"] = report["register_origins"]["x22"]["state_count_at_callsite"]
    report["pointer_load_x22_state_count"] = report["register_origins_at_pointer_load"]["x22"]["state_count_at_callsite"]
    load_x22_states = report["register_origins_at_pointer_load"]["x22"]["states"]
    zero_index = bool(load_x22_states) and all(
        row["kind"] == "instruction_write"
        and row.get("word_le") == EXPECTED_X22_WORD
        and row.get("instruction", "").lower() == EXPECTED_X22_INSN
        for row in load_x22_states
    )
    report["effective_x0_address"] = {
        "pointer_load_site": _hex(EXPECTED_X0_DEF),
        "instruction": EXPECTED_X0_INSN,
        "base_register": "x9",
        "index_register": "x22",
        "scale": 8,
        "symbolic_expression": "[x9 + (x22 << 3)]",
        "static_zero_index_proven_at_load": zero_index,
        "simplified_expression": "[x9]" if zero_index else None,
        "base_register_state_at_load": report["register_origins_at_pointer_load"]["x9"],
        "index_register_state_at_load": report["register_origins_at_pointer_load"]["x22"],
        "callsite_index_state": report["register_origins"]["x22"],
        "parent_observed_x22_values": sorted(row["x22"] for row in seed["observed_state_variants"]),
        "parent_observation_scope": "callsite snapshots only",
        "parent_observations_used_as_load_entry_state": False,
        "base_pointer_value_verified": False,
        "loaded_pointer_value_verified": False,
    }
    report["parent_seed_edge_is_function_entry_proof"] = False
    report["original_main_sha256"] = digest
    report["original_main_bytes"] = len(main)
    report["text_sha256"] = hashlib.sha256(text).hexdigest()
    report["caller_fde_coverage"] = {
        "start": _hex(ENTRY),
        "end_exclusive": _hex(CALLER_END),
        "fde_sha256": CALLER_FDE_SHA256,
        "range_is_unwind_coverage_not_function_identity": True,
    }
    report["parent_evidence"] = {
        "source_commit": parent["provenance"]["source_commit"],
        "source_run_id": parent["provenance"]["source_run_id"],
        "source_job_id": parent["provenance"]["source_job_id"],
        "source_artifact_id": parent["provenance"]["source_artifact_id"],
        "source_report_sha256": parent["provenance"]["source_report_sha256"],
        "callsite_observations": parent["callsite"]["observations"],
        "caller_state_variants": parent["callsite"]["caller_address_state_variant_count"],
    }
    return report


def run_exact(main_path, fragment_path, seed_fixture_path, output):
    report = inspect(main_path.read_bytes(), fragment_path.read_bytes(), seed_fixture_path.read_bytes())
    output.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    (output / "native_fileload_atomic_release_caller.json").write_bytes(payload)
    print(
        "PINNED_FILELOAD_ATOMIC_RELEASE_CALLER_CFG_PASS",
        "unwind_range", _hex(ENTRY), _hex(CALLER_END),
        "callsite", _hex(CALLSITE), "x0_definition", _hex(EXPECTED_X0_DEF),
        "reachable_instructions", report["reachable_instruction_count"],
        "prior_calls_on_witness", len(report["callsite"]["prior_call_sites_on_witness"]),
        "pointer_load_x22_states", report["pointer_load_x22_state_count"],
        "zero_index_at_pointer_load", report["effective_x0_address"]["static_zero_index_proven_at_load"],
        "parent_observed_x22_values", report["effective_x0_address"]["parent_observed_x22_values"],
        "global_x22_states", report["global_may_cfg_x22_state_count"],
        "STATIC_CFG_MAY_PATH_NO_RUNTIME_VALUE_NO_ABI_NO_OWNER_NO_UZUY",
    )
    print("report_bytes", len(payload))
    print("report_sha256", hashlib.sha256(payload).hexdigest())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-fragment", required=True, type=Path)
    parser.add_argument("--seed-fixture", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_fragment, args.seed_fixture, args.output)
