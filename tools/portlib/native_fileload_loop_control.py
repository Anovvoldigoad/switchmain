from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_REG
from portlib.native_fileload_table_cfg import _read_image

MAIN_BYTES = 27_701_509
MAIN_SHA256 = "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
PARENT_BYTES = 16_298
PARENT_SHA256 = "2ce1d3336061e5725c42ac82f1079f2375cee3c5445c029c62c86ff4691e4e14"
WINDOW_BYTES = 0x100
FLAG_WRITERS = {"cmp", "cmn", "tst", "subs", "adds", "ands", "bics", "ccmp", "ccmn"}
CONDITIONAL_BRANCHES = {
    "b.eq", "b.ne", "b.cs", "b.hs", "b.cc", "b.lo", "b.mi", "b.pl",
    "b.vs", "b.vc", "b.hi", "b.ls", "b.ge", "b.lt", "b.gt", "b.le",
    "b.al", "b.nv",
}
DIRECT_COUNTER_BRANCHES = {"cbz", "cbnz", "tbz", "tbnz"}


def _hex(value: int) -> str:
    return f"0x{value:x}"


def _decode(code: bytes, address: int):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    rows = list(decoder.disasm(code, address))
    if len(rows) * 4 != len(code) or any(row.size != 4 for row in rows):
        raise ValueError("Undecodable or partial AArch64 instruction window")
    return rows


def _access(insn):
    try:
        reads, writes = insn.regs_access()
    except Exception as exc:
        raise ValueError(f"Register access unavailable at {_hex(insn.address)}") from exc
    read_names = {insn.reg_name(reg).lower() for reg in reads}
    write_names = {insn.reg_name(reg).lower() for reg in writes}
    if insn.mnemonic.lower() in {"cmp", "cmn", "tst", "ccmp", "ccmn"}:
        write_names = {name for name in write_names if name == "nzcv"}
    return read_names, write_names


def _operands(insn):
    result = []
    for operand in insn.operands:
        if operand.type == ARM64_OP_REG:
            result.append(("reg", insn.reg_name(operand.reg).lower()))
        elif operand.type == ARM64_OP_IMM:
            result.append(("imm", int(operand.imm)))
        else:
            result.append(("other", None))
    return result


def _target(insn):
    for kind, value in reversed(_operands(insn)):
        if kind == "imm":
            return value
    return None


def _physical_register(name: str) -> str:
    if name in {"wzr", "xzr"}:
        return "xzr"
    if name in {"wsp", "sp"}:
        return "sp"
    if name.startswith("w") and name[1:].isdigit():
        return "x" + name[1:]
    return name


