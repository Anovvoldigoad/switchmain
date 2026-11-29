"""Targeted state-budget resume for three pinned FileLoad pointer-page loops.

This is read-only exact-main AArch64 static evidence. It preserves the original
0x100-byte window and raises only the per-reference state cap; calls remain
opaque clobber barriers and no function/consumer ABI is inferred.
"""
import hashlib
import json

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_next_hop import (
    ORIGINAL_MAIN_BYTES,
    PARENT_REPORT_BYTES,
    PARENT_REPORT_SHA256,
    build_pointer_cells,
)
from .native_fileload_table_cfg import (
    MAX_BRANCH_SLICE_INSTRUCTIONS,
    _bounded_branch_state_slice,
    _read_image,
    _reference_adrp_seed_state,
    TABLE_END,
    TABLE_START,
)

DEFAULT_MAX_STATES = MAX_BRANCH_SLICE_INSTRUCTIONS
PARENT_WINDOW_BYTES = 0x100
EXPECTED_REFERENCE_SITES = ("0xab42e8", "0xc14000", "0xcd6574")
EXPECTED_PARENT_STATE_BUDGET = 256
EXPECTED_POINTER_PAGE = 0x2143000


def resume_reference(text, reference_pc, pointer_cells=None, max_states=DEFAULT_MAX_STATES,
                     merge_branch_histories=False):
    """Rebuild one original ADRP seed and resume its exact parent window."""
    if not isinstance(text, (bytes, bytearray, memoryview)) or len(text) < 4:
        raise ValueError("AArch64 text must contain complete instructions")
    if (not isinstance(reference_pc, int) or isinstance(reference_pc, bool)
            or reference_pc < 0 or (reference_pc & 3) or reference_pc + 4 > len(text)):
        raise ValueError("Reference ADRP must be aligned and inside text")
    if (not isinstance(max_states, int) or isinstance(max_states, bool)
            or max_states <= 0 or max_states > MAX_BRANCH_SLICE_INSTRUCTIONS):
        raise ValueError("Targeted loop state budget is invalid")
    if not isinstance(merge_branch_histories, bool):
        raise ValueError("Branch-history merge mode must be boolean")
    pointer_cells = {} if pointer_cells is None else pointer_cells
    if not isinstance(pointer_cells, dict):
        raise ValueError("Static pointer cells must be a mapping")

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    seed = _reference_adrp_seed_state(text, reference_pc, decoder)
    return _bounded_branch_state_slice(
        text,
        reference_pc + 4,
        seed,
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells=pointer_cells,
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=PARENT_WINDOW_BYTES,
        max_states=max_states,
        merge_branch_histories=merge_branch_histories,
    )


