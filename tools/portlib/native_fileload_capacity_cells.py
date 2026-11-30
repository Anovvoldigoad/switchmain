"""Read-only census of the FileLoad registration helper's relocated base/limit cells.

The report separates exact RELA addends from runtime pointer values. It never
assumes that the Switch loader applied relocations or that later writers do not
exist outside the bounded direct-reference scan.
"""
import hashlib
import json

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_registration_lifecycle import (
    _regions,
    inspect as inspect_registration_lifecycle,
)
from .native_fileload_table_cfg import (
    collect_static_pointer_cells,
    scan_address_pages_cfg,
)
from .native_fileload_x22_source_cell import probe_cell
from .native_fileopen_import import _read_image, _tags

BASE_CELL = 0x2143460
LIMIT_CELL = 0x2143468
CELL_PAGE = 0x2143000
CELL_END = LIMIT_CELL + 8
EXPECTED_RELOCATION_ADDEND = 0x2161230
EXPECTED_HELPER_READS = {"0x2a4", "0x2b4"}
WINDOW_BYTES = 0x100
MAX_STATES = 256
MAX_REFERENCES = 65536
MAX_REFERENCES_PER_PAGE = 50000


def one_relative_addend(cell):
    if not isinstance(cell, dict):
        raise ValueError("Relocation cell evidence must be a dictionary")
    rows = cell.get("relocations")
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("Expected exactly one relocation for each pointer cell")
    row = rows[0]
    if (not isinstance(row, dict)
            or row.get("type_name") != "R_AARCH64_RELATIVE"
            or row.get("symbol_index") != 0):
        raise ValueError("Pointer cell must have one symbol-free RELATIVE relocation")
    addend = row.get("addend")
    if (not isinstance(addend, int) or isinstance(addend, bool)
            or not 0 <= addend <= 0xFFFFFFFFFFFFFFFF):
        raise ValueError("RELATIVE relocation addend is outside unsigned 64-bit range")
    return addend


def selected_pointer_pages(pointer_cells, target_page=CELL_PAGE):
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer-cell map must be a dictionary")
    if (not isinstance(target_page, int) or isinstance(target_page, bool)
            or target_page < 0 or (target_page & 0xFFF)):
        raise ValueError("Target page must be an aligned non-negative address")
    pages = {target_page}
    for cell, rows in pointer_cells.items():
        if (not isinstance(cell, int) or isinstance(cell, bool)
                or cell < 0 or (cell & 7)
                or not isinstance(rows, list) or not rows):
            raise ValueError("Malformed static pointer-cell entry")
        pages.add(cell & ~0xFFF)
    if len(pages) > 64:
        raise ValueError("Pointer-cell alias pages exceed the exact scan limit")
    return sorted(pages)


