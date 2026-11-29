"""Resume only exhausted FileLoad windows and trace their preserved next-hop edges."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .native_fileload_resume_next_hop_followup import (
    MAIN_SHA256, MAIN_BYTES, TABLE_REPORT_BYTES, TABLE_REPORT_SHA256,
    STATIC_POINTER_VALUE_PAGE, CHILD_WINDOW_BYTES, _load_exact_json,
    _pointer_cells_from_table_report,
)
from .native_fileload_table_cfg import (
    TABLE_START, TABLE_END, _bounded_branch_state_slice, _read_image,
    _restore_known_state, _state_signature,
)

PARENT_REPORT_BYTES = 4297494
PARENT_REPORT_SHA256 = "5dbf019d72b713df2afc5ee6f88c8d4e04293f7c3ff739550476dad10352dedb"
RESUME_MAX_STATES = 4096
EDGE_MAX_STATES = 256
EXPECTED_RESUME_SIGNATURES = {
    "055291c5c355128c9c6ddf0d6cf5ab36f843f33b7f700716ca63e5db3da5e107",
    "6bf516bab0bb9d56bc2094f1490e6d6c0b1f1736f2527e800fd48e47eb1ac796",
    "90aee354bf62506684cda783e8e71e03a65e368fe1b1e29fc9f01e5b85a67be4",
    "5ca9e31ea674f1ba47c2908866ed731a0ac8c55a1730fff30df501479a2a89c4",
    "1e623e8948f6a0abcde448a64d06632aedf7959dc68900d82692e2a07d9a70d4",
    "f21d7a192dadf4242ca2dd2555980abfcd30e2a374cd5ddd19cafedef01e9dde",
    "67e2d8883d5c1c2cf94edc7dc3034b74004188ab17330919f83b83a64638e18a",
}
EXPECTED_RESUME_TARGET_COUNTS = {"0xc14228": 6, "0xcd6678": 1}
EXPECTED_RESUME_WINDOW_SHA256 = {
    "0xc14228": "67c0b0fbdb77056597b0419b9a641d9f0ed42cc482a1ccb7dc65a9182cca5744",
    "0xcd6678": "d29dea05c5378b500515ab0fa4890369438aed70bafb9c05c8e3109bd8e6bab8",
}
EXPECTED_EDGE_TARGET_COUNTS = {
    "0xc1422c": 6, "0xc14254": 3, "0xc1425c": 3,
    "0xc14268": 6, "0xc1427c": 21,
}
EXPECTED_EDGE_KIND_COUNTS = {"conditional": 21, "fallthrough": 6, "unconditional": 12}
EXPECTED_EDGE_SEED_TARGET = "0xc1412c"
EXPECTED_EDGE_SEED_SIGNATURE = "00c77bf11698282ea461b3b1ef9d853673e1f16b04421ebf3e34193f4730ae54"


def _canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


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


def _register_state(raw, label):
    if not isinstance(raw, dict) or not raw:
        raise ValueError(label + " register state must be a non-empty object")
    return _restore_known_state(raw)


def _validate_resume_row(row, text_size):
    if not isinstance(row, dict):
        raise ValueError("Resume signature row must be an object")
    target = row.get("target")
    if target not in EXPECTED_RESUME_TARGET_COUNTS:
        raise ValueError("Resume target is outside the pinned exhausted-window set")
    target_address = _address(target, "Resume target", text_size)
    branch_sites = row.get("branch_sites")
    if not isinstance(branch_sites, list) or not branch_sites:
        raise ValueError("Resume branch path must be a non-empty list")
    for site in branch_sites:
        _address(site, "Resume branch site", text_size)
    state = row.get("register_state")
    known = _register_state(state, "Resume")
    expected_signature = _digest({
        "target": target, "branch_sites": branch_sites, "register_state": state,
    })
    if row.get("seed_signature_sha256") != expected_signature:
        raise ValueError("Resume target/register/path signature digest mismatch")
    slice_row = row.get("slice")
    if not isinstance(slice_row, dict):
        raise ValueError("Resume slice evidence is missing")
    if (slice_row.get("site") != target
            or slice_row.get("window_end_exclusive") != hex(target_address + CHILD_WINDOW_BYTES)
            or slice_row.get("window_sha256") != EXPECTED_RESUME_WINDOW_SHA256[target]
            or slice_row.get("reachable_state_count") != 256
            or slice_row.get("instruction_budget_exceeded") is not True
            or slice_row.get("bounded_slice_complete") is not False):
        raise ValueError("Resume row no longer matches its exact 256-state parent witness")
    expected_source_count = 152 if target == "0xc14228" else 62
    source_edges = row.get("source_edges")
    if (row.get("source_edge_count") != expected_source_count
            or not isinstance(source_edges, list)
            or len(source_edges) != expected_source_count):
        raise ValueError("Resume source-edge lineage count changed")
    return {
        "target": target, "branch_sites": list(branch_sites),
        "register_state": state, "known": known,
        "seed_signature_sha256": expected_signature,
        "source_edge_count": expected_source_count,
        "source_edges_sha256": _digest(source_edges),
    }


def build_resume_execution_groups(rows, text_size):
    """Group equivalent target/register states but retain every branch-path signature."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("Resume rows must be a non-empty list")
    groups = {}
    signatures = set()
    for row in rows:
        valid = _validate_resume_row(row, text_size)
        signature = valid["seed_signature_sha256"]
        if signature in signatures:
            raise ValueError("Duplicate resume branch-path signature")
        signatures.add(signature)
        key = (
            valid["target"],
            _state_signature(valid["known"], True),
            _canonical_bytes(valid["register_state"]),
        )
        group = groups.get(key)
        if group is None:
            group = {
                "target": valid["target"],
                "register_state": valid["register_state"],
                "known": valid["known"],
                "execution_group_sha256": _digest({
                    "target": valid["target"], "register_state": valid["register_state"],
                }),
                "signatures": [],
            }
            groups[key] = group
        group["signatures"].append({
            "target": valid["target"],
            "branch_sites": valid["branch_sites"],
            "register_state": valid["register_state"],
            "seed_signature_sha256": signature,
            "source_edge_count": valid["source_edge_count"],
            "source_edges_sha256": valid["source_edges_sha256"],
        })
    ordered = sorted(groups.values(), key=lambda item: (item["target"], item["execution_group_sha256"]))
    for group in ordered:
        group["signatures"].sort(key=lambda item: item["seed_signature_sha256"])
    return ordered


