"""Read-only liveness-merged continuation of only exhausted FileLoad windows."""
import argparse, hashlib, json
from pathlib import Path
from .native_fileload_resume_next_hop_followup import (
    MAIN_SHA256, MAIN_BYTES, TABLE_REPORT_BYTES, TABLE_REPORT_SHA256,
    STATIC_POINTER_VALUE_PAGE, CHILD_WINDOW_BYTES, _load_exact_json,
    _pointer_cells_from_table_report,
)
from .native_fileload_resume_next_hop_deep import (
    PARENT_REPORT_BYTES as FOLLOWUP_REPORT_BYTES,
    PARENT_REPORT_SHA256 as FOLLOWUP_REPORT_SHA256, _parse_hex,
)
from .native_fileload_table_cfg import (
    TABLE_START, TABLE_END, _bounded_branch_state_slice, _read_image,
    _restore_known_state, _state_signature,
)

DEEP_REPORT_BYTES = 286335
DEEP_REPORT_SHA256 = "a9cf817ef4717f0fe033e45f442457f0d647045658d453a9447e27fc18259a61"
LIVENESS_MAX_STATES = 4096
EXPECTED_BUDGET_GROUPS = {
    ("resume", "0xc14228"): 6,
    ("resume", "0xcd6678"): 1,
    ("next_hop_edges", "0xc1422c"): 6,
}


def _expect(condition, message):
    if not condition:
        raise ValueError(message)




def _canonical_json_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def _validate_budget_frontier(slice_report, text):
    frontier = slice_report.get("budget_frontier")
    _expect(isinstance(frontier, dict)
            and frontier.get("schema_version") == 1
            and frontier.get("captured") is True
            and frontier.get("complete") is True
            and frontier.get("truncated") is False,
            "Budget frontier is missing or incomplete")
    state_budget = frontier.get("state_budget")
    max_rows = frontier.get("frontier_max_rows")
    rows = frontier.get("rows")
    queue_entries = frontier.get("queue_entries_at_budget")
    state_count = frontier.get("frontier_state_count")
    filtered = frontier.get("filtered_queue_entries")
    _expect(isinstance(state_budget, int) and not isinstance(state_budget, bool)
            and state_budget > 0 and state_budget <= LIVENESS_MAX_STATES
            and max_rows == state_budget * 4
            and isinstance(rows, list) and len(rows) <= max_rows
            and isinstance(queue_entries, int) and not isinstance(queue_entries, bool)
            and queue_entries >= 0
            and isinstance(state_count, int) and not isinstance(state_count, bool)
            and state_count == len(rows)
            and isinstance(filtered, int) and not isinstance(filtered, bool)
            and filtered == queue_entries - len(rows),
            "Budget frontier counts or bounds are inconsistent")
    budget_exceeded = slice_report.get("instruction_budget_exceeded") is True
    _expect(frontier.get("budget_exceeded") is budget_exceeded,
            "Budget frontier completion state differs from its CFG slice")
    if budget_exceeded:
        _expect(queue_entries > 0 and rows,
                "Budget-exhausted slice has no pending frontier state")
    else:
        _expect(queue_entries == 0 and not rows,
                "Completed slice unexpectedly contains a pending frontier")

    site = _parse_hex(slice_report.get("site"), "Frontier window start")
    window_end = _parse_hex(
        slice_report.get("window_end_exclusive"), "Frontier window end"
    )
    valid_registers = {"sp", "xzr"} | {
        "x%d" % index for index in range(31)
    }
    sort_keys = []
    unique_keys = set()
    for row in rows:
        _expect(isinstance(row, dict), "Budget frontier row is malformed")
        pc = _parse_hex(row.get("pc"), "Frontier PC")
        _expect(site <= pc and pc + 4 <= window_end and not (pc & 3),
                "Budget frontier PC is outside its aligned window")
        _expect(row.get("instruction_word_le") ==
                bytes(text[pc:pc + 4]).hex(),
                "Budget frontier instruction bytes differ from original text")
        live_names = row.get("live_register_names")
        register_state = row.get("register_state")
        branch_reachable = row.get("branch_reachable")
        branch_sites = row.get("branch_sites")
        branch_witness = row.get("branch_witness")
        _expect(isinstance(live_names, list)
                and live_names == sorted(set(live_names))
                and set(live_names) <= valid_registers
                and isinstance(register_state, dict)
                and set(register_state) <= set(live_names)
                and isinstance(branch_reachable, bool)
                and isinstance(branch_sites, list)
                and len(branch_sites) == len(set(branch_sites))
                and branch_reachable is bool(branch_sites)
                and isinstance(branch_witness, list)
                and len(branch_witness) == len(branch_sites),
                "Budget frontier register or branch witness is malformed")
        restored = _restore_known_state(register_state)
        for witness, branch_site in zip(branch_witness, branch_sites):
            branch_pc = _parse_hex(branch_site, "Frontier branch site")
            _expect(site <= branch_pc and branch_pc + 4 <= window_end
                    and not (branch_pc & 3)
                    and isinstance(witness, dict)
                    and witness.get("site") == branch_site
                    and witness.get("word_le") ==
                    bytes(text[branch_pc:branch_pc + 4]).hex(),
                    "Budget frontier branch witness differs from original bytes")
        state_payload = {
            "live_register_names": live_names,
            "register_state": register_state,
            "branch_reachable": branch_reachable,
            "state_signature": _state_signature(
                restored, branch_reachable, set(live_names)
            ),
        }
        _expect(row.get("state_signature_sha256") == hashlib.sha256(
            _canonical_json_bytes(state_payload)
        ).hexdigest(), "Budget frontier live-register provenance digest mismatch")
        _expect(row.get("branch_witness_sha256") == hashlib.sha256(
            _canonical_json_bytes(branch_witness)
        ).hexdigest(), "Budget frontier branch witness digest mismatch")
        row_body = {key: value for key, value in row.items() if key != "row_sha256"}
        _expect(row.get("row_sha256") == hashlib.sha256(
            _canonical_json_bytes(row_body)
        ).hexdigest(), "Budget frontier row digest mismatch")
        unique_key = (pc, row["state_signature_sha256"], tuple(branch_sites))
        _expect(unique_key not in unique_keys,
                "Budget frontier contains a duplicate state/path row")
        unique_keys.add(unique_key)
        sort_keys.append((
            pc, tuple(branch_sites), row["state_signature_sha256"]
        ))
    _expect(sort_keys == sorted(sort_keys),
            "Budget frontier rows are not deterministically ordered")
    _expect(frontier.get("frontier_sha256") == hashlib.sha256(
        _canonical_json_bytes(rows)
    ).hexdigest(), "Budget frontier aggregate digest mismatch")
    return {
        "state_count": state_count,
        "queue_entries": queue_entries,
        "sha256": frontier["frontier_sha256"],
    }

