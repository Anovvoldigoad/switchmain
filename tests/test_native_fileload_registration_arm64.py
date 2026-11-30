"""Run exact-main and failure-path regressions for FileLoad helper emulation."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_fileload_registration_arm64 import (
    CODE_ARG, CONTEXT_ARG, MAIN_SHA256, OBJECT_ARG, RECORD, _run_case, inspect,
)
from portlib.nso_profile import segments


def expect_value_error(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def run(main, output):
    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["helper_address"] == "0x290"
    assert report["helper_end_exclusive"] == "0x318"
    assert report["argument_transfer"] == {
        "helper_entry_word_le": "e80300aa",
        "helper_entry_instruction": "mov x8, x0",
        "synthetic_x0": "0x%016x" % CODE_ARG,
        "initial_x8_decoy": "0x0000deadbeef1234",
        "stored_record_field_0": "0x%016x" % CODE_ARG,
        "field_0_source": "helper-entry X0 copied to X8 at 0x290",
    }
    exact_record = RECORD.pack(CODE_ARG, OBJECT_ARG, CONTEXT_ARG).hex()
    assert report["cases"]["single_slot_success"]["record_index"] == 0
    assert report["cases"]["single_slot_success"]["record_hex"] == exact_record
    assert report["cases"]["single_slot_success"]["counter_after"] == 1
    assert report["cases"]["single_slot_full"]["return_u32"] == "0xffffffff"
    assert report["cases"]["single_slot_full"]["record_written"] is False
    assert report["cases"]["capacity_64_last_slot_success"]["record_index"] == 63
    assert report["cases"]["capacity_64_last_slot_success"]["record_hex"] == exact_record
    assert report["cases"]["capacity_64_last_slot_success"]["counter_after"] == 64
    assert report["cases"]["capacity_64_full"]["return_u32"] == "0xffffffff"
    assert report["cases"]["capacity_64_full"]["record_written"] is False
    assert report["cases"]["capacity_minus_one_success"]["return_u32"] == "0x00000000"
    assert report["cases"]["capacity_minus_one_success"]["counter_after"] == 2
    assert report["cases"]["preflight_full"]["return_u32"] == "0xffffffff"
    assert report["cases"]["preflight_full"]["counter_after"] == 2
    assert report["cases"]["zero_capacity_equal_pointers"]["counter_after"] == 0
    assert report["cases"]["null_context"]["counter_after"] == 0
    race = report["cases"]["post_reservation_race_failure"]
    assert race["return_u32"] == "0xffffffff"
    assert race["counter_after"] == 3
    assert race["counter_increment_persisted_after_failure"] is True
    assert race["rollback_store_observed"] is False
    for key, value in report["scope"].items():
        if key in (
            "exact_original_main_guarded", "original_helper_instructions_emulated",
            "synthetic_pointer_cell_values", "synthetic_competing_reservation",
        ):
            assert value is True, (key, value)
        else:
            assert value is False, (key, value)

    text = segments(raw)[0][1]
    invalid_cases = 0
    for capacity in (-1, 65, True):
        expect_value_error(lambda c=capacity: _run_case(text, c, 0),
                           "capacity %r" % (capacity,))
        invalid_cases += 1
    for counter in (-1, 1 << 64, True):
        expect_value_error(lambda c=counter: _run_case(text, 1, c),
                           "counter %r" % (counter,))
        invalid_cases += 1
    for race_counter in (-1, 1 << 64, True):
        expect_value_error(
            lambda c=race_counter: _run_case(text, 1, 0, race_counter=c),
            "race counter %r" % (race_counter,),
        )
        invalid_cases += 1
    expect_value_error(lambda: _run_case(text[:0x317], 1, 0),
                       "truncated helper text")
    invalid_cases += 1
    expect_value_error(lambda: inspect(None), "non-bytes original main")
    invalid_cases += 1

    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_value_error(lambda: inspect(bytes(mutated)), "mutated original main")
    invalid_cases += 1

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_registration_arm64.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_REGISTRATION_HELPER_ARM64_EMULATION_PASS",
        "cases", len(report["cases"]),
        "invalid_inputs_rejected", invalid_cases,
        "helper_sha256", report["helper_sha256"],
        "post_failure_counter", race["counter_after"],
        "NO_RUNTIME_POINTERS_NO_ENGINE_ABI_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
