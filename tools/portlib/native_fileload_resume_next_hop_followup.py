"""Trace deduplicated child windows from the pinned FileLoad next-hop edges."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .native_fileload_next_hop import build_pointer_cells
from .native_fileload_table_cfg import (
    TABLE_START,
    TABLE_END,
    _bounded_branch_state_slice,
    _read_image,
    _restore_known_state,
    _state_signature,
)

MAIN_SHA256 = "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
MAIN_BYTES = 27701509
PARENT_REPORT_BYTES = 14527192
PARENT_REPORT_SHA256 = "0595f446df98d2b322920c95f40d48b64cb37c457de12833676afa28a58e5ddf"
TABLE_REPORT_BYTES = 202329303
TABLE_REPORT_SHA256 = "ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836"

LOOP_REFERENCE_PAGE = 0x2143000
STATIC_POINTER_VALUE_PAGE = 0x4371000
CHILD_WINDOW_BYTES = 0x100
CHILD_MAX_STATES = 256
EXPECTED_PARENT_SITES = ("0xc14000", "0xcd6574")
EXPECTED_FOLLOWUP_TARGETS = ("0xc14128", "0xc142a0", "0xcd6684")
EXPECTED_EDGE_TARGET_COUNTS = {
    "0xc1412c": 1, "0xc14228": 912, "0xc14254": 456,
    "0xc1425c": 456, "0xc14268": 912, "0xc1427c": 3192,
    "0xcd6678": 124,
}
EXPECTED_FOLLOWUP_TARGET_COUNTS = {
    "0xc14128": 5928, "0xc142a0": 1, "0xcd6684": 124,
}
EXPECTED_PARENT_SITE_COUNTS = {"0xc14000": 5929, "0xcd6574": 124}
EXPECTED_EDGE_KINDS = {"conditional": 3254, "unconditional": 1887, "fallthrough": 912}
EXPECTED_EDGE_COUNT = 6053
EXPECTED_SEED_COUNT = 42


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


def _address(value, label, text_size):
    result = _parse_hex(value, label)
    if (result & 3) or result + 4 > text_size:
        raise ValueError(label + " is unaligned or outside original AArch64 text")
    return result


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


def _validate_parent_lineage(lineage, followup_target, text_size):
    if not isinstance(lineage, list) or len(lineage) != 1:
        raise ValueError("Each next-hop edge must retain exactly one parent edge witness")
    parent = lineage[0]
    if not isinstance(parent, dict):
        raise ValueError("Parent edge lineage is malformed")
    site = parent.get("parent_reference_site")
    if site not in EXPECTED_PARENT_SITES:
        raise ValueError("Parent edge root is outside the pinned incomplete-loop set")
    if parent.get("parent_target_page") != hex(LOOP_REFERENCE_PAGE):
        raise ValueError("Parent edge reference page differs from the pinned loop page")
    if (parent.get("parent_reachable_state_count") != 4096
            or parent.get("parent_state_budget_exceeded") is not True
            or parent.get("parent_slice_complete") is not False):
        raise ValueError("Parent edge no longer carries the incomplete 4096-state witness")
    if parent.get("target") != followup_target:
        raise ValueError("Parent lineage target differs from the followed seed")
    if site == "0xc14000" and followup_target not in ("0xc14128", "0xc142a0"):
        raise ValueError("X8 loop lineage reached an unexpected follow-up target")
    if site == "0xcd6574" and followup_target != "0xcd6684":
        raise ValueError("X24 loop lineage reached an unexpected follow-up target")
    if parent.get("kind") not in EXPECTED_EDGE_KINDS:
        raise ValueError("Parent edge kind is not a recorded branch/fallthrough kind")
    _address(parent.get("from"), "Parent edge source", text_size)
    _address(parent.get("target"), "Parent edge target", text_size)
    return {
        "parent_reference_site": site,
        "parent_target_page": parent["parent_target_page"],
        "parent_reachable_state_count": parent["parent_reachable_state_count"],
        "parent_state_budget_exceeded": parent["parent_state_budget_exceeded"],
        "parent_slice_complete": parent["parent_slice_complete"],
        "from": parent["from"],
        "kind": parent["kind"],
        "target": parent["target"],
    }


def build_followup_seeds(edges, text_size):
    """Deduplicate only identical target, register-provenance and branch-path states."""
    if not isinstance(edges, list) or not edges:
        raise ValueError("Next-hop edge inventory must be a non-empty list")

    groups = {}
    edge_kinds = Counter()
    followup_counts = Counter()
    parent_counts = Counter()
    target_counts = Counter()

    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("Next-hop edge must be an object")
        followup_target = edge.get("followup_target")
        if followup_target not in EXPECTED_FOLLOWUP_TARGETS:
            raise ValueError("Next-hop parent target is outside the pinned root set")
        _address(followup_target, "Follow-up parent target", text_size)
        source = _address(edge.get("from"), "Next-hop edge source", text_size)
        target = _address(edge.get("target"), "Next-hop edge target", text_size)
        kind = edge.get("kind")
        if kind not in EXPECTED_EDGE_KINDS:
            raise ValueError("Next-hop edge kind is not a recorded branch/fallthrough kind")

        path = edge.get("branch_sites")
        if not isinstance(path, list) or not path:
            raise ValueError("Next-hop branch path must be a non-empty list")
        for branch_site in path:
            _address(branch_site, "Next-hop branch site", text_size)

        serialized_state = edge.get("register_state")
        known = _restore_known_state(serialized_state)
        lineage = _validate_parent_lineage(
            edge.get("source_edges"), followup_target, text_size
        )
        key = (target, _state_signature(known, bool(path)), tuple(path))
        group = groups.get(key)
        if group is None:
            group = {
                "target": target,
                "branch_sites": list(path),
                "register_state": serialized_state,
                "known": known,
                "source_edges": [],
            }
            groups[key] = group

        group["source_edges"].append({
            "followup_target": followup_target,
            "from": hex(source),
            "kind": kind,
            "target": hex(target),
            "branch_sites": list(path),
            "parent_lineage": lineage,
        })
        edge_kinds[kind] += 1
        followup_counts[followup_target] += 1
        parent_counts[lineage["parent_reference_site"]] += 1
        target_counts[hex(target)] += 1

    ordered = sorted(
        groups.values(),
        key=lambda row: (
            row["target"],
            tuple(row["branch_sites"]),
            json.dumps(row["register_state"], sort_keys=True, separators=(",", ":")),
        ),
    )
    return ordered, {
        "edge_kind_counts": dict(sorted(edge_kinds.items())),
        "followup_target_counts": dict(sorted(followup_counts.items())),
        "parent_reference_site_counts": dict(sorted(parent_counts.items())),
        "edge_target_counts": dict(sorted(target_counts.items())),
    }


def _validate_parent_report(report, table_digest, text_digest):
    if (not isinstance(report, dict)
            or report.get("status") != "PINNED_FILELOAD_BUDGET_LOOP_RESUME_NEXT_HOP_STATIC_ONLY"
            or report.get("original_main_sha256") != MAIN_SHA256
            or report.get("original_main_bytes") != MAIN_BYTES
            or report.get("parent_table_report_sha256") != table_digest
            or report.get("parent_table_report_bytes") != TABLE_REPORT_BYTES
            or report.get("text_sha256") != text_digest):
        raise ValueError("Parent next-hop report is not bound to the pinned original inputs")

    summary = report.get("summary")
    expected = {
        "parent_edge_count": 281,
        "unique_target_state_path_signature_count": 281,
        "duplicate_signature_count": 0,
        "selected_seed_count": 281,
        "stateful_slice_count": 281,
        "complete_window_count": 281,
        "incomplete_window_count": 0,
        "budget_exhausted_window_count": 0,
        "invalid_target_count": 0,
        "missing_target_edge_count": 0,
        "seed_budget_exceeded": False,
        "direct_table_write_candidate_count": 0,
        "direct_table_read_candidate_count": 0,
        "indexed_table_access_candidate_count": 0,
        "memory_loaded_alias_count": 0,
        "ambiguous_pointer_load_count": 0,
        "call_barrier_count": 429,
        "next_hop_edge_count": EXPECTED_EDGE_COUNT,
        "next_hop_target_counts": EXPECTED_EDGE_TARGET_COUNTS,
        "selected_parent_incomplete_reference_sites": [
            "0xab42e8", "0xc14000", "0xcd6574"
        ],
        "selected_seed_paths_exhaustive": False,
    }
    if not isinstance(summary, dict) or any(summary.get(k) != v for k, v in expected.items()):
        raise ValueError("Parent next-hop summary differs from the authenticated run")
    next_hop = report.get("next_hop")
    if not isinstance(next_hop, dict):
        raise ValueError("Parent next-hop result is missing")
    next_summary = next_hop.get("summary")
    if (not isinstance(next_summary, dict)
            or next_hop.get("status") != "PINNED_FILELOAD_BUDGET_LOOP_NEXT_HOP_STATIC_ONLY"
            or next_summary.get("next_hop_edge_count") != EXPECTED_EDGE_COUNT
            or next_summary.get("call_barrier_count") != 429
            or next_hop.get("call_targets_followed") is not False
            or next_hop.get("function_extents_verified") is not False
            or next_hop.get("runtime_values_verified") is not False
            or next_hop.get("parent_loop_paths_exhaustive") is not False):
        raise ValueError("Parent next-hop scope or call barrier changed")
    if (len(next_hop.get("stateful_slices", [])) != 281
            or len(next_hop.get("call_barriers", [])) != 429
            or len(next_hop.get("next_hop_edges", [])) != EXPECTED_EDGE_COUNT):
        raise ValueError("Parent next-hop arrays do not match their authenticated counts")

    scope = report.get("analysis_scope")
    required_true = (
        "original_main_bytes_verified",
        "resume_report_bytes_and_sha256_verified",
        "parent_table_report_bytes_and_sha256_verified",
        "all_three_incomplete_parent_loops_reconstructed",
        "all_281_parent_edges_preserved",
        "all_281_target_state_path_signatures_unique",
        "child_window_fixed_at_0x100",
        "child_state_budget_fixed_at_256",
    )
    required_false = (
        "parent_branch_path_witnesses_exhaustive",
        "child_branch_path_witnesses_exhaustive",
        "call_targets_followed",
        "function_extents_verified",
        "runtime_values_verified",
        "complete_writer_census_verified",
    )
    if (not isinstance(scope, dict)
            or any(scope.get(k) is not True for k in required_true)
            or any(scope.get(k) is not False for k in required_false)):
        raise ValueError("Parent next-hop analysis-scope flags changed")
    limits = report.get("limits")
    if not isinstance(limits, dict) or any(value is not False for value in limits.values()):
        raise ValueError("Parent next-hop report contains a positive runtime/ABI claim")
    return next_hop


def _pointer_cells_from_table_report(table_report):
    static_cells = table_report.get("static_pointer_cells")
    if (not isinstance(static_cells, dict)
            or static_cells.get("candidate_cell_count") != 214
            or len(static_cells.get("cells", [])) != 214
            or static_cells.get("target_page") != hex(STATIC_POINTER_VALUE_PAGE)):
        raise ValueError("Pinned 214-cell static pointer inventory changed")
    cells = build_pointer_cells(static_cells)
    if len(cells) != 214:
        raise ValueError("Unique static pointer-cell reconstruction changed")
    return cells


def inspect(main_bytes, parent_report_bytes, parent_table_report_bytes):
    if not isinstance(main_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(main_bytes)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")

    parent_report, parent_digest = _load_exact_json(
        parent_report_bytes, PARENT_REPORT_BYTES, PARENT_REPORT_SHA256,
        "Parent next-hop report",
    )
    table_report, table_digest = _load_exact_json(
        parent_table_report_bytes, TABLE_REPORT_BYTES, TABLE_REPORT_SHA256,
        "Parent table-pointer report",
    )
    if (not isinstance(table_report, dict)
            or table_report.get("status") !=
            "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or table_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Table-pointer parent is not bound to the pinned original main")

    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    next_hop = _validate_parent_report(parent_report, table_digest, text_digest)
    pointer_cells = _pointer_cells_from_table_report(table_report)

    edges = next_hop["next_hop_edges"]
    seeds, source_counts = build_followup_seeds(edges, len(text))
    if len(edges) != EXPECTED_EDGE_COUNT or len(seeds) != EXPECTED_SEED_COUNT:
        raise ValueError("Exact target/register/provenance/path seed count changed")
    if sum(len(seed["source_edges"]) for seed in seeds) != len(edges):
        raise ValueError("Deduplication did not preserve every source edge record")
    if source_counts["edge_kind_counts"] != EXPECTED_EDGE_KINDS:
        raise ValueError("Next-hop edge-kind distribution changed")
    if source_counts["followup_target_counts"] != EXPECTED_FOLLOWUP_TARGET_COUNTS:
        raise ValueError("Next-hop parent-target distribution changed")
    if source_counts["parent_reference_site_counts"] != EXPECTED_PARENT_SITE_COUNTS:
        raise ValueError("Next-hop parent-root lineage distribution changed")
    if source_counts["edge_target_counts"] != EXPECTED_EDGE_TARGET_COUNTS:
        raise ValueError("Next-hop target-PC distribution changed")

    slices = []
    writes, reads, indexed, aliases, ambiguous, calls, outgoing = (
        [], [], [], [], [], [], []
    )
    for seed in seeds:
        signature_payload = json.dumps(
            {
                "target": hex(seed["target"]),
                "branch_sites": seed["branch_sites"],
                "register_state": seed["register_state"],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        signature_sha = hashlib.sha256(signature_payload).hexdigest()
        result = _bounded_branch_state_slice(
            text,
            seed["target"],
            seed["known"],
            target_start=TABLE_START,
            target_end=TABLE_END,
            pointer_cells=pointer_cells,
            pointer_value_pages={STATIC_POINTER_VALUE_PAGE},
            window_bytes=CHILD_WINDOW_BYTES,
            max_states=CHILD_MAX_STATES,
            merge_branch_histories=False,
        )
        item = {
            "target": hex(seed["target"]),
            "branch_sites": seed["branch_sites"],
            "register_state": seed["register_state"],
            "seed_signature_sha256": signature_sha,
            "source_edge_count": len(seed["source_edges"]),
            "source_edges": seed["source_edges"],
            "slice": result,
        }
        slices.append(item)
        lineage = {
            "seed_target": item["target"],
            "seed_signature_sha256": signature_sha,
            "source_edge_count": item["source_edge_count"],
        }
        writes.extend({**lineage, **row} for row in result["direct_table_write_candidates"])
        reads.extend({**lineage, **row} for row in result["direct_table_read_candidates"])
        indexed.extend({**lineage, **row} for row in result["indexed_table_access_candidates"])
        aliases.extend({**lineage, **row} for row in result["memory_loaded_aliases"])
        ambiguous.extend({**lineage, **row} for row in result["ambiguous_pointer_loads"])
        calls.extend({**lineage, **row} for row in result["call_barriers"])
        outgoing.extend({**lineage, **row} for row in result["out_of_window_edges"])

    complete_count = sum(item["slice"]["bounded_slice_complete"] for item in slices)
    budget_count = sum(item["slice"]["instruction_budget_exceeded"] for item in slices)
    target_counts = dict(sorted(Counter(row["target"] for row in outgoing).items()))
    summary = {
        "parent_edge_count": len(edges),
        "unique_target_state_path_signature_count": len(seeds),
        "duplicate_signature_count": len(edges) - len(seeds),
        "selected_seed_count": len(slices),
        "stateful_slice_count": len(slices),
        "complete_window_count": complete_count,
        "incomplete_window_count": len(slices) - complete_count,
        "budget_exhausted_window_count": budget_count,
        "undecodable_word_count": sum(len(item["slice"]["undecodable_words"]) for item in slices),
        "direct_table_write_candidate_count": len(writes),
        "direct_table_read_candidate_count": len(reads),
        "indexed_table_access_candidate_count": len(indexed),
        "memory_loaded_alias_count": len(aliases),
        "ambiguous_pointer_load_count": len(ambiguous),
        "call_barrier_count": len(calls),
        "next_hop_edge_count": len(outgoing),
        "next_hop_target_counts": target_counts,
        "source_followup_target_counts": source_counts["followup_target_counts"],
        "source_parent_reference_site_counts": source_counts["parent_reference_site_counts"],
        "source_edge_kind_counts": source_counts["edge_kind_counts"],
        "selected_seed_paths_exhaustive": False,
    }
    return {
        "status": "PINNED_FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_STATIC_ONLY",
        "original_main_sha256": main_digest,
        "original_main_bytes": len(raw_main),
        "text_sha256": text_digest,
        "parent_report_sha256": parent_digest,
        "parent_report_bytes": PARENT_REPORT_BYTES,
        "parent_table_report_sha256": table_digest,
        "parent_table_report_bytes": TABLE_REPORT_BYTES,
        "loop_reference_page": hex(LOOP_REFERENCE_PAGE),
        "static_pointer_value_page": hex(STATIC_POINTER_VALUE_PAGE),
        "child_window_bytes": CHILD_WINDOW_BYTES,
        "child_max_states": CHILD_MAX_STATES,
        "static_pointer_cell_count": len(pointer_cells),
        "summary": summary,
        "followup": {
            "status": "BOUNDED_FILELOAD_NEXT_HOP_FOLLOWUP_STATIC_ONLY",
            "stateful_slices": slices,
            "direct_table_write_candidates": writes,
            "direct_table_read_candidates": reads,
            "indexed_table_access_candidates": indexed,
            "memory_loaded_aliases": aliases,
            "ambiguous_pointer_loads": ambiguous,
            "call_barriers": calls,
            "next_hop_edges": outgoing,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "branch_path_witnesses_exhaustive": False,
        },
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "parent_report_bytes_and_sha256_verified": True,
            "parent_table_report_bytes_and_sha256_verified": True,
            "all_6053_parent_next_hop_edges_validated": True,
            "all_42_target_register_provenance_path_signatures_reconstructed": True,
            "all_parent_lineage_records_preserved": True,
            "child_window_fixed_at_0x100": True,
            "child_state_budget_fixed_at_256": True,
            "static_pointer_cell_inventory_fixed_at_214": True,
            "loop_reference_page_kept_at_0x2143000": True,
            "static_pointer_value_page_kept_at_0x4371000": True,
            "branch_path_witnesses_exhaustive": False,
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


def run(main, parent_report, parent_table_report, output):
    raw_main = main.read_bytes()
    raw_parent = parent_report.read_bytes()
    raw_table = parent_table_report.read_bytes()
    report = inspect(raw_main, raw_parent, raw_table)
    assert report["summary"]["parent_edge_count"] == EXPECTED_EDGE_COUNT
    assert report["summary"]["unique_target_state_path_signature_count"] == EXPECTED_SEED_COUNT
    assert report["summary"]["duplicate_signature_count"] == EXPECTED_EDGE_COUNT - EXPECTED_SEED_COUNT
    assert report["analysis_scope"]["all_parent_lineage_records_preserved"] is True
    assert all(value is False for value in report["limits"].values())

    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    _expect_reject(lambda: inspect(bytes(changed_main), raw_parent, raw_table), "mutated original main")
    _expect_reject(lambda: inspect(raw_main, raw_parent + b"x", raw_table), "mutated parent report")
    _expect_reject(lambda: inspect(raw_main, raw_parent, raw_table + b"x"), "mutated table report")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_resume_next_hop_followup.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_PASS",
        "edges", report["summary"]["parent_edge_count"],
        "seeds", report["summary"]["unique_target_state_path_signature_count"],
        "duplicates", report["summary"]["duplicate_signature_count"],
        "windows", report["summary"]["stateful_slice_count"],
        "complete", report["summary"]["complete_window_count"],
        "budget_exhausted", report["summary"]["budget_exhausted_window_count"],
        "writes", report["summary"]["direct_table_write_candidate_count"],
        "reads", report["summary"]["direct_table_read_candidate_count"],
        "calls", report["summary"]["call_barrier_count"],
        "next_edges", report["summary"]["next_hop_edge_count"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


def _expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.parent_table_report, args.output)
