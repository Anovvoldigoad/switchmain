"""Synthetic DWARF CFI regressions and pinned Switch main unwind census."""
import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_unwind import (
    _header,
    _scan_linear,
    discover_metadata,
    inspect,
    map_callers_to_fdes,
    map_addresses_to_fdes,
    decode_cfi_state,
    map_callers_to_cfi_states,
    recover_sp_relative_register_slots,
)


def put_u32(data, offset, value):
    struct.pack_into("<I", data, offset, value & 0xffffffff)


def put_s32(data, offset, value):
    struct.pack_into("<i", data, offset, value)


def fixture(fde_count=2, with_header=True, bad_cie=False, bad_range=False):
    text_va = 0
    text = bytearray(0x3000)
    ro_va = 0x4000
    ro = bytearray(0x1000)
    cie_offset = 0x40
    body = (
        struct.pack("<I", 0)
        + b"\x01zR\x00"
        + b"\x01\x78\x1e\x01\x1b"
        + b"\x0c\x1f\x00\x08\x13\x00\x00"
    )
    assert len(body) == 20
    put_u32(ro, cie_offset, len(body))
    ro[cie_offset + 4:cie_offset + 4 + len(body)] = body

    fde_offsets = []
    starts = []
    next_offset = cie_offset + 4 + len(body)
    for index in range(fde_count):
        fde_offset = next_offset
        fde_offsets.append(fde_offset)
        start = 0x1000 + index * 0x100
        starts.append(start)
        cie_field = fde_offset + 4
        cie_pointer = cie_field - (cie_offset + (4 if bad_cie else 0))
        initial_field = fde_offset + 8
        initial_delta = start - (ro_va + initial_field)
        address_range = 0x30
        if bad_range and index == 0:
            address_range = 0x4000
        fde_body = (
            struct.pack("<I", cie_pointer)
            + struct.pack("<i", initial_delta)
            + struct.pack("<i", address_range)
            + b"\x00"
            + b"\x93\x01\x02\x08\xd3\x0e\x10"
        )
        assert len(fde_body) == 20
        put_u32(ro, fde_offset, len(fde_body))
        ro[fde_offset + 4:fde_offset + 4 + len(fde_body)] = fde_body
        next_offset = fde_offset + 4 + len(fde_body)

    if with_header:
        ro[0:4] = b"\x01\x1b\x03\x3b"
        put_s32(ro, 4, (ro_va + cie_offset) - (ro_va + 4))
        put_u32(ro, 8, fde_count)
        for index, (start, fde_offset) in enumerate(zip(starts, fde_offsets)):
            table_at = 12 + index * 8
            put_s32(ro, table_at, start - ro_va)
            put_s32(ro, table_at + 4, fde_offset)
    return text, ro, text_va, ro_va, starts, fde_offsets


def expect_reject(fn, label):
    try:
        fn()
    except (ValueError, IndexError, struct.error):
        return
    raise AssertionError(label + " was accepted")


def synthetic_header_positive_and_boundaries():
    text, ro, text_va, ro_va, starts, fde_offsets = fixture()
    report = _header(ro, ro_va, text_va, len(text), 0)
    assert report["source"] == "GNU_EH_FRAME_HDR"
    assert report["fde_count"] == 2
    assert [row["start"] for row in report["fdes"]] == starts
    assert [row["fde_offset"] for row in report["fdes"]] == fde_offsets
    assert report["pointer_encodings"] == {
        "eh_frame_ptr": "0x1b", "fde_count": "0x3", "table": "0x3b"
    }
    discovered = discover_metadata([
        (text_va, text, b""),
        (ro_va, ro, b""),
        (0x8000, bytes(0x100), b""),
    ])
    assert discovered["status"] == "GNU_EH_FRAME_HDR_VALIDATED"
    assert len(discovered["fde_records"]) == 2
    callers = [
        {"site": hex(starts[0]), "branch_kind": "BL"},
        {"site": hex(starts[0] + 0x2f), "branch_kind": "BL"},
        {"site": hex(starts[0] + 0x30), "branch_kind": "BL"},
        {"site": hex(starts[1]), "branch_kind": "B"},
    ]
    mappings, ranges = map_callers_to_fdes(callers, report["fdes"], text)
    assert [row["mapping_status"] for row in mappings] == [
        "UNIQUE_FDE_COVERAGE", "UNIQUE_FDE_COVERAGE", "UNMAPPED",
        "UNIQUE_FDE_COVERAGE"
    ]
    assert len(ranges) == 2
    assert all(row["range_is_unwind_coverage_not_function_identity"] for row in ranges)
    anchors = map_addresses_to_fdes({
        "entry": starts[0],
        "inside": starts[0] + 0x2f,
        "end": starts[0] + 0x30,
    }, report["fdes"])
    assert [row["mapping_status"] for row in anchors] == [
        "UNIQUE_FDE_COVERAGE", "UNIQUE_FDE_COVERAGE", "UNMAPPED"
    ]


