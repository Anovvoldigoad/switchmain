import argparse
import json
from pathlib import Path

from portlib.native_cpk_indirect import adrp_add_target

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
    read_file_backed_range,
    build_crc32_be_table,
    compute_table_driven_crc32,
    validate_guard_payload_sequence,
    read_static_c_string,
    trace_strlen_argument,
    analyze_guard_branch_path,
    decode_dynamic_plt,
    trace_single_nested_call,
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



def _encode_cbz_x0(site, target):
    delta = target - site
    if delta & 3 or not -(1 << 20) <= delta < (1 << 20):
        raise ValueError("synthetic CBZ target is out of range")
    word = 0xB4000000 | (((delta >> 2) & 0x7FFFF) << 5)
    return word.to_bytes(4, "little")


def _encode_b(site, target):
    delta = target - site
    if delta & 3 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError("synthetic B target is out of range")
    word = 0x14000000 | ((delta >> 2) & 0x03FFFFFF)
    return word.to_bytes(4, "little")


def _put_word(buf, address, word):
    buf[address:address + 4] = int(word).to_bytes(4, "little")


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


    # Branch-target reachability: positive path, complete bypass, opaque call, and boundary.
    branch_text = bytearray(0x40)
    branch_text[0x0:0x4] = _encode_b(0x0, 0x10)  # FDE entry reaches branch target
    _put_word(branch_text, 0x10, 0xD503201F)  # NOP
    _put_word(branch_text, 0x14, 0xD503201F)  # NOP
    branch_text[0x18:0x1C] = _encode_bl(0x18, 0x30)
    _put_word(branch_text, 0x1C, 0xD65F03C0)  # RET
    path = analyze_guard_branch_path(bytes(branch_text), 0x0, 0x10, 0x20, 0x18)
    assert path["status"] == "RELEASE_SITE_REACHABLE"
    assert path["release_site_path_pcs"] == ["0x10", "0x14", "0x18"]

    bypass_text = bytearray(branch_text)
    _put_word(bypass_text, 0x10, 0xD65F03C0)
    bypass = analyze_guard_branch_path(bytes(bypass_text), 0x0, 0x10, 0x20, 0x18)
    assert bypass["status"] == "RELEASE_SITE_BYPASS_PROVEN_WITHIN_BOUNDED_CFG"
    assert bypass["negative_reachability_complete"] is True

    opaque_text = bytearray(branch_text)
    opaque_text[0x10:0x14] = _encode_bl(0x10, 0x30)
    _put_word(opaque_text, 0x14, 0xD65F03C0)
    opaque = analyze_guard_branch_path(bytes(opaque_text), 0x0, 0x10, 0x20, 0x18)
    assert opaque["status"] == "UNRESOLVED_OPAQUE_OR_INCOMPLETE_CFG"
    assert len(opaque["direct_call_barriers"]) == 1

    edge_text = bytearray(branch_text)
    edge_text[0x10:0x14] = _encode_b(0x10, 0x40)
    edge = analyze_guard_branch_path(bytes(edge_text), 0x0, 0x10, 0x20, 0x18)
    assert edge["status"] == "UNRESOLVED_OPAQUE_OR_INCOMPLETE_CFG"
    assert edge["out_of_window_or_unknown_edges"]

    tampered_text = bytearray(branch_text)
    _put_word(tampered_text, 0x10, 0xD65F03C0)
    assert analyze_guard_branch_path(
        bytes(tampered_text), 0x0, 0x10, 0x20, 0x18
    )["status"] != path["status"]
    try:
        analyze_guard_branch_path(bytes(branch_text), 0x20, 0x20, 0x20, 0x18)
    except ValueError:
        pass
    else:
        raise AssertionError("empty branch CFG window was accepted")


    entry_unreachable_text = bytearray(branch_text)
    _put_word(entry_unreachable_text, 0x0, 0xD65F03C0)
    entry_unreachable = analyze_guard_branch_path(
        bytes(entry_unreachable_text), 0x0, 0x10, 0x20, 0x18
    )
    assert entry_unreachable["status"] == "BRANCH_TARGET_NOT_REACHED_FROM_FDE_ENTRY"

    # Generic PLT structure must agree on the GOT address and branch through X17.
    plt_text = bytearray(16)
    for index, word in enumerate((0xD0007270, 0xF9477E11, 0x913BE210, 0xD61F0220)):
        _put_word(plt_text, index * 4, word)
    plt = decode_dynamic_plt(bytes(plt_text), 0)
    assert plt["branches_through_x17"] is True
    bad_plt = bytearray(plt_text)
    _put_word(bad_plt, 12, 0xD61F0200)
    try:
        decode_dynamic_plt(bytes(bad_plt), 0)
    except ValueError:
        pass
    else:
        raise AssertionError("PLT thunk branching through X16 was accepted")
    bad_plt = bytearray(plt_text)
    _put_word(bad_plt, 8, 0x91000010)
    try:
        decode_dynamic_plt(bytes(bad_plt), 0)
    except ValueError:
        pass
    else:
        raise AssertionError("PLT GOT-address disagreement was accepted")

    # One direct nested BL may establish bounded X27 non-clobber only when its
    # unique-FDE CFG returns without X27 writes or further opaque calls.
    nested_text = bytearray(0x80)
    nested_text[0x10:0x14] = _encode_bl(0x10, 0x40)
    _put_word(nested_text, 0x40, 0xD503201F)
    _put_word(nested_text, 0x44, 0xD65F03C0)
    nested_row = {
        "pc": "0x10", "word_le": nested_text[0x10:0x14].hex(),
        "mnemonic": "bl", "operands": "#0x40",
    }
    nested_fdes = [{"start": 0x40, "end": 0x48, "fde_sha256": "b" * 64}]
    nested = trace_single_nested_call(
        bytes(nested_text), bytes(nested_text), [nested_row], nested_fdes, 0x48
    )
    assert nested["status"] == "BOUNDED_X27_PRESERVED_NO_NESTED_CALLS"
    assert nested["x27_preserved_on_bounded_returns"] is True

    clobber_text = bytearray(nested_text)
    _put_word(clobber_text, 0x40, 0xF940001B)  # LDR X27, [X0]
    clobber = trace_single_nested_call(bytes(clobber_text), bytes(clobber_text), [nested_row], nested_fdes, 0x48)
    assert clobber["x27_preserved_on_bounded_returns"] is False

    call_barrier_text = bytearray(nested_text)
    call_barrier_text[0x40:0x44] = _encode_bl(0x40, 0x60)
    call_barrier = trace_single_nested_call(
        bytes(call_barrier_text), bytes(call_barrier_text), [nested_row], nested_fdes, 0x48
    )
    assert call_barrier["x27_preserved_on_bounded_returns"] is False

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

    # Exact four-instruction X0 flow into strlen, including the null-guard boundary.
    entry, callsite, strlen_target = 0x100, 0x10C, 0x200
    strlen_text = bytearray(0x204)
    strlen_text[entry:entry + 4] = bytes.fromhex("fe4fbfa9")  # STP X30,X19,[SP,#-0x10]!
    strlen_text[entry + 4:entry + 8] = _encode_cbz_x0(entry + 4, entry + 0x44)
    strlen_text[entry + 8:entry + 12] = bytes.fromhex("f30300aa")  # MOV X19,X0
    strlen_text[callsite:callsite + 4] = _encode_bl(callsite, strlen_target)
    flow = trace_strlen_argument(
        bytes(strlen_text), entry, callsite, strlen_target, 0x2345
    )
    assert flow["status"] == "NONZERO_INPUT_FALLTHROUGH_PRESERVES_X0_TO_CALLSITE"
    assert flow["x0_at_callsite"] == "0x2345"
    assert flow["x0_write_sites_before_call"] == []
    null_flow = trace_strlen_argument(
        bytes(strlen_text), entry, callsite, strlen_target, 0
    )
    assert null_flow["status"] == "NULL_GUARD_TAKEN_CALL_UNREACHABLE"
    assert null_flow["call_reachable_for_input"] is False

    bad_flow = bytearray(strlen_text)
    _put_word(bad_flow, entry + 8, 0xAA0103E0)  # MOV X0,X1
    try:
        trace_strlen_argument(bytes(bad_flow), entry, callsite, strlen_target, 0x2345)
    except ValueError:
        pass
    else:
        raise AssertionError("X0 overwrite before strlen was accepted")
    bad_flow = bytearray(strlen_text)
    bad_flow[entry + 4:entry + 8] = _encode_cbz_x0(entry + 4, entry + 0x48)
    try:
        trace_strlen_argument(bytes(bad_flow), entry, callsite, strlen_target, 0x2345)
    except ValueError:
        pass
    else:
        raise AssertionError("changed null-guard target was accepted")
    bad_flow = bytearray(strlen_text)
    bad_flow[callsite:callsite + 4] = _encode_bl(callsite, strlen_target + 4)
    try:
        trace_strlen_argument(bytes(bad_flow), entry, callsite, strlen_target, 0x2345)
    except ValueError:
        pass
    else:
        raise AssertionError("changed strlen BL target was accepted")
    try:
        trace_strlen_argument(bytes(strlen_text[:callsite + 3]), entry, callsite, strlen_target, 0x2345)
    except ValueError:
        pass
    else:
        raise AssertionError("truncated strlen callsite was accepted")

    string_rows = [
        (0x1000, b"\x00", b""),
        (0x2000, b"prefix\x00tail", b""),
    ]
    string = read_static_c_string(string_rows, 0x2002)
    assert string["status"] == "NUL_TERMINATED_FILE_BACKED_STRING"
    assert string["ascii_text"] == "efix"
    assert string["byte_length"] == 4
    assert string["raw_hex"] == "65666978"
    assert read_static_c_string([(0x3000, b"a\x00", b"")], 0x3000, 2)["byte_length"] == 1
    for bad_rows, bad_address, bad_bound in (
        (string_rows, 0x9000, 16),
        ([(0x4000, b"abc", b"")], 0x4000, 3),
        ([(0x5000, b"abc\x00", b""), (0x5000, b"abc\x00", b"")], 0x5000, 4),
    ):
        try:
            read_static_c_string(bad_rows, bad_address, bad_bound)
        except ValueError:
            pass
        else:
            raise AssertionError("unmapped, unterminated or ambiguous string was accepted")
    try:
        read_static_c_string(string_rows, 0, 4)
    except ValueError:
        pass
    else:
        raise AssertionError("null string pointer was accepted")

    # The pinned ADRP/ADD pair resolves to 0x1b97c84, not the adjacent page.
    assert adrp_add_target(0xD0004C0A, 0x9132114A, 0x12154F0) == 0x1B97C84

    # The initializer's exact table recurrence is CRC-32/BZIP2-compatible.
    canonical_table = build_crc32_be_table()
    assert len(canonical_table) == 1024
    assert compute_table_driven_crc32(b"123456789", canonical_table) == 0xFC891918
    assert compute_table_driven_crc32(b"1efc_dmy01", canonical_table) == 0x4EB9C732
    unused_table = bytearray(canonical_table)
    unused_table[0] ^= 1
    assert compute_table_driven_crc32(b"1efc_dmy01", unused_table) == 0x4EB9C732
    first_lookup_index = ((0xFFFFFFFF >> 24) ^ b"1"[0]) & 0xFF
    assert first_lookup_index == 0xCE
    used_table = bytearray(canonical_table)
    used_table[first_lookup_index * 4] ^= 1
    assert compute_table_driven_crc32(b"1efc_dmy01", used_table) != 0x4EB9C732
    try:
        compute_table_driven_crc32(b"abc", canonical_table[:-4])
    except ValueError:
        pass
    else:
        raise AssertionError("truncated CRC table was accepted")
    raw_range, range_info = read_file_backed_range(
        [(0x1000, b"abcdef", b"")], 0x1002, 3
    )
    assert raw_range == b"cde" and range_info["byte_length"] == 3
    end_range, end_info = read_file_backed_range(
        [(0x1000, b"abcdef", b"")], 0x1003, 3
    )
    assert end_range == b"def" and end_info["byte_length"] == 3
    for bad_rows, bad_address, bad_size in (
        ([(0x1000, b"abc", b"")], 0x1002, 2),
        ([(0x1000, b"abc", b"")], 0x1003, 1),
        ([(0x1000, b"abc", b""), (0x1000, b"abc", b"")], 0x1000, 1),
        ([(0x1000, b"abc", b"")], 0x1000, 0),
    ):
        try:
            read_file_backed_range(bad_rows, bad_address, bad_size)
        except ValueError:
            pass
        else:
            raise AssertionError("out-of-bounds, ambiguous or empty range was accepted")

    # The guard's pre/post-call store sequence is byte-pinned and labels
    # post-import base-register values as unresolved rather than assuming ABI.
    guard_text = bytearray(0x200)
    guard_start = 0x100
    guard_words = {
        0x20: "7f0b00b9", 0x24: "7f330039", 0x28: "e00317aa",
        0x2C: "7f0b00f9", 0x34: "600b00b9", 0x38: "28008052",
        0x3C: "e0031baa", 0x40: "68330039", 0x44: "770b00f9",
    }
    for offset, word in guard_words.items():
        guard_text[guard_start + offset:guard_start + offset + 4] = bytes.fromhex(word)
    guard_text[guard_start + 0x30:guard_start + 0x34] = _encode_bl(guard_start + 0x30, 0x180)
    guard_text[guard_start + 0x48:guard_start + 0x4C] = _encode_bl(guard_start + 0x48, 0x190)
    guard_sequence = validate_guard_payload_sequence(
        bytes(guard_text), guard_start, 0x5000, 0x180, 0x190
    )
    assert [row["offset"] for row in guard_sequence["pre_call_writes"]] == ["0x8", "0xc", "0x10"]
    assert [row["offset"] for row in guard_sequence["post_call_writes"]] == ["0x8", "0xc", "0x10"]
    assert guard_sequence["post_call_x27_value_preserved_verified"] is False
    assert guard_sequence["post_call_x23_value_preserved_verified"] is False
    release_transfer = guard_sequence["release_x0_transfer"]
    assert release_transfer["status"] == "PINNED_RELEASE_X0_FROM_POST_INITIALIZER_X27_STATIC_ONLY"
    assert release_transfer["transfer_site"] == hex(guard_start + 0x3C)
    assert release_transfer["source_register"] == "x27"
    assert release_transfer["destination_register"] == "x0"
    assert release_transfer["x0_clobber_free_to_release_call_verified"] is True
    assert release_transfer["same_guard_value_proven"] is False
    assert [row["writes_x0"] for row in release_transfer["intervening_instructions"]] == [False, False]

    bad_guard_text = bytearray(guard_text)
    bad_guard_text[guard_start + 0x3C:guard_start + 0x40] = bytes.fromhex("e00317aa")
    try:
        validate_guard_payload_sequence(bytes(bad_guard_text), guard_start, 0x5000, 0x180, 0x190)
    except ValueError:
        pass
    else:
        raise AssertionError("release X0 source-register mutation was accepted")

    bad_guard_text = bytearray(guard_text)
    bad_guard_text[guard_start + 0x40:guard_start + 0x44] = bytes.fromhex("e00317aa")
    try:
        validate_guard_payload_sequence(bytes(bad_guard_text), guard_start, 0x5000, 0x180, 0x190)
    except ValueError:
        pass
    else:
        raise AssertionError("intervening X0 clobber was accepted")

    try:
        validate_guard_payload_sequence(bytes(guard_text[:guard_start + 0x4B]), guard_start, 0x5000, 0x180, 0x190)
    except ValueError:
        pass
    else:
        raise AssertionError("truncated release BL was accepted")

    bad_guard_text = bytearray(guard_text)
    bad_guard_text[guard_start + 0x34:guard_start + 0x38] = bytes.fromhex("600f00b9")
    try:
        validate_guard_payload_sequence(bytes(bad_guard_text), guard_start, 0x5000, 0x180, 0x190)
    except ValueError:
        pass
    else:
        raise AssertionError("changed guard field offset was accepted")
    bad_guard_text = bytearray(guard_text)
    bad_guard_text[guard_start + 0x30:guard_start + 0x34] = _encode_bl(guard_start + 0x30, 0x184)
    try:
        validate_guard_payload_sequence(bytes(bad_guard_text), guard_start, 0x5000, 0x180, 0x190)
    except ValueError:
        pass
    else:
        raise AssertionError("changed guard initializer BL target was accepted")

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
    assert isinstance(report["guard_window"]["branch_taken_path_bypasses_release_callsite_verified"], bool)
    assert report["guard_window"]["branch_target_path"]["status"] in {
        "RELEASE_SITE_REACHABLE",
        "RELEASE_SITE_BYPASS_PROVEN_WITHIN_BOUNDED_CFG",
        "BRANCH_TARGET_NOT_REACHED_FROM_FDE_ENTRY",
        "UNRESOLVED_OPAQUE_OR_INCOMPLETE_CFG",
        "UNRESOLVED_BRANCH_TARGET_FDE_OR_CFG",
        "BRANCH_TARGET_NOT_IN_ACQUIRE_CALLSITE_FDE",
        "NO_W0_CONDITIONAL_BRANCH",
    }
    if report["guard_window"]["branch_target_path"]["release_site_syntactically_reachable"]:
        assert report["guard_window"]["branch_target_path"]["release_site_path_instructions"][-1]["pc"] == "0x117d258"
    assert isinstance(report["initializer_callee"]["nested_call_trace"]["x27_preserved_on_bounded_returns"], (bool, type(None)))
    if report["initializer_callee"]["nested_call_trace"]["status"] == "DYNAMIC_IMPORT_SYMBOL_RESOLVED_STATIC_ONLY":
        assert report["initializer_callee"]["nested_call_trace"]["symbol"]["name"]
        assert report["initializer_callee"]["nested_call_trace"]["relocation"]["type_name"] in {
            "R_AARCH64_JUMP_SLOT", "R_AARCH64_GLOB_DAT"
        }
        assert report["initializer_callee"]["nested_call_trace"]["plt"]["branches_through_x17"] is True
        assert report["initializer_callee"]["nested_call_trace"]["callsite"] == "0x12154dc"
        assert report["initializer_callee"]["nested_call_trace"]["target"] == "0x12f36d0"
        assert report["initializer_callee"]["nested_call_trace"]["symbol"]["name"] == "strlen"
        context = report["initializer_callee"]["nested_call_trace"]["callsite_context_instructions"]
        assert context[-1]["pc"] == "0x12154dc"
        assert context[-1]["mnemonic"] == "bl"
    assert isinstance(report["initializer_callee"]["x27_preserved_across_initializer"], bool)
    assert isinstance(report["guard_pair"]["branch_taken_path_bypasses_release_callsite_verified"], bool)
    assert isinstance(report["guard_pair"]["release_argument_same_guard_proven"], bool)
    assert report["initializer_callee"]["target"] == "0x12154d0"
    argument_flow = report["initializer_callee"]["nested_call_trace"]["callsite_argument_flow"]
    assert argument_flow["status"] == "NONZERO_INPUT_FALLTHROUGH_PRESERVES_X0_TO_CALLSITE"
    assert argument_flow["incoming_x0"] == report["parent_evidence"]["context"]["initializer_x0"]
    assert argument_flow["x0_at_callsite"] == "0x1a9bda1"
    assert argument_flow["call_target"] == "0x12f36d0"
    static_string = report["initializer_callee"]["nested_call_trace"]["static_c_string_argument"]
    assert static_string["status"] == "NUL_TERMINATED_FILE_BACKED_STRING"
    assert static_string["address"] == "0x1a9bda1"
    assert static_string["segment_index"] == report["guard"]["initializer_argument_segment"]["segment_index"]
    assert static_string["byte_length"] == 10
    assert static_string["ascii_text"] == "1efc_dmy01"
    assert static_string["raw_hex"] == "316566635f646d793031"
    assert static_string["sha256"] == "119d29ffaee2722d7684376adf9f8a86707a4f879c7a62b8c1519217df670ab8"
    assert static_string["segment_va"] == "0x12f6000"
    assert static_string["segment_offset"] == "0x7a5da1"
    assert len(static_string["sha256"]) == 64
    crc = report["initializer_callee"]["crc_hash_analysis"]
    assert crc["status"] == "CRC32_BE_POLYNOMIAL_04C11DB7_TABLE_MATCH"
    assert crc["table_address"] == "0x1b97c84"
    assert crc["table_bytes"] == 1024
    assert crc["table_matches_canonical_crc32_be"] is True
    assert crc["computed_value"] == "0x4eb9c732"
    assert crc["known_crc32_bzip2_vector"] == "0xfc891918"
    assert crc["value_is_runtime_captured"] is False
    length_flow = crc["length_flow"]
    assert length_flow["status"] == "STRLEN_RETURN_TO_CRC_LOOP_COUNTER_STATIC_ONLY"
    assert length_flow["strlen_callsite"] == "0x12154dc"
    assert length_flow["counter_seed"] == {
        "site": "0x12154e8", "source_register": "x0",
        "destination_register": "x9", "mask": "0xffffffff",
    }
    assert length_flow["zero_length_branch"]["target"] == "0x121551c"
    assert length_flow["input_pointer"]["register"] == "x19"
    assert length_flow["input_pointer"]["preservation_across_import_verified"] is False
    assert length_flow["loop"]["back_edge_target"] == "0x12154f8"
    assert length_flow["runtime_strlen_return_captured"] is False
    assert length_flow["dynamic_import_binding_verified"] is False
    assert length_flow["crc_output_runtime_captured"] is False
    assert len(length_flow["instruction_witness"]) == 13
    payload = report["guard_payload_sequence"]
    assert payload["status"] == "PINNED_GUARD_PAYLOAD_STORE_SEQUENCE_STATIC_ONLY"
    assert [row["offset"] for row in payload["pre_call_writes"]] == ["0x8", "0xc", "0x10"]
    assert [row["offset"] for row in payload["post_call_writes"]] == ["0x8", "0xc", "0x10"]
    assert payload["post_call_x27_value_preserved_verified"] is False
    assert payload["post_call_x23_value_preserved_verified"] is False
    assert payload["release_argument_same_guard_proven"] is False
    transfer = payload["release_x0_transfer"]
    assert transfer["status"] == "PINNED_RELEASE_X0_FROM_POST_INITIALIZER_X27_STATIC_ONLY"
    assert transfer["transfer_site"] == "0x117d24c"
    assert transfer["release_callsite"] == "0x117d258"
    assert transfer["release_target"] == "0x12f36a0"
    assert transfer["x0_clobber_free_to_release_call_verified"] is True
    assert transfer["same_guard_value_proven"] is False
    assert report["guard_pair"]["release_x0_from_post_initializer_x27_proven"] is True
    assert report["guard_pair"]["release_argument_same_guard_proven"] is False
    instruction_witnesses = report["initializer_callee"]["reachable_instruction_witnesses"]
    assert len(instruction_witnesses) == report["initializer_callee"]["reachable_instruction_count"] == 22
    assert instruction_witnesses[0]["pc"] == "0x12154d0"
    nested_bl = [row for row in instruction_witnesses if row["mnemonic"].lower() in ("bl", "blr")]
    assert len(nested_bl) == 1
    assert nested_bl[0]["pc"] == "0x12154dc"
    assert nested_bl[0]["word_le"] == "7d780394"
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
        " strlen_x0 " + report["initializer_callee"]["nested_call_trace"]["callsite_argument_flow"]["x0_at_callsite"] +
        " string_sha256 " + report["initializer_callee"]["nested_call_trace"]["static_c_string_argument"]["sha256"] +
        " string_bytes " + str(report["initializer_callee"]["nested_call_trace"]["static_c_string_argument"]["byte_length"]) +
        " crc32 " + report["initializer_callee"]["crc_hash_analysis"]["computed_value"] +
        " crc_table_sha256 " + report["initializer_callee"]["crc_hash_analysis"]["table_sha256"] +
        " guard_payload_writes " + str(len(report["guard_payload_sequence"]["pre_call_writes"]) + len(report["guard_payload_sequence"]["post_call_writes"])) +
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
