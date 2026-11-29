import argparse
import json
from pathlib import Path

from portlib.native_fileload_guard_initializer import (
    ACQUIRE_CALLSITE,
    ACQUIRE_PLT,
    GUARD_ADDRESS,
    INITIALIZER_CALLSITE,
    INITIALIZER_TARGET,
    RELEASE_CALLSITE,
    RELEASE_PLT,
    _bss_bounds,
    _segment_for_address,
    _verify_bl,
    inspect,
    validate_import_report,
    validate_parent_call_context,
)


def _encode_bl(site, target):
    delta = target - site
    if delta & 3 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError("synthetic BL target is out of range")
    word = 0x94000000 | ((delta >> 2) & 0x03FFFFFF)
    return word.to_bytes(4, "little")


def _address(address, chain):
    return {"address": address, "dynamic_terms": [], "chain": chain}


def _parent_report():
    acquire_chain = [
        {"site": "0x117d210", "kind": "ADRP", "page": "0x4371000",
         "destination_register": "x0"},
        {"site": "0x117d214", "kind": "ADD_IMMEDIATE",
         "source_register": "x0", "destination_register": "x0", "immediate": 3480},
    ]
    initializer_guard_chain = [
        {"site": "0x117d228", "kind": "ADRP", "page": "0x4371000",
         "destination_register": "x27"},
        {"site": "0x117d22c", "kind": "ADD_IMMEDIATE",
         "source_register": "x27", "destination_register": "x27", "immediate": 3480},
    ]
    initializer_x0_chain = [
        {"site": "0x117d220", "kind": "ADRP", "page": "0x1a9b000",
         "destination_register": "x23"},
        {"site": "0x117d224", "kind": "ADD_IMMEDIATE",
         "source_register": "x23", "destination_register": "x23", "immediate": 3489},
        {"site": "0x117d238", "kind": "MOV_REGISTER",
         "source_register": "x23", "destination_register": "x0"},
    ]
    calls = [
        {"site": "0x117d218", "kind": "call", "target": "0x12f3690",
         "caller_address_state": {
             "xzr": {"address": 0, "dynamic_terms": [], "chain": [
                 {"kind": "ZERO_REGISTER", "register": "xzr"}]},
             "x0": _address(GUARD_ADDRESS, acquire_chain),
         }},
        {"site": "0x117d240", "kind": "call", "target": "0x12154d0",
         "caller_address_state": {
             "xzr": {"address": 0, "dynamic_terms": [], "chain": [
                 {"kind": "ZERO_REGISTER", "register": "xzr"}]},
             "x0": _address(0x1A9BDA1, initializer_x0_chain),
             "x27": _address(GUARD_ADDRESS, initializer_guard_chain),
         }},
        {"site": "0x117d258", "kind": "call", "target": "0x12f36a0",
         "caller_address_state": {
             "xzr": {"address": 0, "dynamic_terms": [], "chain": [
                 {"kind": "ZERO_REGISTER", "register": "xzr"}]},
         }},
    ]
    return {
        "status": "PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_STATIC_ONLY",
        "original_main_sha256": "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9",
        "original_main_bytes": 27701509,
        "parent_report_sha256": "0d157c67195b4fe421ef2e2584c2c288b00f052ac9e707c47dbcfa275569e898",
        "parent_table_report_sha256": "b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367",
        "summary": {
            "source_edge_count": 75,
            "unique_signature_count": 18,
            "complete_group_count": 18,
            "budget_exhausted_group_count": 0,
            "call_barrier_count": 64,
            "out_of_window_edge_count": 47,
        },
        "edge_groups": [
            {"target": "0x117d210", "slice": {
                "window_sha256": "a" * 64, "call_barriers": calls}},
            {"target": "0x117d210", "slice": {
                "window_sha256": "a" * 64, "call_barriers": calls}},
        ],
    }


def _import_report():
    def row(plt, got, name, index):
        return {
            "plt": hex(plt),
            "got_slot": hex(got),
            "symbol": {"index": index, "name": name},
            "relocation": {
                "table": "DT_JMPREL",
                "type_name": "R_AARCH64_JUMP_SLOT",
                "symbol_index": index,
            },
        }
    return {
        "status": "SHA_PINNED_FILELOAD_PLT_GOT_IMPORT_EVIDENCE_ONLY",
        "original_main_sha256": "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9",
        "imports": {
            "fileload_nested_import_0x116b7e0":
                row(0x12F3690, 0x2141EF8, "__cxa_guard_acquire", 6),
            "fileload_nested_import_0x116b818":
                row(0x12F36A0, 0x2141F00, "__cxa_guard_release", 7),
        },
    }


