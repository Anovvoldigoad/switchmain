"""Synthetic regressions and exact-main FileLoad budget-loop continuation."""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from portlib.native_fileload_table_cfg import (
    TABLE_END,
    TABLE_START,
    _bounded_branch_state_slice,
)
from portlib.native_fileload_budget_loop_continuation import (
    inspect,
    resume_budget_exhausted_slices,
    resume_next_generation_budget_slices,
    trace_next_generation,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_str64(rt, rn, displacement):
    if displacement < 0 or (displacement & 7) or displacement // 8 >= 1 << 12:
        raise ValueError("STR displacement is outside the unsigned scaled range")
    return 0xF9000000 | ((displacement // 8) << 10) | (rn << 5) | rt


def encode_add_imm(rd, rn, immediate):
    if not 0 <= immediate < (1 << 12):
        raise ValueError("ADD immediate is outside the 12-bit range")
    return 0x91000000 | (immediate << 10) | (rn << 5) | rd


def encode_b(pc, target):
    delta = target - pc
    if delta & 3:
        raise ValueError("B target must be instruction aligned")
    immediate = delta >> 2
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("B target is out of range")
    return 0x14000000 | (immediate & 0x3FFFFFF)


def encode_b_cond(pc, target, condition=0):
    delta = target - pc
    if delta & 3:
        raise ValueError("B.cond target must be instruction aligned")
    immediate = delta >> 2
    if not -(1 << 18) <= immediate < (1 << 18):
        raise ValueError("B.cond target is out of range")
    return 0x54000000 | ((immediate & 0x7FFFF) << 5) | condition


def state(address):
    return {
        "x8": {
            "address": address,
            "dynamic_terms": [],
            "chain": [{"site": "0x10", "kind": "SYNTHETIC_POINTER_SEED"}],
        }
    }


def ancestor(text_from="0x20", target="0x40", root="0xc14000"):
    return {
        "parent_reference_site": root,
        "parent_target_page": "0x2143000",
        "parent_reachable_state_count": 4096,
        "parent_state_budget_exceeded": True,
        "parent_slice_complete": False,
        "from": text_from,
        "kind": "conditional",
        "target": target,
    }


def edge(target="0x40", address=TABLE_START, source="0x3c",
         branch_sites=None, parent_from="0x20"):
    path = ["0x3c"] if branch_sites is None else list(branch_sites)
    return {
        "followup_target": "0x40",
        "from": source,
        "kind": "unconditional",
        "target": target,
        "branch_sites": path,
        "register_state": state(address),
        "source_edges": [ancestor(parent_from, "0x40")],
    }


def synthetic_text():
    code = bytearray(0x1000)
    put_word(code, 0x40, encode_str64(1, 8, 0))
    put_word(code, 0x44, 0xD65F03C0)  # RET
    return bytes(code)


def synthetic_branch_diamond(stages=10):
    code = bytearray(0x100)
    for index in range(stages):
        pc = index * 8
        put_word(code, pc, encode_b_cond(pc, pc + 8))
        put_word(code, pc + 4, 0xD503201F)  # NOP
    put_word(code, stages * 8, 0xD65F03C0)  # RET
    return bytes(code)


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def budget_row(code):
    parent_slice = _bounded_branch_state_slice(
        code,
        0,
        {},
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells={},
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=0x100,
        max_states=256,
    )
    assert parent_slice["instruction_budget_exceeded"] is True
    assert parent_slice["bounded_slice_complete"] is False
    return {
        "target": "0x0",
        "branch_sites": [],
        "source_signature_sha256": hashlib.sha256(json.dumps({
            "target": "0x0",
            "register_state": {},
            "branch_sites": [],
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
        "register_state": {},
        "root_reference_sites": ["0xc14000"],
        "ancestor_edges": [ancestor()],
        "slice": parent_slice,
    }


def synthetic_budget_resume():
    code = synthetic_branch_diamond()
    row = budget_row(code)
    report = resume_budget_exhausted_slices(code, [row], {}, max_states=4096)
    assert report["summary"]["resumed_window_count"] == 1
    assert report["summary"]["complete_window_count"] == 1
    assert report["summary"]["still_budget_exhausted_window_count"] == 0
    resumed = report["windows"][0]["resumed_slice"]
    assert resumed["window_sha256"] == row["slice"]["window_sha256"]
    assert resumed["seed_state_sha256"] == row["slice"]["seed_state_sha256"]
    assert resumed["branch_history_merge_enabled"] is True
    assert resumed["branch_path_witnesses_are_exhaustive"] is False
    assert resumed["reachable_state_count"] < 256


def synthetic_next_generation():
    code = synthetic_text()
    first = {
        "followup_target": "0x40",
        "source_signature_sha256": hashlib.sha256(b"parent").hexdigest(),
        "root_reference_sites": ["0xc14000"],
        "ancestor_edges": [ancestor()],
        "from": "0x3c",
        "kind": "unconditional",
        "target": "0x40",
        "branch_sites": ["0x3c"],
        "register_state": state(TABLE_START),
    }
    second = dict(first)
    second["from"] = "0x38"
    report = trace_next_generation(code, [first, second], {})
    assert report["summary"]["parent_edge_count"] == 2
    assert report["summary"]["unique_target_state_path_signature_count"] == 1
    assert report["summary"]["retained_incoming_edge_witness_count"] == 2
    assert report["summary"]["direct_table_write_candidate_count"] == 1
    assert report["stateful_slices"][0]["incoming_edge_count"] == 2
    assert len(report["stateful_slices"][0]["ancestor_edges"]) == 1


def synthetic_branch_path_signature():
    code = synthetic_branch_diamond()
    row = budget_row(code)
    row["branch_sites"] = ["0x4", "0x8"]
    row["source_signature_sha256"] = hashlib.sha256(json.dumps({
        "target": row["target"],
        "register_state": row["register_state"],
        "branch_sites": row["branch_sites"],
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    report = resume_budget_exhausted_slices(code, [row], {}, max_states=4096)
    selected = report["windows"][0]
    assert selected["serialized_source_signature_verified"] is True
    assert selected["source_signature_sha256"] == row["source_signature_sha256"]

    malformed = dict(row)
    malformed["branch_sites"] = "0x4"
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "non-list serialized branch path",
    )
    malformed = dict(row)
    del malformed["branch_sites"]
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "missing serialized branch path",
    )
    malformed = dict(row)
    malformed["branch_sites"] = ["0x1000"]
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "out-of-window serialized branch site",
    )
    malformed = dict(row)
    malformed["branch_sites"] = ["0x4"]
    malformed["source_signature_sha256"] = hashlib.sha256(b"wrong branch history").hexdigest()
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "branch path not covered by canonical source signature",
    )



def next_budget_row(code, branch_sites, known=None):
    known = {} if known is None else known
    target = 0
    parent_slice = _bounded_branch_state_slice(
        code, target, known,
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells={},
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=0x100,
        max_states=256,
    )
    assert parent_slice["instruction_budget_exceeded"] is True
    assert parent_slice["bounded_slice_complete"] is False
    state_json = json.loads(json.dumps(known, sort_keys=True))
    signature = hashlib.sha256(json.dumps({
        "target": hex(target),
        "register_state": state_json,
        "branch_sites": branch_sites,
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    lineage = [ancestor()]
    witness = {
        "followup_target": "0x40",
        "from": "0x3c",
        "kind": "fallthrough",
        "target": hex(target),
        "branch_sites": list(branch_sites),
        "source_edges": [dict(item) for item in lineage],
    }
    return {
        "target": hex(target),
        "branch_sites": list(branch_sites),
        "source_signature_sha256": signature,
        "register_state": state_json,
        "root_reference_sites": ["0xc14000"],
        "ancestor_edges": lineage,
        "incoming_edge_count": 1,
        "incoming_edge_witnesses": [witness],
        "slice": parent_slice,
    }



def synthetic_dead_register_liveness():
    code = bytearray(0x1000)
    put_word(code, 0x40, encode_b_cond(0x40, 0x50))
    put_word(code, 0x44, encode_add_imm(9, 9, 4))
    put_word(code, 0x48, encode_b(0x48, 0x58))
    put_word(code, 0x50, encode_add_imm(9, 9, 8))
    put_word(code, 0x54, 0xD503201F)
    put_word(code, 0x58, encode_str64(1, 8, 0))
    put_word(code, 0x5C, 0xD65F03C0)
    known = state(TABLE_START)
    known["x9"] = {
        "address": 0x1000,
        "dynamic_terms": [],
        "chain": [{"site": "0x10", "kind": "SYNTHETIC_DEAD_REGISTER_SEED"}],
    }
    dead_slice = _bounded_branch_state_slice(
        code, 0x40, known,
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells={},
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=0x100,
        max_states=4096,
        merge_branch_histories=True,
    )
    assert dead_slice["bounded_slice_complete"] is True
    assert dead_slice["liveness_aware_state_merge_enabled"] is True
    assert dead_slice["liveness_state_merges"] >= 1
    assert dead_slice["liveness_pruned_register_count"] >= 1
    assert len(dead_slice["direct_table_write_candidates"]) == 1
    assert dead_slice["branch_path_witnesses_are_exhaustive"] is False

    live_code = bytearray(code)
    put_word(live_code, 0x58, encode_str64(1, 9, 0))
    live_known = {
        "x9": {
            "address": TABLE_START,
            "dynamic_terms": [],
            "chain": [{"site": "0x10", "kind": "SYNTHETIC_LIVE_REGISTER_SEED"}],
        }
    }
    live_slice = _bounded_branch_state_slice(
        live_code, 0x40, live_known,
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells={},
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=0x100,
        max_states=4096,
        merge_branch_histories=True,
    )
    assert live_slice["bounded_slice_complete"] is True
    # The live X9 value must stay distinct through the STR at 0x58.
    # It becomes dead only after that use, so a merge at the following RET is valid.
    assert live_slice["liveness_state_merges"] >= 1
    assert {
        row["effective_address"]
        for row in live_slice["direct_table_write_candidates"]
    } == {hex(TABLE_START + 4), hex(TABLE_START + 8)}

    call_code = bytearray(code)
    put_word(call_code, 0x58, 0xD63F0100)  # BLR X8
    put_word(call_code, 0x5C, 0xD65F03C0)
    call_slice = _bounded_branch_state_slice(
        call_code, 0x40, known,
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells={},
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=0x100,
        max_states=4096,
        merge_branch_histories=True,
    )
    assert call_slice["liveness_state_merges"] == 0
    assert call_slice["call_barriers"]

def synthetic_next_generation_budget_resume():
    code = synthetic_branch_diamond(stages=10)
    first = next_budget_row(code, ["0x4"])
    second = next_budget_row(code, ["0x8"])
    report = resume_next_generation_budget_slices(
        code, [first, second], {}, max_states=4096
    )
    summary = report["summary"]
    assert summary["input_window_count"] == 2
    assert summary["equivalence_group_count"] == 1
    assert summary["resumed_window_count"] == 1
    assert summary["merged_path_signature_count"] == 2
    assert summary["complete_window_count"] == 1
    assert summary["still_budget_exhausted_window_count"] == 0
    resumed = report["stateful_slices"][0]["resumed_slice"]
    assert resumed["branch_history_merge_enabled"] is True
    assert resumed["branch_path_witnesses_are_exhaustive"] is False
    assert report["stateful_slices"][0]["source_signature_sha256s"] == sorted([
        first["source_signature_sha256"], second["source_signature_sha256"],
    ])
    assert {
        tuple(row["branch_sites"])
        for row in report["stateful_slices"][0]["input_paths"]
    } == {("0x4",), ("0x8",)}

    distinct = next_budget_row(code, ["0x10"], state(TABLE_START))
    separate = resume_next_generation_budget_slices(
        code, [first, distinct], {}, max_states=257
    )
    assert separate["summary"]["equivalence_group_count"] == 2
    assert separate["summary"]["merged_path_signature_count"] == 2

    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, second], {}, max_states=256),
        "next-generation resume accepted the parent 256-state cap",
    )
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, second], {}, max_states=4097),
        "next-generation resume exceeded the 4096-state hard cap",
    )
    malformed = json.loads(json.dumps(second))
    malformed["branch_sites"] = "0x8"
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, malformed], {}, max_states=4096),
        "non-list next-generation branch path",
    )
    malformed = json.loads(json.dumps(second))
    malformed["branch_sites"] = ["0x1000"]
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, malformed], {}, max_states=4096),
        "out-of-text next-generation branch site",
    )
    malformed = json.loads(json.dumps(second))
    malformed["source_signature_sha256"] = "0" * 64
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, malformed], {}, max_states=4096),
        "tampered next-generation source signature",
    )
    malformed = json.loads(json.dumps(second))
    malformed["slice"]["window_sha256"] = "0" * 64
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, malformed], {}, max_states=4096),
        "tampered next-generation code-window hash",
    )
    malformed = json.loads(json.dumps(second))
    malformed["slice"]["reachable_state_count"] = 255
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, malformed], {}, max_states=4096),
        "next-generation parent budget boundary changed",
    )
    malformed = json.loads(json.dumps(second))
    malformed["incoming_edge_witnesses"][0]["branch_sites"] = ["0x4"]
    expect_reject(
        lambda: resume_next_generation_budget_slices(code, [first, malformed], {}, max_states=4096),
        "incoming witness path differs from signed parent path",
    )
    expect_reject(
        lambda: resume_next_generation_budget_slices(
            code, [first, first], {}, max_states=4096
        ),
        "duplicate next-generation source signature",
    )


