"""Bounded FileLoad table CFG and static pointer-alias evidence.

This follows in-window AArch64 branch paths from exact ADRP references and
resolves only single-level pointer loads backed by file bytes or
R_AARCH64_RELATIVE relocations. Calls clobber tracked address state. It does
not scan runtime BSS/heap values, infer function extents, or prove a consumer
ABI, ownership, callback, lifecycle, or archive precedence.
"""
import hashlib
import json
import struct
from collections import deque

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_MEM, ARM64_OP_REG

from .native_cpk_cfg import _edges
from .native_cpk_graph import MAIN_SHA256
from .native_fileload_guard_state import _decode_adrp_page
from .native_fileload_registration_target import _memory_access_width
from .native_fileload_table_access import (
    PREFIX_BYTES,
    TABLE_END,
    TABLE_PAGE,
    TABLE_START,
    _decode_one,
    _direction,
    _hex,
    _overlaps,
    _reg_name,
    _update_known,
    _zero_register_state,
    scan_address_page,
)
from .native_fileopen_import import _read_image, _tags

MAX_PAGES = 64
MAX_REFERENCES = 65536
MAX_REFERENCES_PER_PAGE = 50000
DEFAULT_WINDOW_BYTES = 0x100
DEFAULT_MAX_STATES = 256
MAX_BRANCH_SLICE_WINDOW_BYTES = 0x1000
MAX_BRANCH_SLICE_INSTRUCTIONS = 4096
RELATIVE_RELOCATION_TYPE = 1027
CALL_KINDS = {"call", "indirect_call_unresolved"}
TERMINATOR_KINDS = {"return_or_indirect_terminator"}
_ALL_TRACKED_REGISTERS = frozenset(
    ["sp", "xzr"] + ["x%d" % index for index in range(31)]
)


def _clone_known(known):
    return {
        name: {
            "address": value["address"],
            "dynamic_terms": [dict(term) for term in value.get("dynamic_terms", [])],
            "chain": [dict(step) for step in value.get("chain", [])],
        }
        for name, value in known.items()
    }


def _restore_known_state(serialized):
    if not isinstance(serialized, dict) or len(serialized) > len(_ALL_TRACKED_REGISTERS):
        raise ValueError("Serialized register state is invalid")
    known = {}
    for name, value in serialized.items():
        if (not isinstance(name, str) or name not in _ALL_TRACKED_REGISTERS
                or not isinstance(value, dict)):
            raise ValueError("Serialized register name or value is invalid")
        address = value.get("address")
        terms = value.get("dynamic_terms", [])
        chain = value.get("chain", [])
        if (not isinstance(address, int) or isinstance(address, bool)
                or address < 0 or address > 0xFFFFFFFFFFFFFFFF
                or not isinstance(terms, list) or not isinstance(chain, list)
                or any(not isinstance(row, dict) for row in terms + chain)):
            raise ValueError("Serialized register provenance is malformed")
        known[name] = {
            "address": address,
            "dynamic_terms": [dict(row) for row in terms],
            "chain": [dict(row) for row in chain],
        }
    return known