def _validate_deep_report(report, followup_digest, table_digest, text_digest):
    _expect(isinstance(report, dict) and report.get("status") ==
            "PINNED_FILELOAD_RESUME_NEXT_HOP_DEEP_STATIC_ONLY",
            "Deep parent report status is invalid")
    _expect(report.get("original_main_sha256") == MAIN_SHA256
            and report.get("original_main_bytes") == MAIN_BYTES
            and report.get("text_sha256") == text_digest,
            "Deep parent report is not bound to the pinned original main")
    _expect(report.get("parent_report_sha256") == followup_digest
            and report.get("parent_report_bytes") == FOLLOWUP_REPORT_BYTES
            and report.get("parent_table_report_sha256") == table_digest
            and report.get("parent_table_report_bytes") == TABLE_REPORT_BYTES,
            "Deep parent report lineage does not match authenticated inputs")
    _expect(report.get("child_window_bytes") == CHILD_WINDOW_BYTES
            and report.get("resume_max_states") == 4096
            and report.get("next_hop_edge_max_states") == 256
            and report.get("static_pointer_cell_count") == 214,
            "Deep parent analysis bounds or pointer inventory changed")
    expected = {
        "resume_signature_count": 7,
        "resume_execution_group_count": 2,
        "resume_complete_execution_group_count": 0,
        "resume_budget_exhausted_execution_group_count": 2,
        "next_hop_edge_record_count": 39,
        "next_hop_edge_execution_group_count": 5,
        "next_hop_edge_complete_execution_group_count": 4,
        "next_hop_edge_budget_exhausted_execution_group_count": 1,
        "direct_table_write_candidate_count": 0,
        "direct_table_read_candidate_count": 0,
        "indexed_table_access_candidate_count": 0,
        "memory_loaded_alias_count": 0,
        "ambiguous_pointer_load_count": 0,
        "call_barrier_count": 2,
        "out_of_window_edge_count": 0,
    }
    summary = report.get("summary")
    _expect(isinstance(summary, dict) and
            all(summary.get(k) == v for k, v in expected.items()),
            "Deep parent summary differs from authenticated run")
    scope = report.get("analysis_scope")
    _expect(isinstance(scope, dict)
            and scope.get("all_seven_exhausted_window_signatures_preserved") is True
            and scope.get("all_39_next_hop_edge_signatures_preserved") is True
            and scope.get("call_targets_followed") is False
            and scope.get("function_extents_verified") is False
            and scope.get("runtime_values_verified") is False
            and scope.get("branch_path_witnesses_exhaustive") is False,
            "Deep parent scope flags changed")
    limits = report.get("limits")
    _expect(isinstance(limits, dict) and all(v is False for v in limits.values()),
            "Deep parent report contains a positive runtime/ABI claim")


