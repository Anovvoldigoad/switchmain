"""Synthetic and exact-main regressions for FileLoad call-barrier targets."""
import argparse
import json
import struct
from pathlib import Path

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_call_barrier_targets import (
    EXPECTED_CALLSITES,
    decode_callsite,
    group_call_barriers,
    inspect,
    map_fde_coverage,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_bl(site, target):
    delta = target - site
    if delta & 3:
        raise ValueError("Branch target must be word aligned")
    immediate = delta >> 2
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("Branch target is outside AArch64 BL range")
    return 0x94000000 | (immediate & 0x03FFFFFF)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def barrier(site, kind, target, state, followup):
    return {
        "site": site,
        "kind": kind,
        "target": target,
        "caller_address_state": state,
        "register_reads": ["x0"],
        "register_writes": ["x30"],
        "source_edges": [{"parent_reference_site": followup, "from": site}],
        "followup_target": followup,
    }


def synthetic_callsite_decode():
    code = bytearray(0x100)
    put_word(code, 0x10, encode_bl(0x10, 0x40))
    put_word(code, 0x14, 0xD63F0120)  # BLR X9
    direct = decode_callsite(code, 0x10, "call", 0x40)
    assert direct["branch_kind"] == "BL"
    assert direct["direct_target"] == "0x40"
    assert direct["target_value_resolved_from_instruction"] is True
    indirect = decode_callsite(code, 0x14, "indirect_call_unresolved", None)
    assert indirect["branch_kind"] == "INDIRECT_CALL"
    assert indirect["target_register"] == "x9"
    assert indirect["target_value_resolved_from_instruction"] is False
    expect_reject(
        lambda: decode_callsite(code, 0x10, "call", 0x44),
        "direct target mismatch",
    )
    expect_reject(
        lambda: decode_callsite(code, 0x14, "call", 0x40),
        "indirect instruction reported as direct",
    )
    expect_reject(
        lambda: decode_callsite(code, 0x10, "indirect_call_unresolved", None),
        "direct instruction reported as indirect",
    )
    expect_reject(
        lambda: decode_callsite(code, 0x11, "call", 0x40),
        "unaligned callsite",
    )
    expect_reject(
        lambda: decode_callsite(code, 0x100, "call", 0x40),
        "callsite outside text",
    )


def synthetic_fde_mapping():
    fdes = [
        {"start": 0x10, "end": 0x20, "fde_offset": 1, "cie_offset": 0, "fde_sha256": "a"},
        {"start": 0x30, "end": 0x50, "fde_offset": 2, "cie_offset": 0, "fde_sha256": "b"},
        {"start": 0x38, "end": 0x48, "fde_offset": 3, "cie_offset": 0, "fde_sha256": "c"},
    ]
    assert map_fde_coverage(0x14, fdes)["status"] == "UNIQUE_FDE_COVERAGE"
    ambiguous = map_fde_coverage(0x40, fdes)
    assert ambiguous["status"] == "AMBIGUOUS"
    assert ambiguous["matching_fde_count"] == 2
    unmapped = map_fde_coverage(0x24, fdes)
    assert unmapped["status"] == "UNMAPPED"
    assert unmapped["matching_fde_count"] == 0
    expect_reject(lambda: map_fde_coverage(0x11, []), "unaligned FDE query")
    expect_reject(lambda: map_fde_coverage(0x11, None), "invalid FDE inventory")


def synthetic_call_barrier_deduplication():
    rows = [
        barrier("0x10", "call", "0x40", {"x9": {"address": 64, "dynamic_terms": [], "chain": []}}, "0x100"),
        barrier("0x10", "call", "0x40", {"x9": {"address": 64, "dynamic_terms": [], "chain": []}}, "0x104"),
        barrier("0x10", "call", "0x40", {"x9": {"address": 68, "dynamic_terms": [], "chain": []}}, "0x108"),
        barrier("0x14", "indirect_call_unresolved", None, {}, "0x100"),
    ]
    grouped = group_call_barriers(rows)
    assert grouped["observation_count"] == 4
    assert grouped["unique_callsite_count"] == 2
    direct = next(row for row in grouped["call_sites"] if row["site"] == "0x10")
    assert direct["observation_count"] == 3
    assert direct["caller_address_state_variant_count"] == 2
    assert direct["followup_targets"] == ["0x100", "0x104", "0x108"]
    assert len(direct["source_edges"]) == 3
    indirect = next(row for row in grouped["call_sites"] if row["site"] == "0x14")
    assert indirect["target"] is None
    assert indirect["caller_address_state_variant_count"] == 1
    expect_reject(
        lambda: group_call_barriers([dict(rows[0], caller_address_state=[]) ]),
        "malformed caller address state",
    )
    expect_reject(
        lambda: group_call_barriers([dict(rows[0], site="0x11")]),
        "unaligned call-barrier address",
    )


def synthetic_call_barrier_lineage():
    row = barrier("0x10", "call", "0x40", {}, "0x100")
    del row["source_edges"]
    parent_edges = [{"parent_reference_site": "0xab42e8", "from": "0xab43ec"}]
    slices = [{
        "target": "0x100",
        "source_edges": parent_edges,
        "slice": {"call_barriers": [{"site": "0x10", "kind": "call", "target": "0x40"}]},
    }]
    grouped = group_call_barriers([row], slices)
    assert grouped["callsite_lineage_complete"] is True
    assert grouped["call_sites"][0]["source_edges"] == parent_edges


def synthetic_expected_inventory():
    grouped = group_call_barriers([
        barrier("0x10", "call", "0x40", {}, "0x100"),
        barrier("0x14", "indirect_call_unresolved", None, {}, "0x100"),
    ])
    expected = {
        "0x10": ("call", "0x40"),
        "0x14": ("indirect_call_unresolved", None),
    }
    actual = {
        row["site"]: (row["kind"], row["target"])
        for row in grouped["call_sites"]
    }
    assert actual == expected


def run(main, table_report_path, output):
    synthetic_callsite_decode()
    synthetic_fde_mapping()
    synthetic_call_barrier_deduplication()
    synthetic_call_barrier_lineage()
    synthetic_expected_inventory()

    raw = main.read_bytes()
    table_report = json.loads(table_report_path.read_text())
    report = inspect(raw, table_report)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["inventory"] == {
        "observation_count": 33,
        "unique_callsite_count": 4,
        "direct_callsite_count": 3,
        "indirect_callsite_count": 1,
        "expected_sites_verified_against_instruction_bytes": True,
        "callsite_lineage_complete": True,
    }
    assert report["summary"]["direct_target_count"] == 3
    assert report["summary"]["indirect_target_register_trace_available"] is (
        next(row for row in report["call_sites"]
             if row["kind"] == "indirect_call_unresolved")[
                 "caller_register_trace_status"
             ] == "TRACED_BOUNDED"
    )
    assert {
        row["site"]: (row["kind"], row["reported_target"])
        for row in report["call_sites"]
    } == EXPECTED_CALLSITES
    for row in report["call_sites"]:
        assert row["decoded_callsite"]["word_sha256"]
        assert row["callsite_reachability_verified"] is False
        assert row["caller_fde_mapping"]["function_identity_verified"] is False
        if row["caller_register_trace_status"] == "TRACED_BOUNDED":
            trace = row["caller_register_trace"]
            assert trace["callee_saved_register_abi_assumed"] is False
            assert all(
                item["summary"]["runtime_register_value_resolved"] is False
                and item["summary"]["function_level_reaching_definition_proven"] is False
                for item in trace["register_context"].values()
            )
        if row["kind"] == "call":
            assert row["direct_callee"]["analysis"]
            assert row["direct_callee"]["function_identity_or_extent_verified"] is False
        else:
            assert row["indirect_target"]["target_value_resolved"] is False
            assert row["indirect_target"]["branch_target_inferred"] is False
    for key, value in report["limits"].items():
        assert value is False, (key, value)

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(
        lambda: inspect(bytes(mutated), table_report),
        "mutated original main",
    )
    changed_report = json.loads(json.dumps(table_report))
    changed_report["pointer_page_budget_edge_followups"]["call_barriers"][0]["target"] = "0xdeadbe0"
    expect_reject(
        lambda: inspect(raw, changed_report),
        "mutated call-barrier inventory",
    )

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_call_barrier_targets.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_CALL_BARRIERS_PASS",
        "observations", report["inventory"]["observation_count"],
        "sites", report["inventory"]["unique_callsite_count"],
        "direct", report["inventory"]["direct_callsite_count"],
        "indirect", report["inventory"]["indirect_callsite_count"],
        "caller_fde", report["summary"]["caller_unique_fde_count"],
        "caller_traced", report["summary"]["caller_register_trace_count"],
        "direct_fde", report["summary"]["direct_target_unique_fde_count"],
        "direct_cfg", report["summary"]["direct_target_fde_bounded_cfg_count"],
        "NO_ABI_NO_ARGS_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--table-report", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.table_report, args.output)