def _reference_adrp_seed_state(text, pc, decoder=None):
    """Rebuild the bounded straight-line prefix state and apply one ADRP."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if (not isinstance(pc, int) or isinstance(pc, bool) or pc < 0
            or (pc & 3) or pc + 4 > len(text)):
        raise ValueError("Reference ADRP must be aligned and inside text")
    if decoder is None:
        decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        decoder.detail = True
    known = _zero_register_state()
    for prefix_pc in range(max(0, pc - PREFIX_BYTES), pc, 4):
        instruction = _decode_one(decoder, text, prefix_pc)
        if instruction is None:
            known = _zero_register_state()
            continue
        edges = _edges(prefix_pc, instruction.mnemonic, instruction.op_str)
        if any(kind in CALL_KINDS or kind in TERMINATOR_KINDS
               or kind in {"conditional", "unconditional"}
               for kind, _ in edges):
            known = _zero_register_state()
            continue
        if not _update_known(instruction, text, prefix_pc, known):
            known = _zero_register_state()
    adrp = _decode_one(decoder, text, pc)
    if adrp is None or adrp.mnemonic != "adrp" or not _update_known(adrp, text, pc, known):
        raise ValueError("Reference seed is not a decodable ADRP")
    return known


def _state_signature(known, branch_reachable, live_registers=None):
    """Identify live address state while retaining its exact provenance."""
    registers = []
    for name, value in sorted(known.items()):
        if live_registers is not None and name not in live_registers:
            continue
        terms = tuple(
            (term.get("register"), term.get("extension"), term.get("scale"))
            for term in value.get("dynamic_terms", [])
        )
        # Keep provenance distinct for every live register: equal addresses
        # reached through different ADRP/ADD or static-cell chains do not merge.
        chain = tuple(repr(step) for step in value.get("chain", []))
        registers.append((name, value["address"], terms, chain))
    # Keep one branchless and one branch-reachable representative. Values in
    # registers overwritten before any in-window use are not semantic state.
    return tuple(registers), bool(branch_reachable)


def _window_live_in_registers(decoder, text, start, window_end,
                               preserve_all_at_barriers=False):
    if not isinstance(preserve_all_at_barriers, bool):
        raise ValueError("Barrier-preservation mode must be boolean")
    """Conservative backward liveness for one bounded CFG window.

    Conditional successors are unioned. Calls kill cross-call liveness because
    the consumer trace resets all tracked address state at every call barrier.
    An undecodable in-window successor conservatively keeps every tracked
    address register live.
    """
    instructions = {}
    for pc in range(start, window_end, 4):
        instruction = _decode_one(decoder, text, pc)
        if instruction is None:
            continue
        try:
            reads, writes = instruction.regs_access()
            read_names = frozenset(
                _reg_name(instruction, value) for value in reads
            ) - {None}
            written_names = frozenset(
                _reg_name(instruction, value) for value in writes
            ) - {None}
        except Exception:
            instructions[pc] = (
                _ALL_TRACKED_REGISTERS, frozenset(), (), False
            )
            continue
        edges = _edges(pc, instruction.mnemonic, instruction.op_str)
        is_call = any(kind in CALL_KINDS for kind, _ in edges)
        has_unfollowed_edge = any(
            kind not in CALL_KINDS and kind not in TERMINATOR_KINDS
            and (target is None or target < start or target >= window_end or (target & 3))
            for kind, target in edges
        )
        if preserve_all_at_barriers and (is_call or has_unfollowed_edge):
            read_names = _ALL_TRACKED_REGISTERS
        successors = []
        if not is_call:
            for kind, target in edges:
                if kind in CALL_KINDS or kind in TERMINATOR_KINDS:
                    continue
                if (target is not None and start <= target < window_end
                        and not (target & 3)):
                    successors.append(target)
        instructions[pc] = (
            read_names, written_names, tuple(sorted(set(successors))), is_call
        )

    live_in = {pc: set(row[0]) for pc, row in instructions.items()}
    changed = True
    while changed:
        changed = False
        for pc in sorted(instructions, reverse=True):
            reads, writes, successors, is_call = instructions[pc]
            live_out = set()
            if not is_call:
                for target in successors:
                    if target in live_in:
                        live_out.update(live_in[target])
                    else:
                        live_out.update(_ALL_TRACKED_REGISTERS)
            next_live = set(reads) | (live_out - set(writes))
            if next_live != live_in[pc]:
                live_in[pc] = next_live
                changed = True
    return live_in


def _target_page(target_start):
    return target_start & ~0xFFF


def collect_static_pointer_cells(rows, memory, tags, target_start=TABLE_START,
                                 target_end=TABLE_END):
    """Find file-backed or RELATIVE-relocated 64-bit cells into the target page.

    BSS/heap cells without a file-backed value or relocation are deliberately
    not inferred. Values anywhere in the target 4 KiB page are retained so a
    later ADD can reach the exact 64-slot table range.
    """
    if not isinstance(memory, (bytes, bytearray, memoryview)):
        raise ValueError("Mapped NSO memory must be bytes-like")
    if not isinstance(rows, (list, tuple)) or not isinstance(tags, dict):
        raise ValueError("Invalid file-backed segment or dynamic-tag input")
    if (not isinstance(target_start, int) or not isinstance(target_end, int)
            or target_start < 0 or target_end <= target_start
            or (target_start & 7) or (target_end & 7)
            or _target_page(target_start) != _target_page(target_end - 1)):
        raise ValueError("Invalid target range for pointer-cell scan")

    page_start = _target_page(target_start)
    page_end = page_start + 0x1000
    result = {}

    def add(cell, value, source):
        if (not isinstance(cell, int) or cell < 0 or (cell & 7)
                or cell + 8 > len(memory)):
            raise ValueError("Static pointer cell is outside mapped NSO memory")
        if not isinstance(value, int) or not page_start <= value < page_end:
            return
        entries = result.setdefault(cell, [])
        row = {"value": value, "source": source}
        if row not in entries:
            entries.append(row)

    for segment_index, segment in enumerate(rows):
        if segment_index == 0:
            continue  # NSO segment 0 is executable text, not a data pointer-cell pool.
        if not isinstance(segment, (list, tuple)) or len(segment) < 2:
            raise ValueError("Malformed file-backed NSO segment row")
        va, raw = segment[0], segment[1]
        if (not isinstance(va, int) or va < 0
                or not isinstance(raw, (bytes, bytearray, memoryview))
                or va + len(raw) > len(memory)):
            raise ValueError("File-backed NSO segment exceeds mapped memory")
        first = (va + 7) & ~7
        end = va + len(raw)
        byte_count = ((end - first) // 8) * 8
        if byte_count <= 0:
            continue
        view = memoryview(raw)[first - va:first - va + byte_count]
        for index, (value,) in enumerate(struct.iter_unpack("<Q", view)):
            if page_start <= value < page_end:
                add(first + index * 8, value, "FILE_BACKED_LITERAL")

    if (7 in tags) != (8 in tags):
        raise ValueError("Incomplete DT_RELA tag pair")
    if (23 in tags) != (2 in tags):
        raise ValueError("Incomplete DT_JMPREL tag pair")

    tables = []
    if 7 in tags:
        if tags.get(9, 24) != 24:
            raise ValueError("Unexpected DT_RELA entry size")
        tables.append(("DT_RELA", tags[7], tags[8]))
    if 23 in tags:
        if tags.get(20, 7) != 7:
            raise ValueError("DT_JMPREL is not RELA")
        tables.append(("DT_JMPREL", tags[23], tags[2]))

    seen_records = set()
    for name, offset, size in tables:
        if (not isinstance(offset, int) or not isinstance(size, int)
                or offset < 0 or (offset & 7) or size < 0 or (size % 24)
                or offset + size > len(memory)):
            raise ValueError("Dynamic RELA table bounds are invalid")
        for record_offset in range(offset, offset + size, 24):
            if record_offset in seen_records:
                raise ValueError("Overlapping dynamic RELA table records")
            seen_records.add(record_offset)
            destination, info, addend = struct.unpack_from(
                "<QQq", memory, record_offset
            )
            relocation_type = info & 0xFFFFFFFF
            symbol_index = info >> 32
            if relocation_type == RELATIVE_RELOCATION_TYPE and symbol_index == 0:
                add(destination, addend, name + ":R_AARCH64_RELATIVE")

    for entries in result.values():
        entries.sort(key=lambda row: (row["value"], row["source"]))
    return result


def _pointer_cell_report(pointer_cells, target_start=TABLE_START):
    literal_count = 0
    relative_count = 0
    cells = []
    for cell, entries in sorted(pointer_cells.items()):
        sources = sorted({row["source"] for row in entries})
        values = sorted({row["value"] for row in entries})
        literal_count += sum(row["source"] == "FILE_BACKED_LITERAL" for row in entries)
        relative_count += sum(row["source"].endswith(":R_AARCH64_RELATIVE") for row in entries)
        cells.append({
            "cell": _hex(cell),
            "candidate_values": [_hex(value) for value in values],
            "sources": sources,
            "unique_value": len(values) == 1,
        })
    return {
        "target_page": _hex(_target_page(target_start)),
        "candidate_cell_count": len(cells),
        "file_backed_literal_rows": literal_count,
        "relative_relocation_rows": relative_count,
        "cells": cells,
        "non_text_file_backed_segments_scanned": True,
        "executable_text_segment_literal_words_scanned": False,
        "dynamic_relative_relocations_scanned": True,
        "bss_or_heap_cells_without_relocations_scanned": False,
        "runtime_pointer_values_resolved": False,
    }


def _loop_induction_state(summary):
    counter = summary["counter"]
    return {
        "address": 0,
        "dynamic_terms": [{
            "register": counter["register"],
            "extension": "LOOP_INDUCTION",
            "scale": 1,
            "initial_value": counter["initial_value"],
            "stride": counter["stride"],
            "limit": counter["limit"],
            "slot_count_if_counter_preserved": counter["iteration_count_if_preserved"],
        }],
        "chain": [
            {
                "site": counter["initialization_site"],
                "kind": "LOOP_INDUCTION_INIT",
                "register": counter["register"],
                "initial_value": counter["initial_value"],
            },
            {
                "site": counter["increment_site"],
                "kind": "LOOP_INDUCTION_STEP",
                "register": counter["register"],
                "stride": counter["stride"],
            },
            {
                "site": counter["comparison_site"],
                "kind": "LOOP_INDUCTION_BOUND",
                "register": counter["register"],
                "limit": counter["limit"],
                "exit_condition": counter["exit_condition"],
            },
        ],
    }


def _unknown_loop_induction_state(summary):
    return {
        "address": summary["base_value_at_first_observed_header"],
        "dynamic_terms": [{
            "register": summary["counter_register"],
            "extension": "LOOP_INDUCTION_UNKNOWN_BOUND",
            "scale": 1,
            "base_value_at_first_observed_header": summary["base_value_at_first_observed_header"],
            "stride": summary["stride"],
            "update_kind": summary.get("update_kind", "SELF_ADD_IMMEDIATE"),
            "bound_verified": False,
            "preheader_value_verified": False,
            "call_preservation_verified": False,
        }],
        "chain": list(summary["origin_chain"]) + [{
            "site": summary["update_site"],
            "kind": "LOOP_INDUCTION_WIDENING",
            "register": summary["counter_register"],
            "base_value_at_first_observed_header": summary["base_value_at_first_observed_header"],
            "stride": summary["stride"],
            "update_kind": summary.get("update_kind", "SELF_ADD_IMMEDIATE"),
            "backedge_site": summary["backedge_site"],
            "bound_verified": False,
            "preheader_value_verified": False,
            "call_preservation_verified": False,
        }],
    }



def _matches_widened_backedge(summary, state):
    """Recognize the exact update suffix of an already widened counter."""
    counter = summary["counter_register"]
    update_kind = summary.get("update_kind", "SELF_ADD_IMMEDIATE")
    terms = state.get("dynamic_terms", [])
    if not any(
        term.get("register") == counter
        and term.get("extension") == "LOOP_INDUCTION_UNKNOWN_BOUND"
        and term.get("stride") == summary["stride"]
        and term.get("update_kind", "SELF_ADD_IMMEDIATE") == update_kind
        for term in terms
    ):
        return False
    chain = state.get("chain", [])
    if update_kind == "COPY_BACK_ADD_IMMEDIATE":
        if len(chain) < 2:
            return False
        add, move = chain[-2:]
        return (
            add.get("kind") == "ADD_IMMEDIATE"
            and add.get("site") == summary["update_site"]
            and add.get("source_register") == counter
            and add.get("immediate") == summary["stride"]
            and move.get("kind") == "MOV_REGISTER"
            and move.get("source_register") == add.get("destination_register")
            and move.get("destination_register") == counter
        )
    if not chain:
        return False
    update = chain[-1]
    return (
        update.get("kind") == "ADD_IMMEDIATE"
        and update.get("site") == summary["update_site"]
        and update.get("source_register") == counter
        and update.get("destination_register") == counter
        and update.get("immediate") == summary["stride"]
    )

def _chain_sources(chain):
    sources = set()
    for step in chain:
        for key in ("source_register", "source2_register", "left_source",
                    "right_source", "index_register", "base_register"):
            value = step.get(key)
            if isinstance(value, str):
                sources.add(value)
        nested = step.get("right_chain")
        if isinstance(nested, list):
            sources.update(_chain_sources(nested))
    return sources

 
def _derived_register_evidence(name, info, candidate_registers):
    chain = info.get("chain", [])
    address = info.get("address")
    dependencies = sorted(_chain_sources(chain) & candidate_registers)
    if not chain or not isinstance(address, int) or not dependencies:
        return None
    return {
        "register": name,
        "depends_on_counters": dependencies,
        "abstract_address_at_observed_backedge": _hex(address),
        "dynamic_terms": [dict(term) for term in info.get("dynamic_terms", [])],
        "origin_chain": [dict(step) for step in chain],
        "runtime_value_verified": False,
        "effective_address_resolved": False,
    }


def _detect_backedge_induction(header_known, backedge_known, target, branch_pc):
    """Widen exact self-ADD or copy-back ADD counters on a bounded backedge.

    A copy-back is accepted only when the backedge value's final two
    provenance steps are ADD_IMMEDIATE temp <- counter+stride followed by
    MOV_REGISTER counter <- temp, and the preceding chain exactly matches the
    first observed loop-header value. Other changed registers remain derived
    evidence and must depend on a recognized counter.
    """
    common = (set(header_known) & set(backedge_known)) - {"xzr"}
    changed = []
    for name in sorted(common):
        before = header_known[name]
        after = backedge_known[name]
        if (before["address"], before.get("dynamic_terms", [])) != (
                after["address"], after.get("dynamic_terms", [])):
            changed.append(name)

    candidates = []
    derived = []
    for name in changed:
        before = header_known[name]
        after = backedge_known[name]
        chain = after.get("chain", [])
        if not chain:
            return []
        update = chain[-1]
        update_kind = "SELF_ADD_IMMEDIATE"
        is_self_add = (
            update.get("kind") == "ADD_IMMEDIATE"
            and update.get("source_register") == name
            and update.get("destination_register") == name
        )
        if not is_self_add:
            copy_back = False
            if len(chain) >= 2 and update.get("kind") == "MOV_REGISTER":
                add, move = chain[-2:]
                source = move.get("source_register")
                copy_back = (
                    move.get("destination_register") == name
                    and isinstance(source, str)
                    and add.get("kind") == "ADD_IMMEDIATE"
                    and add.get("source_register") == name
                    and add.get("destination_register") == source
                    and chain[:-2] == before.get("chain", [])
                )
            if not copy_back:
                derived.append((name, after))
                continue
            update = chain[-2]
            update_kind = "COPY_BACK_ADD_IMMEDIATE"
        if before.get("dynamic_terms") or after.get("dynamic_terms"):
            return []
        update_site = int(update.get("site", "-1"), 16)
        stride = update.get("immediate")
        if (not isinstance(stride, int) or stride == 0
                or not target <= update_site < branch_pc
                or after["address"] - before["address"] != stride):
            return []
        candidates.append({
            "backedge_target": _hex(target),
            "backedge_site": _hex(branch_pc),
            "counter_register": name,
            "base_value_at_first_observed_header": before["address"],
            "stride": stride,
            "update_site": _hex(update_site),
            "update_kind": update_kind,
            "origin_chain": list(before.get("chain", [])),
            "state": (
                "STATIC_COPY_BACK_ADD_BACKEDGE_WIDENING_UNKNOWN_BOUND"
                if update_kind == "COPY_BACK_ADD_IMMEDIATE"
                else "STATIC_SELF_ADD_BACKEDGE_WIDENING_UNKNOWN_BOUND"
            ),
            "first_state_source": "FIRST_OBSERVED_STATE_AT_TARGET_PC",
            "bound_verified": False,
            "preheader_value_verified": False,
            "iteration_count_verified": False,
            "call_preservation_verified": False,
            "callback_identity_verified": False,
        })
    if not candidates:
        return []
    candidate_registers = {row["counter_register"] for row in candidates}
    derived_evidence = []
    for name, info in derived:
        evidence = _derived_register_evidence(name, info, candidate_registers)
        if evidence is None:
            return []
        derived_evidence.append(evidence)
    for name in (set(backedge_known) - set(header_known)) - {"xzr"}:
        info = backedge_known[name]
        chain = info.get("chain", [])
        if chain:
            last = chain[-1]
            if (last.get("kind") == "ADD_IMMEDIATE"
                    and last.get("source_register") == name
                    and last.get("destination_register") == name):
                return []
            evidence = _derived_register_evidence(name, info, candidate_registers)
            if evidence is None:
                return []
            derived_evidence.append(evidence)
    for candidate in candidates:
        counter = candidate["counter_register"]
        candidate["derived_registers"] = [
            row for row in derived_evidence
            if counter in row["depends_on_counters"]
        ]
    return candidates


def _trace_reference_cfg(text, pc, page, destination, pointer_cells,
                         target_start, target_end, window_bytes, max_states,
                         decoder, loop_summary=None, pointer_value_pages=None):
    prefix_start = max(0, pc - PREFIX_BYTES)
    window_end = min(len(text), pc + window_bytes)
    known = _zero_register_state()

    for prefix_pc in range(prefix_start, pc, 4):
        instruction = _decode_one(decoder, text, prefix_pc)
        if instruction is None:
            known = _zero_register_state()
            continue
        prefix_edges = _edges(prefix_pc, instruction.mnemonic, instruction.op_str)
        if any(kind in CALL_KINDS or kind in TERMINATOR_KINDS
               or kind in {"conditional", "unconditional"}
               for kind, _ in prefix_edges):
            known = _zero_register_state()
            continue
        if not _update_known(instruction, text, prefix_pc, known):
            known = _zero_register_state()

    loop_widening = {"applied": False}
    loop_update_site = None
    if loop_summary is not None:
        counter = loop_summary["counter"]
        induction_register = counter["register"]
        current = known.get(induction_register)
        if (current is not None and current["address"] == counter["initial_value"]
                and not current.get("dynamic_terms")):
            known[induction_register] = _loop_induction_state(loop_summary)
            loop_update_site = int(counter["increment_site"], 16)
            loop_widening = {
                "applied": True,
                "method": "EXACT_COUNTED_LOOP_INDUCTION_CANONICALIZATION",
                "counter_register": induction_register,
                "initial_value": counter["initial_value"],
                "stride": counter["stride"],
                "limit": counter["limit"],
                "slot_count_if_counter_preserved": counter["iteration_count_if_preserved"],
                "table_start": _hex(TABLE_START),
                "table_end_exclusive": _hex(TABLE_END),
                "call_site": loop_summary["indirect_dispatch"]["call_site"],
                "call_target_resolved": False,
                "callee_preserves_counter_verified": False,
                "call_barrier_remains_opaque": True,
                "runtime_iteration_count_verified": False,
                "all_64_slots_runtime_visited": False,
            }

    adrp = _decode_one(decoder, text, pc)
    if adrp is None or adrp.mnemonic != "adrp":
        raise ValueError("Page reference is not a decoded ADRP")
    if not _update_known(adrp, text, pc, known):
        raise ValueError("Unable to seed ADRP reaching state")

    start = pc + 4
    live_in_registers = _window_live_in_registers(
        decoder, text, start, window_end
    )
    liveness_pruned_register_count = 0
    liveness_state_merges = 0
    queue = deque([(start, known, ())])
    visited = {}
    loop_entry_states = {}
    loop_induction_by_update_site = {}
    dynamic_loop_widenings = {}
    equivalent_branch_histories_merged = 0
    decoded_sites = set()
    direct = {}
    indexed = {}
    aliases = {}
    ambiguous = {}
    calls = {}
    outside = {}
    outside_state_rows = {}
    undecodable = set()
    reached_branches = set()
    budget_exceeded = False

    def record_outside_state(source_pc, kind, target, state, path):
        signature = _state_signature(state, bool(path))
        key = (source_pc, kind, target, tuple(path), signature)
        outside_state_rows[key] = {
            "source_reference_site": _hex(pc),
            "from": _hex(source_pc),
            "kind": kind,
            "target": _hex(target) if target is not None else None,
            "branch_sites": list(path),
            "register_state": _clone_known(state),
        }
    page_start = _target_page(target_start)
    page_end = page_start + 0x1000
    alias_pages = {page_start} if pointer_value_pages is None else pointer_value_pages

    def add_access(collection, key, row):
        existing = collection.get(key)
        if existing is None:
            existing = dict(row)
            existing["branch_path_witnesses"] = []
            collection[key] = existing
        if row["branch_sites"]:
            witness = list(row["branch_sites"])
            if witness not in existing["branch_path_witnesses"]:
                existing["branch_path_witnesses"].append(witness)

    while queue:
        current_pc, current_known, branch_sites = queue.popleft()
        if current_pc < start or current_pc >= window_end or (current_pc & 3):
            outside[(current_pc, "queued_target")] = {
                "from": _hex(pc),
                "kind": "queued_target",
                "target": _hex(current_pc),
            }
            record_outside_state(pc, "queued_target", current_pc, current_known, branch_sites)
            continue
        loop_entry_states.setdefault(current_pc, _clone_known(current_known))
        reached_branches.update(branch_sites)
        live_registers = live_in_registers.get(
            current_pc, _ALL_TRACKED_REGISTERS
        )
        liveness_pruned_register_count += len(
            (set(current_known) - {"xzr"}) - live_registers
        )
        signature = _state_signature(
            current_known, bool(branch_sites), live_registers
        )
        full_signature = _state_signature(current_known, bool(branch_sites))
        state_key = (current_pc, signature)
        if state_key in visited:
            previous = visited[state_key]
            if previous["branch_sites"] != tuple(branch_sites):
                equivalent_branch_histories_merged += 1
            if previous["full_signature"] != full_signature:
                liveness_state_merges += 1
            continue
        if len(visited) >= max_states:
            budget_exceeded = True
            break
        visited[state_key] = {
            "branch_sites": tuple(branch_sites),
            "full_signature": full_signature,
        }
        instruction = _decode_one(decoder, text, current_pc)
        if instruction is None:
            undecodable.add(current_pc)
            continue
        decoded_sites.add(current_pc)

        try:
            reads, writes = instruction.regs_access()
        except Exception:
            undecodable.add(current_pc)
            continue
        read_names = sorted({_reg_name(instruction, value) for value in reads} - {None})
        written_names = sorted({_reg_name(instruction, value) for value in writes} - {None})

        next_known = _clone_known(current_known)
        alias_to_apply = None
        for operand_index, operand in enumerate(instruction.operands):
            if operand.type != ARM64_OP_MEM:
                continue
            base = _reg_name(instruction, operand.mem.base)
            index = _reg_name(instruction, operand.mem.index)
            if base not in current_known:
                continue
            base_info = current_known[base]
            address = base_info["address"] + operand.mem.disp
            width, width_source = _memory_access_width(instruction)
            terms = [dict(term) for term in base_info.get("dynamic_terms", [])]
            if index:
                terms.append({
                    "register": index,
                    "extension": "MEMORY_INDEX_UNRESOLVED",
                    "scale": None,
                })
            direction = _direction(instruction.mnemonic)
            if terms:
                if _overlaps(address, width, target_start, target_end):
                    primary = terms[0]
                    row = {
                        "site": _hex(current_pc),
                        "operand_index": operand_index,
                        "word_le": bytes(text[current_pc:current_pc + 4]).hex(),
                        "mnemonic": instruction.mnemonic,
                        "operands": instruction.op_str,
                        "direction": direction,
                        "base_register": base,
                        "index_register": primary.get("register"),
                        "index_scale": primary.get("scale"),
                        "index_extension": primary.get("extension"),
                        "dynamic_index_terms": terms,
                        "base_plus_displacement": _hex(address),
                        "displacement": operand.mem.disp,
                        "width_bytes": width,
                        "width_source": width_source,
                        "effective_address_resolved": False,
                        "origin_chain": list(base_info["chain"]),
                        "branch_sites": list(branch_sites),
                    }
                    key = (
                        row["site"], operand_index, direction, row["base_plus_displacement"],
                        tuple((x.get("register"), x.get("extension"), x.get("scale")) for x in terms),
                        width,
                    )
                    add_access(indexed, key, row)
            elif _overlaps(address, width, target_start, target_end):
                row = {
                    "site": _hex(current_pc),
                    "operand_index": operand_index,
                    "word_le": bytes(text[current_pc:current_pc + 4]).hex(),
                    "mnemonic": instruction.mnemonic,
                    "operands": instruction.op_str,
                    "direction": direction,
                    "effective_address": _hex(address),
                    "width_bytes": width,
                    "width_source": width_source,
                    "base_register": base,
                    "index_register": None,
                    "displacement": operand.mem.disp,
                    "writeback": bool(getattr(instruction, "writeback", False)),
                    "read_registers": read_names,
                    "written_registers": written_names,
                    "effective_address_resolved": True,
                    "origin_chain": list(base_info["chain"]),
                    "branch_sites": list(branch_sites),
                }
                key = (row["site"], operand_index, direction, row["effective_address"], width)
                add_access(direct, key, row)

            if (direction == "read" and width == 8 and index is None and not terms
                    and instruction.mnemonic.lower() in {"ldr", "ldur"}
                    and address in pointer_cells):
                entries = pointer_cells[address]
                values = sorted({entry["value"] for entry in entries})
                sources = sorted({entry["source"] for entry in entries})
                destination_operand = (
                    instruction.operands[0] if instruction.operands else None
                )
                destination_name = (
                    _reg_name(instruction, destination_operand.reg)
                    if destination_operand is not None
                    and destination_operand.type == ARM64_OP_REG else None
                )
                value_in_alias_pages = (
                    len(values) == 1 and any(
                        alias_page <= values[0] < alias_page + 0x1000
                        for alias_page in alias_pages
                    )
                )
                if (value_in_alias_pages and destination_name is not None
                        and destination_name.startswith("x")
                        and destination_name != "xzr"):
                    alias_to_apply = (destination_name, values[0], address, sources, base_info)
                    alias_row = {
                        "site": _hex(current_pc),
                        "cell_address": _hex(address),
                        "loaded_value": _hex(values[0]),
                        "destination_register": destination_name,
                        "sources": sources,
                        "origin_chain": list(base_info["chain"]),
                        "branch_sites": list(branch_sites),
                        "static_candidate_only": True,
                    }
                    aliases[(alias_row["site"], alias_row["cell_address"],
                             alias_row["loaded_value"], destination_name)] = alias_row
                else:
                    ambiguous_row = {
                        "site": _hex(current_pc),
                        "cell_address": _hex(address),
                        "candidate_values": [_hex(value) for value in values],
                        "destination_register": destination_name,
                        "sources": sources,
                        "branch_sites": list(branch_sites),
                        "reason": (
                            "multiple_static_values" if len(values) != 1
                            else "outside_selected_pointer_value_pages"
                            if not value_in_alias_pages
                            else "unsupported_destination_register"
                        ),
                    }
                    ambiguous[(ambiguous_row["site"], ambiguous_row["cell_address"])] = ambiguous_row

        if not _update_known(instruction, text, current_pc, next_known):
            next_known = _zero_register_state()
        counter_state = current_known.get("x20")
        counter_is_tracked = (
            counter_state is not None
            and any(term.get("extension") == "LOOP_INDUCTION"
                    for term in counter_state.get("dynamic_terms", []))
        )
        if (loop_widening["applied"] and current_pc == loop_update_site
                and counter_is_tracked):
            next_known["x20"] = _loop_induction_state(loop_summary)
        for summary in loop_induction_by_update_site.get(current_pc, []):
            counter_register = summary["counter_register"]
            current_counter = current_known.get(counter_register)
            if (current_counter is not None
                    and any(term.get("extension") == "LOOP_INDUCTION_UNKNOWN_BOUND"
                            for term in current_counter.get("dynamic_terms", []))):
                next_known[counter_register] = _unknown_loop_induction_state(summary)
        if alias_to_apply is not None:
            destination_name, value, cell, sources, base_info = alias_to_apply
            next_known[destination_name] = {
                "address": value,
                "dynamic_terms": [],
                "chain": list(base_info["chain"]) + [{
                    "site": _hex(current_pc),
                    "kind": "STATIC_POINTER_LOAD",
                    "cell_address": _hex(cell),
                    "loaded_value": _hex(value),
                    "sources": sources,
                    "destination_register": destination_name,
                }],
            }

        edges = _edges(current_pc, instruction.mnemonic, instruction.op_str)
        is_call = any(kind in CALL_KINDS for kind, _ in edges)
        if is_call:
            for kind, target in edges:
                if kind in CALL_KINDS:
                    calls[(current_pc, kind, target)] = {
                        "site": _hex(current_pc),
                        "kind": kind,
                        "target": _hex(target) if target is not None else None,
                    }
                elif kind.startswith("fallthrough_after"):
                    if target is not None and start <= target < window_end:
                        queue.append((target, _zero_register_state(), branch_sites))
                    elif target is not None:
                        outside[(current_pc, kind, target)] = {
                            "from": _hex(current_pc),
                            "kind": kind,
                            "target": _hex(target),
                        }
                        record_outside_state(
                            current_pc, kind, target, _zero_register_state(), branch_sites
                        )
            continue

        for kind, target in edges:
            if kind in TERMINATOR_KINDS:
                continue
            if kind in CALL_KINDS:
                calls[(current_pc, kind, target)] = {
                    "site": _hex(current_pc),
                    "kind": kind,
                    "target": _hex(target) if target is not None else None,
                }
                continue
            if target is None:
                outside[(current_pc, kind, None)] = {
                    "from": _hex(current_pc),
                    "kind": kind,
                    "target": None,
                }
                record_outside_state(current_pc, kind, None, next_known, branch_sites)
                continue
            next_branches = branch_sites
            if kind in {"conditional", "unconditional"}:
                site = _hex(current_pc)
                next_branches = branch_sites if site in branch_sites else branch_sites + (site,)
            state_for_target = _clone_known(next_known)
            if start <= target < window_end and not (target & 3):
                if kind in {"conditional", "unconditional"} and target < current_pc:
                    header_state = loop_entry_states.get(target)
                    if header_state is not None:
                        summaries = _detect_backedge_induction(
                            header_state, state_for_target, target, current_pc
                        )
                        for summary in summaries:
                            key = (
                                summary["backedge_target"],
                                summary["update_site"],
                                summary["counter_register"],
                            )
                            existing = dynamic_loop_widenings.get(key)
                            if existing is None:
                                dynamic_loop_widenings[key] = summary
                                loop_induction_by_update_site.setdefault(
                                    int(summary["update_site"], 16), []
                                ).append(summary)
                                existing = summary
                            state_for_target[existing["counter_register"]] = (
                                _unknown_loop_induction_state(existing)
                            )
                    for existing in dynamic_loop_widenings.values():
                        if existing["backedge_target"] != _hex(target):
                            continue
                        counter = existing["counter_register"]
                        current_counter = state_for_target.get(counter)
                        if (current_counter is not None
                                and _matches_widened_backedge(existing, current_counter)):
                            state_for_target[counter] = (
                                _unknown_loop_induction_state(existing)
                            )
                queue.append((target, state_for_target, next_branches))
            else:
                outside[(current_pc, kind, target)] = {
                    "from": _hex(current_pc),
                    "kind": kind,
                    "target": _hex(target),
                }
                record_outside_state(current_pc, kind, target, state_for_target, next_branches)

    reference = {
        "site": _hex(pc),
        "destination_register": "x%d" % destination,
        "target_page": _hex(page),
        "prefix_start": _hex(prefix_start),
        "prefix_sha256": hashlib.sha256(text[prefix_start:pc]).hexdigest(),
        "window_end_exclusive": _hex(window_end),
        "window_sha256": hashlib.sha256(text[pc:window_end]).hexdigest(),
        "reachable_state_count": len(visited),
        "decoded_instruction_count": len(decoded_sites),
        "liveness_analysis": {
            "decoded_window_instruction_count": len(live_in_registers),
            "signature_register_pruned_count": liveness_pruned_register_count,
            "state_merges_due_to_dead_registers": liveness_state_merges,
            "conditional_successors_union": True,
            "calls_are_kill_barriers": True,
            "unknown_in_window_successor_keeps_all_tracked_registers_live": True,
            "out_of_window_successors_followed": False,
        },
        "branch_sites_reached": sorted(reached_branches, key=lambda value: int(value, 16)),
        "state_budget_exceeded": budget_exceeded,
        "equivalent_branch_histories_merged": equivalent_branch_histories_merged,
        "branch_path_witnesses_exhaustive": (
            equivalent_branch_histories_merged == 0 and liveness_state_merges == 0
            and not budget_exceeded and not loop_widening["applied"]
            and not dynamic_loop_widenings
        ),
        "loop_widening": loop_widening,
        "dynamic_loop_widenings": sorted(
            dynamic_loop_widenings.values(),
            key=lambda row: (int(row["backedge_target"], 16),
                             int(row["backedge_site"], 16),
                             row["counter_register"]),
        ),
        "undecodable_words": [_hex(value) for value in sorted(undecodable)],
        "bounded_in_window_cfg_complete": (
            not budget_exceeded and not undecodable and not dynamic_loop_widenings
        ),
        "calls_are_clobber_barriers": True,
        "out_of_window_edges": list(outside.values()),
        "out_of_window_edge_states": sorted(
            outside_state_rows.values(),
            key=lambda row: (
                int(row["from"], 16), row["kind"],
                int(row["target"], 16) if row["target"] is not None else -1,
                tuple(row["branch_sites"]),
            ),
        ),
    }
    return {
        "reference": reference,
        "direct_accesses": list(direct.values()),
        "indexed_access_candidates": list(indexed.values()),
        "memory_loaded_aliases": list(aliases.values()),
        "ambiguous_pointer_loads": list(ambiguous.values()),
        "call_barriers": list(calls.values()),
    }


def _select_page_candidates(page_candidates, limit, required_candidates=()):
    """Select a bounded deterministic sample while retaining required anchors."""
    count = len(page_candidates)
    required = set(required_candidates)
    candidate_set = set(page_candidates)
    if not required.issubset(candidate_set):
        raise ValueError("Required ADRP anchors must exist in the selected page")
    if len(required) > limit:
        raise ValueError("Required ADRP anchors exceed the page reference budget")
    if count <= limit:
        return list(page_candidates), None
    if limit <= 0:
        return [], None
    if limit == 1:
        indices = [(count - 1) // 2]
        formula = "floor((N-1)/2)"
    else:
        indices = [(index * (count - 1)) // (limit - 1)
                   for index in range(limit)]
        formula = "floor(i*(N-1)/(K-1))"
    selected = [page_candidates[index] for index in indices]
    missing = sorted(required.difference(selected))
    for anchor in missing:
        removable = [row for row in selected if row not in required]
        if not removable:
            raise ValueError("No sample slot remains for a required ADRP anchor")
        endpoints = {selected[0], selected[-1]}
        interior = [row for row in removable if row not in endpoints]
        pool = interior or removable
        dropped = min(pool, key=lambda row: (
            abs(row[0] - anchor[0]), row[0], row[1]
        ))
        selected.remove(dropped)
        selected.append(anchor)
    selected.sort()
    selected_digest = hashlib.sha256(b"".join(
        struct.pack("<QB", pc, rd) for pc, rd in selected
    )).hexdigest()
    return selected, {
        "selection_method": (
            "EVENLY_SPACED_WITH_REQUIRED_ANCHORS"
            if required else "EVENLY_SPACED_BY_PC_INDEX"
        ),
        "selection_index_formula": formula,
        "required_reference_sites": [
            {"site": _hex(pc), "destination_register": f"x{rd}"}
            for pc, rd in sorted(required)
        ],
        "forced_reference_count": len(missing),
        "candidate_reference_count": count,
        "selected_reference_count": len(selected),
        "omitted_reference_count": count - len(selected),
        "first_candidate_site": _hex(page_candidates[0][0]),
        "last_candidate_site": _hex(page_candidates[-1][0]),
        "first_selected_site": _hex(selected[0][0]),
        "last_selected_site": _hex(selected[-1][0]),
        "selected_candidate_sites_sha256": selected_digest,
    }


def scan_address_pages_cfg(text, pages, pointer_cells=None, target_start=TABLE_START,
                           target_end=TABLE_END, window_bytes=DEFAULT_WINDOW_BYTES,
                           max_states=DEFAULT_MAX_STATES, max_references=MAX_REFERENCES,
                           max_references_per_page=MAX_REFERENCES_PER_PAGE,
                           pointer_value_pages=None, required_reference_sites=None):
    """Trace bounded branch paths from ADRP references to selected pages."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(pages, (list, tuple, set, frozenset)) or not pages:
        raise ValueError("At least one ADRP target page is required")
    page_set = set(pages)
    if pointer_value_pages is None:
        alias_pages = None
    else:
        if not isinstance(pointer_value_pages, (list, tuple, set, frozenset)):
            raise ValueError("Pointer-value pages must be a bounded page collection")
        alias_pages = set(pointer_value_pages)
        if (not alias_pages or len(alias_pages) > MAX_PAGES
                or any(not isinstance(page, int) or page < 0 or (page & 0xFFF)
                       for page in alias_pages)
                or not alias_pages.issubset(page_set)):
            raise ValueError("Pointer-value pages must be selected aligned pages")
    if (len(page_set) > MAX_PAGES
            or any(not isinstance(page, int) or page < 0 or (page & 0xFFF)
                   for page in page_set)):
        raise ValueError("Invalid or excessive ADRP target page set")
    if (not isinstance(target_start, int) or not isinstance(target_end, int)
            or target_start < 0 or (target_start & 7) or (target_end & 7)
            or target_end <= target_start
            or _target_page(target_start) != _target_page(target_end - 1)):
        raise ValueError("Invalid target memory range")
    if (not isinstance(window_bytes, int) or window_bytes < 8
            or (window_bytes & 3) or not isinstance(max_states, int)
            or max_states <= 0 or not isinstance(max_references, int)
            or max_references <= 0 or max_references > MAX_REFERENCES
            or not isinstance(max_references_per_page, int)
            or max_references_per_page <= 0
            or max_references_per_page > MAX_REFERENCES_PER_PAGE):
        raise ValueError("Invalid CFG window or reference/state budget")
    if pointer_cells is None:
        pointer_cells = {}
    if not isinstance(pointer_cells, dict):
        raise ValueError("Pointer-cell map must be a dictionary")
    for cell, entries in pointer_cells.items():
        if (not isinstance(cell, int) or cell < 0 or (cell & 7)
                or not isinstance(entries, list) or not entries
                or any(not isinstance(row, dict)
                       or not isinstance(row.get("value"), int)
                       or not isinstance(row.get("source"), str)
                       for row in entries)):
            raise ValueError("Malformed static pointer-cell map")

    if required_reference_sites is None:
        required_sites = set()
    else:
        if not isinstance(required_reference_sites, (list, tuple, set, frozenset)):
            raise ValueError("Required ADRP references must be a bounded collection")
        required_sites = set()
        for row in required_reference_sites:
            if (not isinstance(row, (list, tuple)) or len(row) != 2
                    or not isinstance(row[0], int) or not isinstance(row[1], int)
                    or row[0] < 0 or (row[0] & 3) or row[0] + 4 > len(text)
                    or row[1] < 0 or row[1] > 30):
                raise ValueError("Invalid required ADRP reference")
            required_sites.add((row[0], row[1]))

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    candidates = {page: [] for page in page_set}
    for pc in range(0, len(text) - 3, 4):
        word = struct.unpack_from("<I", text, pc)[0]
        if word & 0x9F000000 != 0x90000000:
            continue
        page, rd = _decode_adrp_page(word, pc)
        if page not in candidates or rd == 31:
            continue
        instruction = _decode_one(decoder, text, pc)
        if instruction is not None and instruction.mnemonic == "adrp":
            candidates[page].append((pc, rd))

    candidate_sites = {
        row for page_candidates in candidates.values() for row in page_candidates
    }
    if not required_sites.issubset(candidate_sites):
        raise ValueError("Required ADRP reference is not present in selected pages")
    required_by_page = {
        page: tuple(sorted(row for row in required_sites if row in set(rows)))
        for page, rows in candidates.items()
    }

    references = []
    direct = {}
    indexed = {}
    aliases = {}
    ambiguous = {}
    calls = {}
    outside = {}
    undecodable = set()
    state_budget_exceeded = False

    def merge(collection, row, key):
        existing = collection.get(key)
        if existing is None:
            existing = dict(row)
            existing["origin_candidates"] = []
            collection[key] = existing
        origin = {
            "adrp_site": row.get("adrp_site"),
            "origin_chain": row.get("origin_chain", []),
            "branch_sites": row.get("branch_sites", []),
        }
        if origin not in existing["origin_candidates"]:
            existing["origin_candidates"].append(origin)

    target_page = _target_page(target_start)
    page_order = ([target_page] if target_page in page_set else []) + sorted(
        page for page in page_set if page != target_page
    )
    processed_pages = []
    skipped_pages = []
    sampled_pages = []
    page_candidate_counts = [
        {"page": _hex(page), "candidate_reference_count": len(candidates.get(page, []))}
        for page in page_order
    ]
    for page in page_order:
        page_candidates = candidates.get(page, [])
        remaining = max_references - len(references)
        selection_limit = min(max_references_per_page, remaining)
        if selection_limit <= 0:
            if page == target_page:
                raise ValueError("Target-page ADRP reference budget exceeded")
            skipped_pages.append({
                "page": _hex(page),
                "candidate_reference_count": len(page_candidates),
                "remaining_reference_budget": remaining,
                "reason": "reference_budget_exceeded",
            })
            continue
        selected_candidates, sampling = _select_page_candidates(
            page_candidates, selection_limit, required_by_page.get(page, ())
        )
        if sampling is not None:
            if page == target_page:
                raise ValueError("Target-page ADRP reference budget exceeded")
            sampling.update({
                "page": _hex(page),
                "page_reference_budget": max_references_per_page,
                "remaining_total_reference_budget": remaining,
            })
            sampled_pages.append(sampling)
        processed_pages.append(page)
        for pc, rd in selected_candidates:
            loop_summary = None
            if (page == target_page and target_start == TABLE_START
                    and target_end == TABLE_END):
                try:
                    loop_summary = _summarize_counted_slot_loop(text, pc)
                except ValueError:
                    pass
            trace = _trace_reference_cfg(
                text, pc, page, rd, pointer_cells, target_start, target_end,
                window_bytes, max_states, decoder, loop_summary, alias_pages
            )
            reference = trace["reference"]
            references.append(reference)
            state_budget_exceeded = state_budget_exceeded or reference["state_budget_exceeded"]
            undecodable.update(int(value, 16) for value in reference["undecodable_words"])
            for row in trace["direct_accesses"]:
                row["adrp_site"] = _hex(pc)
                key = (row["site"], row["operand_index"], row["direction"],
                       row["effective_address"], row["width_bytes"])
                merge(direct, row, key)
            for row in trace["indexed_access_candidates"]:
                row["adrp_site"] = _hex(pc)
                terms = tuple((x.get("register"), x.get("extension"), x.get("scale"))
                              for x in row["dynamic_index_terms"])
                key = (row["site"], row["operand_index"], row["direction"],
                       row["base_plus_displacement"], terms, row["width_bytes"])
                merge(indexed, row, key)
            for row in trace["memory_loaded_aliases"]:
                row["adrp_site"] = _hex(pc)
                key = (row["site"], row["cell_address"], row["loaded_value"],
                       row["destination_register"])
                merge(aliases, row, key)
            for row in trace["ambiguous_pointer_loads"]:
                row["adrp_site"] = _hex(pc)
                key = (row["site"], row["cell_address"],
                       tuple(row["candidate_values"]))
                merge(ambiguous, row, key)
            for row in trace["call_barriers"]:
                calls[(row["site"], row["kind"], row["target"])] = row
            for row in reference["out_of_window_edges"]:
                outside[(row["from"], row["kind"], row["target"])] = row

    direct_rows = sorted(direct.values(), key=lambda row: (
        int(row["site"], 16), row["operand_index"], row["direction"]
    ))
    indexed_rows = sorted(indexed.values(), key=lambda row: (
        int(row["site"], 16), row["operand_index"], row["direction"]
    ))
    alias_rows = sorted(aliases.values(), key=lambda row: int(row["site"], 16))
    ambiguous_rows = sorted(ambiguous.values(), key=lambda row: int(row["site"], 16))
    branch_rows = [
        row for row in direct_rows + indexed_rows
        if row["branch_path_witnesses"]
    ]
    target_page_scanned = target_page in page_set
    target_references = [
        row for row in references if row["target_page"] == _hex(target_page)
    ]
    pointer_references = [
        row for row in references if row["target_page"] != _hex(target_page)
    ]
    target_page_reference_budget_complete = (
        target_page_scanned
        and len(target_references) == len(candidates.get(target_page, []))
    )
    target_page_state_budget_exceeded = any(
        row["state_budget_exceeded"] for row in target_references
    )
    target_page_undecodable_words = sorted({
        value for row in target_references for value in row["undecodable_words"]
    }, key=lambda value: int(value, 16))
    target_page_cfg_complete = (
        target_page_reference_budget_complete
        and not target_page_state_budget_exceeded
        and not target_page_undecodable_words
    )
    pointer_alias_trace_complete = (
        not skipped_pages
        and not sampled_pages
        and all(row["bounded_in_window_cfg_complete"] for row in pointer_references)
    )
    return {
        "pages_scanned": [_hex(page) for page in processed_pages],
        "pointer_value_pages": (
            None if alias_pages is None else [_hex(page) for page in sorted(alias_pages)]
        ),
        "required_reference_sites": [
            {"site": _hex(pc), "destination_register": f"x{rd}"}
            for pc, rd in sorted(required_sites)
        ],
        "cross_page_pointer_aliasing_enabled": alias_pages is not None and len(alias_pages) > 1,
        "pages_skipped": skipped_pages,
        "pages_sampled": sampled_pages,
        "page_candidate_counts": page_candidate_counts,
        "candidate_reference_count": sum(len(rows) for rows in candidates.values()),
        "page_reference_count": len(references),
        "target_page_scanned": target_page_scanned,
        "target_page_reference_count": len(target_references),
        "target_page_reference_budget_complete": target_page_reference_budget_complete,
        "target_page_state_budget_exceeded": target_page_state_budget_exceeded,
        "target_page_undecodable_words": target_page_undecodable_words,
        "target_page_cfg_complete": target_page_cfg_complete,
        "pointer_alias_trace_complete": pointer_alias_trace_complete,
        "reference_budget": max_references,
        "per_page_reference_budget": max_references_per_page,
        "reference_budget_exceeded": bool(skipped_pages or sampled_pages),
        "page_references": references,
        "direct_accesses": direct_rows,
        "indexed_access_candidates": indexed_rows,
        "memory_loaded_aliases": alias_rows,
        "ambiguous_pointer_loads": ambiguous_rows,
        "branch_path_accesses": branch_rows,
        "branch_path_table_writes": [
            row for row in branch_rows if row["direction"] == "write"
        ],
        "call_barriers": sorted(calls.values(), key=lambda row: (
            int(row["site"], 16), row["kind"]
        )),
        "out_of_window_edges": sorted(outside.values(), key=lambda row: (
            int(row["from"], 16), row["kind"]
        )),
        "undecodable_words": [_hex(value) for value in sorted(undecodable)],
        "state_budget_exceeded": state_budget_exceeded,
        "liveness_pruned_register_count": sum(
            row["liveness_analysis"]["signature_register_pruned_count"]
            for row in references
        ),
        "liveness_state_merges": sum(
            row["liveness_analysis"]["state_merges_due_to_dead_registers"]
            for row in references
        ),
        "liveness_decoded_window_instruction_count": sum(
            row["liveness_analysis"]["decoded_window_instruction_count"]
            for row in references
        ),
        "equivalent_branch_histories_merged": sum(
            row["equivalent_branch_histories_merged"] for row in references
        ),
        "loop_widening_reference_count": sum(
            row["loop_widening"]["applied"] for row in references
        ),
        "dynamic_loop_widening_reference_count": sum(
            bool(row["dynamic_loop_widenings"]) for row in references
        ),
        "dynamic_loop_widening_count": sum(
            len(row["dynamic_loop_widenings"]) for row in references
        ),
        "loop_widening_sites": [
            row["site"] for row in references if row["loop_widening"]["applied"]
        ],
        "branch_path_witnesses_exhaustive": (
            not skipped_pages and not sampled_pages and all(
                row["branch_path_witnesses_exhaustive"] for row in references
            )
        ),
        "state_identity": (
            "pc+live-in-tracked-address-registers+dynamic-terms+origin-chain+"
            "branch-reachable-class+exact-and-unknown-bound-backedge-induction; "
            "dead-register differences are counted separately and do not merge "
            "live address provenance"
        ),
        "bounded_in_window_cfg_complete": (
            target_page_cfg_complete and pointer_alias_trace_complete
            and not state_budget_exceeded and not undecodable
        ),
        "branch_targets_outside_window_followed": False,
        "calls_followed": False,
        "function_extents_verified": False,
    }