def inspect(nso, parent_report_bytes, max_states=DEFAULT_MAX_STATES):
    """Re-run only the three original pointer-page budget slices with a 4096 cap and exact-state path merging."""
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
        raise ValueError("Pinned table-CFG parent report SHA256/size mismatch")
    try:
        parent = json.loads(parent_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Pinned parent report is not valid JSON") from error

    if (not isinstance(parent, dict)
            or parent.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or parent.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Parent report is not bound to the pinned original main")

    rows = parent.get("pointer_page_budget_stateful_slices")
    if not isinstance(rows, list) or len(rows) != len(EXPECTED_REFERENCE_SITES):
        raise ValueError("The three original pointer-page budget slices are missing")
    by_site = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("source_reference_site"), str):
            raise ValueError("Malformed original pointer-page budget row")
        site = row["source_reference_site"]
        if site in by_site:
            raise ValueError("Duplicate original pointer-page budget reference")
        by_site[site] = row
    if tuple(sorted(by_site, key=lambda value: int(value, 16))) != EXPECTED_REFERENCE_SITES:
        raise ValueError("Original pointer-page budget reference inventory changed")

    static_cells = parent.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214
            or static_cells.get("target_page") != hex(TABLE_START & ~0xFFF)):
        raise ValueError("Pinned unique static pointer-cell inventory changed")
    pointer_cells = build_pointer_cells(static_cells)
    if len(pointer_cells) != 214:
        raise ValueError("Unique static pointer-cell reconstruction changed")

    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]

    resumed = []
    for reference_site in EXPECTED_REFERENCE_SITES:
        row = by_site[reference_site]
        parent_slice = row.get("slice")
        if (row.get("target_page") != hex(EXPECTED_POINTER_PAGE)
                or row.get("original_reachable_state_count") != EXPECTED_PARENT_STATE_BUDGET
                or row.get("original_state_budget_exceeded") is not True
                or row.get("state_budget") != EXPECTED_PARENT_STATE_BUDGET
                or not isinstance(parent_slice, dict)
                or parent_slice.get("instruction_budget_exceeded") is not True
                or parent_slice.get("bounded_slice_complete") is not False
                or parent_slice.get("reachable_state_count") != EXPECTED_PARENT_STATE_BUDGET):
            raise ValueError("Original state-budget witness changed at " + reference_site)

        reference_pc = int(reference_site, 16)
        if parent_slice.get("site") != hex(reference_pc + 4):
            raise ValueError("Original resume site no longer follows its ADRP")
        result = resume_reference(
            text, reference_pc, pointer_cells, max_states, merge_branch_histories=True
        )
        if result.get("seed_state_sha256") != parent_slice.get("seed_state_sha256"):
            raise ValueError("Reconstructed ADRP seed differs at " + reference_site)
        if result.get("window_sha256") != parent_slice.get("window_sha256"):
            raise ValueError("Pinned 0x100-byte loop window changed at " + reference_site)

        resumed.append({
            "source_reference_site": reference_site,
            "resume_site": parent_slice["site"],
            "target_page": row["target_page"],
            "original_state_budget": row["state_budget"],
            "original_reachable_state_count": parent_slice["reachable_state_count"],
            "original_window_sha256": parent_slice["window_sha256"],
            "reconstructed_seed_state_sha256": result["seed_state_sha256"],
            "resumed_state_budget": max_states,
            "resumed_slice": result,
        })

    summary = {
        "loop_count": len(resumed),
        "complete_loop_count": sum(
            item["resumed_slice"]["bounded_slice_complete"] for item in resumed
        ),
        "budget_exhausted_loop_count": sum(
            item["resumed_slice"]["instruction_budget_exceeded"] for item in resumed
        ),
        "total_resumed_states": sum(
            item["resumed_slice"]["reachable_state_count"] for item in resumed
        ),
        "direct_table_write_candidate_count": sum(
            len(item["resumed_slice"]["direct_table_write_candidates"]) for item in resumed
        ),
        "direct_table_read_candidate_count": sum(
            len(item["resumed_slice"]["direct_table_read_candidates"]) for item in resumed
        ),
        "indexed_table_access_candidate_count": sum(
            len(item["resumed_slice"]["indexed_table_access_candidates"]) for item in resumed
        ),
        "memory_loaded_alias_count": sum(
            len(item["resumed_slice"]["memory_loaded_aliases"]) for item in resumed
        ),
        "ambiguous_pointer_load_count": sum(
            len(item["resumed_slice"]["ambiguous_pointer_loads"]) for item in resumed
        ),
        "call_barrier_count": sum(
            len(item["resumed_slice"]["call_barriers"]) for item in resumed
        ),
        "out_of_window_edge_count": sum(
            len(item["resumed_slice"]["out_of_window_edges"]) for item in resumed
        ),
    }
    return {
        "status": "PINNED_FILELOAD_BUDGET_LOOP_RESUME_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "text_sha256": hashlib.sha256(text).hexdigest(),
        "parent_report_sha256": parent_digest,
        "parent_report_bytes": len(parent_bytes),
        "window_bytes": PARENT_WINDOW_BYTES,
        "max_states_per_loop": max_states,
        "summary": summary,
        "loops": resumed,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "parent_report_bytes_and_sha256_verified": True,
            "all_three_original_reference_seeds_reconstructed": True,
            "original_seed_and_window_hashes_reproduced": True,
            "only_three_pinned_budget_slices_rerun": True,
            "parent_window_unchanged": True,
            "per_loop_state_budget_increased_only": True,
            "branch_history_merge_enabled": True,
            "branch_path_witnesses_are_exhaustive": False,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "global_writer_census_verified": False,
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