def _budget_groups(report, text_size):
    found = {}
    for section in ("resume", "next_hop_edges"):
        section_report = report.get(section)
        _expect(isinstance(section_report, dict), "Deep parent section is malformed")
        groups = section_report.get("execution_groups")
        _expect(isinstance(groups, list), "Deep parent groups are malformed")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("slice"), dict):
                raise ValueError("Deep parent execution group is malformed")
            parent_slice = group["slice"]
            if parent_slice.get("instruction_budget_exceeded") is not True:
                continue
            target = group.get("target")
            key = (section, target)
            if key in found or target not in ("0xc14228", "0xcd6678", "0xc1422c"):
                raise ValueError("Duplicate or unexpected exhausted target")
            address = _parse_hex(target, "Exhausted target")
            if (address & 3) or address + CHILD_WINDOW_BYTES > text_size:
                raise ValueError("Exhausted target window is outside original text")
            signatures = group.get("signature_sha256s")
            count = group.get("signature_count")
            if (not isinstance(signatures, list) or not signatures or len(signatures) != count
                    or len(set(signatures)) != len(signatures)
                    or any(not isinstance(x, str) or len(x) != 64
                           or any(c not in "0123456789abcdef" for c in x)
                           for x in signatures)):
                raise ValueError("Parent seed signature list is malformed")
            known = _restore_known_state(group.get("register_state"))
            seed_digest = hashlib.sha256(
                repr(_state_signature(known, False)).encode("utf-8")
            ).hexdigest()
            if seed_digest != parent_slice.get("seed_state_sha256"):
                raise ValueError("Parent seed register-state digest mismatch")
            if parent_slice.get("window_end_exclusive") != hex(address + CHILD_WINDOW_BYTES):
                raise ValueError("Parent window bound changed")
            found[key] = group
    if {k: v["signature_count"] for k, v in found.items()} != EXPECTED_BUDGET_GROUPS:
        raise ValueError("The three exhausted groups or their seed counts changed")
    if sum(g["signature_count"] for g in found.values()) != 13:
        raise ValueError("Not all thirteen parent path signatures were retained")
    return found


