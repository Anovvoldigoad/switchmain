import argparse
import hashlib
import json
from pathlib import Path

from portlib.native_fileload_initializer_emulation import run_cases
from portlib.native_fileload_guard_caller_emulation import run_guard_cases


def run_exact(main_path, static_report_path, output_dir):
    main = Path(main_path).read_bytes()
    static_report = json.loads(Path(static_report_path).read_text(encoding="utf-8"))
    report = run_cases(main, static_report)
    guard_cases = run_guard_cases(main, static_report)
    report["guard_caller_case_count"] = len(guard_cases)
    report["guard_caller_cases"] = guard_cases
    assert report["status"] == "PASS_EMULATED_AARCH64_FILELOAD_INITIALIZER_STATIC_ONLY"
    assert report["original_main_sha256"] == "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
    assert report["case_count"] == 7
    by_name = {row["case"]: row for row in report["cases"]}
    assert by_name["pinned_original_string"]["crc32_emulated"] == "0x4eb9c732"
    assert by_name["pinned_original_string"]["input_length_before_first_nul"] == 10
    assert by_name["pinned_original_string"]["loop_iterations"] == 10
    assert by_name["null_pointer_fast_path"]["strlen_stub_calls"] == []
    assert by_name["null_pointer_fast_path"]["crc32_emulated"] == "0x0"
    assert by_name["nonnull_empty_string"]["strlen_stub_calls"][0]["return_length"] == 0
    assert by_name["nonnull_empty_string"]["loop_iterations"] == 0
    assert by_name["one_byte"]["loop_iterations"] == 1
    assert by_name["all_nonzero_byte_values"]["loop_iterations"] == 255
    assert by_name["embedded_nul"]["input_length_before_first_nul"] == 1
    assert by_name["embedded_nul"]["loop_iterations"] == 1
    assert by_name["maximum_4096_byte_bound"]["input_length_before_first_nul"] == 4096
    assert by_name["maximum_4096_byte_bound"]["loop_iterations"] == 4096
    assert report["guard_caller_case_count"] == 2
    guard_by_name = {row["case"]: row for row in guard_cases}
    acquired = guard_by_name["acquire_success_initializes_and_releases"]
    assert acquired["stop_reason"] == "post_release_block_boundary"
    assert acquired["guard_address"] == "0x4371d98"
    assert acquired["guard_crc32"] == "0x4eb9c732"
    assert acquired["guard_initialized_flag"] == 1
    assert acquired["guard_string_pointer"] == "0x1a9bda1"
    assert acquired["release_calls"][0]["guard_argument"] == "0x4371d98"
    assert acquired["release_calls"][0]["x27_at_release"] == "0x4371d98"
    assert acquired["release_calls"][0]["x23_at_release"] == "0x1a9bda1"
    assert acquired["loop_iterations"] == 10
    assert acquired["unexpected_memory_writes"] == []
    bypass = guard_by_name["acquire_zero_bypasses_initializer_and_release"]
    assert bypass["stop_reason"] == "acquire_zero_bypass_target"
    assert bypass["strlen_calls"] == [] and bypass["release_calls"] == []
    assert bypass["guard_payload_after_hex"] == bypass["guard_payload_before_hex"]
    assert bypass["unexpected_memory_writes"] == []
    for row in guard_cases:
        assert row["status"] == "PASS_EMULATED_AARCH64_GUARD_CALLER_WITH_MODELED_CXA_AND_STRLEN"
        assert row["actual_cxa_guard_acquire_executed"] is False
        assert row["actual_cxa_guard_release_executed"] is False
        assert row["native_consumer_abi_verified"] is False
        assert row["uzuy_tested"] is False
    for row in report["cases"]:
        assert row["status"] == "PASS_EMULATED_AARCH64_WITH_MODELED_STRLEN_IMPORT"
        assert row["x19_restored"] and row["sp_restored"] and row["lr_restored"]
        assert row["writes_outside_stack_save"] is False
        assert row["native_import_binding_verified"] is False
        assert row["native_consumer_abi_verified"] is False
        assert row["uzuy_tested"] is False

    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "native_fileload_guard_initializer_emulation.json").write_bytes(payload)
    print(
        "FILELOAD_INITIALIZER_ARM64_EMULATION_PASS "
        "cases " + str(report["case_count"]) +
        " pinned_crc32 " + by_name["pinned_original_string"]["crc32_emulated"] +
        " max_loop " + str(by_name["maximum_4096_byte_bound"]["loop_iterations"]) +
        " guard_cases " + str(report["guard_caller_case_count"]) +
        " guard_crc " + acquired["guard_crc32"] +
        " modeled_cxa_and_strlen NO_RUNTIME_BINDING_NO_ENGINE_ABI_NO_UZUY"
    )
    print("emulation_report_bytes", len(payload))
    print("emulation_report_sha256", hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True)
    parser.add_argument("--static-report", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    run_exact(args.main, args.static_report, args.output)
