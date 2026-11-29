"""One additional bounded hop over the pinned FileLoad pointer-page edge inventory.

This is read-only AArch64 static evidence. It does not follow calls or infer
function extents, runtime values, object identity, ABI, ownership, or lifecycle.
"""
import hashlib
import json
import struct
from collections import Counter

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_table_cfg import (
    DEFAULT_MAX_STATES,
    DEFAULT_WINDOW_BYTES,
    TABLE_END,
    TABLE_START,
    _summarize_pointer_page_budget_edge_followups,
)
from .native_fileopen_import import _read_image


PARENT_REPORT_SHA256 = "ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836"
PARENT_REPORT_BYTES = 202329303
ORIGINAL_MAIN_BYTES = 27701509
EXPECTED_PARENT_TARGET_COUNTS = {
    "0xc14228": 60,
    "0xc14254": 30,
    "0xc1425c": 30,
    "0xc14268": 60,
    "0xc1427c": 210,
    "0xc1412c": 1,
    "0xcd6678": 8,
}


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be hexadecimal text")
    try:
        parsed = int(value, 16)
    except ValueError as error:
        raise ValueError(label + " is not valid hexadecimal text") from error
    if parsed < 0:
        raise ValueError(label + " must be non-negative")
    return parsed


def build_parent_slices(followups):
    """Adapt retained first-hop rows without dropping their parent lineage."""
    if not isinstance(followups, dict):
        raise ValueError("Pointer-page follow-up report must be an object")
    rows = followups.get("stateful_slices")
    if not isinstance(rows, list):
        raise ValueError("Pointer-page follow-up stateful slices are missing")

    parents = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("Pointer-page stateful slice is malformed")
        source_edges = row.get("source_edges")
        slice_report = row.get("slice")
        if not isinstance(source_edges, list) or not source_edges:
            raise ValueError("Pointer-page stateful slice has no parent lineage")
        if (not isinstance(slice_report, dict)
                or not isinstance(slice_report.get("out_of_window_edges"), list)
                or not isinstance(slice_report.get("bounded_slice_complete"), bool)):
            raise ValueError("Pointer-page stateful slice body is malformed")

        for source in source_edges:
            if not isinstance(source, dict):
                raise ValueError("Pointer-page parent edge is malformed")
            reference_site = source.get("parent_reference_site")
            target_page = source.get("parent_target_page")
            _parse_hex(reference_site, "Parent reference site")
            page = _parse_hex(target_page, "Parent target page")
            if page & 0xFFF:
                raise ValueError("Parent target page is not page aligned")
            ancestor_complete = source.get("parent_slice_complete")
            if not isinstance(ancestor_complete, bool):
                raise ValueError("Pointer-page ancestor completeness is missing")
            mapped_slice = dict(slice_report)
            mapped_slice["immediate_window_complete"] = (
                slice_report["bounded_slice_complete"]
            )
            mapped_slice["bounded_slice_complete"] = (
                slice_report["bounded_slice_complete"] and ancestor_complete
            )
            parents.append({
                "source_reference_site": reference_site,
                "target_page": target_page,
                "original_reachable_state_count":
                    source.get("parent_reachable_state_count"),
                "original_state_budget_exceeded":
                    source.get("parent_state_budget_exceeded"),
                "slice": mapped_slice,
            })
    return parents


def build_pointer_cells(static_cells):
    """Rebuild only unique, source-labelled cells from the pinned report."""
    if not isinstance(static_cells, dict):
        raise ValueError("Static pointer-cell report must be an object")
    page = _parse_hex(static_cells.get("target_page"), "Static pointer target page")
    if page & 0xFFF:
        raise ValueError("Static pointer target page is not page aligned")
    rows = static_cells.get("cells")
    if not isinstance(rows, list):
        raise ValueError("Static pointer-cell rows are missing")
    if static_cells.get("candidate_cell_count") != len(rows):
        raise ValueError("Static pointer-cell count does not match its rows")

    result = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("unique_value") is not True:
            raise ValueError("Static pointer cell is not uniquely resolved")
        cell = _parse_hex(row.get("cell"), "Static pointer-cell address")
        values = row.get("candidate_values")
        sources = row.get("sources")
        if (not isinstance(values, list) or len(values) != 1
                or not isinstance(sources, list) or len(sources) != 1
                or not isinstance(sources[0], str) or not sources[0]):
            raise ValueError("Static pointer cell value/source is ambiguous")
        value = _parse_hex(values[0], "Static pointer-cell value")
        if not page <= value < page + 0x1000:
            raise ValueError("Static pointer-cell value is outside its recorded page")
        if cell in result:
            raise ValueError("Duplicate static pointer-cell address")
        result[cell] = [{"value": value, "source": sources[0]}]
    return result


