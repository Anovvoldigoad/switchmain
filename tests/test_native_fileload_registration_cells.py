"""Synthetic transfer regressions plus exact pinned-main pointer-cell scan."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from portlib.native_fileload_registration_cells import CELLS, MAIN_SHA256, decode_adrp_page, scan_address_window


def row(pc, mnemonic, *, writes=(), memories=(), definition=None, control=False):
    return {
        "pc": hex(pc), "word_le": "00000000", "mnemonic": mnemonic,
        "operands": mnemonic, "written_registers": list(writes),
        "memory_operands": list(memories), "address_definition": definition,
        "control_transfer": control,
    }


def mem(base, displacement, direction="write", width=8, index=None, writeback=False):
    return {
        "base_register": base, "index_register": index, "displacement": displacement,
        "direction": direction, "access_size_bytes": width, "writeback": writeback,
    }


def synthetic():
    assert decode_adrp_page(0xF0010A09, 0x2A0) == (0x2143000, 9)
    direct = scan_address_window([
        row(0x100, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x104, "str", memories=(mem("x9", 0x460),)),
    ])
    assert len(direct["accesses"]) == 1
    assert direct["accesses"][0]["cell"] == "table_base_pointer"
    assert direct["accesses"][0]["direction"] == "write"

    add_move = scan_address_window([
        row(0x200, "adrp", writes=("x10",), definition={"kind": "page", "dest": "x10", "value": 0x2143000}),
        row(0x204, "add", writes=("x11",), definition={"kind": "add", "dest": "x11", "source": "x10", "immediate": 0x468}),
        row(0x208, "mov", writes=("x12",), definition={"kind": "move", "dest": "x12", "source": "x11"}),
        row(0x20C, "stp", memories=(mem("x12", 0, width=16),)),
    ])
    assert len(add_move["accesses"]) == 1
    assert add_move["accesses"][0]["cell"] == "table_limit_pointer"

    read_only = scan_address_window([
        row(0x300, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x304, "ldr", writes=("x9",), memories=(mem("x9", 0x460, "read"),)),
    ])
    assert len(read_only["accesses"]) == 1 and read_only["accesses"][0]["direction"] == "read"

    boundary = scan_address_window([
        row(0x400, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x404, "strb", memories=(mem("x9", 0x467, width=1),)),
        row(0x408, "stp", memories=(mem("x9", 0x458, width=16),)),
    ])
    assert len(boundary["accesses"]) == 2

    wrong_cell = scan_address_window([
        row(0x500, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x504, "str", memories=(mem("x9", 0x480),)),
    ])
    assert wrong_cell["accesses"] == []

    clobbered = scan_address_window([
        row(0x600, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x604, "mov", writes=("x9",)),
        row(0x608, "str", memories=(mem("x9", 0x460),)),
    ])
    assert clobbered["accesses"] == []

    after_call = scan_address_window([
        row(0x700, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x704, "bl", writes=("x30",), control=True),
        row(0x708, "str", memories=(mem("x9", 0x460),)),
    ])
    assert after_call["accesses"] == []

    indexed = scan_address_window([
        row(0x800, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x804, "str", memories=(mem("x9", 0, index="x10"),)),
    ])
    assert indexed["accesses"] == []
    assert indexed["unresolved"][0]["reason"] == "INDEX_REGISTER_VALUE_UNRESOLVED"

    writeback = scan_address_window([
        row(0x900, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0x904, "str", memories=(mem("x9", 0x460, writeback=True),)),
    ])
    assert writeback["accesses"] == []
    assert writeback["unresolved"][0]["reason"] == "WRITEBACK_ADDRESS_SEMANTICS_NOT_FOLLOWED"

    unknown_width = scan_address_window([
        row(0xA00, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0xA04, "str", memories=(mem("x9", 0x460, width=None),)),
    ])
    assert unknown_width["accesses"][0]["overlap"] == "possible_unknown_width"

    expired = scan_address_window([
        row(0xB00, "adrp", writes=("x9",), definition={"kind": "page", "dest": "x9", "value": 0x2143000}),
        row(0xB04, "nop"), row(0xB08, "nop"),
        row(0xB0C, "str", memories=(mem("x9", 0x460),)),
    ], max_gap=2)
    assert expired["accesses"] == []
    try:
        scan_address_window([], max_gap=0)
    except ValueError:
        pass
    else:
        raise AssertionError("zero address-window budget was accepted")
    return {"positive_cases": 6, "negative_or_unresolved_cases": 7, "boundary_cases": 2}


def run(main, output):
    cases = synthetic()
    raw = main.read_bytes()
    from portlib.native_fileload_registration_cells import inspect
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert set(report["pointer_cells"]) == set(CELLS)
    assert report["pointer_cells"]["table_base_pointer"]["relocation"]["addend"] == 0x2161230
    assert report["pointer_cells"]["table_limit_pointer"]["relocation"]["addend"] == 0x2161230
    target = report["relocation_target"]
    assert target["region"] == "data_segment_tail_before_bss"
    assert target["data_tail_bytes_before_bss"] == 4
    assert target["candidate_first_record_extent"]["data_bytes"] == 4
    assert target["candidate_first_record_extent"]["bss_bytes"] == 20
    assert target["candidate_first_record_extent"]["crosses_data_bss_boundary"] is True
    assert target["candidate_first_record_extent"]["actual_store_invocation_verified"] is False
    assert report["direct_address_scan"]["read_count"] >= 2
    assert {"0x2a4", "0x2b4"}.issubset({row["site"] for row in report["direct_address_scan"]["reads"]})
    assert report["scope"]["complete_pointer_cell_writer_census"] is False
    assert report["scope"]["runtime_relocated_pointer_values_verified"] is False
    assert report["scope"]["native_consumer_abi_verified"] is False
    assert report["scope"]["native_hook_added"] is False
    assert report["scope"]["original_main_modified"] is False
    assert report["scope"]["full_moddingapi"] is False
    assert report["scope"]["ready_for_gameplay_test"] is False
    assert report["scope"]["emulator_tested"] is False
    changed = bytearray(raw)
    changed[0] ^= 1
    try:
        inspect(bytes(changed))
    except ValueError:
        pass
    else:
        raise AssertionError("modified original main was accepted")
    report["synthetic_regressions"] = cases
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_registration_cells.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PINNED_FILELOAD_REGISTRATION_CELL_SCAN_PASS",
          "adrp_refs", report["direct_address_scan"]["adrp_reference_count"],
          "reads", report["direct_address_scan"]["read_count"],
          "writes", report["direct_address_scan"]["write_count"],
          "NO_COMPLETE_WRITER_CENSUS_NO_ABI_NO_UZUY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.main, args.output)