def synthetic_sp_relative_recovery():
    positive = recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 31, "offset": 32},
        "register_rules": {
            "19": {"kind": "offset", "cfa_offset": -8},
            "20": {"kind": "offset", "cfa_offset": -16},
            "21": {"kind": "same_value"},
            "30": {"kind": "offset", "cfa_offset": -32},
        },
    })
    assert positive["status"] == "SP_RELATIVE_RECOVERY_AVAILABLE"
    assert positive["cfa_sp_offset"] == 32
    assert {
        row["register"]: row["sp_offset"] for row in positive["stack_slots"]
    } == {"x19": 24, "x20": 16, "x30": 0}
    assert positive["non_stack_rules"] == [{
        "dwarf_register": 21, "register": "x21", "rule_kind": "same_value"
    }]

    negative = recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 29, "offset": 32},
        "register_rules": {"19": {"kind": "offset", "cfa_offset": -8}},
    })
    assert negative["status"] == "CFA_NOT_SP_BASED"
    assert negative["stack_slots"] == []

    boundary = recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 31, "offset": 0},
        "register_rules": {"19": {"kind": "offset", "cfa_offset": -8}},
    })
    assert boundary["stack_slots"][0]["sp_offset"] == -8
    assert boundary["stack_slots"][0]["sp_offset_hex"] == "-0x8"

    expect_reject(lambda: recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 31, "offset": 32},
        "register_rules": {"19": {"kind": "offset"}},
    }), "offset rule without CFA offset")
    expect_reject(lambda: recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 31, "offset": "32"},
        "register_rules": {},
    }), "non-integer CFA offset")
    expect_reject(lambda: recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 31, "offset": 32},
        "register_rules": [],
    }), "non-object register rules")
    expect_reject(lambda: recover_sp_relative_register_slots({
        "cfa": {"kind": "register_offset", "register": 31, "offset": 32},
        "register_rules": {"not-a-register": {"kind": "same_value"}},
    }), "non-numeric register key")


def synthetic_cfi_register_rules_and_rejections():
    text, ro, text_va, ro_va, starts, fde_offsets = fixture()
    fdes = _header(ro, ro_va, text_va, len(text), 0)["fdes"]
    fde = fdes[0]

    before_advance = decode_cfi_state(
        ro, ro_va, text_va, len(text), fde, starts[0] + 4
    )
    assert before_advance["status"] == "DECODED_CFI_STATE"
    assert before_advance["cfa"] == {
        "kind": "register_offset", "register": 31, "offset": 0
    }
    assert before_advance["x19_rule"] == {
        "kind": "offset", "cfa_offset": -8
    }
    assert before_advance["return_register"] == 30

    after_restore = decode_cfi_state(
        ro, ro_va, text_va, len(text), fde, starts[0] + 8
    )
    assert after_restore["x19_rule"] == {"kind": "same_value"}
    assert after_restore["cfa"] == {
        "kind": "register_offset", "register": 31, "offset": 16
    }
    expect_reject(
        lambda: decode_cfi_state(
            ro, ro_va, text_va, len(text), fde, starts[0] + 0x30
        ),
        "FDE end boundary query",
    )

    unsupported = bytearray(ro)
    instruction_offset = fde_offsets[0] + 17
    unsupported[instruction_offset] = 0x1d
    expect_reject(
        lambda: decode_cfi_state(
            unsupported, ro_va, text_va, len(text), fde, starts[0] + 4
        ),
        "unsupported DW_CFA opcode",
    )

    truncated = bytearray(ro)
    truncated[fde_offsets[0] + 23] = 0x80
    expect_reject(
        lambda: decode_cfi_state(
            truncated, ro_va, text_va, len(text), fde, starts[0] + 4
        ),
        "truncated DW_CFA operand",
    )