def synthetic_next_generation_no_resume_required():
    code = bytearray(0x100)
    put_word(code, 0x40, 0xD65F03C0)  # RET: one complete, bounded window.
    complete_slice = _bounded_branch_state_slice(
        code, 0x40, state(TABLE_START),
        target_start=TABLE_START,
        target_end=TABLE_END,
        pointer_cells={},
        pointer_value_pages={TABLE_START & ~0xFFF},
        window_bytes=0x100,
        max_states=256,
        merge_branch_histories=True,
    )
    assert complete_slice["bounded_slice_complete"] is True
    assert complete_slice["instruction_budget_exceeded"] is False
    row = {"target": "0x40", "slice": complete_slice}
    report = resume_next_generation_budget_slices(
        code, [row], {}, max_states=4096
    )
    assert report["no_resume_required"] is True
    assert report["summary"]["input_window_count"] == 0
    assert report["summary"]["complete_input_window_count"] == 1
    assert report["summary"]["resumed_window_count"] == 0
    assert report["summary"]["still_budget_exhausted_window_count"] == 0
    assert report["stateful_slices"] == []

    malformed = json.loads(json.dumps(row))
    malformed["slice"]["bounded_slice_complete"] = False
    expect_reject(
        lambda: resume_next_generation_budget_slices(
            code, [malformed], {}, max_states=4096
        ),
        "incomplete non-budget slice was silently skipped",
    )
    malformed = json.loads(json.dumps(row))
    malformed["slice"]["window_sha256"] = "0" * 64
    expect_reject(
        lambda: resume_next_generation_budget_slices(
            code, [malformed], {}, max_states=4096
        ),
        "completed no-resume window hash was not authenticated",
    )
    expect_reject(
        lambda: resume_next_generation_budget_slices(
            code, [row], {}, max_states=256
        ),
        "no-resume path accepted the 256-state parent cap",
    )
    expect_reject(
        lambda: resume_next_generation_budget_slices(
            code, [row], {}, max_states=4097
        ),
        "no-resume path exceeded the 4096-state hard cap",
    )