def inspect(main_bytes, deep_bytes, followup_bytes, table_bytes):
    if not isinstance(main_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(main_bytes)
    digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != MAIN_BYTES or digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")
    deep, deep_digest = _load_exact_json(
        deep_bytes, DEEP_REPORT_BYTES, DEEP_REPORT_SHA256, "Deep parent report")
    followup, followup_digest = _load_exact_json(
        followup_bytes, FOLLOWUP_REPORT_BYTES, FOLLOWUP_REPORT_SHA256,
        "Follow-up parent report")
    table, table_digest = _load_exact_json(
        table_bytes, TABLE_REPORT_BYTES, TABLE_REPORT_SHA256, "Pointer-table parent")
    _expect(followup.get("status") ==
            "PINNED_FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_STATIC_ONLY"
            and followup.get("original_main_sha256") == MAIN_SHA256
            and followup.get("original_main_bytes") == MAIN_BYTES,
            "Follow-up parent report is not bound to original main")
    _expect(table.get("status") ==
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            and table.get("original_main_sha256") == MAIN_SHA256,
            "Pointer-table report is not bound to original main")
    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    _validate_deep_report(deep, followup_digest, table_digest, text_digest)
    pointer_cells = _pointer_cells_from_table_report(table)
    if len(pointer_cells) != 214:
        raise ValueError("Authenticated static pointer-cell inventory changed")

    groups = _budget_groups(deep, len(text))
    results = []
    for (section, target), group in sorted(groups.items()):
        known = _restore_known_state(group["register_state"])
        address = _parse_hex(target, "Liveness trace target")
        parent_slice = group["slice"]
        traced = _bounded_branch_state_slice(
            text, address, known, target_start=TABLE_START, target_end=TABLE_END,
            pointer_cells=pointer_cells,
            pointer_value_pages={STATIC_POINTER_VALUE_PAGE},
            window_bytes=CHILD_WINDOW_BYTES, max_states=LIVENESS_MAX_STATES,
            merge_branch_histories=True, capture_budget_frontier=True,
        )
        frontier_summary = _validate_budget_frontier(traced, text)
        if (traced.get("window_sha256") != parent_slice.get("window_sha256")
                or traced.get("seed_state_sha256") != parent_slice.get("seed_state_sha256")
                or traced.get("window_end_exclusive") != parent_slice.get("window_end_exclusive")):
            raise ValueError("Liveness trace window or seed differs from parent evidence")
        if (traced.get("branch_history_merge_enabled") is not True
                or traced.get("liveness_aware_state_merge_enabled") is not True
                or traced.get("branch_path_witnesses_are_exhaustive") is not False
                or traced.get("call_targets_followed") is not False):
            raise ValueError("Liveness merge mode or safety boundary changed")
        results.append({
            "parent_section": section, "target": target,
            "execution_group_sha256": group.get("execution_group_sha256"),
            "seed_signature_sha256s": list(group["signature_sha256s"]),
            "seed_signature_count": group["signature_count"],
            "parent_reachable_state_count": parent_slice["reachable_state_count"],
            "parent_instruction_budget_exceeded": True, "slice": traced,
        })

    slices = [row["slice"] for row in results]
    summary = {
        "budget_group_count": len(results),
        "seed_signature_count": sum(r["seed_signature_count"] for r in results),
        "complete_group_count": sum(s["bounded_slice_complete"] for s in slices),
        "budget_exhausted_group_count": sum(s["instruction_budget_exceeded"] for s in slices),
        "reachable_state_count": sum(s["reachable_state_count"] for s in slices),
        "liveness_state_merges": sum(s.get("liveness_state_merges", 0) for s in slices),
        "equivalent_branch_histories_merged": sum(
            s.get("equivalent_branch_histories_merged", 0) for s in slices),
        "liveness_pruned_register_count": sum(
            s.get("liveness_pruned_register_count", 0) for s in slices),
        "direct_table_write_candidate_count": sum(
            len(s["direct_table_write_candidates"]) for s in slices),
        "direct_table_read_candidate_count": sum(
            len(s["direct_table_read_candidates"]) for s in slices),
        "indexed_table_access_candidate_count": sum(
            len(s["indexed_table_access_candidates"]) for s in slices),
        "memory_loaded_alias_count": sum(len(s["memory_loaded_aliases"]) for s in slices),
        "ambiguous_pointer_load_count": sum(len(s["ambiguous_pointer_loads"]) for s in slices),
        "call_barrier_count": sum(len(s["call_barriers"]) for s in slices),
        "out_of_window_edge_count": sum(len(s["out_of_window_edges"]) for s in slices),
        "unknown_bound_loop_widening_count": sum(
            s.get("unknown_bound_loop_widening_count", 0) for s in slices),
        "target_signature_counts": {r["target"]: r["seed_signature_count"] for r in results},
        "budget_frontier_state_count": sum(
            r["slice"]["budget_frontier"]["frontier_state_count"] for r in results),
        "budget_frontier_queue_entry_count": sum(
            r["slice"]["budget_frontier"]["queue_entries_at_budget"] for r in results),
        "budget_frontier_sha256_by_target": {
            r["target"]: r["slice"]["budget_frontier"]["frontier_sha256"]
            for r in results
        },
    }
    return {
        "status": "PINNED_FILELOAD_LIVENESS_MERGE_STATIC_ONLY",
        "original_main_sha256": digest, "original_main_bytes": len(raw_main),
        "text_sha256": text_digest,
        "deep_parent_report_sha256": deep_digest, "deep_parent_report_bytes": DEEP_REPORT_BYTES,
        "followup_parent_report_sha256": followup_digest,
        "followup_parent_report_bytes": FOLLOWUP_REPORT_BYTES,
        "table_parent_report_sha256": table_digest, "table_parent_report_bytes": TABLE_REPORT_BYTES,
        "child_window_bytes": CHILD_WINDOW_BYTES, "liveness_max_states": LIVENESS_MAX_STATES,
        "static_pointer_cell_count": len(pointer_cells), "summary": summary,
        "budget_groups": results,
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "deep_parent_report_bytes_and_sha256_verified": True,
            "followup_parent_report_bytes_and_sha256_verified": True,
            "table_parent_report_bytes_and_sha256_verified": True,
            "only_three_parent_budget_exhausted_groups_retraced": True,
            "all_thirteen_parent_seed_signatures_preserved": True,
            "completed_parent_groups_rerun": False,
            "branch_history_merge_enabled": True,
            "liveness_aware_register_state_merge_enabled": True,
            "branch_path_witnesses_exhaustive": False,
            "budget_frontier_captured": True,
            "budget_frontier_instruction_bytes_verified": True,
            "budget_frontier_register_provenance_digest_verified": True,
            "budget_frontier_branch_witnesses_exhaustive": False,
            "unknown_bound_backedge_widening_enabled": True,
            "loop_bounds_verified": False,
            "loop_iteration_counts_verified": False,
            "loop_call_preservation_verified": False,
            "calls_remain_barriers": True, "call_targets_followed": False,
            "function_extents_verified": False, "runtime_values_verified": False,
            "complete_writer_census_verified": False,
        },
        "limits": {
            "native_consumer_abi_verified": False, "object_type_verified": False,
            "ownership_lifecycle_verified": False, "callback_identity_or_invocation_verified": False,
            "lock_unlock_semantics_verified": False, "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False, "archive_precedence_verified": False,
            "emulated_arm64_analyzer_test": False, "uzuy_runtime_tested": False,
            "gameplay_tested": False, "native_hook_added": False, "original_main_modified": False,
            "full_moddingapi": False, "ready_for_gameplay_test": False, "emulator_tested": False,
        },
    }