def _backedge_census(insns, target, counter, update_site, compare_pairs, window, start):
    by_address = {insn.address: insn for insn in insns}
    counter_name = _physical_register(counter)
    calls = [
        insn for insn in insns
        if insn.mnemonic.lower() in {"bl", "blr"}
    ]
    results = []
    for backedge in insns:
        mnemonic = backedge.mnemonic.lower()
        branch_target = _target(backedge)
        if (backedge.address <= target or branch_target != target
                or mnemonic not in CONDITIONAL_BRANCHES | DIRECT_COUNTER_BRANCHES | {"b"}):
            continue

        candidates = []
        for pair in compare_pairs:
            compare_site = int(pair["compare"]["address"], 16)
            branch_site = int(pair["branch"]["address"], 16)
            branch_insn = by_address.get(branch_site)
            compare_insn = by_address.get(compare_site)
            if (compare_insn is None or branch_insn is None
                    or compare_site < target or branch_site < compare_site
                    or branch_site > backedge.address):
                continue
            branch_target_for_guard = _target(branch_insn)
            if branch_site == backedge.address:
                if branch_target_for_guard != target:
                    continue
                guard_kind = "COUNTER_COMPARE_BACKEDGE"
            else:
                if (branch_target_for_guard is None
                        or branch_target_for_guard <= backedge.address):
                    continue
                guard_kind = "COUNTER_FORWARD_EXIT_GUARD"

            register_operands = [
                value for kind, value in _operands(compare_insn) if kind == "reg"
            ]
            physical_operands = [_physical_register(value) for value in register_operands]
            if counter_name not in physical_operands:
                continue
            bound_operands = [
                original for original, physical in zip(register_operands, physical_operands)
                if physical != counter_name
            ]
            bound_registers = sorted({
                _physical_register(value) for value in bound_operands
            })
            if not bound_registers:
                continue
            candidates.append({
                "guard_kind": guard_kind,
                "compare_site": compare_site,
                "branch_site": branch_site,
                "compare_insn": compare_insn,
                "branch_insn": branch_insn,
                "register_operands": register_operands,
                "counter_operand_positions": [
                    index for index, value in enumerate(physical_operands)
                    if value == counter_name
                ],
                "bound_register_operands": bound_operands,
                "bound_registers": bound_registers,
            })

        backedge_row = _row(backedge, window, start)
        if not candidates:
            results.append({
                "loop_header": _hex(target),
                "counter_register": counter,
                "backedge_site": _hex(backedge.address),
                "backedge": backedge_row,
                "backedge_kind": (
                    "conditional" if mnemonic in CONDITIONAL_BRANCHES
                    else "direct_counter" if mnemonic in DIRECT_COUNTER_BRANCHES
                    else "unconditional"
                ),
                "guard_candidate": False,
                "window_local_guard_verified": False,
                "finite_loop_bound_verified": False,
                "reason": "no_counter_compare_with_register_bound_before_backedge",
            })
            continue

        guard = max(candidates, key=lambda row: (row["branch_site"], row["compare_site"]))
        compare_site = guard["compare_site"]
        branch_site = guard["branch_site"]
        bound_registers = set(guard["bound_registers"])

        def writes_any(insn, names):
            _reads, writes = _access(insn)
            return bool({_physical_register(value) for value in writes} & names)

        def rows_in(start_pc, end_pc, predicate):
            return [
                _row(insn, window, start) for insn in insns
                if start_pc < insn.address < end_pc and predicate(insn)
            ]

        bound_writes_header_to_compare = rows_in(
            target - 1, compare_site,
            lambda insn: writes_any(insn, bound_registers),
        )
        bound_writes_compare_to_branch = rows_in(
            compare_site, branch_site,
            lambda insn: writes_any(insn, bound_registers),
        )
        bound_writes_branch_to_backedge = rows_in(
            branch_site, backedge.address,
            lambda insn: writes_any(insn, bound_registers),
        )
        counter_writes_update_to_compare = rows_in(
            update_site, compare_site,
            lambda insn: writes_any(insn, {counter_name}),
        )
        counter_writes_compare_to_branch = rows_in(
            compare_site, branch_site,
            lambda insn: writes_any(insn, {counter_name}),
        )
        counter_writes_branch_to_backedge = rows_in(
            branch_site, backedge.address,
            lambda insn: writes_any(insn, {counter_name}),
        )
        calls_header_to_branch = [
            _row(insn, window, start) for insn in calls
            if target <= insn.address < branch_site
        ]
        calls_branch_to_backedge = [
            _row(insn, window, start) for insn in calls
            if branch_site < insn.address < backedge.address
        ]
        preserved = not (
            bound_writes_branch_to_backedge
            or counter_writes_branch_to_backedge
            or calls_branch_to_backedge
        )
        local_verified = (
            len(bound_registers) == 1
            and not bound_writes_header_to_compare
            and not bound_writes_compare_to_branch
            and not counter_writes_update_to_compare
            and not counter_writes_compare_to_branch
            and not calls_header_to_branch
            and preserved
        )
        branch_mnemonic = guard["branch_insn"].mnemonic.lower()
        counter_position = guard["counter_operand_positions"][0]
        if (guard["guard_kind"] == "COUNTER_FORWARD_EXIT_GUARD"
                and branch_mnemonic in {"b.hs", "b.cs"}
                and counter_position == 0):
            semantics = "UNSIGNED_COUNTER_GE_BOUND_EXIT"
        elif (guard["guard_kind"] == "COUNTER_COMPARE_BACKEDGE"
                and branch_mnemonic == "b.ne"):
            semantics = "COUNTER_NOT_EQUAL_BOUND_BACKEDGE"
        else:
            semantics = "COUNTER_COMPARE_BRANCH_CANDIDATE"

        reason = (
            "window_local_guard_verified_finite_bound_unverified"
            if local_verified else
            "call_or_counter_or_bound_register_clobber_before_backedge"
            if (bound_writes_header_to_compare or bound_writes_compare_to_branch
                or counter_writes_update_to_compare or counter_writes_compare_to_branch
                or calls_header_to_branch or not preserved) else
            "ambiguous_bound_registers"
        )
        results.append({
            "loop_header": _hex(target),
            "counter_register": counter,
            "backedge_site": _hex(backedge.address),
            "backedge": backedge_row,
            "backedge_kind": (
                "conditional" if mnemonic in CONDITIONAL_BRANCHES
                else "direct_counter" if mnemonic in DIRECT_COUNTER_BRANCHES
                else "unconditional"
            ),
            "guard_candidate": True,
            "guard_kind": guard["guard_kind"],
            "guard_compare": _row(guard["compare_insn"], window, start),
            "guard_branch": _row(guard["branch_insn"], window, start),
            "guard_branch_target": (
                _hex(_target(guard["branch_insn"]))
                if _target(guard["branch_insn"]) is not None else None
            ),
            "guard_semantics": semantics,
            "compare_register_operands": guard["register_operands"],
            "counter_operand_positions": guard["counter_operand_positions"],
            "bound_register_operands": guard["bound_register_operands"],
            "bound_registers": sorted(bound_registers),
            "bound_register_writes_header_to_compare": bound_writes_header_to_compare,
            "bound_register_writes_compare_to_branch": bound_writes_compare_to_branch,
            "bound_register_writes_branch_to_backedge": bound_writes_branch_to_backedge,
            "counter_writes_update_to_compare": counter_writes_update_to_compare,
            "counter_writes_compare_to_branch": counter_writes_compare_to_branch,
            "counter_writes_branch_to_backedge": counter_writes_branch_to_backedge,
            "calls_header_to_branch": calls_header_to_branch,
            "calls_branch_to_backedge": calls_branch_to_backedge,
            "guard_preserved_to_backedge": preserved,
            "window_local_guard_verified": local_verified,
            "finite_loop_bound_verified": False,
            "reason": reason,
        })

    return sorted(results, key=lambda row: int(row["backedge_site"], 16))