def synthetic_rejections():
    code = synthetic_branch_diamond()
    row = budget_row(code)
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [row], {}, max_states=256),
        "resume did not raise the 256-state parent cap",
    )
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [row], {}, max_states=4097),
        "resume budget above hard cap",
    )
    malformed = dict(row)
    malformed["source_signature_sha256"] = "0" * 64
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "serialized source-signature mismatch",
    )
    malformed = dict(row)
    malformed["slice"] = dict(row["slice"])
    malformed["slice"]["window_sha256"] = "0" * 64
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "mutated parent window hash",
    )
    malformed = dict(row)
    malformed["slice"] = dict(row["slice"])
    malformed["slice"]["bounded_slice_complete"] = True
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "budget-exhausted parent marked complete",
    )
    malformed = dict(row)
    malformed["target"] = "0x1"
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "unaligned resume target",
    )
    malformed = dict(row)
    malformed["ancestor_edges"] = [ancestor(root="0xab42e8")]
    expect_reject(
        lambda: resume_budget_exhausted_slices(code, [malformed], {}, max_states=4096),
        "unrepresented root lineage",
    )
    malformed_edges = [{
        "followup_target": "0x40",
        "source_signature_sha256": hashlib.sha256(b"parent").hexdigest(),
        "root_reference_sites": ["0xc14000"],
        "ancestor_edges": [],
        "from": "0x3c",
        "kind": "unconditional",
        "target": "0x40",
        "branch_sites": ["0x3c"],
        "register_state": state(TABLE_START),
    }]
    expect_reject(
        lambda: trace_next_generation(synthetic_text(), malformed_edges, {}),
        "next edge without ancestor lineage",
    )
    malformed_edges[0]["ancestor_edges"] = [ancestor()]
    expect_reject(
        lambda: trace_next_generation(
            synthetic_text(), malformed_edges, {}, source_signatures={"f" * 64}
        ),
        "next edge without a known parent-slice signature",
    )
    expect_reject(
        lambda: trace_next_generation(
            synthetic_text(), [edge() for _ in range(129)], {}
        ),
        "next-generation seed batch above 128",
    )