def _validate_edge(edge, text_size):
    if not isinstance(edge, dict):
        raise ValueError("Next-hop edge must be an object")
    if (edge.get("seed_target") != EXPECTED_EDGE_SEED_TARGET
            or edge.get("seed_signature_sha256") != EXPECTED_EDGE_SEED_SIGNATURE
            or edge.get("source_edge_count") != 1):
        raise ValueError("Next-hop edge seed lineage changed")
    source = _address(edge.get("from"), "Next-hop source", text_size)
    target_text = edge.get("target")
    if target_text not in EXPECTED_EDGE_TARGET_COUNTS:
        raise ValueError("Next-hop target is outside the pinned target set")
    target = _address(target_text, "Next-hop target", text_size)
    kind = edge.get("kind")
    if kind not in EXPECTED_EDGE_KIND_COUNTS:
        raise ValueError("Next-hop edge kind is not a recorded branch/fallthrough kind")
    path = edge.get("branch_sites")
    if not isinstance(path, list) or not path:
        raise ValueError("Next-hop branch path must be a non-empty list")
    for site in path:
        _address(site, "Next-hop branch site", text_size)
    state = edge.get("register_state")
    known = _register_state(state, "Next-hop")
    signature = _digest({
        "seed_target": edge["seed_target"],
        "seed_signature_sha256": edge["seed_signature_sha256"],
        "source_edge_count": edge["source_edge_count"],
        "from": edge["from"], "kind": kind, "target": target_text,
        "branch_sites": path, "register_state": state,
    })
    return {
        "seed_target": edge["seed_target"],
        "seed_signature_sha256": edge["seed_signature_sha256"],
        "source_edge_count": 1, "from": edge["from"], "from_address": source,
        "kind": kind, "target": target_text, "target_address": target,
        "branch_sites": list(path), "register_state": state, "known": known,
        "edge_signature_sha256": signature,
    }


