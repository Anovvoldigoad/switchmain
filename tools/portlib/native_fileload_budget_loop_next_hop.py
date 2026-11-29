"""Continue the three exact-main FileLoad budget loops by tracing every edge state.

Read-only AArch64 provenance only. Parent loops remain incomplete and all
consumer/runtime/lifecycle claims stay false.
"""
import hashlib
import json
import struct
from collections import Counter

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_next_hop import (
    PARENT_REPORT_BYTES,
    PARENT_REPORT_SHA256,
    build_pointer_cells,
)
from .native_fileload_table_cfg import (
    TABLE_END,
    TABLE_START,
    _read_image,
    _summarize_pointer_page_budget_edge_followups,
)

ORIGINAL_MAIN_BYTES = 27701509
BUDGET_REPORT_BYTES = 2129014
BUDGET_REPORT_SHA256 = "d27307d85cb0654aae6f4c62f0b6fef5d1fc5c012dfb8dd9e8573e82dc0b0de1"
EXPECTED_POINTER_PAGE = 0x2143000
EXPECTED_REFERENCE_EDGE_COUNTS = {
    "0xab42e8": 3,
    "0xc14000": 153,
    "0xcd6574": 187,
}
EXPECTED_REFERENCE_TARGET_COUNTS = {
    "0xab42e8": {"0xab43ec": 3},
    "0xc14000": {"0xc14128": 152, "0xc142a0": 1},
    "0xcd6574": {"0xcd6684": 92, "0xcd66a0": 95},
}
MAX_SEEDS_PER_BATCH = 128
DEFAULT_WINDOW_BYTES = 0x100
DEFAULT_MAX_STATES = 256


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be hexadecimal text")
    try:
        result = int(value, 16)
    except ValueError as error:
        raise ValueError(label + " is not valid hexadecimal text") from error
    if result < 0:
        raise ValueError(label + " must be non-negative")
    return result


def _edge_signature(edge):
    target = _parse_hex(edge.get("target"), "Budget edge target")
    state = edge.get("register_state")
    path = edge.get("branch_sites")
    if not isinstance(state, dict) or not isinstance(path, list):
        raise ValueError("Budget edge state/path is malformed")
    if any(not isinstance(site, str) for site in path):
        raise ValueError("Budget edge branch path is malformed")
    return (
        target,
        json.dumps(state, sort_keys=True, separators=(",", ":")),
        tuple(path),
    )


def _validate_parent_slices(text, parent_slices):
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must be bytes-like")
    if not isinstance(parent_slices, list) or not parent_slices:
        raise ValueError("Budget-loop parent slices must be a non-empty list")
    observed = 0
    signatures = set()
    parent_sites = set()
    for parent in parent_slices:
        if (not isinstance(parent, dict)
                or not isinstance(parent.get("source_reference_site"), str)
                or not isinstance(parent.get("target_page"), str)
                or not isinstance(parent.get("slice"), dict)):
            raise ValueError("Budget-loop parent slice is malformed")
        site = _parse_hex(parent["source_reference_site"], "Parent reference site")
        page = _parse_hex(parent["target_page"], "Parent pointer page")
        if site & 3 or page != EXPECTED_POINTER_PAGE:
            raise ValueError("Budget-loop parent reference/page differs from the pin")
        if parent["slice"].get("bounded_slice_complete") is not False:
            raise ValueError("Incomplete parent loop must remain explicitly incomplete")
        edges = parent["slice"].get("out_of_window_edges")
        if not isinstance(edges, list):
            raise ValueError("Budget-loop parent edge inventory is missing")
        parent_sites.add(parent["source_reference_site"])
        for edge in edges:
            if (not isinstance(edge, dict)
                    or not isinstance(edge.get("from"), str)
                    or not isinstance(edge.get("kind"), str)):
                raise ValueError("Budget-loop edge is malformed")
            source = _parse_hex(edge["from"], "Budget edge source")
            target = _parse_hex(edge.get("target"), "Budget edge target")
            if source & 3 or source + 4 > len(text):
                raise ValueError("Budget edge source is outside aligned text")
            if target & 3 or target + 4 > len(text):
                raise ValueError("Budget edge target is outside aligned text")
            if not isinstance(edge.get("register_state"), dict):
                raise ValueError("Budget edge register state is missing")
            path = edge.get("branch_sites")
            if (not isinstance(path, list)
                    or any(not isinstance(item, str) for item in path)):
                raise ValueError("Budget edge branch path is malformed")
            for item in path:
                branch_site = _parse_hex(item, "Budget branch site")
                if branch_site & 3 or branch_site + 4 > len(text):
                    raise ValueError("Budget branch site is outside aligned text")
            signatures.add(_edge_signature(edge))
            observed += 1
    if (len(parent_sites) != len(parent_slices)
            or not parent_sites.issubset(set(EXPECTED_REFERENCE_EDGE_COUNTS))):
        raise ValueError("Budget-loop parent reference inventory is malformed")
    return observed, len(signatures)


