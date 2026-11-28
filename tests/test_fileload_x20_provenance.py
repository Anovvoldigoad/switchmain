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
    trace_register_reaching_definitions,
    _trace_register_source_chain,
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




def synthetic_memory_source_registers():
    # MOV X0,X1; CMP X0,X8; query before BL.
    copied = bytearray(0x40)
    put_word(copied, 0x00, 0xAA0103E0)
    put_word(copied, 0x04, 0xEB08001F)
    result = trace_register_reaching_definitions(
        copied, 0, 0, 0x20, 0x08, "x0"
    )
    assert result["status"] == "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW"
    assert result["reaching_definitions"][0]["site"] == "0x0"
    assert result["reaching_definitions"][0]["read_registers"] == ["x1"]
    assert result["non_writing_compare_sites"] == ["0x4"]
    assert result["register_value_resolved"] is False

    # LDR X22,[X19,#0xf0] exposes the address base, not the loaded value.
    loaded = bytearray(0x40)
    put_word(loaded, 0x00, 0xF9407A76)
    result = trace_register_reaching_definitions(
        loaded, 0, 0, 0x20, 0x04, "x22"
    )
    definition = result["reaching_definitions"][0]
    assert definition["site"] == "0x0"
    assert definition["kind"] == "MEMORY_LOAD_DEFINITION"
    assert definition["read_registers"] == ["x19"]
    assert definition["memory_operands"] == [{
        "operand_index": 1, "base": "x19", "index": None, "displacement": 0xF0
    }]
    assert definition["runtime_value_verified"] is False

    # A W-register write is the same architectural X-register definition.
    narrow = bytearray(0x40)
    put_word(narrow, 0x00, 0x2A1303F6)  # MOV W22,W19
    result = trace_register_reaching_definitions(
        narrow, 0, 0, 0x20, 0x04, "x22"
    )
    assert result["reaching_definitions"][0]["site"] == "0x0"
    assert result["reaching_definitions"][0]["read_registers"] == ["x19"]

    # Calls clobber the queried register; no AAPCS64 preservation is assumed.
    called = bytearray(0x40)
    put_word(called, 0x00, 0xAA0103E0)
    put_word(called, 0x04, 0xD63F0100)  # BLR X8
    result = trace_register_reaching_definitions(
        called, 0, 0, 0x20, 0x08, "x0"
    )
    assert result["status"] == "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    assert result["call_barrier_sites"] == ["0x4"]
    assert result["reaching_definitions"][0]["kind"] == (
        "OPAQUE_CALL_REGISTER_CLOBBER_NO_ABI_ASSUMPTION"
    )

    # Two branch-local definitions remain distinct at the join.
    joined = bytearray(0x40)
    put_word(joined, 0x00, encode_b_cond(0x00, 0x0C))
    put_word(joined, 0x04, 0xAA0103E0)  # MOV X0,X1
    put_word(joined, 0x08, encode_b(0x08, 0x10))
    put_word(joined, 0x0C, 0xAA0203E0)  # MOV X0,X2
    result = trace_register_reaching_definitions(
        joined, 0, 0, 0x20, 0x10, "x0"
    )
    assert result["status"] == "MULTIPLE_EXPLICIT_DEFINITIONS_WITHIN_BOUNDED_WINDOW"
    assert [row["site"] for row in result["reaching_definitions"]] == [
        "0x4", "0xc"
    ]

    # A self-based load must trace the prior X22 definition at an earlier PC.
    self_load = bytearray(0x40)
    put_word(self_load, 0x00, 0xAA0103F6)  # MOV X22,X1
    put_word(self_load, 0x04, 0xF94246D6)  # LDR X22,[X22,#0x488]
    self_chain = _trace_register_source_chain(
        self_load, 0, 0, 0x20, 0x08, "x22"
    )
    self_source = self_chain["source_chains"][0]
    assert self_source["source_register"] == "x22"
    assert self_source["origin"]["query_pc"] == "0x4"
    assert self_source["origin"]["trace"]["reaching_definitions"][0]["site"] == "0x0"

    # Follow two source-register edges without resolving values.
    chain_code = bytearray(0x40)
    put_word(chain_code, 0x00, 0xAA0103E0)  # MOV X0,X1
    put_word(chain_code, 0x04, 0xAA0003F6)  # MOV X22,X0
    chain = _trace_register_source_chain(
        chain_code, 0, 0, 0x20, 0x08, "x22"
    )
    first = chain["trace"]["reaching_definitions"][0]
    assert first["site"] == "0x4"
    second = chain["source_chains"][0]["origin"]
    assert second["register"] == "x0"
    assert second["trace"]["reaching_definitions"][0]["site"] == "0x0"
    third = second["source_chains"][0]["origin"]
    assert third["register"] == "x1"
    assert third["trace"]["status"] == (
        "REGISTER_REMAINS_UNKNOWN_FROM_BOUNDED_WINDOW_ENTRY"
    )

    expect_reject(
        lambda: trace_register_reaching_definitions(
            copied, 0, 0, 0x20, 0x21, "x0"
        ),
        "unaligned register query",
    )
    expect_reject(
        lambda: trace_register_reaching_definitions(
            copied, 0, 0, 0x20, 0x20, "x0"
        ),
        "register query at exclusive coverage end",
    )
    short = bytearray(0x20)
    expect_reject(
        lambda: trace_register_reaching_definitions(
            short, 0, 0, 0x24, 0x08, "x0"
        ),
        "register coverage outside text",
    )
    expect_reject(
        lambda: trace_register_reaching_definitions(
            copied, 0, 0, 0x20, 0x08, "x31"
        ),
        "unsupported register",
    )
    expect_reject(
        lambda: trace_register_reaching_definitions(
            copied, 0, 0, 0x20, 0x08, "x0", 0
        ),
        "zero register window",
    )