def synthetic_linear_fde_sequence():
    text, ro, text_va, ro_va, starts, _ = fixture(
        fde_count=MIN_FDES, with_header=False
    )
    candidates, diag = _scan_linear(ro, ro_va, text_va, len(text))
    assert diag["cie_candidates_scanned"] >= 1
    assert len(candidates) == 1
    assert candidates[0]["fde_count"] == MIN_FDES
    assert [row["start"] for row in candidates[0]["fdes"]] == starts


def synthetic_rejections():
    text, ro, text_va, ro_va, _starts, _fds = fixture()
    invalid_version = bytearray(ro)
    invalid_version[0] = 2
    expect_reject(lambda: _header(invalid_version, ro_va, text_va, len(text), 0),
                  "invalid header version")

    unsupported_encoding = bytearray(ro)
    unsupported_encoding[1] = 0x4b
    expect_reject(lambda: _header(unsupported_encoding, ro_va, text_va, len(text), 0),
                  "unsupported header encoding")

    unsorted = bytearray(ro)
    first = bytes(unsorted[12:20])
    second = bytes(unsorted[20:28])
    unsorted[12:20] = second
    unsorted[20:28] = first
    expect_reject(lambda: _header(unsorted, ro_va, text_va, len(text), 0),
                  "unsorted table")

    bad_cie_text, bad_cie_ro, bad_cie_va, bad_ro_va, *_ = fixture(bad_cie=True)
    expect_reject(lambda: _header(
        bad_cie_ro, bad_ro_va, bad_cie_va, len(bad_cie_text), 0
    ), "invalid CIE back-reference")

    bad_range_text, bad_range_ro, bad_range_va, bad_range_ro_va, *_ = fixture(
        bad_range=True
    )
    expect_reject(lambda: _header(
        bad_range_ro, bad_range_ro_va, bad_range_va, len(bad_range_text), 0
    ), "FDE range outside executable text")

    truncated = bytearray(ro[:24])
    expect_reject(lambda: _header(truncated, ro_va, text_va, len(text), 0),
                  "truncated search table")

    oversized = bytearray(ro)
    put_u32(oversized, 8, 0xffffffff)
    expect_reject(lambda: _header(oversized, ro_va, text_va, len(text), 0),
                  "oversized FDE count")


MIN_FDES = 8


def synthetic_ambiguous_mapping_and_absent_metadata():
    overlapping = [
        {
            "start": 0x100, "end": 0x200, "range": 0x100,
            "fde_offset": 0x40, "cie_offset": 0x20,
            "fde_sha256": "a" * 64,
        },
        {
            "start": 0x180, "end": 0x280, "range": 0x100,
            "fde_offset": 0x80, "cie_offset": 0x20,
            "fde_sha256": "b" * 64,
        },
    ]
    mappings, ranges = map_callers_to_fdes(
        [{"site": "0x190", "branch_kind": "BL"}], overlapping, bytes(0x300)
    )
    assert mappings[0]["mapping_status"] == "AMBIGUOUS"
    assert mappings[0]["matching_fde_count"] == 2
    assert ranges == []

    absent = discover_metadata([
        (0, bytes(0x300), b""),
        (0x4000, bytes(0x200), b""),
        (0x8000, bytes(0x100), b""),
    ])
    assert absent["status"] == "NO_RELIABLE_CFI_METADATA_FOUND"
    assert absent["fde_records"] == []