def trace_parent_slices(text, parent_slices, pointer_cells,
                        window_bytes=DEFAULT_WINDOW_BYTES,
                        max_states=DEFAULT_MAX_STATES,
                        max_seeds=MAX_SEEDS_PER_BATCH):
    """Trace every edge-state seed in bounded batches of at most 128."""
    if (not isinstance(window_bytes, int) or isinstance(window_bytes, bool)
            or window_bytes != DEFAULT_WINDOW_BYTES):
        raise ValueError("Budget-loop child window must remain exactly 0x100 bytes")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states != DEFAULT_MAX_STATES):
        raise ValueError("Budget-loop child state budget must remain exactly 256")
    if (not isinstance(max_seeds, int) or isinstance(max_seeds, bool)
            or max_seeds <= 0 or max_seeds > MAX_SEEDS_PER_BATCH):
        raise ValueError("Budget-loop batch seed budget is invalid")
    if not isinstance(pointer_cells, dict) or len(pointer_cells) != 214:
        raise ValueError("Pinned 214-cell pointer inventory is required")

    observed_edges, unique_signatures = _validate_parent_slices(text, parent_slices)
    all_slices = []
    invalid_target_count = 0
    missing_target_edge_count = 0
    seed_budget_exceeded = False

    for parent in parent_slices:
        edges = parent["slice"]["out_of_window_edges"]
        for start in range(0, len(edges), max_seeds):
            chunk = edges[start:start + max_seeds]
            chunk_parent = dict(parent)
            chunk_parent["slice"] = dict(parent["slice"])
            chunk_parent["slice"]["out_of_window_edges"] = chunk
            child = _summarize_pointer_page_budget_edge_followups(
                text,
                [chunk_parent],
                target_start=TABLE_START,
                target_end=TABLE_END,
                pointer_cells=pointer_cells,
                pointer_value_pages={TABLE_START & ~0xFFF},
                window_bytes=window_bytes,
                max_states=max_states,
                max_seeds=max_seeds,
            )
            if child["observed_parent_edge_count"] != len(chunk):
                raise ValueError("A bounded batch did not consume every parent edge")
            if child["seed_budget_exceeded"]:
                seed_budget_exceeded = True
                raise ValueError("A bounded batch exceeded its 128-seed cap")
            if child["missing_target_edge_count"] != 0:
                missing_target_edge_count += child["missing_target_edge_count"]
                raise ValueError("A parent edge has no concrete target")
            invalid_target_count += child["invalid_target_count"]
            if child["invalid_target_count"]:
                raise ValueError("A parent edge target failed aligned text bounds")
            if child["selected_seed_count"] != child["unique_seed_count"]:
                raise ValueError("A bounded batch omitted one or more unique seeds")
            if child["stateful_slice_count"] != child["unique_seed_count"]:
                raise ValueError("A bounded batch did not produce every selected slice")
            all_slices.extend(child["stateful_slices"])

    if len(all_slices) != unique_signatures:
        raise ValueError("Cross-batch state/path signature accounting changed")

    writes = []
    reads = []
    indexed = []
    aliases = []
    ambiguous = []
    calls = []
    next_edges = []
    for item in all_slices:
        result = item["slice"]
        lineage = item["source_edges"]
        writes.extend({"followup_target": item["target"], "source_edges": lineage, **row}
                      for row in result["direct_table_write_candidates"])
        reads.extend({"followup_target": item["target"], "source_edges": lineage, **row}
                     for row in result["direct_table_read_candidates"])
        indexed.extend({"followup_target": item["target"], "source_edges": lineage, **row}
                       for row in result["indexed_table_access_candidates"])
        aliases.extend({"followup_target": item["target"], "source_edges": lineage, **row}
                       for row in result["memory_loaded_aliases"])
        ambiguous.extend({"followup_target": item["target"], "source_edges": lineage, **row}
                         for row in result["ambiguous_pointer_loads"])
        calls.extend({"followup_target": item["target"], **row}
                     for row in result["call_barriers"])
        next_edges.extend({"followup_target": item["target"], "source_edges": lineage, **row}
                          for row in result["out_of_window_edges"])

    complete_count = sum(item["slice"]["bounded_slice_complete"] for item in all_slices)
    budget_exhausted_count = sum(
        item["slice"]["instruction_budget_exceeded"] for item in all_slices
    )
    incomplete_parent_sites = sorted({
        edge["parent_reference_site"]
        for item in all_slices for edge in item["source_edges"]
        if edge["parent_slice_complete"] is not True
    })
    target_counts = dict(sorted(Counter(edge["target"] for edge in next_edges).items()))
    summary = {
        "parent_edge_count": observed_edges,
        "unique_target_state_path_signature_count": unique_signatures,
        "duplicate_signature_count": observed_edges - unique_signatures,
        "selected_seed_count": len(all_slices),
        "stateful_slice_count": len(all_slices),
        "complete_window_count": complete_count,
        "incomplete_window_count": len(all_slices) - complete_count,
        "budget_exhausted_window_count": budget_exhausted_count,
        "invalid_target_count": invalid_target_count,
        "missing_target_edge_count": missing_target_edge_count,
        "seed_budget_exceeded": seed_budget_exceeded,
        "direct_table_write_candidate_count": len(writes),
        "direct_table_read_candidate_count": len(reads),
        "indexed_table_access_candidate_count": len(indexed),
        "memory_loaded_alias_count": len(aliases),
        "ambiguous_pointer_load_count": len(ambiguous),
        "call_barrier_count": len(calls),
        "next_hop_edge_count": len(next_edges),
        "next_hop_target_counts": target_counts,
        "selected_parent_incomplete_reference_sites": incomplete_parent_sites,
        "selected_seed_paths_exhaustive": False,
    }
    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_NEXT_HOP_STATIC_ONLY",
        "summary": summary,
        "stateful_slices": all_slices,
        "direct_table_write_candidates": writes,
        "direct_table_read_candidates": reads,
        "indexed_table_access_candidates": indexed,
        "memory_loaded_aliases": aliases,
        "ambiguous_pointer_loads": ambiguous,
        "call_barriers": calls,
        "next_hop_edges": next_edges,
        "call_targets_followed": False,
        "function_extents_verified": False,
        "runtime_values_verified": False,
        "parent_loop_paths_exhaustive": False,
    }