def build_edge_execution_groups(edges, text_size):
    """Trace once per target/register state while preserving all edge/path records."""
    if not isinstance(edges, list) or not edges:
        raise ValueError("Next-hop edge inventory must be a non-empty list")
    groups, signatures, paths = {}, set(), set()
    target_counts, kind_counts = Counter(), Counter()
    records = []
    for edge in edges:
        valid = _validate_edge(edge, text_size)
        signature = valid["edge_signature_sha256"]
        if signature in signatures:
            raise ValueError("Duplicate next-hop edge signature")
        signatures.add(signature)
        path_key = tuple(valid["branch_sites"])
        if path_key in paths:
            raise ValueError("Duplicate next-hop branch-path witness")
        paths.add(path_key)
        key = (
            valid["target"],
            _state_signature(valid["known"], True),
            _canonical_bytes(valid["register_state"]),
        )
        group = groups.get(key)
        if group is None:
            group = {
                "target": valid["target"],
                "register_state": valid["register_state"],
                "known": valid["known"],
                "execution_group_sha256": _digest({
                    "target": valid["target"], "register_state": valid["register_state"],
                }),
                "edge_signature_sha256s": [],
            }
            groups[key] = group
        group["edge_signature_sha256s"].append(signature)
        records.append({
            key: value for key, value in valid.items()
            if key not in ("known", "from_address", "target_address")
        })
        target_counts[valid["target"]] += 1
        kind_counts[valid["kind"]] += 1
    ordered = sorted(groups.values(), key=lambda item: (item["target"], item["execution_group_sha256"]))
    for group in ordered:
        group["edge_signature_sha256s"].sort()
    records.sort(key=lambda item: item["edge_signature_sha256"])
    return ordered, records, dict(sorted(target_counts.items())), dict(sorted(kind_counts.items()))


def _validate_parent_report(report, table_digest, text_digest):
    if (not isinstance(report, dict)
            or report.get("status") != "PINNED_FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_STATIC_ONLY"
            or report.get("original_main_sha256") != MAIN_SHA256
            or report.get("original_main_bytes") != MAIN_BYTES
            or report.get("parent_table_report_sha256") != table_digest
            or report.get("parent_table_report_bytes") != TABLE_REPORT_BYTES
            or report.get("text_sha256") != text_digest
            or report.get("child_window_bytes") != CHILD_WINDOW_BYTES
            or report.get("child_max_states") != EDGE_MAX_STATES
            or report.get("static_pointer_cell_count") != 214
            or report.get("loop_reference_page") != "0x2143000"
            or report.get("static_pointer_value_page") != hex(STATIC_POINTER_VALUE_PAGE)):
        raise ValueError("Parent follow-up report is not bound to the pinned original inputs")
    summary = report.get("summary")
    expected = {
        "parent_edge_count": 6053,
        "unique_target_state_path_signature_count": 42,
        "duplicate_signature_count": 6011,
        "selected_seed_count": 42,
        "stateful_slice_count": 42,
        "complete_window_count": 35,
        "incomplete_window_count": 7,
        "budget_exhausted_window_count": 7,
        "undecodable_word_count": 0,
        "direct_table_write_candidate_count": 0,
        "direct_table_read_candidate_count": 0,
        "indexed_table_access_candidate_count": 0,
        "memory_loaded_alias_count": 0,
        "ambiguous_pointer_load_count": 0,
        "call_barrier_count": 6,
        "next_hop_edge_count": 39,
        "next_hop_target_counts": EXPECTED_EDGE_TARGET_COUNTS,
        "selected_seed_paths_exhaustive": False,
    }
    if not isinstance(summary, dict) or any(summary.get(key) != value for key, value in expected.items()):
        raise ValueError("Parent follow-up summary differs from the authenticated run")
    followup = report.get("followup")
    if (not isinstance(followup, dict)
            or followup.get("status") != "BOUNDED_FILELOAD_NEXT_HOP_FOLLOWUP_STATIC_ONLY"
            or len(followup.get("stateful_slices", [])) != 42
            or len(followup.get("call_barriers", [])) != 6
            or len(followup.get("next_hop_edges", [])) != 39
            or followup.get("call_targets_followed") is not False
            or followup.get("function_extents_verified") is not False
            or followup.get("runtime_values_verified") is not False
            or followup.get("branch_path_witnesses_exhaustive") is not False):
        raise ValueError("Parent follow-up arrays or scope changed")
    scope = report.get("analysis_scope")
    required_true = (
        "original_main_bytes_verified", "parent_report_bytes_and_sha256_verified",
        "parent_table_report_bytes_and_sha256_verified",
        "all_6053_parent_next_hop_edges_validated",
        "all_42_target_register_provenance_path_signatures_reconstructed",
        "all_parent_lineage_records_preserved", "child_window_fixed_at_0x100",
        "child_state_budget_fixed_at_256", "static_pointer_cell_inventory_fixed_at_214",
        "loop_reference_page_kept_at_0x2143000", "static_pointer_value_page_kept_at_0x4371000",
    )
    required_false = (
        "branch_path_witnesses_exhaustive", "call_targets_followed",
        "function_extents_verified", "runtime_values_verified", "complete_writer_census_verified",
    )
    if (not isinstance(scope, dict)
            or any(scope.get(key) is not True for key in required_true)
            or any(scope.get(key) is not False for key in required_false)):
        raise ValueError("Parent follow-up analysis-scope flags changed")
    limits = report.get("limits")
    if not isinstance(limits, dict) or any(value is not False for value in limits.values()):
        raise ValueError("Parent follow-up report contains a positive runtime/ABI claim")
    return followup


