import argparse
import hashlib
import json
from pathlib import Path

from portlib.native_fileload_initializer_emulation import run_cases


def run_exact(main_path, static_report_path, output_dir):
    main = Path(main_path).read_bytes()
    static_report = json.loads(Path(static_report_path).read_text(encoding="utf-8"))
    report = run_cases(main, static_report)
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
        " modeled_strlen NO_LIBC_BINDING_NO_ENGINE_ABI_NO_UZUY"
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