def summarize_writer_scan(scan):
    if not isinstance(scan, dict):
        raise ValueError("Pointer-cell scan must be a dictionary")
    direct = scan.get("direct_accesses")
    indexed = scan.get("indexed_access_candidates")
    aliases = scan.get("memory_loaded_aliases")
    branch_writes = scan.get("branch_path_table_writes")
    if any(not isinstance(value, list)
           for value in (direct, indexed, aliases, branch_writes)):
        raise ValueError("Pointer-cell scan access rows are missing")
    for row in direct + indexed + branch_writes:
        if not isinstance(row, dict) or row.get("direction") not in {"read", "write"}:
            raise ValueError("Malformed pointer-cell access row")
    direct_writes = [row for row in direct if row["direction"] == "write"]
    indexed_writes = [row for row in indexed if row["direction"] == "write"]
    calls = scan.get("call_barriers")
    outside = scan.get("out_of_window_edges")
    ambiguous = scan.get("ambiguous_pointer_loads")
    skipped = scan.get("pages_skipped")
    sampled = scan.get("pages_sampled")
    undecodable = scan.get("undecodable_words")
    if any(not isinstance(value, list)
           for value in (calls, outside, ambiguous, skipped, sampled, undecodable)):
        raise ValueError("Pointer-cell scan completeness metadata is malformed")
    complete = (
        scan.get("target_page_cfg_complete") is True
        and scan.get("pointer_alias_trace_complete") is True
        and scan.get("bounded_in_window_cfg_complete") is True
        and scan.get("branch_path_witnesses_exhaustive") is True
        and scan.get("state_budget_exceeded") is False
        and not skipped and not sampled and not undecodable
        and not calls and not outside and not ambiguous and not indexed_writes
    )
    no_writes = not direct_writes and not indexed_writes
    return {
        "direct_access_count": len(direct),
        "direct_read_count": sum(row["direction"] == "read" for row in direct),
        "direct_write_count": len(direct_writes),
        "direct_write_sites": sorted(
            {row.get("site") for row in direct_writes if isinstance(row.get("site"), str)}
        ),
        "indexed_candidate_count": len(indexed),
        "indexed_write_candidate_count": len(indexed_writes),
        "indexed_write_candidate_sites": sorted(
            {row.get("site") for row in indexed_writes if isinstance(row.get("site"), str)}
        ),
        "memory_loaded_alias_count": len(aliases),
        "branch_path_write_count": len(branch_writes),
        "ambiguous_pointer_load_count": len(ambiguous),
        "call_barrier_count": len(calls),
        "out_of_window_edge_count": len(outside),
        "skipped_page_count": len(skipped),
        "sampled_page_count": len(sampled),
        "undecodable_word_count": len(undecodable),
        "target_page_cfg_complete": scan.get("target_page_cfg_complete") is True,
        "pointer_alias_trace_complete": scan.get("pointer_alias_trace_complete") is True,
        "bounded_in_window_cfg_complete": scan.get("bounded_in_window_cfg_complete") is True,
        "branch_path_witnesses_exhaustive": scan.get("branch_path_witnesses_exhaustive") is True,
        "bounded_writer_census_complete": complete,
        "no_write_in_observed_bounded_scan": no_writes,
        "no_write_proof_within_complete_bounded_scan": complete and no_writes,
        "complete_global_writer_census": False,
        "runtime_cell_mutation_excluded": False,
    }