def run(main, edgegen_report, table_report, output):
    synthetic_budget_resume()
    synthetic_branch_path_signature()
    synthetic_next_generation()
    synthetic_dead_register_liveness()
    synthetic_next_generation_budget_resume()
    synthetic_next_generation_no_resume_required()
    synthetic_rejections()

    raw_main = main.read_bytes()
    edgegen_bytes = edgegen_report.read_bytes()
    table_bytes = table_report.read_bytes()
    report = inspect(raw_main, edgegen_bytes, table_bytes)
    assert report["original_main_bytes"] == 27701509
    assert report["edgegen_report_bytes"] == 4949370
    assert report["table_report_bytes"] == 202329303
    assert report["summary"]["parent_budget_exhausted_windows"] == 19
    assert report["summary"]["next_generation_edges"] == 39
    assert all(value is False for value in report["limits"].values())

    mutated_main = bytearray(raw_main)
    mutated_main[0] ^= 1
    expect_reject(
        lambda: inspect(bytes(mutated_main), edgegen_bytes, table_bytes),
        "mutated original main",
    )
    expect_reject(
        lambda: inspect(raw_main, edgegen_bytes + b"x", table_bytes),
        "mutated edge-generation report",
    )
    expect_reject(
        lambda: inspect(raw_main, edgegen_bytes, table_bytes + b"x"),
        "mutated static-pointer report",
    )

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_budget_loop_continuation.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_BUDGET_LOOP_CONTINUATION_PASS",
        "resumed", report["summary"]["parent_budget_exhausted_windows"],
        "resume_complete", report["summary"]["resumed_complete_windows"],
        "resume_budget_exhausted",
        report["summary"]["resumed_still_budget_exhausted_windows"],
        "resume_writes", report["summary"]["resumed_table_writes"],
        "resume_edges", report["summary"]["resumed_next_edges"],
        "next_edges", report["summary"]["next_generation_edges"],
        "next_complete", report["summary"]["next_generation_complete_windows"],
        "next_budget_exhausted",
        report["summary"]["next_generation_budget_exhausted_windows"],
        "next_writes", report["summary"]["next_generation_table_writes"],
        "next_out_edges", report["summary"]["next_generation_out_of_window_edges"],
        "next_budget_input", report["summary"]["next_budget_input_windows"],
        "next_budget_groups", report["summary"]["next_budget_equivalence_groups"],
        "next_budget_complete", report["summary"]["next_budget_complete_windows"],
        "next_budget_exhausted", report["summary"]["next_budget_still_exhausted_windows"],
        "next_budget_liveness_merges", report["summary"]["next_budget_liveness_state_merges"],
        "next_budget_liveness_pruned", report["summary"]["next_budget_liveness_pruned_registers"],
        "STATIC_ONLY_NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--edgegen-report", required=True, type=Path)
    parser.add_argument("--table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.edgegen_report, args.table_report, args.output)