def _load_exact_json(raw, expected_bytes, expected_sha256, label):
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ValueError(label + " must be bytes-like")
    data = bytes(raw)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != expected_bytes or digest != expected_sha256:
        raise ValueError(label + " SHA256/size mismatch")
    try:
        return json.loads(data), digest
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(label + " is not valid JSON") from error


def inspect(nso, budget_report_bytes, parent_table_report_bytes):
    """Authenticate both parent reports, then trace all 343 exact-main edge states."""
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(nso)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != ORIGINAL_MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    budget_report, budget_digest = _load_exact_json(
        budget_report_bytes, BUDGET_REPORT_BYTES, BUDGET_REPORT_SHA256,
        "Pinned budget-loop report",
    )
    if (not isinstance(budget_report, dict)
            or budget_report.get("status") != "PINNED_FILELOAD_BUDGET_LOOP_RESUME_STATIC_ONLY"
            or budget_report.get("original_main_sha256") != MAIN_SHA256
            or budget_report.get("original_main_bytes") != ORIGINAL_MAIN_BYTES
            or budget_report.get("parent_report_sha256") != PARENT_REPORT_SHA256
            or budget_report.get("parent_report_bytes") != PARENT_REPORT_BYTES):
        raise ValueError("Budget-loop report is not bound to the pinned parent/main")

    parent_report, parent_digest = _load_exact_json(
        parent_table_report_bytes, PARENT_REPORT_BYTES, PARENT_REPORT_SHA256,
        "Pinned table-CFG parent report",
    )
    if (not isinstance(parent_report, dict)
            or parent_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or parent_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Table-CFG parent report is not bound to the pinned main")

    summary = budget_report.get("summary")
    if (not isinstance(summary, dict)
            or summary.get("loop_count") != 3
            or summary.get("complete_loop_count") != 0
            or summary.get("budget_exhausted_loop_count") != 3
            or summary.get("total_resumed_states") != 12288
            or summary.get("out_of_window_edge_count") != 343
            or summary.get("direct_table_write_candidate_count") != 0
            or summary.get("direct_table_read_candidate_count") != 0
            or summary.get("indexed_table_access_candidate_count") != 0):
        raise ValueError("Pinned three-loop budget result changed")

    loops = budget_report.get("loops")
    if not isinstance(loops, list) or len(loops) != 3:
        raise ValueError("Pinned three-loop inventory is missing")
    by_site = {}
    parent_slices = []
    for row in loops:
        if not isinstance(row, dict) or not isinstance(row.get("source_reference_site"), str):
            raise ValueError("Budget-loop row is malformed")
        site = row["source_reference_site"]
        if site in by_site:
            raise ValueError("Duplicate budget-loop reference")
        by_site[site] = row
        resumed = row.get("resumed_slice")
        if (not isinstance(resumed, dict)
                or resumed.get("reachable_state_count") != 4096
                or resumed.get("instruction_budget_exceeded") is not True
                or resumed.get("bounded_slice_complete") is not False
                or resumed.get("branch_history_merge_enabled") is not True
                or resumed.get("branch_path_witnesses_are_exhaustive") is not False
                or resumed.get("window_sha256") != row.get("original_window_sha256")
                or resumed.get("seed_state_sha256") !=
                row.get("reconstructed_seed_state_sha256")):
            raise ValueError("Pinned parent loop state/window witness changed at " + site)
        edges = resumed.get("out_of_window_edges")
        if not isinstance(edges, list) or len(edges) != EXPECTED_REFERENCE_EDGE_COUNTS.get(site):
            raise ValueError("Pinned parent loop edge count changed at " + site)
        target_counts = dict(sorted(Counter(edge.get("target") for edge in edges).items()))
        if target_counts != dict(sorted(EXPECTED_REFERENCE_TARGET_COUNTS[site].items())):
            raise ValueError("Pinned parent loop target distribution changed at " + site)
        parent_slices.append({
            "source_reference_site": site,
            "target_page": hex(EXPECTED_POINTER_PAGE),
            "original_reachable_state_count": 4096,
            "original_state_budget_exceeded": True,
            "slice": {
                "bounded_slice_complete": False,
                "out_of_window_edges": edges,
            },
        })
    if tuple(sorted(by_site, key=lambda value: int(value, 16))) != tuple(
            sorted(EXPECTED_REFERENCE_EDGE_COUNTS, key=lambda value: int(value, 16))):
        raise ValueError("Pinned budget-loop reference inventory changed")

    static_cells = parent_report.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214
            or static_cells.get("target_page") != hex(TABLE_START & ~0xFFF)):
        raise ValueError("Pinned 214-cell static pointer inventory changed")
    pointer_cells = build_pointer_cells(static_cells)
    if len(pointer_cells) != 214:
        raise ValueError("Pinned unique static pointer-cell reconstruction changed")

    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    bss_size = struct.unpack_from("<I", raw_main, 60)[0]
    bss_start = segments[2][0] + len(segments[2][1])
    bss_end = bss_start + bss_size
    if not (bss_start <= TABLE_START < TABLE_END <= bss_end):
        raise ValueError("Pinned FileLoad table range is no longer inside BSS")

    traced = trace_parent_slices(text, parent_slices, pointer_cells)
    per_parent = []
    for site in EXPECTED_REFERENCE_EDGE_COUNTS:
        slices = [
            item for item in traced["stateful_slices"]
            if any(edge["parent_reference_site"] == site for edge in item["source_edges"])
        ]
        per_parent.append({
            "source_reference_site": site,
            "parent_edge_count": EXPECTED_REFERENCE_EDGE_COUNTS[site],
            "stateful_slice_count": len(slices),
            "complete_window_count": sum(item["slice"]["bounded_slice_complete"] for item in slices),
            "budget_exhausted_window_count": sum(
                item["slice"]["instruction_budget_exceeded"] for item in slices
            ),
            "direct_table_write_candidate_count": sum(
                len(item["slice"]["direct_table_write_candidates"]) for item in slices
            ),
            "direct_table_read_candidate_count": sum(
                len(item["slice"]["direct_table_read_candidates"]) for item in slices
            ),
            "call_barrier_count": sum(len(item["slice"]["call_barriers"]) for item in slices),
            "next_hop_edge_count": sum(len(item["slice"]["out_of_window_edges"]) for item in slices),
        })
    if traced["summary"]["parent_edge_count"] != 343:
        raise ValueError("Not all 343 pinned parent edges were consumed")
    if traced["summary"]["unique_target_state_path_signature_count"] != 343:
        raise ValueError("Pinned 343 target/state/path signatures changed")
    if traced["summary"]["stateful_slice_count"] != 343:
        raise ValueError("Not all 343 unique parent edge states were traced")
    if traced["summary"]["selected_parent_incomplete_reference_sites"] != [
            "0xab42e8", "0xc14000", "0xcd6574"]:
        raise ValueError("Incomplete parent loop lineage was not preserved")

    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_NEXT_HOP_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "budget_report_sha256": budget_digest,
        "budget_report_bytes": len(budget_report_bytes),
        "parent_table_report_sha256": parent_digest,
        "parent_table_report_bytes": len(parent_table_report_bytes),
        "pointer_page": hex(EXPECTED_POINTER_PAGE),
        "table_range": [hex(TABLE_START), hex(TABLE_END)],
        "parent_loop_results": per_parent,
        "summary": traced["summary"],
        "next_hop": traced,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "budget_report_bytes_and_sha256_verified": True,
            "table_parent_report_bytes_and_sha256_verified": True,
            "all_three_incomplete_parent_loops_reproduced": True,
            "all_343_parent_edge_states_traced": True,
            "edge_state_batches_capped_at_128": True,
            "child_windows_fixed_at_0x100_bytes": True,
            "child_state_budget_fixed_at_256": True,
            "static_pointer_cells_reused_only_when_unique": True,
            "parent_loop_paths_exhaustive": False,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "complete_writer_census_verified": False,
        },
        "limits": {
            "native_consumer_abi_verified": False,
            "function_identity_or_extent_verified": False,
            "runtime_pointer_values_verified": False,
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