def _decode_absolute(decoder, text, base_address, pc):
    offset = pc - base_address
    if offset < 0 or offset + 4 > len(text) or (offset & 3):
        return None
    rows = list(decoder.disasm(bytes(text[offset:offset + 4]), pc))
    if len(rows) != 1 or rows[0].size != 4:
        return None
    return rows[0]


def _summarize_counted_slot_loop(text, site, base_address=0):
    """Recognize the exact 64-slot FileLoad loop shape; never infer its callee."""
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True

    def decode(pc):
        instruction = _decode_absolute(decoder, text, base_address, pc)
        if instruction is None:
            raise ValueError("Undecodable instruction at " + _hex(pc))
        return instruction

    def expect(pc, mnemonic, operands):
        instruction = decode(pc)
        if instruction.mnemonic != mnemonic or instruction.op_str != operands:
            raise ValueError("Unexpected instruction at " + _hex(pc))
        return instruction

    def edge_target(instruction, pc, kind):
        return next(
            (target for edge_kind, target in _edges(
                pc, instruction.mnemonic, instruction.op_str
            ) if edge_kind == kind),
            None,
        )

    init_site = site - 8
    expect(init_site, "mov", "x20, xzr")
    pre_init = decode(site - 4)
    try:
        _, pre_init_writes = pre_init.regs_access()
    except Exception as exc:
        raise ValueError("Register effects unavailable before loop") from exc
    if "x20" in {
        _reg_name(pre_init, register_id) for register_id in pre_init_writes
    }:
        raise ValueError("Counter is modified after initialization")
    adrp = decode(site)
    if adrp.mnemonic != "adrp":
        raise ValueError("Missing table-page ADRP")
    word_offset = site - base_address
    if word_offset < 0 or word_offset + 4 > len(text):
        raise ValueError("ADRP word outside supplied bytes")
    page, register = _decode_adrp_page(
        struct.unpack_from("<I", text, word_offset)[0], site
    )
    if page != TABLE_PAGE or register != 21:
        raise ValueError("Unexpected table-page ADRP destination")
    expect(site + 4, "add", "x21, x21, #0x7d8")

    initial_branch = expect(site + 8, "b", "#0x%x" % (site + 0x18))
    update_site = site + 0x0C
    expect(update_site, "add", "x20, x20, #8")
    expect(site + 0x10, "cmp", "x20, #0x200")
    exit_branch = expect(site + 0x14, "b.eq", "#0x%x" % (site + 0x38))
    if edge_target(initial_branch, site + 8, "unconditional") != site + 0x18:
        raise ValueError("Initial branch does not skip the first counter update")
    if edge_target(exit_branch, site + 0x14, "conditional") != site + 0x38:
        raise ValueError("Counter equality does not branch to loop exit")

    expect(site + 0x18, "add", "x8, x21, x20")
    expect(site + 0x1C, "ldr", "x0, [x8, #0x28]")
    null_branch = expect(site + 0x20, "cbz", "x0, #0x%x" % update_site)
    expect(site + 0x24, "ldr", "x8, [x0]")
    dispatch = decode(site + 0x28)
    if dispatch.mnemonic != "ldr" or dispatch.op_str not in {
        "x8, [x8, #0x60]", "x8, [x8, #0x68]"
    }:
        raise ValueError("Indirect target load is not one of the pinned offsets")
    dispatch_offset = 0x60 if "#0x60]" in dispatch.op_str else 0x68
    expect(site + 0x2C, "blr", "x8")
    expect(site + 0x30, "add", "x19, x0, x19")
    loop_branch = expect(site + 0x34, "b", "#0x%x" % update_site)
    if edge_target(null_branch, site + 0x20, "conditional") != update_site:
        raise ValueError("Null-entry path does not reach the counter update")
    if edge_target(loop_branch, site + 0x34, "unconditional") != update_site:
        raise ValueError("Callback path does not reach the counter update")

    # Every caller instruction in the recognized body is matched exactly.
    # The unresolved BLR target may still affect X20; that remains unproven.

    table_base = page + 0x7D8 + 0x28
    stride = 8
    limit = 0x200
    if (table_base != TABLE_START or table_base + limit != TABLE_END
            or limit % stride):
        raise ValueError("Loop range does not exactly cover the pinned 64-slot table")
    loop_start = init_site
    loop_end = site + 0x38
    loop_offset = loop_start - base_address
    loop_end_offset = loop_end - base_address
    if loop_offset < 0 or loop_end_offset > len(text):
        raise ValueError("Loop evidence bytes are outside the supplied image")
    return {
        "site": _hex(site),
        "state": "PROVEN_STATIC_LOOP_STRUCTURE_CONDITIONAL_ON_X20_PRESERVATION",
        "loop_bytes_sha256": hashlib.sha256(
            text[loop_offset:loop_end_offset]
        ).hexdigest(),
        "counter": {
            "register": "x20",
            "initial_value": 0,
            "initialization_site": _hex(init_site),
            "initialization": "mov x20, xzr",
            "stride": stride,
            "increment_site": _hex(update_site),
            "comparison_site": _hex(site + 0x10),
            "limit": limit,
            "exit_branch_site": _hex(site + 0x14),
            "exit_condition": "b.eq",
            "iteration_count_if_preserved": limit // stride,
        },
        "table_read": {
            "site": _hex(site + 0x1C),
            "base": _hex(table_base),
            "first_slot": _hex(table_base),
            "last_slot_if_counter_preserved": _hex(table_base + limit - stride),
            "end_exclusive_if_counter_preserved": _hex(table_base + limit),
            "slot_stride_bytes": stride,
            "slot_count_if_counter_preserved": limit // stride,
            "direction": "read",
            "width_bytes": 8,
            "operand": "ldr x0, [x8, #0x28]",
        },
        "control_flow": {
            "initial_skip_update_site": _hex(site + 8),
            "initial_skip_target": _hex(site + 0x18),
            "null_entry_branch_site": _hex(site + 0x20),
            "null_entry_target": _hex(update_site),
            "callback_back_edge_site": _hex(site + 0x34),
            "callback_back_edge_target": _hex(update_site),
            "loop_exit_target": _hex(site + 0x38),
            "caller_explicit_x20_writes_beyond_increment": 0,
        },
        "indirect_dispatch": {
            "object_pointer_load": "ldr x8, [x0]",
            "target_load": dispatch.op_str,
            "target_load_offset": dispatch_offset,
            "call_site": _hex(site + 0x2C),
            "call": "blr x8",
            "target_resolved": False,
            "callback_identity_verified": False,
            "callee_preserves_x20_verified": False,
        },
        "return_accumulator": {
            "register": "x19",
            "instruction_site": _hex(site + 0x30),
            "instruction": "add x19, x0, x19",
        },
        "limits": {
            "runtime_iteration_count_verified": False,
            "all_64_slots_runtime_visited": False,
            "native_consumer_abi_verified": False,
            "object_type_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_verified": False,
            "async_verified": False,
            "rollback_unbind_verified": False,
            "destructor_identity_verified": False,
            "archive_precedence_verified": False,
            "native_hook_added": False,
            "uzuy_verified": False,
            "gameplay_verified": False,
        },
    }