def trace_next_hop(text, parent_slices, pointer_cells, pointer_value_pages,
                   window_bytes=DEFAULT_WINDOW_BYTES,
                   max_states=DEFAULT_MAX_STATES, max_seeds=64):
    """Trace one additional bounded window per unique target/state/path seed."""
    return _summarize_pointer_page_budget_edge_followups(
        text,
        parent_slices,
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells=pointer_cells,
        pointer_value_pages=pointer_value_pages,
        window_bytes=window_bytes,
        max_states=max_states,
        max_seeds=max_seeds,
    )


def _parent_signature_count(edges):
    signatures = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("Parent next-hop edge is malformed")
        target = _parse_hex(edge.get("target"), "Parent next-hop target")
        state = edge.get("register_state")
        branch_sites = edge.get("branch_sites")
        if not isinstance(state, dict) or not isinstance(branch_sites, list):
            raise ValueError("Parent next-hop state/path is malformed")
        if any(not isinstance(site, str) for site in branch_sites):
            raise ValueError("Parent next-hop branch path is malformed")
        signatures.add((
            target,
            json.dumps(state, sort_keys=True, separators=(",", ":")),
            tuple(branch_sites),
        ))
    return len(signatures)


def inspect(nso, parent_report_bytes):
    """Validate the pinned parent artifact and trace its 399 recorded edges."""
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(nso)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != ORIGINAL_MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    if not isinstance(parent_report_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Parent report must be bytes-like")
    parent_bytes = bytes(parent_report_bytes)
    parent_digest = hashlib.sha256(parent_bytes).hexdigest()
    if (len(parent_bytes) != PARENT_REPORT_BYTES
            or parent_digest != PARENT_REPORT_SHA256):
        raise ValueError("Pinned first-hop report SHA256/size mismatch")
    try:
        parent_report = json.loads(parent_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Pinned first-hop report is not valid JSON") from error

    if (not isinstance(parent_report, dict)
            or parent_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or parent_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Parent report is not bound to the pinned original main")

    followups = parent_report.get("pointer_page_budget_edge_followups")
    if (not isinstance(followups, dict)
            or followups.get("status") !=
            "BOUNDED_POINTER_PAGE_BUDGET_EDGE_FOLLOWUPS_STATIC_ONLY"):
        raise ValueError("Parent pointer-page follow-up evidence is missing")
    parent_edges = followups.get("next_hop_edges")
    if (not isinstance(parent_edges, list)
            or len(parent_edges) != 399
            or followups.get("next_hop_edge_count") != 399
            or followups.get("unique_seed_count") != 37
            or followups.get("stateful_slice_count") != 37
            or followups.get("stateful_slice_complete_count") != 37
            or followups.get("call_barrier_count") != 33):
        raise ValueError("Parent 399-edge inventory no longer matches its pin")
    target_counts = dict(sorted(Counter(
        edge.get("target") for edge in parent_edges
    ).items()))
    if target_counts != dict(sorted(EXPECTED_PARENT_TARGET_COUNTS.items())):
        raise ValueError("Parent next-hop target distribution changed")
    unique_signatures = _parent_signature_count(parent_edges)
    if unique_signatures != 43:
        raise ValueError("Parent target/state/path signature count changed")

    static_cells = parent_report.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214):
        raise ValueError("Parent static pointer-cell inventory changed")
    pointer_page = _parse_hex(
        static_cells.get("target_page"), "Static pointer target page"
    )
    if pointer_page != (TABLE_START & ~0xFFF):
        raise ValueError("Parent static pointer page does not match the table page")

    rows, _memory = _read_image(raw_main)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = rows[0][1]
    bss_size = struct.unpack_from("<I", raw_main, 60)[0]
    bss_start = rows[2][0] + len(rows[2][1])
    bss_end = bss_start + bss_size
    if not (bss_start <= TABLE_START < TABLE_END <= bss_end):
        raise ValueError("Pinned 64-slot table range is no longer inside BSS")

    parent_slices = build_parent_slices(followups)
    if len(parent_slices) != 37:
        raise ValueError("Parent slice lineage count changed")
    pointer_cells = build_pointer_cells(static_cells)
    if len(pointer_cells) != 214:
        raise ValueError("Unique static pointer-cell count changed")

    child = trace_next_hop(
        text,
        parent_slices,
        pointer_cells,
        {pointer_page},
        window_bytes=DEFAULT_WINDOW_BYTES,
        max_states=DEFAULT_MAX_STATES,
        max_seeds=64,
    )
    incomplete_parent_sites = sorted({
        row["source_reference_site"] for row in parent_slices
        if row["slice"]["bounded_slice_complete"] is False
    })
    child_checks = {
        "observed_parent_edge_count": child.get("observed_parent_edge_count"),
        "unique_seed_count": child.get("unique_seed_count"),
        "selected_seed_count": child.get("selected_seed_count"),
        "seed_budget_exceeded": child.get("seed_budget_exceeded"),
        "missing_target_edge_count": child.get("missing_target_edge_count"),
        "invalid_target_count": child.get("invalid_target_count"),
        "stateful_slice_count": child.get("stateful_slice_count"),
        "selected_parent_incomplete_slice_count":
            child.get("selected_parent_incomplete_slice_count"),
        "selected_seed_paths_exhaustive":
            child.get("selected_seed_paths_exhaustive"),
        "expected_incomplete_parent_sites": incomplete_parent_sites,
    }
    child_parent_sites = sorted({
        edge["parent_reference_site"]
        for item in child["stateful_slices"] for edge in item["source_edges"]
        if edge["parent_slice_complete"] is not True
    })
    unrepresented_parent_sites = sorted(
        set(incomplete_parent_sites) - set(child_parent_sites)
    )
    child_checks["selected_parent_incomplete_slice_count"] = (
        child.get("selected_parent_incomplete_slice_count")
    )
    child_checks["represented_incomplete_parent_sites"] = child_parent_sites
    child_checks["unrepresented_incomplete_parent_sites"] = unrepresented_parent_sites
    if (child_checks["observed_parent_edge_count"] != 399
            or child_checks["unique_seed_count"] != 43
            or child_checks["selected_seed_count"] != 43
            or child_checks["seed_budget_exceeded"] is not False
            or child_checks["missing_target_edge_count"] != 0
            or child_checks["invalid_target_count"] != 0
            or child_checks["stateful_slice_count"] != 43
            or child_checks["selected_parent_incomplete_slice_count"] !=
            len(child_parent_sites)
            or child_parent_sites != ["0xc14000", "0xcd6574"]
            or unrepresented_parent_sites != ["0xab42e8"]
            or child_checks["selected_seed_paths_exhaustive"] is not False
            or len(incomplete_parent_sites) != 3):
        raise ValueError(
            "Next-hop seed inventory or parent lineage is incomplete: "
            + json.dumps(child_checks, sort_keys=True)
        )

    following_parents = build_parent_slices(child)
    following_signature_count = _parent_signature_count(child["next_hop_edges"])
    if len(following_parents) != child["stateful_slice_count"]:
        raise ValueError("Following-hop parent lineage count changed")
    following = trace_next_hop(
        text,
        following_parents,
        pointer_cells,
        {pointer_page},
        window_bytes=DEFAULT_WINDOW_BYTES,
        max_states=DEFAULT_MAX_STATES,
        max_seeds=64,
    )
    following_parent_sites = sorted({
        edge["parent_reference_site"]
        for item in following["stateful_slices"] for edge in item["source_edges"]
        if edge["parent_slice_complete"] is not True
    })
    unrepresented_following_parent_sites = sorted(
        set(child_parent_sites) - set(following_parent_sites)
    )
    if (following.get("observed_parent_edge_count") != child["next_hop_edge_count"]
            or following.get("unique_seed_count") != following_signature_count
            or following.get("selected_seed_count") != following_signature_count
            or following.get("seed_budget_exceeded") is not False
            or following.get("missing_target_edge_count") != 0
            or following.get("invalid_target_count") != 0
            or following.get("stateful_slice_count") != following_signature_count
            or following.get("selected_parent_incomplete_slice_count") !=
            len(following_parent_sites)
            or following_parent_sites != ["0xc14000"]
            or unrepresented_following_parent_sites != ["0xcd6574"]
            or following.get("selected_seed_paths_exhaustive") is not False):
        raise ValueError(
            "Following-hop seed inventory or ancestor lineage is incomplete: "
            + json.dumps({
                "observed_parent_edge_count": following.get("observed_parent_edge_count"),
                "unique_seed_count": following.get("unique_seed_count"),
                "selected_seed_count": following.get("selected_seed_count"),
                "stateful_slice_count": following.get("stateful_slice_count"),
                "selected_parent_incomplete_slice_count":
                    following.get("selected_parent_incomplete_slice_count"),
                "represented_parent_sites": following_parent_sites,
                "unrepresented_parent_sites": unrepresented_following_parent_sites,
                "selected_seed_paths_exhaustive":
                    following.get("selected_seed_paths_exhaustive"),
            }, sort_keys=True)
        )

    next_target_counts = dict(sorted(Counter(
        row["target"] for row in child["next_hop_edges"]
    ).items()))
    following_target_counts = dict(sorted(Counter(
        row["target"] for row in following["next_hop_edges"]
    ).items()))
    incomplete_parent_sites = sorted({
        row["source_reference_site"] for row in parent_slices
        if row["slice"]["bounded_slice_complete"] is False
    })
    summary = {
        "parent_edge_count": len(parent_edges),
        "parent_unique_target_state_path_signatures": unique_signatures,
        "parent_target_counts": target_counts,
        "parent_stateful_slice_count": len(parent_slices),
        "original_incomplete_parent_reference_sites": incomplete_parent_sites,
        "next_hop_represented_incomplete_parent_reference_sites": child_parent_sites,
        "unrepresented_original_incomplete_parent_reference_sites": unrepresented_parent_sites,
        "following_hop_represented_incomplete_parent_reference_sites": following_parent_sites,
        "following_hop_unrepresented_incomplete_parent_reference_sites":
            unrepresented_following_parent_sites,
        "static_pointer_cell_count": len(pointer_cells),
        "next_hop_unique_seed_count": child["unique_seed_count"],
        "next_hop_selected_seed_count": child["selected_seed_count"],
        "next_hop_selected_parent_incomplete_slice_count":
            child["selected_parent_incomplete_slice_count"],
        "next_hop_windows_complete": child["selected_seed_windows_complete"],
        "next_hop_paths_exhaustive": child["selected_seed_paths_exhaustive"],
        "next_hop_direct_table_writes": child["direct_table_write_candidate_count"],
        "next_hop_direct_table_reads": child["direct_table_read_candidate_count"],
        "next_hop_indexed_accesses": child["indexed_table_access_candidate_count"],
        "next_hop_memory_loaded_aliases": child["memory_loaded_alias_count"],
        "next_hop_ambiguous_pointer_loads": child["ambiguous_pointer_load_count"],
        "next_hop_call_barriers": child["call_barrier_count"],
        "next_hop_outgoing_edges": child["next_hop_edge_count"],
        "next_hop_target_counts": next_target_counts,
        "following_hop_unique_seed_count": following["unique_seed_count"],
        "following_hop_selected_seed_count": following["selected_seed_count"],
        "following_hop_selected_parent_incomplete_slice_count":
            following["selected_parent_incomplete_slice_count"],
        "following_hop_windows_complete": following["selected_seed_windows_complete"],
        "following_hop_paths_exhaustive": following["selected_seed_paths_exhaustive"],
        "following_hop_direct_table_writes":
            following["direct_table_write_candidate_count"],
        "following_hop_direct_table_reads":
            following["direct_table_read_candidate_count"],
        "following_hop_indexed_accesses":
            following["indexed_table_access_candidate_count"],
        "following_hop_memory_loaded_aliases":
            following["memory_loaded_alias_count"],
        "following_hop_ambiguous_pointer_loads":
            following["ambiguous_pointer_load_count"],
        "following_hop_call_barriers": following["call_barrier_count"],
        "following_hop_outgoing_edges": following["next_hop_edge_count"],
        "following_hop_target_counts": following_target_counts,
    }
    return {
        "status": "PINNED_FILELOAD_NEXT_HOP_EDGE_CONTINUATION_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "parent_report_sha256": parent_digest,
        "parent_report_bytes": len(parent_bytes),
        "summary": summary,
        "next_hop": child,
        "following_hop": following,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "parent_report_bytes_and_sha256_verified": True,
            "parent_edge_targets_decoded_from_pinned_report": True,
            "one_bounded_window_per_unique_target_state_path": True,
            "static_pointer_cells_reused_only_when_unique": True,
            "original_incomplete_parent_loops_accounted_for": True,
            "unrepresented_parent_loop_is_explicit": True,
            "two_additional_bounded_hops_traced": True,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "parent_incomplete_loops_closed": False,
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