def synthetic_tests():
    parent = _parent_report()
    context = validate_parent_call_context(parent)
    assert context["guard_address"] == hex(GUARD_ADDRESS)
    assert context["initializer_target"] == hex(INITIALIZER_TARGET)
    assert context["parent_observation_count"] == {
        "guard_acquire": 2, "initializer_call": 2, "guard_release": 2}
    assert context["release_x0_known_in_parent_trace"] is False

    broken = json.loads(json.dumps(parent))
    broken["edge_groups"][1]["slice"]["call_barriers"][0]["target"] = "0x12f36a0"
    try:
        validate_parent_call_context(broken)
    except ValueError:
        pass
    else:
        raise AssertionError("conflicting duplicate call target was accepted")

    broken = json.loads(json.dumps(parent))
    broken["edge_groups"][0]["slice"]["call_barriers"][0]["caller_address_state"]["x0"]["address"] = 0x4371800
    try:
        validate_parent_call_context(broken)
    except ValueError:
        pass
    else:
        raise AssertionError("wrong guard pointer was accepted")

    broken = json.loads(json.dumps(parent))
    broken["edge_groups"][0]["slice"]["call_barriers"].pop()
    try:
        validate_parent_call_context(broken)
    except ValueError:
        pass
    else:
        raise AssertionError("missing guard release observation was accepted")

    imports = validate_import_report(_import_report())
    assert imports["__cxa_guard_acquire"]["plt"] == "0x12f3690"
    assert imports["__cxa_guard_release"]["got_slot"] == "0x2141f00"

    bad_imports = _import_report()
    bad_imports["imports"]["fileload_nested_import_0x116b7e0"]["relocation"]["type_name"] = "R_AARCH64_RELATIVE"
    try:
        validate_import_report(bad_imports)
    except ValueError:
        pass
    else:
        raise AssertionError("non-JUMP_SLOT guard import was accepted")

    text = bytearray(8)
    text[:4] = _encode_bl(0, 0x100)
    assert _verify_bl(bytes(text), 0, 0x100)["target"] == "0x100"
    try:
        _verify_bl(bytes(text), 0, 0x104)
    except ValueError:
        pass
    else:
        raise AssertionError("wrong BL target was accepted")
    try:
        _verify_bl(bytes(text[:3]), 0, 0x100)
    except ValueError:
        pass
    else:
        raise AssertionError("truncated BL was accepted")

    header = bytearray(64)
    header[60:64] = (0x100).to_bytes(4, "little")
    rows = [
        (0, b"", b""),
        (0x1000, b"", b""),
        (0x2000, bytes(0x100), bytes(0x100)),
    ]
    assert _bss_bounds(bytes(header), rows) == (0x2100, 0x2200, 0x100)
    assert _segment_for_address(rows, 0x2008)["segment_index"] == 2
    assert _segment_for_address(rows, 0x2200) is None


def run_exact(main_path, third_hop_path, import_path, output_dir):
    synthetic_tests()
    main = Path(main_path).read_bytes()
    third_hop = Path(third_hop_path).read_bytes()
    imports = Path(import_path).read_bytes()
    report = inspect(main, third_hop, imports)

    assert report["status"] == "PINNED_FILELOAD_GUARD_INITIALIZER_STATIC_ONLY"
    assert report["original_main_sha256"] == "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
    assert report["guard"]["storage"] == "NSO_BSS"
    assert report["guard"]["outside_fileload_table_range"] is True
    assert len(report["call_sites"]) == 3
    assert report["guard_window"]["branch_after_acquire"] is not None
    assert report["guard_window"]["branch_edges"]
    assert isinstance(report["guard_window"]["guarded_initializer_sequence_verified"], bool)
    assert isinstance(report["guard_pair"]["release_argument_same_guard_proven"], bool)
    assert report["initializer_callee"]["target"] == "0x12154d0"
    assert isinstance(report["guard_pair"]["release_argument_same_guard_proven"], bool)
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["ownership_lifecycle_verified"] is False
    assert report["limits"]["archive_precedence_verified"] is False
    assert report["limits"]["native_hook_added"] is False

    try:
        inspect(bytes([main[0] ^ 1]) + main[1:], third_hop, imports)
    except ValueError:
        pass
    else:
        raise AssertionError("mutated original main was accepted")
    try:
        inspect(main, third_hop[:-1] + bytes([third_hop[-1] ^ 1]), imports)
    except ValueError:
        pass
    else:
        raise AssertionError("mutated third-hop parent report was accepted")
    try:
        inspect(main, third_hop, imports[:-1] + bytes([imports[-1] ^ 1]))
    except ValueError:
        pass
    else:
        raise AssertionError("mutated import parent report was accepted")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    (out / "native_fileload_guard_initializer.json").write_bytes(payload)
    print(
        "PINNED_FILELOAD_GUARD_INITIALIZER_PASS "
        "guard " + report["guard"]["address"] +
        " initializer " + report["initializer_callee"]["target"] +
        " returns " + str(len(report["initializer_callee"]["return_sites"])) +
        " release_same_guard " + str(report["guard_pair"]["release_argument_same_guard_proven"]) +
        " STATIC_ONLY"
    )
    print("report_bytes", len(payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True)
    parser.add_argument("--third-hop-report", required=True)
    parser.add_argument("--import-report", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    run_exact(args.main, args.third_hop_report, args.import_report, args.output)