def _bounded_reference_disassembly(text, site, window_bytes=DEFAULT_WINDOW_BYTES):
    """Retain exact bytes and decoded control-flow edges for a pinned window."""
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    end = min(len(text), site + window_bytes)
    rows = []
    for pc in range(site, end, 4):
        word = bytes(text[pc:pc + 4])
        instruction = _decode_one(decoder, text, pc)
        if instruction is None:
            rows.append({
                "site": _hex(pc),
                "word_le": word.hex(),
                "decoded": False,
                "edges": [],
            })
            continue
        edges = _edges(pc, instruction.mnemonic, instruction.op_str)
        rows.append({
            "site": _hex(pc),
            "word_le": word.hex(),
            "decoded": True,
            "mnemonic": instruction.mnemonic,
            "operands": instruction.op_str,
            "edges": [
                {
                    "kind": kind,
                    "target": _hex(target) if target is not None else None,
                }
                for kind, target in edges
            ],
        })
    return {
        "site": _hex(site),
        "window_end_exclusive": _hex(end),
        "window_sha256": hashlib.sha256(text[site:end]).hexdigest(),
        "instruction_count": len(rows),
        "decoded_instruction_count": sum(row["decoded"] for row in rows),
        "rows": rows,
    }





def _bounded_branch_slice(text, site, window_bytes=DEFAULT_WINDOW_BYTES,
                          max_instructions=256):
    """Trace syntax-only AArch64 control flow; never propagate register state."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if (not isinstance(site, int) or isinstance(site, bool) or site < 0
            or (site & 3) or site + 4 > len(text)):
        raise ValueError("Branch-slice start must be an aligned instruction in text")
    if (not isinstance(window_bytes, int) or isinstance(window_bytes, bool)
            or window_bytes < 4 or (window_bytes & 3)
            or window_bytes > MAX_BRANCH_SLICE_WINDOW_BYTES):
        raise ValueError("Branch-slice window is outside the hard byte bound")
    if (not isinstance(max_instructions, int) or isinstance(max_instructions, bool)
            or max_instructions <= 0
            or max_instructions > MAX_BRANCH_SLICE_INSTRUCTIONS):
        raise ValueError("Branch-slice instruction budget is invalid")

    window_end = min(len(text), site + window_bytes)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    queue = deque([site])
    rows = {}
    undecodable = set()
    outside = {}
    calls = {}
    unresolved = {}
    terminals = set()
    backedges = {}
    malformed_targets = {}
    budget_exceeded = False

    while queue:
        current = queue.popleft()
        if current < site or current >= window_end or (current & 3):
            continue
        if current in rows or current in undecodable:
            continue
        if current + 4 > window_end:
            undecodable.add(current)
            continue
        if len(rows) + len(undecodable) >= max_instructions:
            budget_exceeded = True
            break

        instruction = _decode_one(decoder, text, current)
        if instruction is None:
            undecodable.add(current)
            continue

        edges = _edges(current, instruction.mnemonic, instruction.op_str)
        edge_rows = []
        for kind, target in edges:
            target_hex = _hex(target) if target is not None else None
            inside = (
                target is not None and site <= target < window_end
                and not (target & 3)
            )
            edge_rows.append({
                "kind": kind,
                "target": target_hex,
                "inside_window": inside,
            })

            if kind in CALL_KINDS:
                calls[(current, kind, target)] = {
                    "site": _hex(current),
                    "kind": kind,
                    "target": target_hex,
                }
                continue
            if kind in TERMINATOR_KINDS:
                terminals.add(current)
                continue
            if target is None:
                unresolved[(current, kind)] = {
                    "site": _hex(current),
                    "kind": kind,
                    "target": None,
                }
                continue
            if target & 3:
                malformed_targets[(current, kind, target)] = {
                    "from": _hex(current),
                    "kind": kind,
                    "target": target_hex,
                }
                continue
            if inside:
                if kind in {"conditional", "unconditional"} and target <= current:
                    backedges[(current, kind, target)] = {
                        "from": _hex(current),
                        "kind": kind,
                        "target": target_hex,
                    }
                queue.append(target)
            else:
                outside[(current, kind, target)] = {
                    "from": _hex(current),
                    "kind": kind,
                    "target": target_hex,
                }

        rows[current] = {
            "site": _hex(current),
            "word_le": bytes(text[current:current + 4]).hex(),
            "mnemonic": instruction.mnemonic,
            "operands": instruction.op_str,
            "edges": edge_rows,
        }

    leaders = {site}
    for pc, row in rows.items():
        edge_kinds = {edge["kind"] for edge in row["edges"]}
        for edge in row["edges"]:
            if (edge["kind"] in {"conditional", "unconditional"}
                    and edge["inside_window"]):
                leaders.add(int(edge["target"], 16))
            if (edge["kind"].startswith("fallthrough_after_")
                    and edge["inside_window"]):
                leaders.add(int(edge["target"], 16))
        if "conditional" in edge_kinds and pc + 4 in rows:
            leaders.add(pc + 4)

    blocks = []
    assigned = set()
    for start_pc in sorted(rows):
        if start_pc in assigned:
            continue
        block_sites = [start_pc]
        assigned.add(start_pc)
        current = start_pc
        while True:
            row = rows[current]
            ends_block = any(
                edge["kind"] in (
                    {"conditional", "unconditional"} | CALL_KINDS | TERMINATOR_KINDS
                )
                for edge in row["edges"]
            )
            if ends_block:
                break
            next_pc = current + 4
            if next_pc not in rows or next_pc in leaders:
                break
            block_sites.append(next_pc)
            assigned.add(next_pc)
            current = next_pc
        terminal_row = rows[block_sites[-1]]
        blocks.append({
            "start": _hex(block_sites[0]),
            "end_exclusive": _hex(block_sites[-1] + 4),
            "instruction_count": len(block_sites),
            "instruction_sites": [_hex(value) for value in block_sites],
            "terminal_site": terminal_row["site"],
            "successors": terminal_row["edges"],
        })

    instruction_rows = [rows[pc] for pc in sorted(rows)]
    out_of_window_edges = sorted(
        outside.values(),
        key=lambda row: (int(row["from"], 16), row["kind"], int(row["target"], 16)),
    )
    loop_backedges = sorted(
        backedges.values(),
        key=lambda row: (int(row["from"], 16), int(row["target"], 16), row["kind"]),
    )
    call_barriers = sorted(
        calls.values(),
        key=lambda row: (int(row["site"], 16), row["kind"]),
    )
    unresolved_edges = sorted(
        unresolved.values(),
        key=lambda row: (int(row["site"], 16), row["kind"]),
    )
    return {
        "site": _hex(site),
        "window_end_exclusive": _hex(window_end),
        "window_sha256": hashlib.sha256(bytes(text[site:window_end])).hexdigest(),
        "instruction_count": len(rows) + len(undecodable),
        "decoded_instruction_count": len(rows),
        "undecodable_words": [_hex(value) for value in sorted(undecodable)],
        "basic_block_count": len(blocks),
        "basic_blocks": blocks,
        "branch_counts": {
            "conditional": sum(
                any(edge["kind"] == "conditional" for edge in row["edges"])
                for row in instruction_rows
            ),
            "unconditional": sum(
                any(edge["kind"] == "unconditional" for edge in row["edges"])
                for row in instruction_rows
            ),
            "direct_calls": sum(
                any(edge["kind"] == "call" for edge in row["edges"])
                for row in instruction_rows
            ),
            "indirect_calls": sum(
                any(edge["kind"] == "indirect_call_unresolved" for edge in row["edges"])
                for row in instruction_rows
            ),
            "return_or_indirect_terminators": len(terminals),
        },
        "loop_backedges": loop_backedges,
        "call_barriers": call_barriers,
        "unresolved_edges": unresolved_edges,
        "out_of_window_edges": out_of_window_edges,
        "malformed_targets": sorted(
            malformed_targets.values(),
            key=lambda row: (int(row["from"], 16), row["kind"]),
        ),
        "bounded_slice_complete": (
            not budget_exceeded and not undecodable and not malformed_targets
        ),
        "instruction_budget_exceeded": budget_exceeded,
        "control_flow_only": True,
        "register_state_propagated": False,
        "call_targets_followed": False,
        "function_extent_verified": False,
        "instruction_rows": instruction_rows,
    }


def _bounded_branch_state_slice(
        text, site, initial_known, target_start=TABLE_START, target_end=TABLE_END,
        pointer_cells=None, pointer_value_pages=None,
        window_bytes=DEFAULT_WINDOW_BYTES, max_states=256,
        merge_branch_histories=False, capture_budget_frontier=False):
    """Propagate address provenance through one bounded edge window only.

    Optional branch-history merging deduplicates only identical register/provenance
    states; it does not merge different address states or claim exhaustive paths.
    """
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if (not isinstance(site, int) or isinstance(site, bool) or site < 0
            or (site & 3) or site + 4 > len(text)):
        raise ValueError("State-slice start must be aligned and inside text")
    if (not isinstance(target_start, int) or isinstance(target_start, bool)
            or not isinstance(target_end, int) or isinstance(target_end, bool)
            or target_start < 0 or target_end <= target_start):
        raise ValueError("State-slice target range is invalid")
    if (not isinstance(window_bytes, int) or isinstance(window_bytes, bool)
            or window_bytes < 4 or (window_bytes & 3)
            or window_bytes > MAX_BRANCH_SLICE_WINDOW_BYTES):
        raise ValueError("State-slice window is outside the hard byte bound")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states <= 0 or max_states > MAX_BRANCH_SLICE_INSTRUCTIONS):
        raise ValueError("State-slice budget is invalid")
    if not isinstance(merge_branch_histories, bool):
        raise ValueError("Branch-history merge mode must be boolean")
    if not isinstance(capture_budget_frontier, bool):
        raise ValueError("Budget-frontier capture mode must be boolean")
    if capture_budget_frontier and not merge_branch_histories:
        raise ValueError("Budget-frontier capture requires liveness-aware merging")
    known_seed = _restore_known_state(initial_known)
    pointer_cells = {} if pointer_cells is None else pointer_cells
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    alias_pages = (
        {_target_page(target_start)} if pointer_value_pages is None
        else set(pointer_value_pages)
    )
    if any(not isinstance(page, int) or isinstance(page, bool) or page < 0
           or (page & 0xFFF) for page in alias_pages):
        raise ValueError("Pointer-value pages must be page-aligned")

    window_end = min(len(text), site + window_bytes)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    live_in_registers = (
        _window_live_in_registers(
            decoder, text, site, window_end, preserve_all_at_barriers=True
        )
        if merge_branch_histories else {}
    )
    liveness_pruned_register_count = 0
    liveness_state_merges = 0
    equivalent_branch_histories_merged = 0
    queue = deque([(site, known_seed, ())])
    visited = {}
    direct = {}
    indexed = {}
    aliases = {}
    ambiguous = {}
    calls = {}
    outside = {}
    undecodable = set()
    malformed = {}
    budget_exceeded = False
    budget_frontier_pending = []
    loop_entry_states = {}
    loop_entry_signatures = {}
    loop_entry_ambiguous = set()
    loop_induction_by_update_site = {}
    dynamic_loop_widenings = {}

    def add_outside(source_pc, kind, target, state, path, state_key):
        signature = _state_signature(state, bool(path))
        path_key = state_key if merge_branch_histories else tuple(path)
        outside[(source_pc, kind, target, path_key, signature)] = {
            "from": _hex(source_pc), "kind": kind,
            "target": _hex(target) if target is not None else None,
            "branch_sites": list(path), "register_state": _clone_known(state),
        }

    while queue:
        current_pc, current_known, branch_sites = queue.popleft()
        if current_pc < site or current_pc >= window_end or (current_pc & 3):
            continue
        has_unknown_induction = any(
            term.get("extension") == "LOOP_INDUCTION_UNKNOWN_BOUND"
            for info in current_known.values()
            for term in info.get("dynamic_terms", [])
        )
        if not has_unknown_induction:
            loop_signature = _state_signature(current_known, bool(branch_sites))
            previous_loop_signature = loop_entry_signatures.get(current_pc)
            if previous_loop_signature is None:
                loop_entry_signatures[current_pc] = loop_signature
                loop_entry_states[current_pc] = _clone_known(current_known)
            elif previous_loop_signature != loop_signature:
                loop_entry_ambiguous.add(current_pc)
        full_signature = _state_signature(current_known, bool(branch_sites))
        live_registers = (
            live_in_registers.get(current_pc, _ALL_TRACKED_REGISTERS)
            if merge_branch_histories else None
        )
        signature = (
            _state_signature(current_known, bool(branch_sites), live_registers)
            if merge_branch_histories else full_signature
        )
        state_key = (
            current_pc, signature,
            () if merge_branch_histories else tuple(branch_sites),
        )
        branch_key = state_key if merge_branch_histories else tuple(branch_sites)
        if state_key in visited:
            previous = visited[state_key]
            if merge_branch_histories:
                if previous["full_signature"] != full_signature:
                    liveness_state_merges += 1
                if previous["branch_sites"] != tuple(branch_sites):
                    equivalent_branch_histories_merged += 1
            continue
        if len(visited) >= max_states:
            budget_exceeded = True
            if capture_budget_frontier:
                budget_frontier_pending = [
                    (current_pc, current_known, branch_sites)
                ] + list(queue)
            break
        visited[state_key] = {
            "full_signature": full_signature,
            "branch_sites": tuple(branch_sites),
        }
        if merge_branch_histories:
            liveness_pruned_register_count += len(
                (set(current_known) - {"xzr"}) - set(live_registers)
            )
        if current_pc + 4 > window_end:
            undecodable.add(current_pc)
            continue
        instruction = _decode_one(decoder, text, current_pc)
        if instruction is None:
            undecodable.add(current_pc)
            continue
        try:
            reads, writes = instruction.regs_access()
        except Exception:
            undecodable.add(current_pc)
            continue
        read_names = sorted({_reg_name(instruction, value) for value in reads} - {None})
        written_names = sorted({_reg_name(instruction, value) for value in writes} - {None})
        next_known = _clone_known(current_known)
        alias_to_apply = None

        for operand_index, operand in enumerate(instruction.operands):
            if operand.type != ARM64_OP_MEM:
                continue
            base = _reg_name(instruction, operand.mem.base)
            index = _reg_name(instruction, operand.mem.index)
            if base not in current_known:
                continue
            base_info = current_known[base]
            address = base_info["address"] + operand.mem.disp
            width, width_source = _memory_access_width(instruction)
            if not isinstance(width, int) or width <= 0:
                continue
            terms = [dict(term) for term in base_info.get("dynamic_terms", [])]
            if index:
                terms.append({
                    "register": index, "extension": "MEMORY_INDEX_UNRESOLVED",
                    "scale": None,
                })
            direction = _direction(instruction.mnemonic)
            if direction not in ("read", "write"):
                continue
            if _overlaps(address, width, target_start, target_end):
                row = {
                    "site": _hex(current_pc), "operand_index": operand_index,
                    "word_le": bytes(text[current_pc:current_pc + 4]).hex(),
                    "mnemonic": instruction.mnemonic, "operands": instruction.op_str,
                    "direction": direction, "base_register": base,
                    "base_plus_displacement": _hex(address), "width_bytes": width,
                    "width_source": width_source, "branch_sites": list(branch_sites),
                    "origin_chain": list(base_info["chain"]),
                    "effective_address_resolved": not terms,
                }
                if terms:
                    row["dynamic_index_terms"] = terms
                    indexed[(row["site"], operand_index, direction,
                             row["base_plus_displacement"], branch_key)] = row
                else:
                    row["effective_address"] = _hex(address)
                    row["read_registers"] = read_names
                    row["written_registers"] = written_names
                    direct[(row["site"], operand_index, direction,
                            row["effective_address"], branch_key)] = row

            if (direction == "read" and width == 8 and not index and not terms
                    and instruction.mnemonic.lower() in {"ldr", "ldur"}
                    and address in pointer_cells):
                entries = pointer_cells[address]
                if not isinstance(entries, list):
                    raise ValueError("Static pointer-cell entries are malformed")
                values = sorted({
                    entry["value"] for entry in entries
                    if isinstance(entry, dict) and isinstance(entry.get("value"), int)
                    and not isinstance(entry.get("value"), bool)
                })
                sources = sorted({
                    entry["source"] for entry in entries
                    if isinstance(entry, dict) and isinstance(entry.get("source"), str)
                })
                destination = instruction.operands[0] if instruction.operands else None
                destination_name = (
                    _reg_name(instruction, destination.reg)
                    if destination is not None and destination.type == ARM64_OP_REG else None
                )
                in_alias_page = (
                    len(values) == 1 and any(
                        page <= values[0] < page + 0x1000 for page in alias_pages
                    )
                )
                if (in_alias_page and destination_name is not None
                        and destination_name.startswith("x") and destination_name != "xzr"):
                    alias_to_apply = (
                        destination_name, values[0], address, sources, base_info
                    )
                else:
                    row = {
                        "site": _hex(current_pc), "cell_address": _hex(address),
                        "candidate_values": [_hex(value) for value in values],
                        "destination_register": destination_name, "sources": sources,
                        "branch_sites": list(branch_sites),
                        "reason": (
                            "multiple_static_values" if len(values) > 1
                            else "outside_selected_pointer_value_pages"
                            if len(values) == 1 and not in_alias_page
                            else "missing_or_unsupported_static_value"
                        ),
                    }
                    ambiguous[(row["site"], row["cell_address"], branch_key)] = row

        if not _update_known(instruction, text, current_pc, next_known):
            next_known = _zero_register_state()
        for summary in loop_induction_by_update_site.get(current_pc, []):
            counter_register = summary["counter_register"]
            current_counter = current_known.get(counter_register)
            if (current_counter is not None
                    and any(term.get("extension") == "LOOP_INDUCTION_UNKNOWN_BOUND"
                            for term in current_counter.get("dynamic_terms", []))):
                next_known[counter_register] = _unknown_loop_induction_state(summary)
        if alias_to_apply is not None:
            destination, value, cell, sources, base_info = alias_to_apply
            next_known[destination] = {
                "address": value, "dynamic_terms": [],
                "chain": list(base_info["chain"]) + [{
                    "site": _hex(current_pc), "kind": "STATIC_POINTER_LOAD",
                    "cell_address": _hex(cell), "loaded_value": _hex(value),
                    "sources": sources, "destination_register": destination,
                }],
            }
            alias = {
                "site": _hex(current_pc), "cell_address": _hex(cell),
                "loaded_value": _hex(value), "destination_register": destination,
                "sources": sources, "origin_chain": list(base_info["chain"]),
                "branch_sites": list(branch_sites), "static_candidate_only": True,
            }
            aliases[(alias["site"], alias["cell_address"], alias["loaded_value"], destination)] = alias

        edges = _edges(current_pc, instruction.mnemonic, instruction.op_str)
        is_call = any(kind in CALL_KINDS for kind, _ in edges)
        if is_call:
            for kind, target in edges:
                if kind in CALL_KINDS:
                    calls[(current_pc, kind, target)] = {
                        "site": _hex(current_pc), "kind": kind,
                        "target": _hex(target) if target is not None else None,
                        "caller_address_state": _clone_known(current_known),
                        "register_reads": read_names,
                        "register_writes": written_names,
                    }
                elif kind.startswith("fallthrough_after"):
                    if target is not None and site <= target < window_end and not (target & 3):
                        queue.append((target, _zero_register_state(), branch_sites))
                    elif target is not None:
                        add_outside(current_pc, kind, target, _zero_register_state(), branch_sites, state_key)
            continue

        for kind, target in edges:
            if kind in TERMINATOR_KINDS or kind in CALL_KINDS:
                if kind in CALL_KINDS:
                    calls[(current_pc, kind, target)] = {
                        "site": _hex(current_pc), "kind": kind,
                        "target": _hex(target) if target is not None else None,
                        "caller_address_state": _clone_known(current_known),
                        "register_reads": read_names,
                        "register_writes": written_names,
                    }
                continue
            if target is None:
                continue
            next_branches = branch_sites
            if kind in {"conditional", "unconditional"}:
                here = _hex(current_pc)
                next_branches = branch_sites if here in branch_sites else branch_sites + (here,)
            if site <= target < window_end and not (target & 3):
                state_for_target = _clone_known(next_known)
                if kind in {"conditional", "unconditional"} and target < current_pc:
                    header_state = loop_entry_states.get(target)
                    if header_state is not None and target not in loop_entry_ambiguous:
                        summaries = _detect_backedge_induction(
                            header_state, state_for_target, target, current_pc
                        )
                        for summary in summaries:
                            key = (
                                summary["backedge_target"],
                                summary["update_site"],
                                summary["counter_register"],
                            )
                            existing = dynamic_loop_widenings.get(key)
                            if existing is None:
                                dynamic_loop_widenings[key] = summary
                                loop_induction_by_update_site.setdefault(
                                    int(summary["update_site"], 16), []
                                ).append(summary)
                                existing = summary
                            state_for_target[existing["counter_register"]] = (
                                _unknown_loop_induction_state(existing)
                            )
                    for existing in dynamic_loop_widenings.values():
                        if existing["backedge_target"] != _hex(target):
                            continue
                        counter = existing["counter_register"]
                        current_counter = state_for_target.get(counter)
                        if (current_counter is not None
                                and _matches_widened_backedge(existing, current_counter)):
                            state_for_target[counter] = _unknown_loop_induction_state(existing)
                queue.append((target, state_for_target, next_branches))
            elif target & 3:
                malformed[(current_pc, kind, target)] = {
                    "from": _hex(current_pc), "kind": kind, "target": _hex(target),
                }
            else:
                add_outside(current_pc, kind, target, next_known, next_branches, state_key)


    budget_frontier = None
    if capture_budget_frontier:
        def canonical_frontier_bytes(value):
            return json.dumps(
                value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("utf-8")

        frontier_rows = {}
        for frontier_pc, frontier_known, frontier_branches in budget_frontier_pending:
            if (frontier_pc < site or frontier_pc + 4 > window_end
                    or (frontier_pc & 3)):
                continue
            live = live_in_registers.get(frontier_pc, _ALL_TRACKED_REGISTERS)
            live_names = sorted(set(live) & _ALL_TRACKED_REGISTERS)
            live_state = _clone_known({
                name: value for name, value in frontier_known.items()
                if name in live_names
            })
            branch_sites = list(frontier_branches)
            branch_witness = []
            for branch_site in branch_sites:
                if not isinstance(branch_site, str):
                    raise ValueError("Budget frontier branch site is malformed")
                try:
                    branch_pc = int(branch_site, 16)
                except ValueError as error:
                    raise ValueError("Budget frontier branch site is malformed") from error
                if (branch_pc < site or branch_pc + 4 > window_end
                        or (branch_pc & 3)):
                    raise ValueError("Budget frontier branch witness is outside its window")
                branch_witness.append({
                    "site": branch_site,
                    "word_le": bytes(text[branch_pc:branch_pc + 4]).hex(),
                })
            state_signature = _state_signature(
                frontier_known, bool(branch_sites), set(live_names)
            )
            state_payload = {
                "live_register_names": live_names,
                "register_state": live_state,
                "branch_reachable": bool(branch_sites),
                "state_signature": state_signature,
            }
            state_digest = hashlib.sha256(
                canonical_frontier_bytes(state_payload)
            ).hexdigest()
            branch_digest = hashlib.sha256(
                canonical_frontier_bytes(branch_witness)
            ).hexdigest()
            row = {
                "pc": _hex(frontier_pc),
                "instruction_word_le": bytes(text[frontier_pc:frontier_pc + 4]).hex(),
                "live_register_names": live_names,
                "register_state": live_state,
                "branch_reachable": bool(branch_sites),
                "branch_sites": branch_sites,
                "branch_witness": branch_witness,
                "state_signature_sha256": state_digest,
                "branch_witness_sha256": branch_digest,
            }
            row["row_sha256"] = hashlib.sha256(
                canonical_frontier_bytes(row)
            ).hexdigest()
            state_key = (
                frontier_pc, state_signature, ()
            )
            if state_key in visited:
                continue
            row_key = (frontier_pc, state_digest, tuple(branch_sites))
            frontier_rows[row_key] = row

        ordered_frontier_rows = sorted(
            frontier_rows.values(),
            key=lambda row: (
                int(row["pc"], 16), tuple(row["branch_sites"]),
                row["state_signature_sha256"],
            ),
        )
        frontier_max_rows = max_states * 4
        if len(ordered_frontier_rows) > frontier_max_rows:
            raise ValueError("Budget frontier exceeded its derived row bound")
        budget_frontier = {
            "schema_version": 1,
            "captured": True,
            "complete": True,
            "truncated": False,
            "budget_exceeded": budget_exceeded,
            "state_budget": max_states,
            "frontier_max_rows": frontier_max_rows,
            "queue_entries_at_budget": len(budget_frontier_pending),
            "frontier_state_count": len(ordered_frontier_rows),
            "filtered_queue_entries": (
                len(budget_frontier_pending) - len(ordered_frontier_rows)
            ),
            "frontier_sha256": hashlib.sha256(
                canonical_frontier_bytes(ordered_frontier_rows)
            ).hexdigest(),
            "rows": ordered_frontier_rows,
        }

    direct_rows = sorted(direct.values(), key=lambda row: (
        int(row["site"], 16), row["operand_index"], row["direction"],
        row["effective_address"], tuple(row["branch_sites"]),
    ))
    indexed_rows = sorted(indexed.values(), key=lambda row: (
        int(row["site"], 16), row["operand_index"], row["direction"],
        row["base_plus_displacement"], tuple(row["branch_sites"]),
    ))
    meaningful_seed = sorted(set(known_seed) - {"xzr"})
    return {
        "site": _hex(site),
        "window_end_exclusive": _hex(window_end),
        "window_sha256": hashlib.sha256(bytes(text[site:window_end])).hexdigest(),
        "seed_register_names": meaningful_seed,
        "seed_register_count": len(meaningful_seed),
        "seed_state_sha256": hashlib.sha256(
            repr(_state_signature(known_seed, False)).encode("utf-8")
        ).hexdigest(),
        "reachable_state_count": len(visited),
        "decoded_instruction_count": len(visited) - len(undecodable),
        "undecodable_words": [_hex(value) for value in sorted(undecodable)],
        "instruction_budget_exceeded": budget_exceeded,
        "bounded_slice_complete": not budget_exceeded and not undecodable and not malformed,
        "direct_accesses": direct_rows,
        "direct_table_write_candidates": [row for row in direct_rows if row["direction"] == "write"],
        "direct_table_read_candidates": [row for row in direct_rows if row["direction"] == "read"],
        "indexed_table_access_candidates": indexed_rows,
        "memory_loaded_aliases": sorted(aliases.values(), key=lambda row: int(row["site"], 16)),
        "ambiguous_pointer_loads": sorted(ambiguous.values(), key=lambda row: int(row["site"], 16)),
        "call_barriers": sorted(calls.values(), key=lambda row: (int(row["site"], 16), row["kind"])),
        "out_of_window_edges": sorted(outside.values(), key=lambda row: (
            int(row["from"], 16), row["kind"],
            int(row["target"], 16) if row["target"] is not None else -1,
        )),
        "register_state_propagated": bool(meaningful_seed),
        "call_targets_followed": False,
        "function_extent_verified": False,
        "runtime_values_verified": False,
        "unknown_bound_loop_widenings": sorted(
            dynamic_loop_widenings.values(),
            key=lambda row: (
                int(row["backedge_target"], 16),
                int(row["update_site"], 16),
                row["counter_register"],
            ),
        ),
        "unknown_bound_loop_widening_count": len(dynamic_loop_widenings),
        "loop_bounds_verified": False,
        "loop_iteration_counts_verified": False,
        "loop_call_preservation_verified": False,
        **({"budget_frontier": budget_frontier} if capture_budget_frontier else {}),
        **(
            {
                "branch_history_merge_enabled": True,
                "branch_path_witnesses_are_exhaustive": False,
                "liveness_aware_state_merge_enabled": True,
                "liveness_pruned_register_count": liveness_pruned_register_count,
                "liveness_state_merges": liveness_state_merges,
                "equivalent_branch_histories_merged": equivalent_branch_histories_merged,
            }
            if merge_branch_histories else {}
        ),
    }


def _summarize_target_page_out_of_window_edges(
        text, references, window_bytes=DEFAULT_WINDOW_BYTES, max_instructions=256,
        target_start=TABLE_START, target_end=TABLE_END,
        pointer_cells=None, pointer_value_pages=None):
    """Follow recorded target-page edges into deduplicated bounded CFG windows."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(references, list):
        raise ValueError("Target-page references must be an evidence list")

    source_start = 0x116B000
    source_end = 0x116C000
    priority_target_start = 0x116B000
    priority_target_end = 0x116E000
    edges = []
    state_variants_by_edge = {}
    for reference in references:
        if not isinstance(reference, dict) or not isinstance(reference.get("site"), str):
            raise ValueError("Malformed target-page reference")
        edge_rows = reference.get("out_of_window_edges")
        if not isinstance(edge_rows, list):
            raise ValueError("Target-page out-of-window edges are missing")
        for state_row in reference.get("out_of_window_edge_states", []):
            if not isinstance(state_row, dict):
                raise ValueError("Malformed out-of-window edge state")
            state_key = (
                reference["site"], state_row.get("from"), state_row.get("kind"),
                state_row.get("target"),
            )
            state = _restore_known_state(state_row.get("register_state"))
            path = state_row.get("branch_sites", [])
            if not isinstance(path, list) or any(not isinstance(site, str) for site in path):
                raise ValueError("Malformed out-of-window branch path")
            state_variants_by_edge.setdefault(state_key, []).append({
                "branch_sites": list(path), "register_state": state,
            })
        for edge in edge_rows:
            if (not isinstance(edge, dict) or not isinstance(edge.get("from"), str)
                    or not isinstance(edge.get("kind"), str)):
                raise ValueError("Malformed target-page out-of-window edge")
            try:
                source = int(edge["from"], 16)
                target = None if edge.get("target") is None else int(edge["target"], 16)
            except (TypeError, ValueError) as error:
                raise ValueError("Out-of-window edge address is not hexadecimal") from error
            if source < 0 or (target is not None and target < 0):
                raise ValueError("Out-of-window edge address is negative")
            priority = (
                source_start <= source < source_end
                or (target is not None
                    and priority_target_start <= target < priority_target_end)
            )
            edge_key = (
                reference["site"], _hex(source), edge["kind"],
                _hex(target) if target is not None else None,
            )
            edges.append({
                "source_reference_site": reference["site"],
                "from": _hex(source), "kind": edge["kind"],
                "target": _hex(target) if target is not None else None,
                "priority": priority,
                "register_state_variants": state_variants_by_edge.get(edge_key, []),
            })

    target_frequency = {}
    for edge in edges:
        if edge["target"] is not None:
            target = int(edge["target"], 16)
            target_frequency[target] = target_frequency.get(target, 0) + 1
    priority_targets = sorted({
        int(edge["target"], 16) for edge in edges
        if edge["priority"] and edge["target"] is not None
    })
    priority_target_set = set(priority_targets)
    ordered_targets = sorted(
        target_frequency,
        key=lambda value: (
            0 if value in priority_target_set else 1,
            -target_frequency[value],
            value,
        ),
    )
    target_slices = []
    for target in ordered_targets:
        if (target & 3) or target + 4 > len(text):
            continue
        branch_slice = _bounded_branch_slice(
            text, target, window_bytes=window_bytes,
            max_instructions=max_instructions,
        )
        branch_slice["edge_reference_count"] = target_frequency[target]
        target_slices.append(branch_slice)

    slice_targets = {int(row["site"], 16) for row in target_slices}
    context_complete = (
        len(slice_targets) == len(target_frequency)
        and all(row["bounded_slice_complete"] for row in target_slices)
        and all(edge["target"] is not None for edge in edges)
    )
    ordered_edges = sorted(
        edges,
        key=lambda row: (
            0 if row["priority"] else 1,
            int(row["from"], 16),
            row["kind"],
            int(row["target"], 16) if row["target"] is not None else -1,
        ),
    )
    seeds = {}
    edge_state_variant_count = 0
    for edge in ordered_edges:
        for variant in edge["register_state_variants"]:
            edge_state_variant_count += 1
            if edge["target"] is None:
                continue
            known = _restore_known_state(variant["register_state"])
            path = tuple(variant["branch_sites"])
            key = (int(edge["target"], 16), _state_signature(known, bool(path)), path)
            source_edge = {
                "source_reference_site": edge["source_reference_site"],
                "from": edge["from"], "kind": edge["kind"], "target": edge["target"],
            }
            if key not in seeds:
                seeds[key] = {
                    "target": int(edge["target"], 16), "known": known,
                    "branch_sites": list(path), "source_edges": [],
                }
            if source_edge not in seeds[key]["source_edges"]:
                seeds[key]["source_edges"].append(source_edge)

    stateful_slices = []
    stateful_writes = []
    stateful_reads = []
    stateful_indexed = []
    stateful_aliases = []
    stateful_ambiguous = []
    stateful_calls = []
    stateful_next_edges = []
    invalid_targets = []
    for seed in sorted(seeds.values(), key=lambda row: (
            row["target"], tuple(row["branch_sites"]), repr(row["source_edges"]))):
        target = seed["target"]
        if (target & 3) or target + 4 > len(text):
            invalid_targets.append(_hex(target))
            continue
        branch_slice = _bounded_branch_state_slice(
            text, target, seed["known"], target_start=target_start,
            target_end=target_end, pointer_cells=pointer_cells,
            pointer_value_pages=pointer_value_pages,
            window_bytes=window_bytes, max_states=max_instructions,
        )
        item = {
            "target": _hex(target), "branch_sites": seed["branch_sites"],
            "source_edges": seed["source_edges"], "slice": branch_slice,
        }
        stateful_slices.append(item)
        for row in branch_slice["direct_table_write_candidates"]:
            stateful_writes.append({"target": item["target"], "source_edges": item["source_edges"], **row})
        for row in branch_slice["direct_table_read_candidates"]:
            stateful_reads.append({"target": item["target"], "source_edges": item["source_edges"], **row})
        for row in branch_slice["indexed_table_access_candidates"]:
            stateful_indexed.append({"target": item["target"], "source_edges": item["source_edges"], **row})
        for row in branch_slice["memory_loaded_aliases"]:
            stateful_aliases.append({"target": item["target"], "source_edges": item["source_edges"], **row})
        for row in branch_slice["ambiguous_pointer_loads"]:
            stateful_ambiguous.append({"target": item["target"], "source_edges": item["source_edges"], **row})
        stateful_calls.extend(branch_slice["call_barriers"])
        stateful_next_edges.extend(branch_slice["out_of_window_edges"])

    missing_edges = sum(
        edge["target"] is not None and not edge["register_state_variants"]
        for edge in ordered_edges
    )
    complete_count = sum(item["slice"]["bounded_slice_complete"] for item in stateful_slices)
    stateful_complete = (
        missing_edges == 0 and not invalid_targets and bool(stateful_slices)
        and complete_count == len(stateful_slices)
    )
    propagated = any(item["slice"]["register_state_propagated"] for item in stateful_slices)
    priority_edges = [row for row in ordered_edges if row["priority"]]
    return {
        "status": "BOUNDED_CONTROL_FLOW_CONTEXT_ONLY",
        "edge_count": len(edges),
        "unique_target_count": len(target_frequency),
        "sliced_target_count": len(target_slices),
        "priority_edge_count": len(priority_edges),
        "priority_targets": [_hex(value) for value in priority_targets],
        "priority_anchor_sweep_paths": ["0x116b8b0", "0x116b934"],
        "priority_source_region": {
            "start": _hex(source_start),
            "end_exclusive": _hex(source_end),
        },
        "priority_target_region": {
            "start": _hex(priority_target_start),
            "end_exclusive": _hex(priority_target_end),
        },
        "priority_edges": priority_edges,
        "edges": ordered_edges,
        "target_slices": target_slices,
        "context_complete": context_complete,
        "edge_state_variant_count": edge_state_variant_count,
        "state_capture_missing_edge_count": missing_edges,
        "stateful_invalid_target_count": len(invalid_targets),
        "stateful_invalid_targets": invalid_targets,
        "stateful_slice_count": len(stateful_slices),
        "stateful_slice_complete_count": complete_count,
        "stateful_window_slices_complete": stateful_complete,
        "register_state_propagated": propagated,
        "stateful_target_slices": stateful_slices,
        "stateful_direct_table_write_candidate_count": len(stateful_writes),
        "stateful_direct_table_write_candidates": stateful_writes,
        "stateful_direct_table_read_candidate_count": len(stateful_reads),
        "stateful_direct_table_read_candidates": stateful_reads,
        "stateful_indexed_table_access_candidate_count": len(stateful_indexed),
        "stateful_indexed_table_access_candidates": stateful_indexed,
        "stateful_memory_loaded_alias_count": len(stateful_aliases),
        "stateful_memory_loaded_aliases": stateful_aliases,
        "stateful_ambiguous_pointer_load_count": len(stateful_ambiguous),
        "stateful_ambiguous_pointer_loads": stateful_ambiguous,
        "stateful_call_barrier_count": len(stateful_calls),
        "stateful_call_barriers": stateful_calls,
        "stateful_next_hop_edge_count": len(stateful_next_edges),
        "stateful_next_hop_edges": stateful_next_edges,
        "stateful_trace_is_one_hop_only": True,
        "call_targets_followed": False,
        "function_extents_verified": False,
    }




