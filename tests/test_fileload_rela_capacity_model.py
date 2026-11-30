"""Regressions for the conditional FileLoad RELA-capacity model."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.fileload_rela_capacity_model import (
    INT64_MAX,
    UINT64_MAX,
    capacity_from_pointers,
    evaluate_relative_capacity,
    inspect,
    preflight_taken,
    relocate_relative,
)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_relocation_model():
    assert relocate_relative(0x1000, 0x2161230) == 0x2162230
    assert relocate_relative(0x1000, -0x100) == 0xF00
    expect_reject(lambda: relocate_relative(0, -1), "RELATIVE underflow")
    expect_reject(lambda: relocate_relative(UINT64_MAX, 1), "RELATIVE overflow")
    expect_reject(lambda: relocate_relative(True, 1), "boolean load base")
    expect_reject(lambda: relocate_relative(0, 1 << 63), "out-of-range signed addend")


def synthetic_capacity_and_preflight():
    assert capacity_from_pointers(100, 124, 24) == 1
    assert capacity_from_pointers(100, 100, 24) == 0
    assert capacity_from_pointers(100, 99, 24) == 0
    assert capacity_from_pointers(100, 76, 24) == -1
    expect_reject(lambda: capacity_from_pointers(0, UINT64_MAX, 24),
                  "signed pointer-difference overflow")
    expect_reject(lambda: capacity_from_pointers(0, 24, 0), "zero stride")
    expect_reject(lambda: capacity_from_pointers(0, 24, True), "boolean stride")

    assert preflight_taken(0, 0)
    assert preflight_taken(1, 0)
    assert preflight_taken(UINT64_MAX, 0)
    assert not preflight_taken(0, -1)
    assert preflight_taken(UINT64_MAX, -1)
    assert not preflight_taken(0, 1)
    assert preflight_taken(1, 1)
    assert not preflight_taken(0, INT64_MAX)
    assert preflight_taken(UINT64_MAX, INT64_MAX)

    same = evaluate_relative_capacity(0x1000, 0x2161230, 0x2161230)
    assert same["base_pointer"] == same["limit_pointer"]
    assert same["signed_capacity"] == 0
    assert same["preflight_for_counter_u64_max"] is True

    one_record = evaluate_relative_capacity(0x1000, 0x2161230, 0x2161248)
    assert one_record["signed_capacity"] == 1
    assert one_record["preflight_for_counter_0"] is False


def run(main, output):
    synthetic_relocation_model()
    synthetic_capacity_and_preflight()

    report = inspect(main.read_bytes(), repo_root=ROOT)
    assert report["original_main_sha256"] == (
        "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
    )
    assert report["original_main_bytes"] == 27701509
    assert report["cells"]["base"]["address"] == "0x2143460"
    assert report["cells"]["limit"]["address"] == "0x2143468"
    assert report["cells"]["addends_equal"] is True
    assert report["cells"]["shared_addend"] == "0x2161230"
    assert report["helper"]["record_stride_bytes"] == 24
    assert report["helper"]["preflight"]["taken_path"] == ["0x2d4", "0x30c"]
    assert report["helper"]["taken_preflight_bypasses_all_three_write_sites"] is True
    assert report["reference_loader_model"]["capacity_zero_for_all_samples"] is True
    assert report["conditional_x19_effect"]["helper_stack_alias_blocker"] == (
        "CONDITIONALLY_DISCHARGED"
    )
    assert report["conditional_x19_effect"]["overall_x19_preservation_proven"] is False
    assert report["conditional_x19_effect"]["x1_helper_entry_x0_proven"] is False
    assert report["limits"]["target_game_loader_semantics_verified"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["uzuy_runtime_tested"] is False
    assert report["limits"]["full_moddingapi"] is False
    assert report["prior_dispatch_x19_ci"]["current_source_test_blob_sha1"] == {
        "source": "5203ef7156fe3356650f261951ccefb4833e6a74",
        "test": "724d2aa4d43672550d96ebe58b62caf8d30a7022",
    }

    output.mkdir(parents=True, exist_ok=True)
    (output / "fileload_rela_capacity_model.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        "FILELOAD_RELA_CAPACITY_MODEL_STATIC_PASS",
        "base_addend", report["cells"]["shared_addend"],
        "stride", report["helper"]["record_stride_bytes"],
        "load_bases", len(report["reference_loader_model"]["load_base_samples"]),
        "conditional_zero_capacity", report["reference_loader_model"]["capacity_zero_for_all_samples"],
        "bypassed_writes", len(report["helper"]["bypassed_writes"]),
        "X19_OVERALL_UNRESOLVED_TARGET_LOADER_UNVERIFIED_NO_UZUY",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