def _cell_report(evidence):
    return {
        "address": evidence["address"],
        "region": evidence["region"],
        "raw_u64": evidence["raw_u64"],
        "relocation_status": evidence["relocation_status"],
        "relocations": evidence["relocations"],
    }


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw = bytes(nso)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")

    lifecycle = inspect_registration_lifecycle(raw)
    capacity = lifecycle["registration_helper"]["record_layout"]["capacity_protocol"]
    rows, memory = _read_image(raw)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO segment layout changed")
    text = rows[0][1]
    tags = _tags(memory)
    regions = _regions(raw, rows)

    base = probe_cell(memory, tags, BASE_CELL, regions)
    limit = probe_cell(memory, tags, LIMIT_CELL, regions)
    if base.get("address") != hex(BASE_CELL) or limit.get("address") != hex(LIMIT_CELL):
        raise ValueError("Base/limit pointer-cell addresses changed")
    if base.get("region") != "data" or limit.get("region") != "data":
        raise ValueError("Base/limit pointer cells are no longer file-backed data cells")
    base_addend = one_relative_addend(base)
    limit_addend = one_relative_addend(limit)
    if base_addend != EXPECTED_RELOCATION_ADDEND:
        raise ValueError("Base pointer-cell RELATIVE addend changed")
    if limit_addend != EXPECTED_RELOCATION_ADDEND:
        raise ValueError("Limit pointer-cell RELATIVE addend changed")
    if capacity.get("base_relocation_addend") != hex(base_addend):
        raise ValueError("Lifecycle base relocation does not match independent cell probe")
    if capacity.get("limit_relocation_addend") != hex(limit_addend):
        raise ValueError("Lifecycle limit relocation does not match independent cell probe")

    pointer_cells = collect_static_pointer_cells(
        rows, memory, tags,
        target_start=CELL_PAGE,
        target_end=CELL_PAGE + 0x1000,
    )
    pages = selected_pointer_pages(pointer_cells)
    scan = scan_address_pages_cfg(
        text,
        pages,
        pointer_cells,
        target_start=BASE_CELL,
        target_end=CELL_END,
        window_bytes=WINDOW_BYTES,
        max_states=MAX_STATES,
        max_references=MAX_REFERENCES,
        max_references_per_page=MAX_REFERENCES_PER_PAGE,
        pointer_value_pages=pages,
    )
    summary = summarize_writer_scan(scan)
    direct_read_sites = {
        row["site"] for row in scan["direct_accesses"]
        if row.get("direction") == "read" and isinstance(row.get("site"), str)
    }
    if not EXPECTED_HELPER_READS.issubset(direct_read_sites):
        raise ValueError("Exact helper base/limit reads are missing from the reference scan")

    canonical_scan = json.dumps(
        scan, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    same_addend = base_addend == limit_addend
    return {
        "status": "PINNED_FILELOAD_CAPACITY_CELL_WRITER_SCAN_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(raw),
        "cells": {
            "base": _cell_report(base),
            "limit": _cell_report(limit),
            "same_relative_addend": same_addend,
            "expected_relative_addend": hex(EXPECTED_RELOCATION_ADDEND),
            "runtime_pointer_values_verified": False,
        },
        "helper_capacity": {
            "call_site": "0x116b810",
            "helper": "0x290",
            "record_stride_bytes": 24,
            "capacity_formula": "signed_trunc_toward_zero((limit_pointer - base_pointer) / 24)",
            "capacity_from_equal_link_time_addends": 0 if same_addend else None,
            "preflight_branch_site": capacity["preflight_guard"]["branch_site"],
            "preflight_condition": capacity["preflight_guard"]["condition"],
            "preflight_target": capacity["preflight_guard"]["target"],
            "if_relative_relocations_apply_same_load_bias": {
                "base_pointer_equals_limit_pointer": same_addend,
                "capacity": 0 if same_addend else None,
                "preflight_taken_for_every_unsigned_counter": same_addend,
                "atomic_reservation_reached": False if same_addend else None,
                "record_stores_reached": False if same_addend else None,
            },
            "loader_semantics_verified": False,
            "runtime_cell_mutation_excluded": False,
        },
        "writer_scan": {
            "target_range": [hex(BASE_CELL), hex(CELL_END)],
            "target_page": hex(CELL_PAGE),
            "selected_pages": [hex(page) for page in pages],
            "static_pointer_cell_count": len(pointer_cells),
            "summary": summary,
            "helper_direct_read_sites": sorted(EXPECTED_HELPER_READS),
            "direct_accesses": scan["direct_accesses"],
            "indexed_access_candidates": scan["indexed_access_candidates"],
            "memory_loaded_aliases": scan["memory_loaded_aliases"],
            "ambiguous_pointer_loads": scan["ambiguous_pointer_loads"],
            "branch_path_table_writes": scan["branch_path_table_writes"],
            "call_barriers": scan["call_barriers"],
            "out_of_window_edges": scan["out_of_window_edges"],
            "pages_skipped": scan["pages_skipped"],
            "pages_sampled": scan["pages_sampled"],
            "undecodable_words": scan["undecodable_words"],
            "scan_sha256": hashlib.sha256(canonical_scan).hexdigest(),
            "complete_global_writer_census": False,
        },
        "x19_alias_reduction": {
            "caller_callee_call_site": "0x116b810",
            "saved_register": "x19",
            "saved_slot": "SP+0x18",
            "helper_store_sites": ["0x304", "0x308"],
            "helper_store_base": "x9 = base_pointer + reserved_index * 24",
            "conditional_no_store_if_equal_runtime_pointers": same_addend,
            "runtime_equal_pointer_proven": False,
            "unconditional_x19_preservation_proven": False,
        },
        "limits": {
            "native_consumer_abi_verified": False,
            "runtime_pointer_values_verified": False,
            "loader_semantics_verified": False,
            "complete_global_writer_census": False,
            "runtime_cell_mutation_excluded": False,
            "x19_preservation_unconditional": False,
            "callback_identity_or_invocation_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "native_hook_added": False,
            "original_main_modified": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_capacity_cells.py")