def _summarize_target_page_pointer_state_second_hop(
        text, first_hop_context, target_start=TABLE_START, target_end=TABLE_END,
        pointer_cells=None, pointer_value_pages=None,
        window_bytes=DEFAULT_WINDOW_BYTES, max_states=256, max_seeds=128, hop_number=2):
    """Follow one bounded window for edge states retaining a pointer into the target page."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(first_hop_context, dict):
        raise ValueError("First-hop context must be an evidence object")
    if (not isinstance(target_start, int) or isinstance(target_start, bool)
            or not isinstance(target_end, int) or isinstance(target_end, bool)
            or target_start < 0 or target_end <= target_start):
        raise ValueError("Second-hop target range is invalid")
    if (not isinstance(window_bytes, int) or isinstance(window_bytes, bool)
            or window_bytes < 4 or (window_bytes & 3)
            or window_bytes > MAX_BRANCH_SLICE_WINDOW_BYTES):
        raise ValueError("Second-hop window is outside the hard byte bound")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states <= 0 or max_states > MAX_BRANCH_SLICE_INSTRUCTIONS):
        raise ValueError("Second-hop state budget is invalid")
    if (not isinstance(max_seeds, int) or isinstance(max_seeds, bool)
            or max_seeds <= 0 or max_seeds > 256):
        raise ValueError("Second-hop seed budget is invalid")
    if not isinstance(hop_number, int) or isinstance(hop_number, bool) or hop_number not in (2, 3):
        raise ValueError("Pointer-state follow-up hop number is invalid")
    pointer_cells = {} if pointer_cells is None else pointer_cells
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    pages = (
        {_target_page(target_start)} if pointer_value_pages is None
        else set(pointer_value_pages)
    )
    if any(not isinstance(page, int) or isinstance(page, bool) or page < 0
           or (page & 0xFFF) for page in pages):
        raise ValueError("Second-hop pointer pages must be page-aligned")

    parents = first_hop_context.get("stateful_target_slices")
    if not isinstance(parents, list):
        raise ValueError("First-hop stateful slices are missing")

    seeds = {}
    observed_edge_count = 0
    pointer_page_state_edge_count = 0
    missing_target_edge_count = 0
    invalid_targets = []
    selected_parent_incomplete = set()

    for parent_index, parent in enumerate(parents):
        if (not isinstance(parent, dict) or not isinstance(parent.get("target"), str)
                or not isinstance(parent.get("source_edges"), list)
                or not isinstance(parent.get("slice"), dict)):
            raise ValueError("Malformed first-hop stateful slice")
        parent_slice = parent["slice"]
        edge_rows = parent_slice.get("out_of_window_edges")
        if not isinstance(edge_rows, list):
            raise ValueError("First-hop stateful edge list is missing")
        parent_complete = parent_slice.get("bounded_slice_complete") is True

        for edge in edge_rows:
            observed_edge_count += 1
            if (not isinstance(edge, dict) or not isinstance(edge.get("from"), str)
                    or not isinstance(edge.get("kind"), str)
                    or not isinstance(edge.get("branch_sites"), list)
                    or any(not isinstance(site, str) for site in edge["branch_sites"])):
                raise ValueError("Malformed first-hop edge")
            known = _restore_known_state(edge.get("register_state"))
            pointer_registers = {
                name: info["address"] for name, info in known.items()
                if isinstance(info.get("address"), int)
                and any(page <= info["address"] < page + 0x1000 for page in pages)
            }
            if not pointer_registers:
                continue
            pointer_page_state_edge_count += 1
            if not parent_complete:
                selected_parent_incomplete.add(parent_index)

            target_value = edge.get("target")
            if target_value is None:
                missing_target_edge_count += 1
                continue
            if not isinstance(target_value, str):
                raise ValueError("Second-hop edge target must be hexadecimal text")
            try:
                target = int(target_value, 16)
            except ValueError as error:
                raise ValueError("Second-hop edge target is not hexadecimal") from error
            if target < 0:
                raise ValueError("Second-hop edge target is negative")
            if (target & 3) or target + 4 > len(text):
                invalid_targets.append({
                    "first_hop_target": parent["target"],
                    "from": edge["from"], "target": target_value,
                    "reason": "unaligned_or_outside_text",
                })
                continue

            path = tuple(edge["branch_sites"])
            key = (target, _state_signature(known, bool(path)), path)
            source_edge = {
                "parent_hop_number": hop_number - 1,
                "parent_target": parent["target"],
                "parent_source_edges": parent["source_edges"],
                "from": edge["from"], "kind": edge["kind"],
                "target": target_value,
            }
            if hop_number == 2:
                source_edge["first_hop_target"] = parent["target"]
                source_edge["first_hop_source_edges"] = parent["source_edges"]
            if key not in seeds:
                seeds[key] = {
                    "target": target, "known": known,
                    "branch_sites": list(path), "source_edges": [],
                    "pointer_page_registers": {
                        name: _hex(address)
                        for name, address in sorted(pointer_registers.items())
                    },
                }
            if source_edge not in seeds[key]["source_edges"]:
                seeds[key]["source_edges"].append(source_edge)

    ordered_seeds = sorted(seeds.values(), key=lambda row: (
        row["target"], tuple(row["branch_sites"]),
        tuple(row["pointer_page_registers"].items()),
    ))
    seed_budget_exceeded = len(ordered_seeds) > max_seeds
    selected_seeds = ordered_seeds[:max_seeds]

    stateful_slices = []
    writes = []
    reads = []
    indexed = []
    aliases = []
    ambiguous = []
    calls = []
    next_edges = []
    for seed in selected_seeds:
        branch_slice = _bounded_branch_state_slice(
            text, seed["target"], seed["known"],
            target_start=target_start, target_end=target_end,
            pointer_cells=pointer_cells, pointer_value_pages=pages,
            window_bytes=window_bytes, max_states=max_states,
        )
        item = {
            "target": _hex(seed["target"]),
            "branch_sites": seed["branch_sites"],
            "source_edges": seed["source_edges"],
            "pointer_page_registers": seed["pointer_page_registers"],
            "slice": branch_slice,
        }
        stateful_slices.append(item)
        for row in branch_slice["direct_table_write_candidates"]:
            writes.append({
                "second_hop_target": item["target"],
                "source_edges": item["source_edges"], **row,
            })
        for row in branch_slice["direct_table_read_candidates"]:
            reads.append({
                "second_hop_target": item["target"],
                "source_edges": item["source_edges"], **row,
            })
        for row in branch_slice["indexed_table_access_candidates"]:
            indexed.append({
                "second_hop_target": item["target"],
                "source_edges": item["source_edges"], **row,
            })
        for row in branch_slice["memory_loaded_aliases"]:
            aliases.append({
                "second_hop_target": item["target"],
                "source_edges": item["source_edges"], **row,
            })
        for row in branch_slice["ambiguous_pointer_loads"]:
            ambiguous.append({
                "second_hop_target": item["target"],
                "source_edges": item["source_edges"], **row,
            })
        calls.extend({
            "second_hop_target": item["target"], **row,
        } for row in branch_slice["call_barriers"])
        next_edges.extend({
            "second_hop_target": item["target"],
            "source_edges": item["source_edges"], **row,
        } for row in branch_slice["out_of_window_edges"])

    complete_count = sum(
        item["slice"]["bounded_slice_complete"] for item in stateful_slices
    )
    selected_windows_complete = (
        bool(selected_seeds) and not seed_budget_exceeded and not invalid_targets
        and missing_target_edge_count == 0
        and len(selected_seeds) == len(ordered_seeds)
        and complete_count == len(stateful_slices)
    )
    selected_paths_exhaustive = (
        selected_windows_complete and not next_edges and not calls
        and not selected_parent_incomplete
    )
    return {
        "status": "BOUNDED_POINTER_STATE_%s_HOP_STATIC_ONLY" % {2: "SECOND", 3: "THIRD"}[hop_number],
        "hop_number": hop_number,
        "pointer_value_pages": [_hex(page) for page in sorted(pages)],
        "observed_parent_edge_count": observed_edge_count,
        **({"observed_first_hop_edge_count": observed_edge_count} if hop_number == 2 else {}),
        "pointer_page_state_edge_count": pointer_page_state_edge_count,
        "unique_seed_count": len(ordered_seeds),
        "selected_seed_count": len(selected_seeds),
        "seed_budget": max_seeds,
        "seed_budget_exceeded": seed_budget_exceeded,
        "missing_target_edge_count": missing_target_edge_count,
        "invalid_target_count": len(invalid_targets),
        "invalid_targets": invalid_targets,
        "selected_parent_incomplete_slice_count": len(selected_parent_incomplete),
        "stateful_slice_count": len(stateful_slices),
        "stateful_slice_complete_count": complete_count,
        "selected_seed_windows_complete": selected_windows_complete,
        "selected_seed_paths_exhaustive": selected_paths_exhaustive,
        "stateful_slices": stateful_slices,
        "direct_table_write_candidate_count": len(writes),
        "direct_table_write_candidates": writes,
        "direct_table_read_candidate_count": len(reads),
        "direct_table_read_candidates": reads,
        "indexed_table_access_candidate_count": len(indexed),
        "indexed_table_access_candidates": indexed,
        "memory_loaded_alias_count": len(aliases),
        "memory_loaded_aliases": aliases,
        "ambiguous_pointer_load_count": len(ambiguous),
        "ambiguous_pointer_loads": ambiguous,
        "call_barrier_count": len(calls),
        "call_barriers": calls,
        "next_hop_edge_count": len(next_edges),
        "next_hop_edges": next_edges,
        "function_extents_verified": False,
        "call_targets_followed": False,
        "runtime_values_verified": False,
        "global_writer_census_complete": False,
    }


def summarize_table_write_footprints(cfg, target_start=TABLE_START, target_end=TABLE_END):
    """Summarize observed table writes without promoting bounded evidence to a global census."""
    if not isinstance(cfg, dict):
        raise ValueError("CFG report must be an object")
    if (not isinstance(target_start, int) or isinstance(target_start, bool)
            or not isinstance(target_end, int) or isinstance(target_end, bool)
            or target_start < 0 or target_end <= target_start
            or target_start % 8 or target_end % 8):
        raise ValueError("Table range must be a positive, ordered, 8-byte-aligned range")

    target_page = _target_page(target_start)
    target_page_hex = _hex(target_page)
    references = cfg.get("page_references")
    direct_rows = cfg.get("direct_accesses")
    indexed_rows = cfg.get("indexed_access_candidates")
    candidate_pages = cfg.get("page_candidate_counts")
    if not all(isinstance(value, list) for value in (
            references, direct_rows, indexed_rows, candidate_pages)):
        raise ValueError("CFG report is missing a required evidence array")

    def parse_address(value, label):
        if isinstance(value, str):
            try:
                result = int(value, 16)
            except ValueError as error:
                raise ValueError(label + " is not a hexadecimal address") from error
        elif isinstance(value, int) and not isinstance(value, bool):
            result = value
        else:
            raise ValueError(label + " is not an address")
        if result < 0:
            raise ValueError(label + " is negative")
        return result

    def parse_width(value, label):
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(label + " must be a positive byte width")
        return value

    target_references = [
        row for row in references
        if isinstance(row, dict) and row.get("target_page") == target_page_hex
    ]
    target_candidate_count = next(
        (row.get("candidate_reference_count") for row in candidate_pages
         if isinstance(row, dict) and row.get("page") == target_page_hex),
        None,
    )
    if (target_candidate_count is not None
            and (not isinstance(target_candidate_count, int)
                 or isinstance(target_candidate_count, bool)
                 or target_candidate_count < 0)):
        raise ValueError("Target-page candidate count is invalid")

    direct_table_accesses = []
    for row in direct_rows:
        if not isinstance(row, dict):
            raise ValueError("Direct access row is not an object")
        direction = row.get("direction")
        if direction not in ("read", "write"):
            raise ValueError("Direct access direction is invalid")
        start = parse_address(row.get("effective_address"), "Direct effective address")
        width = parse_width(row.get("width_bytes"), "Direct access width")
        end = start + width
        if start < target_end and target_start < end:
            witnesses = row.get("branch_path_witnesses", [])
            if not isinstance(witnesses, list):
                raise ValueError("Direct branch-path witnesses are invalid")
            direct_table_accesses.append({
                "site": str(row.get("site", "")),
                "direction": direction,
                "start": start,
                "end_exclusive": end,
                "width_bytes": width,
                "branch_path_witnesses": witnesses,
                "partially_outside_table": start < target_start or end > target_end,
            })

    indexed_table_accesses = []
    for row in indexed_rows:
        if not isinstance(row, dict):
            raise ValueError("Indexed access row is not an object")
        direction = row.get("direction")
        if direction not in ("read", "write"):
            raise ValueError("Indexed access direction is invalid")
        base = parse_address(row.get("base_plus_displacement"),
                             "Indexed base-plus-displacement")
        width = parse_width(row.get("width_bytes"), "Indexed access width")
        if base < target_end and target_start < base + width:
            indexed_table_accesses.append({
                "site": str(row.get("site", "")),
                "direction": direction,
                "base_plus_displacement": _hex(base),
                "width_bytes": width,
                "dynamic_index_terms": row.get("dynamic_index_terms", []),
                "effective_address_resolved": row.get("effective_address_resolved") is True,
            })

    direct_writes = [
        row for row in direct_table_accesses if row["direction"] == "write"
    ]
    direct_reads = [
        row for row in direct_table_accesses if row["direction"] == "read"
    ]
    indexed_writes = [
        row for row in indexed_table_accesses if row["direction"] == "write"
    ]
    indexed_reads = [
        row for row in indexed_table_accesses if row["direction"] == "read"
    ]

    grouped_writes = {}
    for row in direct_writes:
        witnesses = row["branch_path_witnesses"]
        if not witnesses:
            grouped_writes.setdefault((), []).append(row)
            continue
        seen = set()
        for witness in witnesses:
            if not isinstance(witness, list) or any(
                    not isinstance(site, str) for site in witness):
                raise ValueError("Branch-path witness must be a list of site strings")
            key = tuple(witness)
            if key not in seen:
                grouped_writes.setdefault(key, []).append(row)
                seen.add(key)

    sweeps = []
    table_bytes = target_end - target_start
    for witness, rows in sorted(grouped_writes.items(), key=lambda item: item[0]):
        intervals = sorted(
            (row["start"], row["end_exclusive"], row["site"])
            for row in rows
        )
        cursor = target_start
        unique_covered = 0
        overlap_bytes = 0
        gaps = []
        outside_sites = []
        for start, end, site in intervals:
            if start < target_start or end > target_end:
                outside_sites.append(site)
            clipped_start = max(start, target_start)
            clipped_end = min(end, target_end)
            if clipped_start >= clipped_end:
                continue
            if clipped_start > cursor:
                gaps.append((cursor, clipped_start))
                unique_covered += clipped_end - clipped_start
                cursor = clipped_end
            elif clipped_start < cursor:
                overlap_bytes += max(0, min(cursor, clipped_end) - clipped_start)
                if clipped_end > cursor:
                    unique_covered += clipped_end - cursor
                    cursor = clipped_end
            else:
                unique_covered += clipped_end - clipped_start
                cursor = clipped_end
        if cursor < target_end:
            gaps.append((cursor, target_end))
        exact_cover = (
            bool(intervals) and not gaps and overlap_bytes == 0
            and not outside_sites and unique_covered == table_bytes
        )
        sweeps.append({
            "branch_path_witness": list(witness),
            "witnessed": bool(witness),
            "write_count": len(rows),
            "write_sites": sorted({row["site"] for row in rows}),
            "write_intervals": [
                {"site": site, "start": _hex(start),
                 "end_exclusive": _hex(end), "width_bytes": end - start}
                for start, end, site in intervals
            ],
            "written_bytes": sum(row["width_bytes"] for row in rows),
            "unique_covered_bytes": unique_covered,
            "overlap_bytes": overlap_bytes,
            "gap_ranges": [
                {"start": _hex(start), "end_exclusive": _hex(end)}
                for start, end in gaps
            ],
            "out_of_range_write_sites": sorted(set(outside_sites)),
            "exact_cover": exact_cover,
            "witnessed_exact_cover": bool(witness) and exact_cover,
        })

    target_out_of_window_edges = sum(
        len(row.get("out_of_window_edges", [])) for row in target_references
    )
    target_state_budget = sum(
        bool(row.get("state_budget_exceeded")) for row in target_references
    )
    target_undecodable = sum(
        len(row.get("undecodable_words", [])) for row in target_references
    )
    global_state_budget = sum(
        bool(row.get("state_budget_exceeded")) for row in references
    )
    copy_back_widenings = sum(
        widening.get("update_kind") == "COPY_BACK_ADD_IMMEDIATE"
        for row in references
        for widening in row.get("dynamic_loop_widenings", [])
    )
    target_inventory_complete = (
        cfg.get("target_page_reference_budget_complete") is True
        and target_candidate_count is not None
        and len(target_references) == target_candidate_count
    )
    target_cfg_complete = cfg.get("target_page_cfg_complete") is True
    target_page_not_sampled = (
        target_page_hex not in cfg.get("pages_sampled", [])
        and target_page_hex not in cfg.get("pages_skipped", [])
    )
    complete_target_page_direct_writer_census = (
        target_inventory_complete and target_cfg_complete
        and target_out_of_window_edges == 0
        and target_state_budget == 0 and target_undecodable == 0
        and not indexed_writes and target_page_not_sampled
    )
    blockers = []
    if target_out_of_window_edges:
        blockers.append("target_page_out_of_window_edges_not_register_traced")
    if global_state_budget:
        blockers.append("pointer_page_state_budget_exhausted")
    if cfg.get("dynamic_loop_widening_reference_count", 0):
        blockers.append("unknown_bound_loop_widening_remains_symbolic")
    if not cfg.get("pointer_alias_trace_complete"):
        blockers.append("cross_page_pointer_alias_trace_incomplete")
    blockers.extend([
        "bss_or_heap_pointer_cells_without_relocations_not_scanned",
        "runtime_pointer_values_not_resolved",
    ])
    if indexed_writes:
        blockers.append("indexed_table_write_candidate_present")

    sweeps_exact = bool(sweeps) and all(row["exact_cover"] for row in sweeps)
    return {
        "status": "OBSERVED_DIRECT_TABLE_WRITE_SWEEPS_STATIC_ONLY",
        "scope": "bounded CFG references to the table ADRP page; not a global writer census",
        "table_range": {
            "base": _hex(target_start),
            "end_exclusive": _hex(target_end),
            "bytes": table_bytes,
        },
        "target_page_adrp_candidate_count": target_candidate_count,
        "target_page_adrp_reference_count": len(target_references),
        "target_page_adrp_reference_inventory_complete": target_inventory_complete,
        "target_page_cfg_complete": target_cfg_complete,
        "target_page_out_of_window_edge_count": target_out_of_window_edges,
        "target_page_state_budget_reference_count": target_state_budget,
        "target_page_undecodable_word_count": target_undecodable,
        "global_state_budget_reference_count": global_state_budget,
        "global_unknown_bound_loop_widening_reference_count": cfg.get(
            "dynamic_loop_widening_reference_count", 0
        ),
        "global_unknown_bound_loop_widening_count": cfg.get(
            "dynamic_loop_widening_count", 0
        ),
        "global_copy_back_loop_widening_count": copy_back_widenings,
        "direct_table_access_count": len(direct_table_accesses),
        "direct_table_read_count": len(direct_reads),
        "direct_table_write_count": len(direct_writes),
        "direct_table_read_sites": sorted({row["site"] for row in direct_reads}),
        "direct_table_write_sites": sorted({row["site"] for row in direct_writes}),
        "indexed_table_access_candidate_count": len(indexed_table_accesses),
        "indexed_table_read_candidate_count": len(indexed_reads),
        "indexed_table_write_candidate_count": len(indexed_writes),
        "indexed_table_access_candidates": indexed_table_accesses,
        "direct_table_write_sweeps": sweeps,
        "bounded_direct_write_sweeps_exact": sweeps_exact,
        "complete_target_page_direct_writer_census": complete_target_page_direct_writer_census,
        "complete_global_writer_census": False,
        "pointer_alias_trace_complete": cfg.get("pointer_alias_trace_complete") is True,
        "global_census_blockers": blockers,
    }



def _summarize_pointer_page_budget_edge_followups(
        text, parent_slices, target_start=TABLE_START, target_end=TABLE_END,
        pointer_cells=None, pointer_value_pages=None,
        window_bytes=DEFAULT_WINDOW_BYTES, max_states=DEFAULT_MAX_STATES,
        max_seeds=64):
    """Follow one bounded stateful window from each recorded budget-slice edge."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if not isinstance(parent_slices, list):
        raise ValueError("Pointer-page budget parent slices must be a list")
    if (not isinstance(target_start, int) or isinstance(target_start, bool)
            or not isinstance(target_end, int) or isinstance(target_end, bool)
            or target_start < 0 or target_end <= target_start):
        raise ValueError("Pointer-page budget follow-up target range is invalid")
    if (not isinstance(window_bytes, int) or isinstance(window_bytes, bool)
            or window_bytes < 4 or (window_bytes & 3)
            or window_bytes > MAX_BRANCH_SLICE_WINDOW_BYTES):
        raise ValueError("Pointer-page budget follow-up window is invalid")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states <= 0 or max_states > MAX_BRANCH_SLICE_INSTRUCTIONS):
        raise ValueError("Pointer-page budget follow-up state budget is invalid")
    if (not isinstance(max_seeds, int) or isinstance(max_seeds, bool)
            or max_seeds <= 0 or max_seeds > 128):
        raise ValueError("Pointer-page budget follow-up seed budget is invalid")
    pointer_cells = {} if pointer_cells is None else pointer_cells
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")
    pages = (
        {_target_page(target_start)} if pointer_value_pages is None
        else set(pointer_value_pages)
    )
    if any(not isinstance(page, int) or isinstance(page, bool) or page < 0
           or (page & 0xFFF) for page in pages):
        raise ValueError("Pointer-page budget alias pages must be page-aligned")

    seeds = {}
    observed_edge_count = 0
    missing_target_edge_count = 0
    invalid_targets = []
    for parent in parent_slices:
        if (not isinstance(parent, dict)
                or not isinstance(parent.get("source_reference_site"), str)
                or not isinstance(parent.get("target_page"), str)
                or not isinstance(parent.get("slice"), dict)):
            raise ValueError("Malformed pointer-page budget parent slice")
        parent_slice = parent["slice"]
        edge_rows = parent_slice.get("out_of_window_edges")
        if not isinstance(edge_rows, list):
            raise ValueError("Pointer-page budget parent edge list is missing")
        parent_complete = parent_slice.get("bounded_slice_complete") is True
        for edge in edge_rows:
            observed_edge_count += 1
            if (not isinstance(edge, dict) or not isinstance(edge.get("from"), str)
                    or not isinstance(edge.get("kind"), str)
                    or not isinstance(edge.get("branch_sites"), list)
                    or any(not isinstance(site, str) for site in edge["branch_sites"])):
                raise ValueError("Malformed pointer-page budget edge")
            known = _restore_known_state(edge.get("register_state"))
            target_value = edge.get("target")
            if target_value is None:
                missing_target_edge_count += 1
                continue
            if not isinstance(target_value, str):
                raise ValueError("Pointer-page budget edge target must be hexadecimal text")
            try:
                target = int(target_value, 16)
            except ValueError as error:
                raise ValueError("Pointer-page budget edge target is not hexadecimal") from error
            if target < 0 or (target & 3) or target + 4 > len(text):
                invalid_targets.append({
                    "source_reference_site": parent["source_reference_site"],
                    "from": edge["from"], "target": target_value,
                    "reason": "unaligned_or_outside_text",
                })
                continue
            path = tuple(edge["branch_sites"])
            key = (target, _state_signature(known, bool(path)), path)
            source_edge = {
                "parent_reference_site": parent["source_reference_site"],
                "parent_target_page": parent["target_page"],
                "parent_reachable_state_count": parent.get("original_reachable_state_count"),
                "parent_state_budget_exceeded": parent.get("original_state_budget_exceeded"),
                "parent_slice_complete": parent_complete,
                "from": edge["from"], "kind": edge["kind"], "target": target_value,
            }
            if key not in seeds:
                seeds[key] = {
                    "target": target, "known": known,
                    "branch_sites": list(path), "source_edges": [],
                }
            if source_edge not in seeds[key]["source_edges"]:
                seeds[key]["source_edges"].append(source_edge)

    ordered_seeds = sorted(seeds.values(), key=lambda row: (
        row["target"], tuple(row["branch_sites"]),
        tuple((edge["parent_reference_site"], edge["from"], edge["kind"])
              for edge in row["source_edges"]),
    ))
    seed_budget_exceeded = len(ordered_seeds) > max_seeds
    selected_seeds = ordered_seeds[:max_seeds]
    stateful_slices = []
    writes, reads, indexed, aliases, ambiguous, calls, next_edges = (
        [], [], [], [], [], [], []
    )
    for seed in selected_seeds:
        branch_slice = _bounded_branch_state_slice(
            text, seed["target"], seed["known"],
            target_start=target_start, target_end=target_end,
            pointer_cells=pointer_cells, pointer_value_pages=pages,
            window_bytes=window_bytes, max_states=max_states,
        )
        item = {
            "target": _hex(seed["target"]),
            "branch_sites": seed["branch_sites"],
            "source_edges": seed["source_edges"],
            "slice": branch_slice,
        }
        stateful_slices.append(item)
        for row in branch_slice["direct_table_write_candidates"]:
            writes.append({"followup_target": item["target"],
                           "source_edges": item["source_edges"], **row})
        for row in branch_slice["direct_table_read_candidates"]:
            reads.append({"followup_target": item["target"],
                          "source_edges": item["source_edges"], **row})
        for row in branch_slice["indexed_table_access_candidates"]:
            indexed.append({"followup_target": item["target"],
                            "source_edges": item["source_edges"], **row})
        for row in branch_slice["memory_loaded_aliases"]:
            aliases.append({"followup_target": item["target"],
                            "source_edges": item["source_edges"], **row})
        for row in branch_slice["ambiguous_pointer_loads"]:
            ambiguous.append({"followup_target": item["target"],
                              "source_edges": item["source_edges"], **row})
        calls.extend({"followup_target": item["target"], **row}
                     for row in branch_slice["call_barriers"])
        next_edges.extend({"followup_target": item["target"],
                           "source_edges": item["source_edges"], **row}
                          for row in branch_slice["out_of_window_edges"])

    complete_count = sum(
        item["slice"]["bounded_slice_complete"] for item in stateful_slices
    )
    selected_parent_incomplete = {
        edge["parent_reference_site"]
        for item in stateful_slices for edge in item["source_edges"]
        if edge["parent_slice_complete"] is not True
    }
    windows_complete = (
        bool(selected_seeds) and not seed_budget_exceeded
        and not invalid_targets and missing_target_edge_count == 0
        and complete_count == len(stateful_slices)
    )
    paths_exhaustive = (
        windows_complete and not selected_parent_incomplete
        and len(selected_seeds) == len(ordered_seeds)
    )
    return {
        "status": "BOUNDED_POINTER_PAGE_BUDGET_EDGE_FOLLOWUPS_STATIC_ONLY",
        "observed_parent_edge_count": observed_edge_count,
        "unique_seed_count": len(ordered_seeds),
        "selected_seed_count": len(selected_seeds),
        "seed_budget": max_seeds,
        "seed_budget_exceeded": seed_budget_exceeded,
        "missing_target_edge_count": missing_target_edge_count,
        "invalid_target_count": len(invalid_targets),
        "invalid_targets": invalid_targets,
        "selected_parent_incomplete_slice_count": len(selected_parent_incomplete),
        "stateful_slice_count": len(stateful_slices),
        "stateful_slice_complete_count": complete_count,
        "selected_seed_windows_complete": windows_complete,
        "selected_seed_paths_exhaustive": paths_exhaustive,
        "direct_table_write_candidate_count": len(writes),
        "direct_table_write_candidates": writes,
        "direct_table_read_candidate_count": len(reads),
        "direct_table_read_candidates": reads,
        "indexed_table_access_candidate_count": len(indexed),
        "indexed_table_access_candidates": indexed,
        "memory_loaded_alias_count": len(aliases),
        "memory_loaded_aliases": aliases,
        "ambiguous_pointer_load_count": len(ambiguous),
        "ambiguous_pointer_loads": ambiguous,
        "call_barrier_count": len(calls),
        "call_barriers": calls,
        "next_hop_edge_count": len(next_edges),
        "next_hop_edges": next_edges,
        "stateful_slices": stateful_slices,
        "call_targets_followed": False,
        "function_extents_verified": False,
        "runtime_values_verified": False,
    }