def _row(insn, window: bytes, start: int):
    offset = insn.address - start
    reads, writes = _access(insn)
    mnemonic = insn.mnemonic.lower()
    branch = (
        mnemonic == "b"
        or mnemonic in CONDITIONAL_BRANCHES
        or mnemonic in DIRECT_COUNTER_BRANCHES
        or mnemonic in {"bl", "blr"}
    )
    target = _target(insn) if branch else None
    return {
        "address": _hex(insn.address),
        "word_le": window[offset:offset + 4].hex(),
        "instruction": f"{mnemonic} {insn.op_str}".strip(),
        "register_reads": sorted(reads),
        "register_writes": sorted(writes),
        "branch_target": _hex(target) if target is not None else None,
    }


def _is_flag_writer(insn, writes) -> bool:
    return (
        "nzcv" in writes
        or bool(getattr(insn, "update_flags", False))
        or insn.mnemonic.lower() in FLAG_WRITERS
    )


def analyze_widening(text: bytes, widening: dict, loop_slice: dict) -> dict:
    start = int(loop_slice["site"], 16)
    end = int(loop_slice["window_end_exclusive"], 16)
    if start & 3 or end - start != WINDOW_BYTES or end > len(text):
        raise ValueError("Loop window is not an aligned 0x100-byte main range")
    window = text[start:end]
    window_sha = hashlib.sha256(window).hexdigest()
    if window_sha != loop_slice["window_sha256"]:
        raise ValueError("Loop-window bytes differ from the parent digest")

    counter = widening["counter_register"]
    update_site = int(widening["update_site"], 16)
    backedge_site = int(widening["backedge_site"], 16)
    target = int(widening["backedge_target"], 16)
    stride = widening["stride"]
    if not (start <= target < end and start <= update_site < end and start <= backedge_site < end):
        raise ValueError("Parent loop sites do not match the authenticated window")

    insns = _decode(window, start)
    by_address = {insn.address: insn for insn in insns}
    update = by_address.get(update_site)
    backedge = by_address.get(backedge_site)
    if update is None or backedge is None:
        raise ValueError("Update/backedge site is not an instruction boundary")
    ops = _operands(update)
    update_ok = (
        widening["update_kind"] == "SELF_ADD_IMMEDIATE"
        and update.mnemonic.lower() == "add"
        and ops == [("reg", counter), ("reg", counter), ("imm", stride)]
    )
    branch_target = _target(backedge)
    backedge_ok = (
        backedge.mnemonic.lower() in CONDITIONAL_BRANCHES | DIRECT_COUNTER_BRANCHES | {"b"}
        and branch_target == target
    )
    if not update_ok or not backedge_ok:
        raise ValueError("Original instruction bytes contradict the parent loop witness")

    writes_to_counter = []
    calls = []
    for insn in insns:
        reads, writes = _access(insn)
        if counter in writes:
            writes_to_counter.append(_row(insn, window, start))
        if insn.mnemonic.lower() in {"bl", "blr"}:
            calls.append(_row(insn, window, start))

    compare_pairs = []
    for index, insn in enumerate(insns):
        reads, writes = _access(insn)
        operand_registers = {
            value for kind, value in _operands(insn) if kind == "reg"
        }
        if insn.mnemonic.lower() not in FLAG_WRITERS or (
            counter not in reads and counter not in operand_registers
        ):
            continue
        for branch in insns[index + 1:index + 5]:
            _, branch_writes = _access(branch)
            if branch.mnemonic.lower() in CONDITIONAL_BRANCHES:
                between = [
                    row for row in writes_to_counter
                    if insn.address < int(row["address"], 16) < branch.address
                ]
                compare_pairs.append({
                    "compare": _row(insn, window, start),
                    "branch": _row(branch, window, start),
                    "targets_loop_header": _target(branch) == target,
                    "is_reported_backedge": branch.address == backedge_site,
                    "counter_write_between": between,
                    "bound_candidate": (
                        _target(branch) == target
                        and branch.address == backedge_site
                        and not between
                    ),
                    "forward_exit_candidate": (
                        branch.address < backedge_site < (_target(branch) or -1)
                    ),
                    "bound_verified": False,
                })
                if branch.address == backedge_site or _target(branch) == target:
                    break
                continue
            if _is_flag_writer(branch, branch_writes) or branch.mnemonic.lower() in {"b", "bl", "blr", "ret"}:
                break

    direct_branches = []
    for insn in insns:
        if insn.mnemonic.lower() not in DIRECT_COUNTER_BRANCHES:
            continue
        operands = _operands(insn)
        if not operands or operands[0] != ("reg", counter):
            continue
        direct_branches.append({
            "instruction": _row(insn, window, start),
            "targets_loop_header": _target(insn) == target,
            "is_reported_backedge": insn.address == backedge_site,
            "bound_candidate": _target(insn) == target and insn.address == backedge_site,
            "forward_exit_candidate": (
                insn.address < backedge_site < (_target(insn) or -1)
            ),
            "bound_verified": False,
        })

    backedge_census = _backedge_census(
        insns, target, counter, update_site, compare_pairs, window, start
    )

    backedge_index = next(i for i, insn in enumerate(insns) if insn.address == backedge_site)
    flag_producer = None
    flag_producer_index = None
    for index in range(backedge_index - 1, -1, -1):
        candidate = insns[index]
        _, candidate_writes = _access(candidate)
        if _is_flag_writer(candidate, candidate_writes):
            flag_producer = _row(candidate, window, start)
            flag_producer_index = index
            break
    branches_between_flags = []
    if flag_producer_index is not None:
        branches_between_flags = [
            _row(candidate, window, start)
            for candidate in insns[flag_producer_index + 1:backedge_index]
            if candidate.mnemonic.lower() == "b"
            or candidate.mnemonic.lower() in CONDITIONAL_BRANCHES
            or candidate.mnemonic.lower() in DIRECT_COUNTER_BRANCHES
        ]

    origin = None
    chain = widening.get("origin_chain", [])
    if chain and chain[-1].get("kind") == "MOV_REGISTER":
        origin_site = int(chain[-1]["site"], 16)
        if origin_site < 0 or origin_site + 4 > len(text):
            raise ValueError("Loop origin instruction lies outside original main")
        origin_insn = _decode(text[origin_site:origin_site + 4], origin_site)[0]
        origin_ops = _operands(origin_insn)
        origin = {
            "site": _hex(origin_site),
            "word_le": text[origin_site:origin_site + 4].hex(),
            "instruction": f"{origin_insn.mnemonic.lower()} {origin_insn.op_str}".strip(),
            "matches_mov_counter_from_xzr": (
                origin_insn.mnemonic.lower() == "mov"
                and origin_ops == [("reg", counter), ("reg", "xzr")]
            ),
            "preheader_dominance_verified": False,
        }

    return {
        "window_start": _hex(start),
        "loop_header": _hex(target),
        "window_sha256": window_sha,
        "counter_register": counter,
        "stride": stride,
        "update": _row(update, window, start),
        "backedge": _row(backedge, window, start),
        "update_verified": update_ok,
        "backedge_verified": backedge_ok,
        "origin": origin,
        "counter_write_sites": writes_to_counter,
        "update_site_is_counter_write": any(
            int(row["address"], 16) == update_site for row in writes_to_counter
        ),
        "compare_branch_pairs": compare_pairs,
        "direct_counter_branches": direct_branches,
        "backedge_census": backedge_census,
        "backedge_census_complete_within_window": True,
        "backedge_flag_producer": flag_producer,
        "branches_between_flag_producer_and_backedge": branches_between_flags,
        "window_instructions": [_row(insn, window, start) for insn in insns],
        "call_barriers": calls,
        "bound_candidate_count": (
            sum(row["bound_candidate"] for row in compare_pairs)
            + sum(row["bound_candidate"] for row in direct_branches)
        ),
        "forward_exit_candidate_count": (
            sum(row["forward_exit_candidate"] for row in compare_pairs)
            + sum(row["forward_exit_candidate"] for row in direct_branches)
        ),
        "loop_bound_verified": False,
        "iteration_count_verified": False,
        "preheader_dominance_verified": False,
        "function_extent_verified": False,
        "branch_path_witnesses_exhaustive": False,
    }