def _trace_groups(text, groups, pointer_cells, max_states):
    results = []
    for group in groups:
        result = _bounded_branch_state_slice(
            text, _parse_hex(group["target"], "Trace target"), group["known"],
            target_start=TABLE_START, target_end=TABLE_END,
            pointer_cells=pointer_cells,
            pointer_value_pages={STATIC_POINTER_VALUE_PAGE},
            window_bytes=CHILD_WINDOW_BYTES, max_states=max_states,
            merge_branch_histories=False,
        )
        signatures = group.get("signatures", group.get("edge_signature_sha256s", []))
        results.append({
            "target": group["target"],
            "register_state": group["register_state"],
            "execution_group_sha256": group["execution_group_sha256"],
            "signature_count": len(signatures),
            "signature_sha256s": (
                [item["seed_signature_sha256"] for item in signatures]
                if "signatures" in group else list(signatures)
            ),
            "slice": result,
        })
    return results


def _aggregate(results):
    names = ("writes", "reads", "indexed", "aliases", "ambiguous", "calls", "outgoing")
    aggregate = {name: [] for name in names}
    keys = {
        "writes": "direct_table_write_candidates",
        "reads": "direct_table_read_candidates",
        "indexed": "indexed_table_access_candidates",
        "aliases": "memory_loaded_aliases",
        "ambiguous": "ambiguous_pointer_loads",
        "calls": "call_barriers",
        "outgoing": "out_of_window_edges",
    }
    for group in results:
        lineage = {
            "seed_target": group["target"],
            "execution_group_sha256": group["execution_group_sha256"],
            "signature_count": group["signature_count"],
        }
        for name, field in keys.items():
            aggregate[name].extend({**lineage, **row} for row in group["slice"][field])
    return aggregate