def synthetic_caller_cfi_mapping_fail_closed():
    callers = [
        {"site": "0x190", "branch_kind": "BL"},
        {"site": "0x200", "branch_kind": "B"},
    ]
    absent = map_callers_to_cfi_states(
        callers, [], [], None, 0, 0
    )
    assert [row["status"] for row in absent] == [
        "NO_SELECTED_CFI_METADATA", "NO_SELECTED_CFI_METADATA"
    ]

    overlapping = [
        {
            "start": 0x100, "end": 0x200, "range": 0x100,
            "fde_offset": 0x40, "cie_offset": 0x20,
            "fde_sha256": "a" * 64,
        },
        {
            "start": 0x180, "end": 0x280, "range": 0x100,
            "fde_offset": 0x80, "cie_offset": 0x20,
            "fde_sha256": "b" * 64,
        },
    ]
    ambiguous = map_callers_to_cfi_states(
        [callers[0]], overlapping, [(0, b"", b"")], {"segment_index": 0}, 0, 0
    )
    assert ambiguous[0]["status"] == "AMBIGUOUS"
    assert ambiguous[0]["matching_fde_count"] == 2

    boundary = map_callers_to_cfi_states(
        [callers[1]],
        [overlapping[0]],
        [(0, b"", b"")],
        {"segment_index": 0},
        0,
        0,
    )
    assert boundary[0]["status"] == "UNMAPPED"
    expect_reject(
        lambda: map_callers_to_cfi_states(
            [{"site": "not-hex", "branch_kind": "BL"}],
            [], [], None, 0, 0
        ),
        "malformed caller address",
    )
    expect_reject(
        lambda: map_callers_to_cfi_states(
            [{"site": "0x100", "branch_kind": "BR"}],
            [], [], None, 0, 0
        ),
        "unsupported branch kind",
    )