def run(main, output):
    synthetic_unique_definition()
    synthetic_compare_alias_does_not_write_x20()
    synthetic_branch_join_and_bypass()
    synthetic_multiple_definitions_and_call_barrier()
    synthetic_indirect_and_out_of_window_edges()
    synthetic_boundaries()
    synthetic_memory_source_registers()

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
    expected_memory_bases = {
        "0xb93d4": ("x0", 0x150),
        "0xbb298": ("x0", 0x150),
        "0xbc06c": ("x0", 0x150),
        "0x45b690": ("x22", 0x6DA8),
        "0x1194114": ("x19", 0xF0),
    }
    observed_memory_sources = {}
    for load in report["memory_source_loads"]:
        for operand in load["memory_operands"]:
            if operand.get("base") is not None:
                observed_memory_sources.setdefault(load["site"], set()).add(
                    (operand["base"], operand["displacement"])
                )
            for origin in operand["register_origins"].values():
                trace = origin["trace"]
                assert trace["register_value_resolved"] is False
                assert trace["external_inbound_edges_scanned"] is False
                assert trace["function_identity_verified"] is False
    for site, expected in expected_memory_bases.items():
        assert expected in observed_memory_sources.get(site, set())
    assert set(expected_memory_bases).issubset(observed_memory_sources)
    x22_load = next(row for row in report["memory_source_loads"]
                    if row["site"] == "0x45b690")
    x22_base_chain = x22_load["memory_operands"][0]["register_origins"]["base"]
    assert any(
        edge["source_register"] == "x22"
        and edge["origin"]["query_pc"] == "0x45b688"
        for edge in x22_base_chain["source_chains"]
    )
    assert report["memory_source_chain_max_depth"] == 2
    assert report["limits"]["memory_source_register_values_resolved"] is False
    assert report["limits"]["loaded_memory_values_resolved"] is False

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
    print(
        "PINNED_FILELOAD_X20_MEMORY_SOURCES_PASS",
        "loads", report["memory_source_load_count"],
        "register_traces", report["memory_source_register_trace_count"],
        "chain_depth", report["memory_source_chain_max_depth"],
        "NO_RUNTIME_VALUES_NO_ABI_NO_OWNER_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