def inspect(main_bytes, parent_report_bytes, parent_table_report_bytes):
    if not isinstance(main_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw_main = bytes(main_bytes)
    main_digest = hashlib.sha256(raw_main).hexdigest()
    if len(raw_main) != MAIN_BYTES or main_digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")
    parent_report, parent_digest = _load_exact_json(
        parent_report_bytes, PARENT_REPORT_BYTES, PARENT_REPORT_SHA256, "Parent follow-up report",
    )
    table_report, table_digest = _load_exact_json(
        parent_table_report_bytes, TABLE_REPORT_BYTES, TABLE_REPORT_SHA256, "Parent table-pointer report",
    )
    if (not isinstance(table_report, dict)
            or table_report.get("status") != "PINNED_FILELOAD_TABLE_CFG_BRANCH_AND_STATIC_ALIAS_CENSUS_STATIC_ONLY"
            or table_report.get("original_main_sha256") != MAIN_SHA256):
        raise ValueError("Table-pointer parent is not bound to the pinned original main")
    segments, _memory = _read_image(raw_main)
    if len(segments) != 3 or segments[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = segments[0][1]
    text_digest = hashlib.sha256(text).hexdigest()
    followup = _validate_parent_report(parent_report, table_digest, text_digest)
    pointer_cells = _pointer_cells_from_table_report(table_report)

    parent_slices = followup["stateful_slices"]
    budget_rows = [
        row for row in parent_slices
        if isinstance(row, dict) and isinstance(row.get("slice"), dict)
        and row["slice"].get("instruction_budget_exceeded") is True
    ]
    if len(budget_rows) != 7:
        raise ValueError("Parent no longer has exactly seven exhausted child windows")
    resume_targets = dict(sorted(Counter(row.get("target") for row in budget_rows).items()))
    if resume_targets != EXPECTED_RESUME_TARGET_COUNTS:
        raise ValueError("Exhausted child-window target distribution changed")
    if {row.get("seed_signature_sha256") for row in budget_rows} != EXPECTED_RESUME_SIGNATURES:
        raise ValueError("Exhausted child-window path signatures changed")
    resume_groups = build_resume_execution_groups(budget_rows, len(text))
    if len(resume_groups) != 2 or sum(len(group["signatures"]) for group in resume_groups) != 7:
        raise ValueError("Resume execution grouping did not preserve seven signatures")

    edge_groups, edge_records, edge_target_counts, edge_kind_counts = build_edge_execution_groups(
        followup["next_hop_edges"], len(text)
    )
    if (len(edge_records) != 39 or len(edge_groups) != 5
            or edge_target_counts != EXPECTED_EDGE_TARGET_COUNTS
            or edge_kind_counts != EXPECTED_EDGE_KIND_COUNTS):
        raise ValueError("The 39 next-hop edge signatures or target/kind distribution changed")

    resumed = _trace_groups(text, resume_groups, pointer_cells, RESUME_MAX_STATES)
    traced_edges = _trace_groups(text, edge_groups, pointer_cells, EDGE_MAX_STATES)
    resume_aggregate, edge_aggregate = _aggregate(resumed), _aggregate(traced_edges)

    resume_group_by_signature = {
        row["seed_signature_sha256"]: group["execution_group_sha256"]
        for group in resume_groups for row in group["signatures"]
    }
    resume_signatures = [
        {**row, "execution_group_sha256": resume_group_by_signature[row["seed_signature_sha256"]]}
        for group in resume_groups for row in group["signatures"]
    ]
    edge_group_by_signature = {
        signature: group["execution_group_sha256"]
        for group in edge_groups for signature in group["edge_signature_sha256s"]
    }
    for row in edge_records:
        row["execution_group_sha256"] = edge_group_by_signature[row["edge_signature_sha256"]]

    resume_complete = sum(group["slice"]["bounded_slice_complete"] for group in resumed)
    resume_budget = sum(group["slice"]["instruction_budget_exceeded"] for group in resumed)
    edge_complete = sum(group["slice"]["bounded_slice_complete"] for group in traced_edges)
    edge_budget = sum(group["slice"]["instruction_budget_exceeded"] for group in traced_edges)
    outgoing = resume_aggregate["outgoing"] + edge_aggregate["outgoing"]
    summary = {
        "resume_signature_count": len(resume_signatures),
        "resume_execution_group_count": len(resumed),
        "resume_complete_execution_group_count": resume_complete,
        "resume_budget_exhausted_execution_group_count": resume_budget,
        "resume_reachable_state_count": sum(group["slice"]["reachable_state_count"] for group in resumed),
        "next_hop_edge_record_count": len(edge_records),
        "next_hop_edge_execution_group_count": len(traced_edges),
        "next_hop_edge_complete_execution_group_count": edge_complete,
        "next_hop_edge_budget_exhausted_execution_group_count": edge_budget,
        "next_hop_edge_reachable_state_count": sum(group["slice"]["reachable_state_count"] for group in traced_edges),
        "direct_table_write_candidate_count": len(resume_aggregate["writes"]) + len(edge_aggregate["writes"]),
        "direct_table_read_candidate_count": len(resume_aggregate["reads"]) + len(edge_aggregate["reads"]),
        "indexed_table_access_candidate_count": len(resume_aggregate["indexed"]) + len(edge_aggregate["indexed"]),
        "memory_loaded_alias_count": len(resume_aggregate["aliases"]) + len(edge_aggregate["aliases"]),
        "ambiguous_pointer_load_count": len(resume_aggregate["ambiguous"]) + len(edge_aggregate["ambiguous"]),
        "call_barrier_count": len(resume_aggregate["calls"]) + len(edge_aggregate["calls"]),
        "out_of_window_edge_count": len(outgoing),
        "out_of_window_target_counts": dict(sorted(Counter(row["target"] for row in outgoing).items())),
        "resume_target_counts": resume_targets,
        "next_hop_target_counts": edge_target_counts,
        "next_hop_edge_kind_counts": edge_kind_counts,
    }
    return {
        "status": "PINNED_FILELOAD_RESUME_NEXT_HOP_DEEP_STATIC_ONLY",
        "original_main_sha256": main_digest, "original_main_bytes": len(raw_main),
        "text_sha256": text_digest, "parent_report_sha256": parent_digest,
        "parent_report_bytes": PARENT_REPORT_BYTES,
        "parent_table_report_sha256": table_digest,
        "parent_table_report_bytes": TABLE_REPORT_BYTES,
        "child_window_bytes": CHILD_WINDOW_BYTES,
        "resume_max_states": RESUME_MAX_STATES,
        "next_hop_edge_max_states": EDGE_MAX_STATES,
        "static_pointer_cell_count": len(pointer_cells),
        "summary": summary,
        "resume": {
            "status": "BOUNDED_EXHAUSTED_WINDOW_RESUME_STATIC_ONLY",
            "signatures": resume_signatures, "execution_groups": resumed,
            "direct_table_write_candidates": resume_aggregate["writes"],
            "direct_table_read_candidates": resume_aggregate["reads"],
            "indexed_table_access_candidates": resume_aggregate["indexed"],
            "memory_loaded_aliases": resume_aggregate["aliases"],
            "ambiguous_pointer_loads": resume_aggregate["ambiguous"],
            "call_barriers": resume_aggregate["calls"],
            "out_of_window_edges": resume_aggregate["outgoing"],
        },
        "next_hop_edges": {
            "status": "BOUNDED_39_EDGE_TRACE_STATIC_ONLY",
            "edge_signatures": edge_records, "execution_groups": traced_edges,
            "direct_table_write_candidates": edge_aggregate["writes"],
            "direct_table_read_candidates": edge_aggregate["reads"],
            "indexed_table_access_candidates": edge_aggregate["indexed"],
            "memory_loaded_aliases": edge_aggregate["aliases"],
            "ambiguous_pointer_loads": edge_aggregate["ambiguous"],
            "call_barriers": edge_aggregate["calls"],
            "out_of_window_edges": edge_aggregate["outgoing"],
        },
        "analysis_scope": {
            "original_main_bytes_verified": True,
            "parent_followup_report_bytes_and_sha256_verified": True,
            "parent_table_report_bytes_and_sha256_verified": True,
            "all_seven_exhausted_window_signatures_preserved": True,
            "equivalent_resume_states_deduplicated_without_dropping_paths": True,
            "resume_window_fixed_at_0x100": True,
            "resume_state_budget_fixed_at_4096": True,
            "all_39_next_hop_edge_signatures_preserved": True,
            "next_hop_edge_windows_fixed_at_0x100": True,
            "next_hop_edge_state_budget_fixed_at_256": True,
            "static_pointer_cell_inventory_fixed_at_214": True,
            "call_targets_followed": False,
            "function_extents_verified": False,
            "runtime_values_verified": False,
            "branch_path_witnesses_exhaustive": False,
            "complete_writer_census_verified": False,
        },
        "limits": {
            "native_consumer_abi_verified": False,
            "object_type_verified": False,
            "ownership_lifecycle_verified": False,
            "callback_identity_or_invocation_verified": False,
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


def _expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def run(main, parent_report, parent_table_report, output):
    raw_main, raw_parent, raw_table = main.read_bytes(), parent_report.read_bytes(), parent_table_report.read_bytes()
    report = inspect(raw_main, raw_parent, raw_table)
    assert report["summary"]["resume_signature_count"] == 7
    assert report["summary"]["resume_execution_group_count"] == 2
    assert report["summary"]["next_hop_edge_record_count"] == 39
    assert report["summary"]["next_hop_edge_execution_group_count"] == 5
    assert report["analysis_scope"]["all_seven_exhausted_window_signatures_preserved"] is True
    assert report["analysis_scope"]["all_39_next_hop_edge_signatures_preserved"] is True
    assert all(value is False for value in report["limits"].values())
    changed_main = bytearray(raw_main)
    changed_main[0] ^= 1
    _expect_reject(lambda: inspect(bytes(changed_main), raw_parent, raw_table), "mutated original main")
    _expect_reject(lambda: inspect(raw_main, raw_parent + b"x", raw_table), "mutated parent report")
    _expect_reject(lambda: inspect(raw_main, raw_parent, raw_table + b"x"), "mutated table report")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_resume_next_hop_deep.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        "PINNED_FILELOAD_RESUME_NEXT_HOP_DEEP_PASS",
        "resume_signatures", report["summary"]["resume_signature_count"],
        "resume_groups", report["summary"]["resume_execution_group_count"],
        "edge_records", report["summary"]["next_hop_edge_record_count"],
        "edge_groups", report["summary"]["next_hop_edge_execution_group_count"],
        "resume_complete", report["summary"]["resume_complete_execution_group_count"],
        "resume_budget", report["summary"]["resume_budget_exhausted_execution_group_count"],
        "edge_complete", report["summary"]["next_hop_edge_complete_execution_group_count"],
        "edge_budget", report["summary"]["next_hop_edge_budget_exhausted_execution_group_count"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-report", required=True, type=Path)
    parser.add_argument("--parent-table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.parent_report, args.parent_table_report, args.output)
