"""Synthetic regressions and exact-main FileLoad capacity-cell writer scan."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_capacity_cells import (
    BASE_CELL,
    CELL_END,
    CELL_PAGE,
    EXPECTED_RELOCATION_ADDEND,
    LIMIT_CELL,
    inspect,
    one_relative_addend,
    selected_pointer_pages,
    summarize_writer_scan,
)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_relocation_pair():
    good = {
        "relocations": [{
            "type_name": "R_AARCH64_RELATIVE",
            "symbol_index": 0,
            "addend": EXPECTED_RELOCATION_ADDEND,
        }]
    }
    assert one_relative_addend(good) == EXPECTED_RELOCATION_ADDEND
    for bad, label in (
        ({"relocations": []}, "missing relocation"),
        ({"relocations": [good["relocations"][0], good["relocations"][0]]},
         "duplicate relocation"),
        ({"relocations": [{
            "type_name": "R_AARCH64_JUMP_SLOT",
            "symbol_index": 0,
            "addend": EXPECTED_RELOCATION_ADDEND,
        }]}, "wrong relocation type"),
        ({"relocations": [{
            "type_name": "R_AARCH64_RELATIVE",
            "symbol_index": 1,
            "addend": EXPECTED_RELOCATION_ADDEND,
        }]}, "nonzero relocation symbol"),
        ({"relocations": [{
            "type_name": "R_AARCH64_RELATIVE",
            "symbol_index": 0,
            "addend": True,
        }]}, "boolean addend"),
        ({"relocations": [{
            "type_name": "R_AARCH64_RELATIVE",
            "symbol_index": 0,
            "addend": -1,
        }]}, "negative addend"),
        ({"relocations": [{
            "type_name": "R_AARCH64_RELATIVE",
            "symbol_index": 0,
            "addend": 1 << 64,
        }]}, "overflow addend"),
    ):
        expect_reject(lambda bad=bad: one_relative_addend(bad), label)


def synthetic_page_selection():
    cells = {
        0x2143460: [{"value": 0x2143000, "source": "DT_RELA:R_AARCH64_RELATIVE"}],
        0x21620D8: [{"value": 0x2143F00, "source": "FILE_BACKED_LITERAL"}],
    }
    assert selected_pointer_pages(cells) == [0x2143000, 0x2162000]
    expect_reject(lambda: selected_pointer_pages({0x2143461: [{"value": 1, "source": "x"}]}),
                  "unaligned pointer-cell key")
    expect_reject(lambda: selected_pointer_pages({0x2143460: []}),
                  "empty pointer-cell entries")
    pages_64 = {
        (index << 12) + 0x100: [{"value": CELL_PAGE, "source": "fixture"}]
        for index in range(2, 65)
    }
    assert len(selected_pointer_pages(pages_64)) == 64
    pages_65 = dict(pages_64)
    pages_65[(65 << 12) + 0x100] = [{"value": CELL_PAGE, "source": "fixture"}]
    expect_reject(lambda: selected_pointer_pages(pages_65), "65th alias page")


def complete_scan():
    return {
        "direct_accesses": [
            {"site": "0x2a4", "direction": "read", "effective_address": hex(BASE_CELL)},
            {"site": "0x2b4", "direction": "read", "effective_address": hex(LIMIT_CELL)},
        ],
        "indexed_access_candidates": [],
        "memory_loaded_aliases": [],
        "branch_path_table_writes": [],
        "call_barriers": [],
        "out_of_window_edges": [],
        "ambiguous_pointer_loads": [],
        "pages_skipped": [],
        "pages_sampled": [],
        "undecodable_words": [],
        "target_page_cfg_complete": True,
        "pointer_alias_trace_complete": True,
        "bounded_in_window_cfg_complete": True,
        "branch_path_witnesses_exhaustive": True,
        "state_budget_exceeded": False,
    }


def synthetic_scan_summary():
    report = summarize_writer_scan(complete_scan())
    assert report["bounded_writer_census_complete"] is True
    assert report["no_write_proof_within_complete_bounded_scan"] is True
    assert report["direct_read_count"] == 2

    scan = complete_scan()
    scan["direct_accesses"].append({"site": "0x310", "direction": "write"})
    report = summarize_writer_scan(scan)
    assert report["bounded_writer_census_complete"] is True
    assert report["direct_write_count"] == 1
    assert report["no_write_proof_within_complete_bounded_scan"] is False

    for key, value in (
        ("indexed_access_candidates", [{"site": "0x2a4", "direction": "write"}]),
        ("call_barriers", [{"site": "0x2a4", "target": "0x1000"}]),
        ("out_of_window_edges", [{"from": "0x2a4", "target": "0x3000"}]),
        ("ambiguous_pointer_loads", [{"site": "0x2a4"}]),
        ("pages_skipped", [{"page": "0x2162000"}]),
        ("pages_sampled", [{"page": "0x2162000"}]),
        ("undecodable_words", ["0x2a4"]),
    ):
        scan = complete_scan()
        scan[key] = value
        report = summarize_writer_scan(scan)
        assert report["bounded_writer_census_complete"] is False, key
        assert report["complete_global_writer_census"] is False

    scan = complete_scan()
    scan["state_budget_exceeded"] = True
    assert summarize_writer_scan(scan)["bounded_writer_census_complete"] is False
    scan = complete_scan()
    scan["branch_path_witnesses_exhaustive"] = False
    assert summarize_writer_scan(scan)["bounded_writer_census_complete"] is False

    expect_reject(lambda: summarize_writer_scan({"direct_accesses": "bad"}),
                  "malformed access list")
    expect_reject(lambda: summarize_writer_scan({
        **complete_scan(),
        "direct_accesses": [{"site": "0x2a4", "direction": "maybe"}],
    }), "invalid access direction")


def run(main, output):
    synthetic_relocation_pair()
    synthetic_page_selection()
    synthetic_scan_summary()

    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["cells"]["base"]["address"] == hex(BASE_CELL)
    assert report["cells"]["limit"]["address"] == hex(LIMIT_CELL)
    assert report["cells"]["base"]["region"] == "data"
    assert report["cells"]["limit"]["region"] == "data"
    assert report["cells"]["base"]["relocations"][0]["type_name"] == "R_AARCH64_RELATIVE"
    assert report["cells"]["limit"]["relocations"][0]["type_name"] == "R_AARCH64_RELATIVE"
    assert report["cells"]["same_relative_addend"] is True
    assert report["helper_capacity"]["capacity_from_equal_link_time_addends"] == 0
    assert report["helper_capacity"]["loader_semantics_verified"] is False
    assert report["writer_scan"]["target_range"] == [hex(BASE_CELL), hex(CELL_END)]
    assert {"0x2a4", "0x2b4"}.issubset(set(report["writer_scan"]["helper_direct_read_sites"]))
    assert report["writer_scan"]["scan_sha256"]
    assert report["x19_alias_reduction"]["runtime_equal_pointer_proven"] is False
    assert report["x19_alias_reduction"]["unconditional_x19_preservation_proven"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["complete_global_writer_census"] is False
    assert report["limits"]["uzuy_runtime_tested"] is False
    assert report["limits"]["full_moddingapi"] is False

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_capacity_cells.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_CAPACITY_CELL_SCAN_PASS",
        "same_rela_addend", report["cells"]["same_relative_addend"],
        "pages", len(report["writer_scan"]["selected_pages"]),
        "direct_reads", report["writer_scan"]["summary"]["direct_read_count"],
        "direct_writes", report["writer_scan"]["summary"]["direct_write_count"],
        "indexed_writes", report["writer_scan"]["summary"]["indexed_write_candidate_count"],
        "bounded_complete", report["writer_scan"]["summary"]["bounded_writer_census_complete"],
        "NO_RUNTIME_POINTER_VALUES_NO_GLOBAL_CENSUS_NO_X19_ABI_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
