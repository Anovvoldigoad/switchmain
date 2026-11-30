"""Synthetic and exact-main regressions for the FileLoad atomic-release caller CFG."""
import argparse
import hashlib
import json
from pathlib import Path

from portlib.native_fileload_atomic_release import CALLSITE, CALL_TARGET, MAIN_BYTES
from portlib.native_fileload_atomic_release_caller import (
    EXPECTED_X0_DEF, EXPECTED_X9_DEF, EXPECTED_X22_DEF,
    WINDOW_BYTES, analyze_window, inspect,
)
from portlib.native_cpk_graph import MAIN_SHA256


def put_word(buffer, offset, word):
    buffer[offset:offset + 4] = word.to_bytes(4, "little")


def encode_cbz_x19(pc, target):
    delta = target - pc
    if delta % 4:
        raise ValueError("unaligned CBZ target")
    return 0xB4000000 | (((delta // 4) & 0x7FFFF) << 5) | 19


def encode_b(pc, target):
    delta = target - pc
    if delta % 4:
        raise ValueError("unaligned B target")
    return 0x14000000 | ((delta // 4) & 0x03FFFFFF)


def encode_bl(pc, target):
    delta = target - pc
    if delta % 4:
        raise ValueError("unaligned BL target")
    return 0x94000000 | ((delta // 4) & 0x03FFFFFF)


def synthetic_window(start=0x1000, target=0x2000, prior_call=False):
    raw = bytearray(b"\x1f\x20\x03\xd5" * (WINDOW_BYTES // 4))
    if prior_call:
        put_word(raw, 0, encode_bl(start, target))
        put_word(raw, 4, int.from_bytes(bytes.fromhex("207976f8"), "little"))
        put_word(raw, 8, 0xF100001F)  # CMP X0, #0: NZCV write, no GPR write.
        put_word(raw, 12, encode_bl(start + 12, target))
        put_word(raw, 16, 0xD65F03C0)
        return bytes(raw), start + 12, start + 4
    put_word(raw, 0, encode_cbz_x19(start, start + 8))
    put_word(raw, 4, 0xD503201F)
    put_word(raw, 8, int.from_bytes(bytes.fromhex("207976f8"), "little"))
    put_word(raw, 12, 0xF100001F)  # CMP X0, #0: must not clobber the LDR source.
    put_word(raw, 16, encode_bl(start + 16, target))
    put_word(raw, 20, 0xD65F03C0)
    return bytes(raw), start + 16, start + 8


def expect_reject(fn, label):
    try:
        fn()
    except (TypeError, ValueError, KeyError):
        return
    raise AssertionError(label + " was accepted")


def synthetic_parent_seeded_path():
    start = 0x3000
    raw = bytearray(b"\x1f\x20\x03\xd5" * (WINDOW_BYTES // 4))
    put_word(raw, 0, encode_b(start, start + 8))
    put_word(raw, 8, int.from_bytes(bytes.fromhex("692640f9"), "little"))
    put_word(raw, 12, int.from_bytes(bytes.fromhex("207976f8"), "little"))
    put_word(raw, 16, 0xF100001F)
    put_word(raw, 20, encode_bl(start + 20, 0x4000))
    put_word(raw, 24, 0xD65F03C0)
    initial = ("parent_seeded_constant", start, "0", "parent_state", "x22=0")
    report = analyze_window(
        bytes(raw), start, start + 20, 0x4000, start + 12, {"x22": initial}
    )
    assert report["callsite"]["path_witness"][0]["branch_target"] == hex(start + 8)
    assert report["register_origins"]["x9"]["definition_site"] == hex(start + 8)
    assert report["register_origins"]["x0"]["definition_site"] == hex(start + 12)
    assert report["register_origins"]["x22"]["states"][0]["kind"] == "parent_seeded_constant"
    assert report["register_origins"]["x22"]["states"][0]["seed_value"] == 0

    changed = bytearray(raw)
    put_word(changed, 8, 0x910006D6)  # ADD X22, X22, #1 invalidates the seeded zero.
    put_word(changed, 12, int.from_bytes(bytes.fromhex("692640f9"), "little"))
    put_word(changed, 16, int.from_bytes(bytes.fromhex("207976f8"), "little"))
    put_word(changed, 20, 0xF100001F)
    put_word(changed, 24, encode_bl(start + 24, 0x4000))
    changed_report = analyze_window(
        bytes(changed), start, start + 24, 0x4000, start + 16, {"x22": initial}
    )
    assert changed_report["register_origins"]["x22"]["states"][0]["kind"] == "instruction_write"
    assert changed_report["register_origins"]["x22"]["definition_site"] == hex(start + 8)


def synthetic_positive_and_boundary_cases():
    synthetic_parent_seeded_path()
    raw, callsite, x0_def = synthetic_window()
    report = analyze_window(raw, 0x1000, callsite, 0x2000, x0_def)
    assert report["callsite"]["syntactic_cfg_path_exists"] is True
    assert report["callsite"]["conditional_feasibility_verified"] is False
    assert report["callsite"]["x0_source"]["definition_site"] == hex(x0_def)
    assert report["callsite"]["x0_source"]["definition_word_le"] == "207976f8"
    assert report["register_origins"]["x9"]["states"][0]["kind"] == "entry_unknown"
    assert report["register_origins"]["x22"]["states"][0]["kind"] == "entry_unknown"
    assert report["callsite"]["prior_call_sites_on_witness"] == []
    assert len(report["reachable_call_barriers"]) == 1

    with_call, callsite, x0_def = synthetic_window(prior_call=True)
    call_report = analyze_window(with_call, 0x1000, callsite, 0x2000, x0_def)
    assert call_report["callsite"]["x0_source"]["definition_site"] == hex(x0_def)
    assert call_report["callsite"]["witness_requires_prior_call_return"] is True
    assert call_report["callsite"]["prior_call_sites_on_witness"] == ["0x1000"]

    end_exact, _, _ = synthetic_window()
    end_report = analyze_window(end_exact, 0x1000, 0x1010, 0x2000, 0x1008)
    assert end_report["callsite"]["address"] == "0x1010"


def synthetic_negative_cases():
    raw, callsite, x0_def = synthetic_window()
    expect_reject(
        lambda: analyze_window(raw, 0x1000, callsite, 0x2004, x0_def),
        "changed direct-call target",
    )
    changed_load = bytearray(raw)
    changed_load[8:12] = bytes.fromhex("1f2003d5")
    expect_reject(
        lambda: analyze_window(bytes(changed_load), 0x1000, callsite, 0x2000, x0_def),
        "missing X0 pointer-load definition",
    )
    unreachable = bytearray(raw)
    put_word(unreachable, 0, encode_b(0x1000, 0x2000))
    expect_reject(
        lambda: analyze_window(bytes(unreachable), 0x1000, callsite, 0x2000, x0_def),
        "unreachable release callsite",
    )
    expect_reject(
        lambda: analyze_window(raw[:-2], 0x1000, callsite, 0x2000),
        "partial AArch64 word",
    )
    expect_reject(
        lambda: analyze_window(raw, 0x1002, callsite, 0x2000),
        "unaligned caller window",
    )
    expect_reject(
        lambda: analyze_window(raw, 0x1000, 0x1100, 0x2000),
        "callsite at exclusive window end",
    )
    expect_reject(
        lambda: analyze_window(raw, 0x1000, 0x1011, 0x2000),
        "unaligned callsite",
    )


def run_exact(main_path, fragment_path, seed_fixture_path, output):
    main = main_path.read_bytes()
    assert len(main) == MAIN_BYTES
    assert hashlib.sha256(main).hexdigest() == MAIN_SHA256
    synthetic_positive_and_boundary_cases()
    synthetic_negative_cases()
    report = inspect(main, fragment_path.read_bytes(), seed_fixture_path.read_bytes())
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["callsite"]["address"] == hex(CALLSITE)
    assert report["callsite"]["target"] == hex(CALL_TARGET)
    assert report["callsite"]["x0_source"]["definition_site"] == hex(EXPECTED_X0_DEF)
    assert report["callsite"]["x0_value_verified"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    seed_path = report["parent_observed_seed_path"]
    assert seed_path["register_origins"]["x22"]["states"][0]["kind"] == "parent_seeded_constant"
    assert seed_path["effective_x0_address"]["effective_address_expression"] == "[x9]"
    assert report["global_may_cfg_x22_state_count"] == 2
    global_x22_sites = {row.get("site") for row in report["register_origins"]["x22"]["states"]}
    assert global_x22_sites == {hex(EXPECTED_X22_DEF), "0xcd6678"}
    assert seed_path["register_origins"]["x9"]["definition_site"] == hex(EXPECTED_X9_DEF)
    assert seed_path["register_origins"]["x22"]["states"][0]["seed_value"] == 0
    output.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    (output / "native_fileload_atomic_release_caller.json").write_bytes(payload)
    print(
        "PINNED_FILELOAD_ATOMIC_RELEASE_CALLER_TEST_PASS",
        "synthetic_positive 3", "negative 7",
        "main_sha256", MAIN_SHA256,
        "cfg_may_reach", report["callsite"]["syntactic_cfg_path_exists"],
        "x0_source", hex(EXPECTED_X0_DEF),
        "FLAG_ONLY_COMPARE_NO_CLOBBER_REGRESSION",
        "STATIC_ONLY_NO_RUNTIME_VALUE_NO_ABI_NO_OWNER_NO_UZUY",
    )
    print("report_bytes", len(payload))
    print("report_sha256", hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--parent-fragment", required=True, type=Path)
    parser.add_argument("--seed-fixture", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run_exact(args.main, args.parent_fragment, args.seed_fixture, args.output)
