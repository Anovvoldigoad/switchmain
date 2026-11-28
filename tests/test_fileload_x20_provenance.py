"""Synthetic CFG regressions plus pinned-main X20 provenance census."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.fileload_x20_provenance import (
    inspect,
    trace_x20_reaching_definitions,
)


def put_word(data, offset, value):
    data[offset:offset + 4] = int(value & 0xffffffff).to_bytes(4, "little")


def encode_b(site, target, link=False):
    delta = target - site
    if delta & 3:
        raise ValueError("unaligned branch target")
    immediate = (delta >> 2) & 0x03ffffff
    return (0x94000000 if link else 0x14000000) | immediate


def encode_b_cond(site, target, condition=0):
    delta = target - site
    if delta & 3:
        raise ValueError("unaligned conditional target")
    immediate = (delta >> 2) & 0x7ffff
    return 0x54000000 | (immediate << 5) | condition


def mov_x20_xzr():
    return 0xAA1F03F4


def mov_x20_x0():
    return 0xAA0003F4


def mov_x20_x1():
    return 0xAA0103F4


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_unique_definition():
    code = bytearray(0x40)
    put_word(code, 0x00, mov_x20_xzr())
    put_word(code, 0x04, 0xD503201F)
    put_word(code, 0x08, encode_b(0x08, 0x40, link=True))
    result = trace_x20_reaching_definitions(code, 0, 0, 0x20, 0x08)
    assert result["status"] == "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    assert result["must_have_one_explicit_definition_within_window"] is True
    definition = result["reaching_definitions"][0]
    assert definition["site"] == "0x0"
    assert definition["kind"] == "ZERO_REGISTER_COPY"
    assert definition["known_constant_at_definition"] == 0
    assert result["complete_function_level_reaching_definition_proven"] is False
    assert result["x20_runtime_value_resolved"] is False


def synthetic_compare_alias_does_not_write_x20():
    # CMP X20, X8 (bytes 9f 02 08 eb) is a flag-only alias.
    code = bytearray(0x40)
    put_word(code, 0x00, mov_x20_xzr())
    put_word(code, 0x04, 0xEB08029F)
    result = trace_x20_reaching_definitions(code, 0, 0, 0x20, 0x08)
    assert result["status"] == "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    assert result["reaching_definition_tokens"] == ["DEF@0x0"]
    assert result["non_writing_compare_sites"] == ["0x4"]
    assert all(row.get("mnemonic") != "cmp"
               for row in result["reaching_definitions"])

    # CMP W20, W21, UXTH (bytes 9f 22 35 6b) must also preserve X20 provenance.
    narrow = bytearray(0x40)
    put_word(narrow, 0x00, 0x6B35229F)
    result = trace_x20_reaching_definitions(narrow, 0, 0, 0x20, 0x04)
    assert result["non_writing_compare_sites"] == ["0x0"]
    assert result["explicit_definition_count"] == 0
    assert all(row.get("mnemonic") != "cmp"
               for row in result["reaching_definitions"])


def synthetic_branch_join_and_bypass():
    joined = bytearray(0x40)
    put_word(joined, 0x00, encode_b_cond(0x00, 0x0c))
    put_word(joined, 0x04, 0xD503201F)
    put_word(joined, 0x08, encode_b(0x08, 0x10))
    put_word(joined, 0x0c, 0xD503201F)
    put_word(joined, 0x10, mov_x20_xzr())
    put_word(joined, 0x14, encode_b(0x14, 0x40, link=True))
    result = trace_x20_reaching_definitions(joined, 0, 0, 0x20, 0x14)
    assert result["status"] == "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    assert result["reaching_definition_tokens"] == ["DEF@0x10"]

    bypass = bytearray(0x40)
    put_word(bypass, 0x00, encode_b_cond(0x00, 0x10))
    put_word(bypass, 0x04, mov_x20_xzr())
    put_word(bypass, 0x08, encode_b(0x08, 0x14))
    put_word(bypass, 0x0c, 0xD503201F)
    put_word(bypass, 0x10, 0xD503201F)
    put_word(bypass, 0x14, encode_b(0x14, 0x40, link=True))
    result = trace_x20_reaching_definitions(bypass, 0, 0, 0x20, 0x14)
    assert result["status"] == "EXPLICIT_AND_UNKNOWN_PATHS_MERGE"
    assert any(row["kind"] == "UNKNOWN_VALUE_AT_BOUNDED_WINDOW_ENTRY"
               for row in result["reaching_definitions"])


def synthetic_multiple_definitions_and_call_barrier():
    code = bytearray(0x40)
    put_word(code, 0x00, encode_b_cond(0x00, 0x10))
    put_word(code, 0x04, mov_x20_x0())
    put_word(code, 0x08, encode_b(0x08, 0x14))
    put_word(code, 0x0c, 0xD503201F)
    put_word(code, 0x10, mov_x20_x1())
    put_word(code, 0x14, encode_b(0x14, 0x40, link=True))
    result = trace_x20_reaching_definitions(code, 0, 0, 0x20, 0x14)
    assert result["status"] == "MULTIPLE_EXPLICIT_DEFINITIONS_WITHIN_BOUNDED_WINDOW"
    assert result["explicit_definition_count"] == 2

    call = bytearray(0x30)
    put_word(call, 0x00, mov_x20_xzr())
    put_word(call, 0x04, 0xD63F0100)
    put_word(call, 0x08, encode_b(0x08, 0x40, link=True))
    result = trace_x20_reaching_definitions(call, 0, 0, 0x20, 0x08)
    assert result["status"] == "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    assert result["call_barrier_sites"] == ["0x4"]
    assert result["reaching_definitions"][0]["kind"] == (
        "OPAQUE_CALL_X20_CLOBBER_NO_ABI_ASSUMPTION"
    )


def synthetic_indirect_and_out_of_window_edges():
    indirect = bytearray(0x30)
    put_word(indirect, 0x00, 0xD61F0100)
    put_word(indirect, 0x04, mov_x20_xzr())
    result = trace_x20_reaching_definitions(indirect, 0, 0, 0x20, 0x08)
    assert result["status"] == "NO_PATH_FROM_BOUNDED_COVERAGE_WINDOW_START"
    assert result["unresolved_control_flow"][0]["kind"] == "INDIRECT_TERMINAL_BRANCH"

    outside = bytearray(0x30)
    put_word(outside, 0x00, encode_b(0x00, 0x40))
    result = trace_x20_reaching_definitions(outside, 0, 0, 0x20, 0x04)
    assert result["status"] == "NO_PATH_FROM_BOUNDED_COVERAGE_WINDOW_START"
    assert result["out_of_window_edges"] == [
        {"site": "0x0", "target": "0x40", "kind": "UNCONDITIONAL"}
    ]


def synthetic_boundaries():
    code = bytearray(0x20)
    put_word(code, 0x00, mov_x20_xzr())
    expect_reject(
        lambda: trace_x20_reaching_definitions(code, 0, 0, 0x20, 0x21),
        "unaligned query",
    )
    expect_reject(
        lambda: trace_x20_reaching_definitions(code, 0, 0, 0x20, 0x24),
        "query at exclusive coverage end",
    )
    expect_reject(
        lambda: trace_x20_reaching_definitions(code, 0, 0, 0x24, 0x08),
        "coverage outside text",
    )
    expect_reject(
        lambda: trace_x20_reaching_definitions(code, 0, 0, 0x20, 0x08, 0),
        "zero window",
    )


def run(main, output):
    synthetic_unique_definition()
    synthetic_compare_alias_does_not_write_x20()
    synthetic_branch_join_and_bypass()
    synthetic_multiple_definitions_and_call_barrier()
    synthetic_indirect_and_out_of_window_edges()
    synthetic_boundaries()

    report = inspect(main.read_bytes())
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["caller_count"] == 114
    assert len(report["callers"]) == 114
    assert {row["call_site"] for row in report["table_path_callers"]} == {
        "0x116b8a4", "0x116b928"
    }
    assert all(row["fde_range_is_coverage_only"] for row in report["callers"])
    assert all(row["x20_reaching_definitions"]["x20_runtime_value_resolved"] is False
               for row in report["callers"]
               if row["x20_reaching_definitions"] is not None)
    assert all(row["x20_reaching_definitions"]["complete_function_level_reaching_definition_proven"] is False
               for row in report["callers"]
               if row["x20_reaching_definitions"] is not None)
    callers_by_site = {row["call_site"]: row for row in report["callers"]}
    expected_compare_sites = {
        "0xb93f0": "0xb93dc",
        "0xbb2b4": "0xbb2a0",
        "0xbc088": "0xbc074",
        "0x45b7a4": "0x45b694",
        "0x45b7b4": "0x45b694",
        "0x1194168": "0x1194140",
    }
    for caller_site, compare_site in expected_compare_sites.items():
        trace = callers_by_site[caller_site]["x20_reaching_definitions"]
        assert compare_site in trace["non_writing_compare_sites"]
        assert all(row["site"] != compare_site
                   for row in trace["reaching_definitions"])
    assert all(
        definition.get("mnemonic") != "cmp"
        for caller in report["callers"]
        for definition in (caller.get("x20_reaching_definitions") or {}).get(
            "reaching_definitions", []
        )
    )
    observed_compare_sites = sorted({
        site
        for caller in report["callers"]
        for site in (caller.get("x20_reaching_definitions") or {}).get(
            "non_writing_compare_sites", []
        )
    })
    assert observed_compare_sites == [
        "0x1175240", "0x119232c", "0x11923c4", "0x1194140",
        "0x45b694", "0x45b6b4", "0xb93dc", "0xbb2a0", "0xbc074",
    ]

    expected_preceding_loads = {
        "0xb93f0": ("0xb93d4", "ldp", "x20, x8, [x0, #0x150]"),
        "0xbb2b4": ("0xbb298", "ldp", "x20, x8, [x0, #0x150]"),
        "0xbc088": ("0xbc06c", "ldp", "x20, x8, [x0, #0x150]"),
    }
    for caller_site, (load_site, mnemonic, operands) in expected_preceding_loads.items():
        definitions = callers_by_site[caller_site]["x20_reaching_definitions"][
            "reaching_definitions"
        ]
        assert any(
            row.get("site") == load_site
            and row.get("mnemonic") == mnemonic
            and row.get("operands") == operands
            for row in definitions
        )

    for caller_site in ("0x45b7a4", "0x45b7b4"):
        definitions = callers_by_site[caller_site]["x20_reaching_definitions"][
            "reaching_definitions"
        ]
        assert any(
            row.get("site") == "0x45b690"
            and row.get("mnemonic") == "ldr"
            and row.get("operands") == "x20, [x22, #0x6da8]"
            for row in definitions
        )
    definitions = callers_by_site["0x1194168"]["x20_reaching_definitions"][
        "reaching_definitions"
    ]
    assert any(
        row.get("site") == "0x1194114"
        and row.get("mnemonic") == "ldrh"
        and row.get("operands") == "w20, [x19, #0xf0]"
        for row in definitions
    )
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_x20_provenance.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_X20_PROVENANCE_PASS",
        "callers", report["caller_count"],
        "saved_x20_slots", report["saved_caller_x20_slot_count"],
        "statuses", json.dumps(report["x20_reaching_definition_status_counts"],
                               sort_keys=True),
        "cmp_alias_sites", sum(len((row.get("x20_reaching_definitions") or {}).get("non_writing_compare_sites", [])) for row in report["callers"]),
        "NO_FUNCTION_IDENTITY_NO_ABI_NO_OWNER_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