def inspect(main: bytes, parent_bytes: bytes) -> dict:
    if len(main) != MAIN_BYTES or hashlib.sha256(main).hexdigest() != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main does not match its pinned size/SHA-256")
    if len(parent_bytes) != PARENT_BYTES or hashlib.sha256(parent_bytes).hexdigest() != PARENT_SHA256:
        raise ValueError("Liveness parent report does not match its pinned size/SHA-256")
    parent = json.loads(parent_bytes)
    segments, _memory = _read_image(main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout differs from the authenticated parent")
    text = segments[0][1]
    text_sha = hashlib.sha256(text).hexdigest()
    if parent.get("text_sha256") != text_sha:
        raise ValueError("Decompressed original text differs from the liveness parent")
    summary = parent.get("summary", {})
    if (
        parent.get("original_main_sha256") != MAIN_SHA256
        or summary.get("budget_group_count") != 3
        or summary.get("seed_signature_count") != 13
        or summary.get("complete_group_count") != 3
        or summary.get("budget_exhausted_group_count") != 0
        or summary.get("unknown_bound_loop_widening_count") != 3
    ):
        raise ValueError("Unexpected liveness parent scope; refusing to continue")

    loops = []
    for group in parent.get("budget_groups", []):
        loop_slice = group.get("slice", {})
        widenings = loop_slice.get("unknown_bound_loop_widenings", [])
        if len(widenings) != 1:
            raise ValueError("Each parent group must contain exactly one widening")
        loops.append(analyze_widening(text, widenings[0], loop_slice))
    if len(loops) != 3:
        raise ValueError("Expected three authenticated loop windows")

    return {
        "schema_version": 2,
        "status": "STATIC_CONTROL_WITNESS_ONLY",
        "original_main_bytes": len(main),
        "original_main_sha256": MAIN_SHA256,
        "text_bytes": len(text),
        "text_sha256": text_sha,
        "liveness_parent_report_bytes": len(parent_bytes),
        "liveness_parent_report_sha256": PARENT_SHA256,
        "summary": {
            "loop_windows": len(loops),
            "updates_verified": sum(row["update_verified"] for row in loops),
            "backedges_verified": sum(row["backedge_verified"] for row in loops),
            "compare_branch_pairs": sum(len(row["compare_branch_pairs"]) for row in loops),
            "direct_counter_branches": sum(len(row["direct_counter_branches"]) for row in loops),
            "bound_candidates": sum(row["bound_candidate_count"] for row in loops),
            "unique_backedge_bound_candidates": len({
                (pair["compare"]["address"], pair["branch"]["address"])
                for loop in loops for pair in loop["compare_branch_pairs"]
                if pair["bound_candidate"]
            }),
            "forward_exit_candidates": sum(row["forward_exit_candidate_count"] for row in loops),
            "direct_backedge_count": sum(len(row["backedge_census"]) for row in loops),
            "unique_direct_backedge_count": len({
                (row["loop_header"], row["backedge_site"])
                for loop in loops for row in loop["backedge_census"]
            }),
            "window_local_guard_verified_backedge_count": sum(
                row["window_local_guard_verified"]
                for loop in loops for row in loop["backedge_census"]
            ),
            "unique_window_local_guard_verified_backedge_count": len({
                (row["loop_header"], row["backedge_site"])
                for loop in loops for row in loop["backedge_census"]
                if row["window_local_guard_verified"]
            }),
            "unpreserved_guard_backedge_count": sum(
                row["guard_candidate"] and not row["guard_preserved_to_backedge"]
                for loop in loops for row in loop["backedge_census"]
            ),
            "finite_loop_bound_verified_count": sum(
                row["finite_loop_bound_verified"]
                for loop in loops for row in loop["backedge_census"]
            ),
            "call_barriers": sum(len(row["call_barriers"]) for row in loops),
        },
        "loops": loops,
        "limits": {
            "loop_bounds_verified": False,
            "loop_iteration_counts_verified": False,
            "preheader_dominance_verified": False,
            "all_control_flow_paths_verified": False,
            "function_extent_verified": False,
            "runtime_values_verified": False,
            "native_consumer_abi_verified": False,
            "ownership_lifecycle_verified": False,
            "callback_lock_async_rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "native_hook_added": False,
            "original_main_modified": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


def run_exact(main_path: Path, parent_path: Path, output: Path) -> dict:
    report = inspect(main_path.read_bytes(), parent_path.read_bytes())
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_loop_control.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(
        "PINNED_FILELOAD_LOOP_CONTROL_WITNESS_PASS",
        "loops", report["summary"]["loop_windows"],
        "updates", report["summary"]["updates_verified"],
        "backedges", report["summary"]["backedges_verified"],
        "compare_pairs", report["summary"]["compare_branch_pairs"],
        "bound_candidates", report["summary"]["bound_candidates"],
        "unique_backedge_candidates", report["summary"]["unique_backedge_bound_candidates"],
        "forward_exit_candidates", report["summary"]["forward_exit_candidates"],
        "STATIC_ONLY_NO_BOUND_NO_ABI_NO_OWNER_NO_UZUY",
    )
    return report


def main_cli() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--liveness-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.liveness_report, args.output)


if __name__ == "__main__":
    main_cli()
