"""Run exact-main and failure-path regressions for FileLoad helper emulation."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_fileload_registration_arm64 import MAIN_SHA256, inspect


def run(main, output):
    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["helper_address"] == "0x290"
    assert report["helper_end_exclusive"] == "0x318"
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
        if key in ("exact_original_main_guarded", "original_helper_instructions_emulated",
                   "synthetic_pointer_cell_values", "synthetic_competing_reservation"):
            assert value is True, (key, value)
        else:
            assert value is False, (key, value)

    mutated = bytearray(raw)
    mutated[0] ^= 1
    try:
        inspect(bytes(mutated))
    except ValueError as exc:
        assert "SHA256" in str(exc)
    else:
        raise AssertionError("Mutated original main was accepted")

    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_registration_arm64.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "PINNED_FILELOAD_REGISTRATION_HELPER_ARM64_EMULATION_PASS",
        "cases", len(report["cases"]),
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