def run(main, output):
    synthetic_header_positive_and_boundaries()
    synthetic_sp_relative_recovery()
    synthetic_cfi_register_rules_and_rejections()
    synthetic_linear_fde_sequence()
    synthetic_rejections()
    synthetic_ambiguous_mapping_and_absent_metadata()
    synthetic_caller_cfi_mapping_fail_closed()

    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    assert report["caller_census_dependency"] == {
        "target": "0x116b390",
        "raw_candidates": 114,
        "capstone_confirmed": 114,
        "unconfirmed": 0,
    }
    assert report["caller_mapping"]["total"] == 114
    assert sum(report["caller_mapping"]["counts"].values()) == 114
    caller_cfi = report["caller_cfi_states"]
    caller_cfi_counts = report["caller_cfi_state_counts"]
    assert caller_cfi_counts["total"] == 114
    assert sum(value for key, value in caller_cfi_counts.items()
               if key != "total") == 114
    assert caller_cfi_counts["no_selected_metadata"] == 0
    assert caller_cfi_counts["decoded"] == 114
    assert report["caller_cfi_x19_rule_kind_counts"] == {
        "offset": 112, "unspecified": 2
    }
    assert report["caller_cfi_cfa_rule_kind_counts"] == {
        "register_offset": 114
    }
    table_path_cfi = {
        row["call_site"]: row for row in report["table_path_cfi_states"]
    }
    assert set(table_path_cfi) == {"0x116b8a4", "0x116b928"}
    assert (
        table_path_cfi["0x116b8a4"]["fde_start"],
        table_path_cfi["0x116b8a4"]["fde_end_exclusive"],
    ) == ("0x116b888", "0x116b90c")
    assert (
        table_path_cfi["0x116b928"]["fde_start"],
        table_path_cfi["0x116b928"]["fde_end_exclusive"],
    ) == ("0x116b90c", "0x116b990")
    anchor_cfi = {
        row["pc"]: row for row in report["cfi_state_at_targets"]
    }
    for site in ("0x116b8a4", "0x116b928"):
        row = table_path_cfi[site]
        assert row["status"] == "DECODED_CFI_STATE"
        assert row["cfi"] == anchor_cfi[site]["cfi"]
        recovery = row["cfi"]["sp_relative_recovery"]
        assert recovery["status"] == "SP_RELATIVE_RECOVERY_AVAILABLE"
        assert {
            item["register"]: item["sp_offset"]
            for item in recovery["stack_slots"]
        } == {"x19": 0x18, "x20": 0x10, "x30": 0}
    assert [row["call_site"] for row in report["table_path_callers"]] == [
        "0x116b8a4", "0x116b928"
    ]
    anchors = {row["name"]: row for row in report["analysis_anchor_mappings"]}
    assert set(anchors) == {
        "fileload_helper_entry", "fileload_helper_br_x2",
        "registration_walk_candidate", "second_table_path_range_start",
    }
    assert all(row["mapping_status"] == "UNIQUE_FDE_COVERAGE"
               for row in anchors.values())
    helper_entry = anchors["fileload_helper_entry"]
    helper_branch = anchors["fileload_helper_br_x2"]
    assert helper_entry["fde_start"] == helper_branch["fde_start"] == "0x116b390"
    assert helper_entry["fde_end_exclusive"] == helper_branch["fde_end_exclusive"] == "0x116b3f0"
    assert helper_entry["fde_sha256"] == helper_branch["fde_sha256"]
    branch_cfi = next(
        row["cfi"] for row in report["cfi_state_at_targets"]
        if row["name"] == "fileload_helper_br_x2"
    )
    assert branch_cfi["cfa"] == {
        "kind": "register_offset", "register": 31, "offset": 32
    }
    assert branch_cfi["x19_rule"] == {"kind": "offset", "cfa_offset": -8}
    assert branch_cfi["return_register_rule"] == {
        "kind": "offset", "cfa_offset": -32
    }
    branch_recovery = branch_cfi["sp_relative_recovery"]
    assert branch_recovery["status"] == "SP_RELATIVE_RECOVERY_AVAILABLE"
    assert branch_recovery["cfa_sp_offset"] == 0x20
    assert {
        row["register"]: row["sp_offset"]
        for row in branch_recovery["stack_slots"]
    } == {"x19": 0x18, "x20": 0x10, "x30": 0}
    assert report["stack_layout_crosscheck"]["status"] == (
        "CFI_MATCHES_PINNED_STACK_SAVE_RESTORE"
    )
    assert report["stack_layout_crosscheck"]["recovered_stack_slots"] == {
        "x20": "SP+0x10", "x19": "SP+0x18", "x30": "SP+0x0"
    }
    stack_summary = report["caller_cfi_sp_recovery_summary"]
    assert stack_summary["total"] == 114
    assert stack_summary["sp_relative_available"] == 114
    assert stack_summary["unavailable_or_non_sp_based"] == 0
    assert stack_summary["register_slot_rule_counts"]["x19"] == 112
    assert stack_summary["register_slot_rule_counts"]["x20"] == 84
    assert stack_summary["register_slot_rule_counts"]["x30"] == 112
    assert report["cfi_state_counts"] == {
        "decoded": 6, "unsupported": 0, "unmapped": 0, "ambiguous": 0
    }
    cfi_targets = {row["name"]: row for row in report["cfi_state_at_targets"]}
    assert set(cfi_targets) == {
        "fileload_helper_entry", "fileload_helper_br_x2",
        "registration_walk_candidate", "second_table_path_range_start",
        "table_path_call_0", "table_path_call_1",
    }
    assert all(row["status"] == "DECODED_CFI_STATE" for row in cfi_targets.values())
    assert all(row["cfi"]["cfi_state_is_static_unwind_metadata_not_runtime_register_capture"]
               for row in cfi_targets.values())
    assert all(row["cfi"]["return_register"] == 30 for row in cfi_targets.values())
    for key, value in report["limits"].items():
        assert value is False or (
            key == "fde_range_is_exact_cfi_coverage_only" and value is True
        )
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_unwind.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_UNWIND_SCAN_PASS",
        report["metadata"]["status"],
        "fde_records", report["metadata"]["fde_records_validated"],
        "mapped", report["caller_mapping"]["counts"]["unique_fde_coverage"],
        "unmapped", report["caller_mapping"]["counts"]["unmapped"],
        "ambiguous", report["caller_mapping"]["counts"]["ambiguous"],
        "cfi_decoded", report["cfi_state_counts"]["decoded"],
        "caller_cfi_decoded", report["caller_cfi_state_counts"]["decoded"],
        "x19_offset", report["caller_cfi_x19_rule_kind_counts"].get("offset", 0),
        "x19_unspecified", report["caller_cfi_x19_rule_kind_counts"].get("unspecified", 0),
        "NO_FUNCTION_IDENTITY_NO_ABI_NO_OWNER_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