def run(main, deep, followup, table, output):
    report = inspect(main.read_bytes(), deep.read_bytes(), followup.read_bytes(), table.read_bytes())
    if report["summary"]["budget_group_count"] != 3 or report["summary"]["seed_signature_count"] != 13:
        raise AssertionError("Expected exactly three exhausted groups and thirteen parent signatures")
    if report["summary"]["equivalent_branch_histories_merged"] <= 0:
        raise AssertionError("Liveness merge did not collapse equivalent path histories")
    if report["summary"]["budget_exhausted_group_count"] >= 3:
        raise AssertionError("Liveness merge did not complete any exhausted parent group")
    if report["summary"]["budget_frontier_state_count"] <= 0:
        raise AssertionError("No deterministic budget frontier was exported")
    if any(row["slice"]["branch_history_merge_enabled"] is not True for row in report["budget_groups"]):
        raise AssertionError("A budget group did not use liveness-aware merging")
    if any(value is not False for value in report["limits"].values()):
        raise AssertionError("Static analysis cannot promote runtime or release flags")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_resume_next_hop_liveness.json").write_text(
        json.dumps(report, indent=2) + "\n")
    print("PINNED_FILELOAD_LIVENESS_MERGE_PASS",
          "groups", report["summary"]["budget_group_count"],
          "signatures", report["summary"]["seed_signature_count"],
          "complete", report["summary"]["complete_group_count"],
          "budget", report["summary"]["budget_exhausted_group_count"],
          "merged_paths", report["summary"]["equivalent_branch_histories_merged"],
          "frontier_states", report["summary"]["budget_frontier_state_count"],
          "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-deep-report", required=True, type=Path)
    parser.add_argument("--parent-followup-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_deep_report, args.parent_followup_report, args.parent_table_report, args.output)