def inspect(nso):
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    rows, memory = _read_image(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = rows[0][1]
    bss_size = struct.unpack_from("<I", nso, 60)[0]
    bss_start = rows[2][0] + len(rows[2][1])
    bss_end = bss_start + bss_size
    if not (bss_start <= TABLE_START < TABLE_END <= bss_end):
        raise ValueError("Pinned 64-slot table range is no longer fully inside BSS")

    baseline = scan_address_page(text)
    pointer_cells = collect_static_pointer_cells(rows, memory, _tags(memory))
    pages = {_target_page(TABLE_START)}
    pages.update(cell & ~0xFFF for cell in pointer_cells)
    cfg = scan_address_pages_cfg(text, pages, pointer_cells)
    direct_table_write_footprints = summarize_table_write_footprints(cfg)
    target_page_refs = [
        row for row in cfg["page_references"]
        if row["target_page"] == _hex(_target_page(TABLE_START))
    ]
    target_budget_refs = [
        row for row in target_page_refs if row["state_budget_exceeded"]
    ]
    target_page_budget_disassembly = [
        _bounded_reference_disassembly(text, int(row["site"], 16))
        for row in target_budget_refs
    ]
    pointer_page_budget_refs = [
        row for row in cfg["page_references"]
        if row["target_page"] != _hex(_target_page(TABLE_START))
        and row["state_budget_exceeded"]
    ]
    pointer_page_budget_disassembly = [
        _bounded_reference_disassembly(text, int(row["site"], 16))
        for row in pointer_page_budget_refs
    ]
    target_page_out_of_window_edge_context = _summarize_target_page_out_of_window_edges(
        text, target_page_refs, pointer_cells=pointer_cells,
        pointer_value_pages={_target_page(TABLE_START)},
    )
    target_page_pointer_state_second_hop = _summarize_target_page_pointer_state_second_hop(
        text, target_page_out_of_window_edge_context,
        pointer_cells=pointer_cells,
        pointer_value_pages={_target_page(TABLE_START)},
    )
    target_page_pointer_state_third_hop = _summarize_target_page_pointer_state_second_hop(
        text,
        {"stateful_target_slices": target_page_pointer_state_second_hop["stateful_slices"]},
        pointer_cells=pointer_cells,
        pointer_value_pages={_target_page(TABLE_START)},
        hop_number=3,
    )
    pointer_budget_decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    pointer_budget_decoder.detail = True
    pointer_page_budget_stateful_slices = [
        {
            "source_reference_site": row["site"],
            "target_page": row["target_page"],
            "original_reachable_state_count": row["reachable_state_count"],
            "original_state_budget_exceeded": row["state_budget_exceeded"],
            "state_budget": DEFAULT_MAX_STATES,
            "slice": _bounded_branch_state_slice(
                text, int(row["site"], 16) + 4,
                _reference_adrp_seed_state(text, int(row["site"], 16), pointer_budget_decoder),
                target_start=TABLE_START, target_end=TABLE_END,
                pointer_cells=pointer_cells,
                pointer_value_pages={_target_page(TABLE_START)},
                window_bytes=DEFAULT_WINDOW_BYTES,
                max_states=DEFAULT_MAX_STATES,
            ),
        }
        for row in pointer_page_budget_refs
    ]
    pointer_page_budget_edge_followups = _summarize_pointer_page_budget_edge_followups(
        text, pointer_page_budget_stateful_slices,
        pointer_cells=pointer_cells,
        pointer_value_pages={_target_page(TABLE_START)},
    )
    pointer_page_budget_basic_block_slices = [
        {
            "source_reference_site": row["site"],
            "target_page": row["target_page"],
            "original_reachable_state_count": row["reachable_state_count"],
            "original_state_budget_exceeded": row["state_budget_exceeded"],
            "slice": _bounded_branch_slice(text, int(row["site"], 16)),
        }
        for row in pointer_page_budget_refs
    ]
    pointer_budget_structure_complete = all(
        row["slice"]["bounded_slice_complete"]
        for row in pointer_page_budget_basic_block_slices
    )
    direct_table_write_footprints["target_page_out_of_window_edge_context"] = {
        "edge_count": target_page_out_of_window_edge_context["edge_count"],
        "unique_target_count": target_page_out_of_window_edge_context["unique_target_count"],
        "sliced_target_count": target_page_out_of_window_edge_context["sliced_target_count"],
        "priority_edge_count": target_page_out_of_window_edge_context["priority_edge_count"],
        "priority_targets": target_page_out_of_window_edge_context["priority_targets"],
        "context_complete": target_page_out_of_window_edge_context["context_complete"],
        "edge_state_variant_count": target_page_out_of_window_edge_context["edge_state_variant_count"],
        "state_capture_missing_edge_count": target_page_out_of_window_edge_context["state_capture_missing_edge_count"],
        "stateful_invalid_target_count": target_page_out_of_window_edge_context["stateful_invalid_target_count"],
        "stateful_slice_count": target_page_out_of_window_edge_context["stateful_slice_count"],
        "stateful_slice_complete_count": target_page_out_of_window_edge_context["stateful_slice_complete_count"],
        "stateful_window_slices_complete": target_page_out_of_window_edge_context["stateful_window_slices_complete"],
        "register_state_propagated": target_page_out_of_window_edge_context["register_state_propagated"],
        "stateful_direct_table_write_candidate_count": target_page_out_of_window_edge_context["stateful_direct_table_write_candidate_count"],
        "stateful_direct_table_read_candidate_count": target_page_out_of_window_edge_context["stateful_direct_table_read_candidate_count"],
        "stateful_indexed_table_access_candidate_count": target_page_out_of_window_edge_context["stateful_indexed_table_access_candidate_count"],
        "stateful_memory_loaded_alias_count": target_page_out_of_window_edge_context["stateful_memory_loaded_alias_count"],
        "stateful_call_barrier_count": target_page_out_of_window_edge_context["stateful_call_barrier_count"],
        "stateful_next_hop_edge_count": target_page_out_of_window_edge_context["stateful_next_hop_edge_count"],
        "stateful_trace_is_one_hop_only": True,
    }
    direct_table_write_footprints["out_of_window_edge_direct_table_write_candidates"] = (
        target_page_out_of_window_edge_context["stateful_direct_table_write_candidates"]
    )
    direct_table_write_footprints["target_page_pointer_state_second_hop"] = {
        "pointer_page_state_edge_count": target_page_pointer_state_second_hop["pointer_page_state_edge_count"],
        "unique_seed_count": target_page_pointer_state_second_hop["unique_seed_count"],
        "selected_seed_count": target_page_pointer_state_second_hop["selected_seed_count"],
        "stateful_slice_complete_count": target_page_pointer_state_second_hop["stateful_slice_complete_count"],
        "direct_table_write_candidate_count": target_page_pointer_state_second_hop["direct_table_write_candidate_count"],
        "direct_table_read_candidate_count": target_page_pointer_state_second_hop["direct_table_read_candidate_count"],
        "indexed_table_access_candidate_count": target_page_pointer_state_second_hop["indexed_table_access_candidate_count"],
        "memory_loaded_alias_count": target_page_pointer_state_second_hop["memory_loaded_alias_count"],
        "call_barrier_count": target_page_pointer_state_second_hop["call_barrier_count"],
        "next_hop_edge_count": target_page_pointer_state_second_hop["next_hop_edge_count"],
        "selected_seed_windows_complete": target_page_pointer_state_second_hop["selected_seed_windows_complete"],
        "selected_seed_paths_exhaustive": target_page_pointer_state_second_hop["selected_seed_paths_exhaustive"],
    }
    direct_table_write_footprints["second_hop_direct_table_write_candidates"] = (
        target_page_pointer_state_second_hop["direct_table_write_candidates"]
    )
    direct_table_write_footprints["target_page_pointer_state_third_hop"] = {
        "pointer_page_state_edge_count": target_page_pointer_state_third_hop["pointer_page_state_edge_count"],
        "unique_seed_count": target_page_pointer_state_third_hop["unique_seed_count"],
        "selected_seed_count": target_page_pointer_state_third_hop["selected_seed_count"],
        "selected_parent_incomplete_slice_count": target_page_pointer_state_third_hop["selected_parent_incomplete_slice_count"],
        "stateful_slice_complete_count": target_page_pointer_state_third_hop["stateful_slice_complete_count"],
        "direct_table_write_candidate_count": target_page_pointer_state_third_hop["direct_table_write_candidate_count"],
        "direct_table_read_candidate_count": target_page_pointer_state_third_hop["direct_table_read_candidate_count"],
        "indexed_table_access_candidate_count": target_page_pointer_state_third_hop["indexed_table_access_candidate_count"],
        "call_barrier_count": target_page_pointer_state_third_hop["call_barrier_count"],
        "next_hop_edge_count": target_page_pointer_state_third_hop["next_hop_edge_count"],
        "selected_seed_windows_complete": target_page_pointer_state_third_hop["selected_seed_windows_complete"],
        "selected_seed_paths_exhaustive": target_page_pointer_state_third_hop["selected_seed_paths_exhaustive"],
    }
    direct_table_write_footprints["third_hop_direct_table_write_candidates"] = (
        target_page_pointer_state_third_hop["direct_table_write_candidates"]
    )
    direct_table_write_footprints["pointer_page_budget_structure_slices"] = {
        "reference_count": len(pointer_page_budget_basic_block_slices),
        "bounded_slices_complete": pointer_budget_structure_complete,
        "original_state_budget_exhaustion_resolved": False,
        "register_state_propagated": False,
        "stateful_followup_slice_count": len(pointer_page_budget_stateful_slices),
        "stateful_followup_state_budget": DEFAULT_MAX_STATES,
        "stateful_followup_slice_complete_count": sum(
            row["slice"]["bounded_slice_complete"] for row in pointer_page_budget_stateful_slices
        ),
        "stateful_followup_direct_table_write_candidate_count": sum(
            len(row["slice"]["direct_table_write_candidates"])
            for row in pointer_page_budget_stateful_slices
        ),
        "stateful_followup_memory_loaded_alias_count": sum(
            len(row["slice"]["memory_loaded_aliases"])
            for row in pointer_page_budget_stateful_slices
        ),
    }
    direct_table_write_footprints["pointer_page_budget_edge_followups"] = {
        "observed_parent_edge_count": pointer_page_budget_edge_followups["observed_parent_edge_count"],
        "unique_seed_count": pointer_page_budget_edge_followups["unique_seed_count"],
        "selected_seed_count": pointer_page_budget_edge_followups["selected_seed_count"],
        "selected_parent_incomplete_slice_count": pointer_page_budget_edge_followups["selected_parent_incomplete_slice_count"],
        "stateful_slice_complete_count": pointer_page_budget_edge_followups["stateful_slice_complete_count"],
        "direct_table_write_candidate_count": pointer_page_budget_edge_followups["direct_table_write_candidate_count"],
        "direct_table_read_candidate_count": pointer_page_budget_edge_followups["direct_table_read_candidate_count"],
        "indexed_table_access_candidate_count": pointer_page_budget_edge_followups["indexed_table_access_candidate_count"],
        "memory_loaded_alias_count": pointer_page_budget_edge_followups["memory_loaded_alias_count"],
        "call_barrier_count": pointer_page_budget_edge_followups["call_barrier_count"],
        "next_hop_edge_count": pointer_page_budget_edge_followups["next_hop_edge_count"],
        "selected_seed_windows_complete": pointer_page_budget_edge_followups["selected_seed_windows_complete"],
        "selected_seed_paths_exhaustive": pointer_page_budget_edge_followups["selected_seed_paths_exhaustive"],
    }
    if not target_page_out_of_window_edge_context["context_complete"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_out_of_window_edge_context_incomplete"
        )
    if not pointer_budget_structure_complete:
        direct_table_write_footprints["global_census_blockers"].append(
            "pointer_page_budget_structure_slices_incomplete"
        )
    direct_table_write_footprints["global_census_blockers"] = [
        blocker for blocker in direct_table_write_footprints["global_census_blockers"]
        if blocker != "target_page_out_of_window_edges_not_register_traced"
    ]
    if (target_page_out_of_window_edge_context["stateful_next_hop_edge_count"]
            or not target_page_out_of_window_edge_context["stateful_window_slices_complete"]):
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_out_of_window_edge_chains_remain_after_one_bounded_hop"
        )
    if target_page_out_of_window_edge_context["state_capture_missing_edge_count"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_out_of_window_edge_register_state_missing"
        )
    direct_table_write_footprints["global_census_blockers"].append(
        "pointer_page_budget_followups_are_bounded_two_windows_only"
    )
    if (pointer_page_budget_edge_followups["next_hop_edge_count"]
            or not pointer_page_budget_edge_followups["selected_seed_windows_complete"]):
        direct_table_write_footprints["global_census_blockers"].append(
            "pointer_page_budget_followup_edges_remain"
        )
    if not pointer_page_budget_edge_followups["selected_seed_paths_exhaustive"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "pointer_page_state_budget_not_resolved_by_followups"
        )
    if not target_page_pointer_state_second_hop["selected_seed_paths_exhaustive"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_pointer_state_second_hop_not_exhaustive"
        )
    if target_page_pointer_state_second_hop["next_hop_edge_count"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_pointer_state_second_hop_edges_remain"
        )
    if not target_page_pointer_state_third_hop["selected_seed_paths_exhaustive"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_pointer_state_third_hop_not_exhaustive"
        )
    if target_page_pointer_state_third_hop["next_hop_edge_count"]:
        direct_table_write_footprints["global_census_blockers"].append(
            "target_page_pointer_state_third_hop_edges_remain"
        )
    target_page_counted_loops = []
    target_page_counted_loop_disassembly = []
    for row in target_page_refs:
        if not row["loop_widening"]["applied"]:
            continue
        target_page_counted_loops.append(
            _summarize_counted_slot_loop(text, int(row["site"], 16))
        )
        target_page_counted_loop_disassembly.append(
            _bounded_reference_disassembly(text, int(row["site"], 16))
        )

    def access_key(row):
        return (
            row["site"], row.get("operand_index", 1 if "base_plus_displacement" in row else None), row["direction"],
            row.get("effective_address", row.get("base_plus_displacement")),
            row.get("width_bytes"),
        )

    cfg_keys = {
        access_key(row)
        for row in cfg["direct_accesses"] + cfg["indexed_access_candidates"]
    }
    baseline_keys = {
        access_key(row)
        for row in baseline["direct_accesses"] + baseline["indexed_access_candidates"]
    }
    missing_baseline = sorted(baseline_keys - cfg_keys, key=repr)
    if missing_baseline:
        raise ValueError("CFG scan lost a previously verified linear table witness")

    return {
        "status": "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY",
        "original_main_sha256": digest,
        "table": {
            "base": _hex(TABLE_START),
            "end_exclusive": _hex(TABLE_END),
            "slot_count": (TABLE_END - TABLE_START) // 8,
            "slot_stride_bytes": 8,
            "bss_start": _hex(bss_start),
            "bss_end": _hex(bss_end),
            "runtime_slot_values_verified": False,
        },
        "linear_baseline": {
            "page_reference_count": baseline["page_reference_count"],
            "direct_access_count": len(baseline["direct_accesses"]),
            "indexed_access_count": len(baseline["indexed_access_candidates"]),
            "all_baseline_witnesses_preserved": True,
        },
        "static_pointer_cells": _pointer_cell_report(pointer_cells),
        "target_page_budget_reference_disassembly": target_page_budget_disassembly,
        "pointer_page_budget_reference_disassembly": pointer_page_budget_disassembly,
        "pointer_page_budget_basic_block_slices": pointer_page_budget_basic_block_slices,
        "pointer_page_budget_stateful_slices": pointer_page_budget_stateful_slices,
        "pointer_page_budget_edge_followups": pointer_page_budget_edge_followups,
        "target_page_out_of_window_edge_context": target_page_out_of_window_edge_context,
        "target_page_pointer_state_second_hop": target_page_pointer_state_second_hop,
        "target_page_pointer_state_third_hop": target_page_pointer_state_third_hop,
        "pointer_page_sampling": cfg["pages_sampled"],
        "target_page_counted_loop_disassembly": target_page_counted_loop_disassembly,
        "target_page_counted_slot_loops": target_page_counted_loops,
        "direct_table_write_footprints": direct_table_write_footprints,
        "branch_cfg_scan": cfg,
        "analysis_scope": {
            "all_aligned_adrp_words_for_selected_pages_scanned": True,
            "conditional_and_unconditional_in_window_edges_followed": True,
            "out_of_window_edges_recorded_not_followed": True,
            "target_page_out_of_window_edge_context_sliced": True,
            "target_page_edge_context_register_state_propagated": (
                target_page_out_of_window_edge_context["register_state_propagated"]
            ),
            "target_page_edge_state_propagation_bounded_one_hop": True,
            "target_page_pointer_state_second_hop_followup_sliced": True,
            "target_page_pointer_state_second_hop_seeded_only_from_known_table_page_registers": True,
            "target_page_pointer_state_second_hop_bounded_one_window": True,
            "target_page_pointer_state_second_hop_paths_exhaustive": (
                target_page_pointer_state_second_hop["selected_seed_paths_exhaustive"]
            ),
            "target_page_pointer_state_third_hop_followup_sliced": True,
            "target_page_pointer_state_third_hop_seeded_only_from_known_table_page_registers": True,
            "target_page_pointer_state_third_hop_bounded_one_window": True,
            "target_page_pointer_state_third_hop_paths_exhaustive": (
                target_page_pointer_state_third_hop["selected_seed_paths_exhaustive"]
            ),
            "pointer_page_budget_references_basic_block_sliced": True,
            "pointer_page_budget_stateful_followups_sliced": (
                len(pointer_page_budget_stateful_slices) == len(pointer_page_budget_refs)
            ),
            "pointer_page_budget_state_propagated": any(
                row["slice"]["register_state_propagated"]
                for row in pointer_page_budget_stateful_slices
            ),
            "pointer_page_budget_edge_followups_sliced": True,
            "pointer_page_budget_edge_followups_bounded_one_additional_window": True,
            "pointer_page_budget_edge_followups_paths_exhaustive": (
                pointer_page_budget_edge_followups["selected_seed_paths_exhaustive"]
            ),
            "pointer_page_budget_callsite_address_state_captured": True,
            "pointer_page_state_budget_resolved": False,
            "direct_and_authenticated_calls_are_clobber_barriers": True,
            "non_text_file_backed_8_byte_pointer_literals_scanned": True,
            "executable_text_segment_literal_words_scanned": False,
            "R_AARCH64_RELATIVE_pointer_addends_scanned": True,
            "single_level_static_pointer_loads_traced": True,
            "exact_counted_loop_induction_widening": True,
            "unknown_bound_self_add_backedge_widening": True,
            "pointer_page_reference_selection": (
                "ALL_CANDIDATES" if not cfg["pages_sampled"] and not cfg["pages_skipped"]
                else "EVENLY_SPACED_BY_PC_INDEX"
            ),
            "pointer_page_sampling_is_exhaustive": (
                not cfg["pages_sampled"] and not cfg["pages_skipped"]
            ),
            "all_candidate_references_selected": (
                len(cfg["page_references"]) == cfg["candidate_reference_count"]
                and not cfg["pages_sampled"] and not cfg["pages_skipped"]
            ),
            "bounded_window_traces_complete": cfg["bounded_in_window_cfg_complete"],
            "indirect_callback_counter_preservation_assumed": False,
            "bss_or_heap_pointer_cells_without_relocations_scanned": False,
            "dynamic_pointer_values_resolved": False,
            "complete_branch_path_writer_census": False,
            "function_extents_or_object_types_inferred": False,
        },
        "limits": {
            "producer_identity_verified": False,
            "complete_branch_path_writer_census_verified": False,
            "complete_pointer_alias_census_verified": False,
            "runtime_table_values_verified": False,
            "br_x2_target_resolved": False,
            "callback_identity_verified": False,
            "destructor_identity_verified": False,
            "object_type_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_behavior_verified": False,
            "rollback_unbind_verified": False,
            "native_consumer_abi_verified": False,
            "archive_precedence_verified": False,
            "native_hook_added": False,
            "gameplay_verified": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_table_cfg.py")
