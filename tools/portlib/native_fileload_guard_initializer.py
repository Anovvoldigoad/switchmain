"""Exact-main static proof for a FileLoad-reachable C++ guard/initializer path.

This deliberately stops at static unwind/CFG evidence. It does not infer a
Switch engine ABI, object type, runtime binding, ownership or lifecycle.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from .fileload_x20_provenance import _trace_register_source_chain
from .native_cpk_cfg import _edges
from .native_cpk_graph import MAIN_SHA256, direct_branch
from .native_cpk_indirect import adrp_add_target, adrp_ldr_slot
from .native_fileload_call_target import analyze_bounded_callee
from .native_fileload_registration_target import analyze_window
from .native_fileopen_import import _read_image, _scan_relocations, _symbol, _tags
from .native_fileload_unwind import decode_cfi_state, discover_metadata
from .nso_profile import segments

MAIN_BYTES = 27701509
THIRD_HOP_REPORT_BYTES = 333510
THIRD_HOP_REPORT_SHA256 = "aa5dc3c207beaa933e33bc6c4e4a7c2ac4b04d1d05035f414a80fd9f4861ca25"
IMPORT_REPORT_BYTES = 532712
IMPORT_REPORT_SHA256 = "80cf529b59fecc6ae7dc9e9153ec03ee51b0051f33275b11ecc2e8d530893efe"

THIRD_HOP_STATUS = "PINNED_FILELOAD_TARGET_PAGE_THIRD_HOP_RESUME_STATIC_ONLY"
IMPORT_STATUS = "SHA_PINNED_FILELOAD_PLT_GOT_IMPORT_EVIDENCE_ONLY"
THIRD_HOP_PARENT_SHA256 = "0d157c67195b4fe421ef2e2584c2c288b00f052ac9e707c47dbcfa275569e898"
THIRD_HOP_TABLE_SHA256 = "b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367"

GUARD_WINDOW_START = 0x117D210
GUARD_WINDOW_END = 0x117D25C
ACQUIRE_CALLSITE = 0x117D218
INITIALIZER_CALLSITE = 0x117D240
RELEASE_CALLSITE = 0x117D258
ACQUIRE_PLT = 0x12F3690
RELEASE_PLT = 0x12F36A0
INITIALIZER_TARGET = 0x12154D0
GUARD_ADDRESS = 0x4371D98
TABLE_RANGE = (0x4371800, 0x4371A00)


def _sha256(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def _hex(value):
    return hex(value)


def _parse_hex(value, label):
    if not isinstance(value, str) or not value.startswith("0x"):
        raise ValueError(label + " must be a hexadecimal string")
    try:
        parsed = int(value, 16)
    except ValueError as exc:
        raise ValueError(label + " is malformed") from exc
    if parsed < 0:
        raise ValueError(label + " cannot be negative")
    return parsed


def _known_address(state, register):
    if not isinstance(state, dict):
        return None
    row = state.get(register)
    if not isinstance(row, dict):
        return None
    value = row.get("address")
    return value if type(value) is int and value >= 0 else None


def _find_call_rows(report, site, target):
    matches = []
    for group in report.get("edge_groups", []):
        if not isinstance(group, dict) or group.get("target") != _hex(GUARD_WINDOW_START):
            continue
        slice_row = group.get("slice")
        if not isinstance(slice_row, dict):
            continue
        for row in slice_row.get("call_barriers", []):
            if not isinstance(row, dict) or row.get("site") != _hex(site):
                continue
            if row.get("target") != _hex(target):
                raise ValueError("Pinned guard callsite target differs from expected PLT/direct target")
            matches.append(row)
    if len(matches) != 2:
        raise ValueError("Expected two authenticated target-page observations for guard callsite")
    states = [row.get("caller_address_state") for row in matches]
    if not all(isinstance(state, dict) for state in states):
        raise ValueError("Guard callsite lacks caller register-state evidence")
    canonical = json.dumps(states[0], sort_keys=True, separators=(",", ":"))
    if any(json.dumps(state, sort_keys=True, separators=(",", ":")) != canonical
           for state in states[1:]):
        raise ValueError("Duplicate guard callsite observations disagree on register state")
    return matches


def validate_parent_call_context(report):
    if not isinstance(report, dict):
        raise ValueError("Third-hop report must be an object")
    if report.get("status") != THIRD_HOP_STATUS:
        raise ValueError("Unexpected third-hop report status")
    if report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("Third-hop report is not bound to pinned original main")
    if report.get("original_main_bytes") != MAIN_BYTES:
        raise ValueError("Third-hop original-main byte count changed")
    if report.get("parent_report_sha256") != THIRD_HOP_PARENT_SHA256:
        raise ValueError("Third-hop parent report lineage changed")
    if report.get("parent_table_report_sha256") != THIRD_HOP_TABLE_SHA256:
        raise ValueError("Third-hop table report lineage changed")
    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("Third-hop summary is missing")
    expected_summary = {
        "source_edge_count": 75,
        "unique_signature_count": 18,
        "complete_group_count": 18,
        "budget_exhausted_group_count": 0,
        "call_barrier_count": 64,
        "out_of_window_edge_count": 47,
    }
    for key, expected in expected_summary.items():
        if summary.get(key) != expected:
            raise ValueError("Third-hop summary changed: " + key)

    acquire = _find_call_rows(report, ACQUIRE_CALLSITE, ACQUIRE_PLT)
    initializer = _find_call_rows(report, INITIALIZER_CALLSITE, INITIALIZER_TARGET)
    release = _find_call_rows(report, RELEASE_CALLSITE, RELEASE_PLT)

    acquire_state = acquire[0]["caller_address_state"]
    initializer_state = initializer[0]["caller_address_state"]
    release_state = release[0]["caller_address_state"]

    if _known_address(acquire_state, "x0") != GUARD_ADDRESS:
        raise ValueError("Guard-acquire X0 address differs from pinned BSS guard")
    if _known_address(initializer_state, "x27") != GUARD_ADDRESS:
        raise ValueError("Initializer caller X27 does not carry the pinned guard address")
    initializer_argument = _known_address(initializer_state, "x0")
    if initializer_argument is None:
        raise ValueError("Initializer X0 argument is not statically resolved")
    if _known_address(release_state, "x0") is not None:
        raise ValueError("Release X0 unexpectedly resolved in parent trace; inspect new lineage")

    acquire_chain = acquire_state["x0"].get("chain")
    initializer_guard_chain = initializer_state["x27"].get("chain")
    if acquire_chain != [
        {"site": _hex(0x117D210), "kind": "ADRP", "page": _hex(0x4371000),
         "destination_register": "x0"},
        {"site": _hex(0x117D214), "kind": "ADD_IMMEDIATE",
         "source_register": "x0", "destination_register": "x0", "immediate": 3480},
    ]:
        raise ValueError("Acquire guard pointer chain changed")
    if initializer_guard_chain != [
        {"site": _hex(0x117D228), "kind": "ADRP", "page": _hex(0x4371000),
         "destination_register": "x27"},
        {"site": _hex(0x117D22C), "kind": "ADD_IMMEDIATE",
         "source_register": "x27", "destination_register": "x27", "immediate": 3480},
    ]:
        raise ValueError("Initializer guard-register chain changed")
    if initializer_state["x0"].get("chain") != [
        {"site": _hex(0x117D220), "kind": "ADRP", "page": _hex(0x1A9B000),
         "destination_register": "x23"},
        {"site": _hex(0x117D224), "kind": "ADD_IMMEDIATE",
         "source_register": "x23", "destination_register": "x23", "immediate": 3489},
        {"site": _hex(0x117D238), "kind": "MOV_REGISTER",
         "source_register": "x23", "destination_register": "x0"},
    ]:
        raise ValueError("Initializer X0 source chain changed")

    group_hashes = set()
    for group in report["edge_groups"]:
        if group.get("target") == _hex(GUARD_WINDOW_START):
            slice_row = group.get("slice") or {}
            digest = slice_row.get("window_sha256")
            if not isinstance(digest, str) or len(digest) != 64:
                raise ValueError("Guard window lacks an authenticated byte digest")
            group_hashes.add(digest)
    if len(group_hashes) != 1:
        raise ValueError("Target-page guard observations disagree on window bytes")

    return {
        "parent_report_sha256": THIRD_HOP_REPORT_SHA256,
        "parent_window_sha256": next(iter(group_hashes)),
        "parent_observation_count": {
            "guard_acquire": len(acquire),
            "initializer_call": len(initializer),
            "guard_release": len(release),
        },
        "guard_address": _hex(GUARD_ADDRESS),
        "initializer_target": _hex(INITIALIZER_TARGET),
        "initializer_x0": _hex(initializer_argument),
        "release_x0_known_in_parent_trace": False,
        "parent_branch_path_witnesses_exhaustive": False,
    }


def validate_import_report(report):
    if not isinstance(report, dict):
        raise ValueError("PLT import report must be an object")
    if report.get("status") != IMPORT_STATUS:
        raise ValueError("Unexpected PLT import report status")
    if report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("PLT import report is not bound to pinned original main")
    imports = report.get("imports")
    if not isinstance(imports, dict):
        raise ValueError("PLT import inventory is missing")
    expected = {
        "fileload_nested_import_0x116b7e0": (0x12F3690, 0x2141EF8, "__cxa_guard_acquire"),
        "fileload_nested_import_0x116b818": (0x12F36A0, 0x2141F00, "__cxa_guard_release"),
    }
    result = {}
    for key, (plt, got, name) in expected.items():
        row = imports.get(key)
        if not isinstance(row, dict):
            raise ValueError("Pinned guard import is missing: " + key)
        symbol = row.get("symbol")
        relocation = row.get("relocation")
        if (row.get("plt") != _hex(plt) or row.get("got_slot") != _hex(got)
                or not isinstance(symbol, dict) or symbol.get("name") != name
                or not isinstance(relocation, dict)
                or relocation.get("table") != "DT_JMPREL"
                or relocation.get("type_name") != "R_AARCH64_JUMP_SLOT"
                or relocation.get("symbol_index") != symbol.get("index")):
            raise ValueError("Pinned guard import relocation/symbol differs: " + key)
        result[name] = {
            "plt": _hex(plt),
            "got_slot": _hex(got),
            "symbol_index": symbol.get("index"),
            "relocation": row.get("relocation"),
            "symbol_name_is_dynamic_relocation_evidence_only": True,
        }
    return result


def _verify_bl(text, site, target):
    if type(site) is not int or type(target) is not int:
        raise ValueError("BL site and target must be integers")
    if site < 0 or site + 4 > len(text) or site & 3 or target & 3:
        raise ValueError("BL site/target is outside aligned executable text")
    edge = direct_branch(int.from_bytes(text[site:site + 4], "little"), site)
    if edge != ("BL", target):
        raise ValueError("Pinned callsite is not the expected direct BL")
    return {
        "site": _hex(site),
        "word_le": text[site:site + 4].hex(),
        "kind": edge[0],
        "target": _hex(edge[1]),
    }


def _bss_bounds(nso, rows):
    if len(nso) < 64 or len(rows) != 3:
        raise ValueError("Pinned NSO header/segment layout is incomplete")
    bss_size = struct.unpack_from("<I", nso, 60)[0]
    data_va, data, _stored = rows[2]
    start = data_va + len(data)
    end = start + bss_size
    if bss_size <= 0 or end <= start:
        raise ValueError("Pinned NSO BSS range is invalid")
    return start, end, bss_size


def _segment_for_address(rows, address):
    for index, (segment_va, data, _stored) in enumerate(rows):
        if segment_va <= address < segment_va + len(data):
            return {
                "segment_index": index,
                "segment_va": _hex(segment_va),
                "offset": _hex(address - segment_va),
                "available_bytes": len(data) - (address - segment_va),
            }
    return None


def read_static_c_string(rows, address, max_bytes=4096):
    """Read one bounded NUL-terminated string from a unique file-backed NSO segment."""
    if type(address) is not int or address <= 0:
        raise ValueError("Static string address must be a non-zero integer")
    if type(max_bytes) is not int or not 1 <= max_bytes <= 0x10000:
        raise ValueError("Static string bound must be between 1 and 65536 bytes")
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError("NSO segment rows are missing")

    matches = [
        (index, segment_va, data)
        for index, (segment_va, data, _stored) in enumerate(rows)
        if type(segment_va) is int and isinstance(data, (bytes, bytearray, memoryview))
        and segment_va <= address < segment_va + len(data)
    ]
    if len(matches) != 1:
        raise ValueError("Static string pointer must map to exactly one file-backed segment")

    index, segment_va, data = matches[0]
    offset = address - segment_va
    available = len(data) - offset
    sample_bytes = min(available, max_bytes)
    sample = bytes(data[offset:offset + sample_bytes])
    terminator = sample.find(b"\x00")
    if terminator < 0:
        raise ValueError("Static string has no NUL terminator within the bounded segment window")

    value = sample[:terminator]
    printable = all(0x20 <= byte <= 0x7e for byte in value)
    return {
        "status": "NUL_TERMINATED_FILE_BACKED_STRING",
        "address": _hex(address),
        "segment_index": index,
        "segment_va": _hex(segment_va),
        "segment_offset": _hex(offset),
        "available_segment_bytes": available,
        "sample_bound_bytes": sample_bytes,
        "terminator_offset": terminator,
        "byte_length": len(value),
        "raw_hex": value.hex(),
        "sha256": _sha256(value),
        "ascii_text": value.decode("ascii") if printable else None,
        "ascii_printable": printable,
    }


def trace_strlen_argument(text, entry, callsite, target, incoming_x0):
    """Prove the exact four-instruction non-null X0 path into one strlen BL."""
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("Initializer text must be bytes-like")
    if any(type(value) is not int for value in (entry, callsite, target, incoming_x0)):
        raise ValueError("Initializer argument trace values must be integers")
    if incoming_x0 < 0:
        raise ValueError("Initializer X0 cannot be negative")
    if (entry < 0 or entry & 3 or callsite != entry + 12
            or callsite + 4 > len(text) or target & 3):
        raise ValueError("Initializer argument trace window is invalid")

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    decoded = list(decoder.disasm(bytes(text[entry:callsite + 4]), entry))
    if len(decoded) != 4 or any(row.size != 4 for row in decoded):
        raise ValueError("Initializer argument trace contains an undecodable instruction")
    expected = ("stp", "cbz", "mov", "bl")
    if tuple(row.mnemonic.lower() for row in decoded) != expected:
        raise ValueError("Initializer argument instruction sequence changed")
    if decoded[2].op_str.replace(" ", "").lower() != "x19,x0":
        raise ValueError("Initializer no longer copies incoming X0 to X19")
    conditional_edges = [
        edge for edge in _edges(
            decoded[1].address, decoded[1].mnemonic, decoded[1].op_str
        ) if edge[0] == "conditional"
    ]
    if (len(conditional_edges) != 1
            or conditional_edges[0][1] != entry + 0x44
            or not decoded[1].op_str.lower().startswith("x0,")):
        raise ValueError("Initializer null-guard branch target or register changed")
    branch = direct_branch(
        int.from_bytes(bytes(decoded[3].bytes), "little"), decoded[3].address
    )
    if branch != ("BL", target):
        raise ValueError("Initializer strlen call target changed")

    instruction_rows = []
    x0_write_sites = []
    for row in decoded:
        reads, writes = row.regs_access()
        read_names = sorted({decoder.reg_name(register).lower() for register in reads})
        write_names = sorted({decoder.reg_name(register).lower() for register in writes})
        if "x0" in write_names:
            x0_write_sites.append(_hex(row.address))
        instruction_rows.append({
            "pc": _hex(row.address),
            "word_le": bytes(row.bytes).hex(),
            "mnemonic": row.mnemonic,
            "operands": row.op_str,
            "read_registers": read_names,
            "written_registers": write_names,
        })
    if x0_write_sites:
        raise ValueError("Initializer overwrites X0 before the strlen callsite")

    call_reachable = incoming_x0 != 0
    return {
        "status": (
            "NONZERO_INPUT_FALLTHROUGH_PRESERVES_X0_TO_CALLSITE"
            if call_reachable else "NULL_GUARD_TAKEN_CALL_UNREACHABLE"
        ),
        "entry": _hex(entry),
        "callsite": _hex(callsite),
        "call_target": _hex(target),
        "incoming_x0": _hex(incoming_x0),
        "null_guard_site": _hex(decoded[1].address),
        "null_guard_target": _hex(conditional_edges[0][1]),
        "null_guard_taken": not call_reachable,
        "call_reachable_for_input": call_reachable,
        "x0_at_callsite": _hex(incoming_x0) if call_reachable else None,
        "x0_write_sites_before_call": x0_write_sites,
        "instruction_witness": instruction_rows,
        "register_flow_scope": "exact four-instruction path only; no imported implementation or engine ABI claim",
    }


CRC_TABLE_SITE = 0x12154F0
CRC_TABLE_ADDRESS = 0x1B97C84
CRC_TABLE_BYTES = 256 * 4


def read_file_backed_range(rows, address, size):
    """Read a bounded range from exactly one file-backed NSO segment."""
    if type(address) is not int or address < 0 or type(size) is not int or size <= 0:
        raise ValueError("File-backed range address/size is invalid")
    if size > 0x10000 or not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError("File-backed range bound or NSO segment rows are invalid")
    matches = [
        (index, segment_va, data)
        for index, (segment_va, data, _stored) in enumerate(rows)
        if type(segment_va) is int and isinstance(data, (bytes, bytearray, memoryview))
        and segment_va <= address < segment_va + len(data)
    ]
    if len(matches) != 1:
        raise ValueError("File-backed range must map to exactly one segment")
    index, segment_va, data = matches[0]
    offset = address - segment_va
    if offset + size > len(data):
        raise ValueError("File-backed range crosses its segment boundary")
    value = bytes(data[offset:offset + size])
    return value, {
        "segment_index": index,
        "segment_va": _hex(segment_va),
        "segment_offset": _hex(offset),
        "byte_length": size,
        "sha256": _sha256(value),
    }


def build_crc32_be_table():
    """Build the non-reflected CRC-32 table used by the exact initializer loop."""
    polynomial = 0x04C11DB7
    table = bytearray()
    for index in range(256):
        value = index << 24
        for _ in range(8):
            if value & 0x80000000:
                value = ((value << 1) ^ polynomial) & 0xFFFFFFFF
            else:
                value = (value << 1) & 0xFFFFFFFF
        table.extend(struct.pack("<I", value))
    return bytes(table)


def compute_table_driven_crc32(data, table_bytes):
    """Replay the AArch64 X8/W8 table recurrence without assuming a runtime library."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError("CRC input must be bytes-like")
    if not isinstance(table_bytes, (bytes, bytearray, memoryview)) or len(table_bytes) != CRC_TABLE_BYTES:
        raise ValueError("CRC table must contain exactly 256 little-endian words")
    crc = 0xFFFFFFFF
    for byte in bytes(data):
        index = ((crc >> 24) ^ byte) & 0xFF
        table_value = struct.unpack_from("<I", table_bytes, index * 4)[0]
        crc = (table_value ^ ((crc << 8) & 0xFFFFFFFF)) & 0xFFFFFFFF
    return (~crc) & 0xFFFFFFFF


def analyze_initializer_crc32(text, rows, input_string):
    """Verify the exact lookup-loop bytes, table pointer and data-derived hash candidate."""
    if not isinstance(input_string, (bytes, bytearray, memoryview)):
        raise ValueError("Initializer CRC input must be bytes-like")
    expected_words = {
        0x12154E0: "1f040071",
        0x12154E4: "cb010054",
        0x12154E8: "097c4092",
        0x12154EC: "08008012",
        0x12154F0: "0a4c00d0",
        0x12154F4: "4a113291",
        0x12154F8: "6b164038",
        0x12154FC: "6b61484a",
        0x1215500: "4b596bb8",
        0x1215504: "6821084a",
        0x1215508: "290500f1",
        0x121550C: "61ffff54",
        0x1215510: "e003282a",
    }
    for site, expected in expected_words.items():
        if site < 0 or site + 4 > len(text) or bytes(text[site:site + 4]).hex() != expected:
            raise ValueError("Pinned initializer CRC instruction changed at " + _hex(site))
    table_address = adrp_add_target(
        int.from_bytes(text[CRC_TABLE_SITE:CRC_TABLE_SITE + 4], "little"),
        int.from_bytes(text[CRC_TABLE_SITE + 4:CRC_TABLE_SITE + 8], "little"),
        CRC_TABLE_SITE,
    )
    if table_address != CRC_TABLE_ADDRESS:
        raise ValueError("Initializer CRC table ADRP/ADD target changed")
    loop_edges = [
        edge for edge in _edges(0x121550C, "b.ne", "#0x12154f8")
        if edge[0] == "conditional"
    ]
    if len(loop_edges) != 1 or loop_edges[0][1] != 0x12154F8:
        raise ValueError("Initializer CRC loop back-edge changed")
    length_rows = _decode_window(text, 0x12154E0, 0x1215514)
    length_by_pc = {row["pc"]: row for row in length_rows}
    expected_operands = {
        "0x12154e0": ("cmp", "w0, #1"),
        "0x12154e4": ("b.lt", "#0x121551c"),
        "0x12154e8": ("and", "x9, x0, #0xffffffff"),
        "0x12154f8": ("ldrb", "w11, [x19], #1"),
        "0x1215500": ("ldr", "w11, [x10, w11, uxtw #2]"),
        "0x1215508": ("subs", "x9, x9, #1"),
        "0x121550c": ("b.ne", "#0x12154f8"),
        "0x1215510": ("mvn", "w0, w8"),
    }
    for site, (mnemonic, operands) in expected_operands.items():
        row = length_by_pc.get(site)
        if (not isinstance(row, dict) or row.get("mnemonic", "").lower() != mnemonic
                or row.get("operands", "").lower() != operands):
            raise ValueError("Initializer CRC length/dataflow instruction changed at " + site)
    length_flow = {
        "status": "STRLEN_RETURN_TO_CRC_LOOP_COUNTER_STATIC_ONLY",
        "strlen_callsite": _hex(0x12154DC),
        "strlen_return_register": "w0",
        "zero_length_branch": {
            "site": _hex(0x12154E4), "condition": "lt", "target": _hex(0x121551C),
        },
        "counter_seed": {
            "site": _hex(0x12154E8), "source_register": "x0",
            "destination_register": "x9", "mask": "0xffffffff",
        },
        "input_pointer": {
            "register": "x19", "origin_site": _hex(0x12154D8),
            "origin_instruction": "mov x19, x0", "byte_load_site": _hex(0x12154F8),
            "post_index_increment": 1, "preservation_across_import_verified": False,
        },
        "loop": {
            "counter_register": "x9", "decrement_site": _hex(0x1215508),
            "back_edge_site": _hex(0x121550C), "back_edge_target": _hex(0x12154F8),
            "condition": "ne",
        },
        "table_lookup": {
            "base_register": "x10", "index_register": "w11",
            "entry_scale_bytes": 4, "load_site": _hex(0x1215500),
        },
        "crc_accumulator_register": "w8",
        "crc_output": {
            "site": _hex(0x1215510), "register": "w0", "instruction": "mvn w0, w8",
        },
        "runtime_strlen_return_captured": False,
        "dynamic_import_binding_verified": False,
        "crc_output_runtime_captured": False,
        "instruction_witness": length_rows,
    }
    table_bytes, table_location = read_file_backed_range(
        rows, table_address, CRC_TABLE_BYTES
    )
    canonical = build_crc32_be_table()
    value = compute_table_driven_crc32(input_string, table_bytes)
    matches = table_bytes == canonical
    return {
        "status": (
            "CRC32_BE_POLYNOMIAL_04C11DB7_TABLE_MATCH"
            if matches else "PINNED_TABLE_DRIVEN_32BIT_HASH_UNCLASSIFIED"
        ),
        "table_address": _hex(table_address),
        "table_location": table_location,
        "table_bytes": len(table_bytes),
        "table_sha256": _sha256(table_bytes),
        "table_matches_canonical_crc32_be": matches,
        "polynomial_if_canonical": "0x04c11db7" if matches else None,
        "input_byte_length": len(input_string),
        "input_sha256": _sha256(input_string),
        "computed_value": _hex(value),
        "known_crc32_bzip2_vector": _hex(compute_table_driven_crc32(b"123456789", canonical)),
        "value_is_runtime_captured": False,
        "loop_count_depends_on_imported_strlen_return": True,
        "length_flow": length_flow,
        "dynamic_strlen_binding_verified": False,
        "initializer_function_identity_or_extent_verified": False,
    }


def validate_guard_payload_sequence(text, window_start, guard_address,
                                     initializer_target, release_target):
    """Validate the exact pre/post-call stores around the C++ guard initializer."""
    if any(type(value) is not int for value in
           (window_start, guard_address, initializer_target, release_target)):
        raise ValueError("Guard payload sequence addresses must be integers")
    if window_start < 0 or window_start & 3 or guard_address <= 0:
        raise ValueError("Guard payload sequence base is invalid")
    expected_words = {
        0x20: "7f0b00b9",
        0x24: "7f330039",
        0x28: "e00317aa",
        0x2C: "7f0b00f9",
        0x34: "600b00b9",
        0x38: "28008052",
        0x3C: "e0031baa",
        0x40: "68330039",
        0x44: "770b00f9",
    }
    for offset, expected in expected_words.items():
        site = window_start + offset
        if site + 4 > len(text) or bytes(text[site:site + 4]).hex() != expected:
            raise ValueError("Guard payload store instruction changed at " + _hex(site))
    init_site = window_start + 0x30
    release_site = window_start + 0x48
    for site, expected_target in ((init_site, initializer_target), (release_site, release_target)):
        if site + 4 > len(text):
            raise ValueError("Guard payload callsite leaves text")
        branch = direct_branch(int.from_bytes(text[site:site + 4], "little"), site)
        if branch != ("BL", expected_target):
            raise ValueError("Guard payload direct BL target changed at " + _hex(site))

    # The post-initializer caller copies X27 to X0, then performs two stores
    # before BL. Pin all four words: this proves the release argument's
    # register source without claiming X27 still contains the original guard.
    release_x0_transfer = {
        "status": "PINNED_RELEASE_X0_FROM_POST_INITIALIZER_X27_STATIC_ONLY",
        "transfer_site": _hex(window_start + 0x3C),
        "transfer_word_le": expected_words[0x3C],
        "destination_register": "x0",
        "source_register": "x27",
        "intervening_instructions": [
            {
                "site": _hex(window_start + 0x40),
                "word_le": expected_words[0x40],
                "operation": "STRB W8, [X27, #0xC]",
                "writes_x0": False,
            },
            {
                "site": _hex(window_start + 0x44),
                "word_le": expected_words[0x44],
                "operation": "STR X23, [X27, #0x10]",
                "writes_x0": False,
            },
        ],
        "release_callsite": _hex(release_site),
        "release_target": _hex(release_target),
        "x0_clobber_free_to_release_call_verified": True,
        "x0_source_at_release_call": "x27_at_transfer_site",
        "x27_same_as_pre_initializer_guard_verified": False,
        "same_guard_value_proven": False,
    }
    return {
        "status": "PINNED_GUARD_PAYLOAD_STORE_SEQUENCE_STATIC_ONLY",
        "base_register": "x27",
        "guard_base_before_initializer": _hex(guard_address),
        "pre_call_writes": [
            {"site": _hex(window_start + 0x20), "offset": "0x8", "width_bytes": 4,
             "source_register": "wzr", "value": 0, "absolute_guard_address_proven": True},
            {"site": _hex(window_start + 0x24), "offset": "0xc", "width_bytes": 1,
             "source_register": "wzr", "value": 0, "absolute_guard_address_proven": True},
            {"site": _hex(window_start + 0x2C), "offset": "0x10", "width_bytes": 8,
             "source_register": "xzr", "value": 0, "absolute_guard_address_proven": True},
        ],
        "initializer_callsite": _hex(init_site),
        "initializer_target": _hex(initializer_target),
        "post_call_writes": [
            {"site": _hex(window_start + 0x34), "offset": "0x8", "width_bytes": 4,
             "source_register": "w0", "value_source": "initializer_return",
             "absolute_guard_address_proven": False},
            {"site": _hex(window_start + 0x40), "offset": "0xc", "width_bytes": 1,
             "source_register": "w8", "value": 1, "absolute_guard_address_proven": False},
            {"site": _hex(window_start + 0x44), "offset": "0x10", "width_bytes": 8,
             "source_register": "x23", "value_source": "caller_string_pointer_not_revalidated_after_import",
             "absolute_guard_address_proven": False},
        ],
        "post_call_x27_value_preserved_verified": False,
        "post_call_x23_value_preserved_verified": False,
        "release_callsite": _hex(release_site),
        "release_target": _hex(release_target),
        "release_x0_source_register": "x27",
        "release_x0_transfer": release_x0_transfer,
        "release_argument_same_guard_proven": False,
        "post_call_absolute_field_addresses_unresolved": True,
        "function_or_object_type_verified": False,
    }


def _decode_window(text, start, end):
    if not (0 <= start < end <= len(text)) or start & 3 or end & 3:
        raise ValueError("Guard instruction window is out of bounds/alignment")
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    rows = []
    for insn in decoder.disasm(text[start:end], start):
        rows.append({
            "pc": _hex(insn.address),
            "word_le": bytes(insn.bytes).hex(),
            "mnemonic": insn.mnemonic,
            "operands": insn.op_str,
        })
    if len(rows) != (end - start) // 4:
        raise ValueError("Guard window contains an undecodable instruction word")
    return rows


def _unique_fde(fdes, pc, label):
    matches = [row for row in fdes if row["start"] <= pc < row["end"]]
    if len(matches) != 1:
        raise ValueError(label + " lacks unique FDE unwind coverage")
    return matches[0]


def _cfi_at(rows, selected, fdes, text_va, text_size, pc):
    segment_index = selected["segment_index"]
    segment_va, segment_data, _stored = rows[segment_index]
    fde = _unique_fde(fdes, pc, "CFI query")
    try:
        state = decode_cfi_state(
            segment_data, segment_va, text_va, text_size, fde, pc
        )
    except ValueError as exc:
        return {
            "pc": _hex(pc),
            "status": "UNSUPPORTED_CFI_PROGRAM",
            "error": str(exc),
            "static_unwind_metadata_not_runtime_register_capture": True,
        }
    return {
        "pc": _hex(pc),
        "status": state["status"],
        "fde_start": state["fde_start"],
        "fde_end_exclusive": state["fde_end_exclusive"],
        "fde_sha256": state["fde_sha256"],
        "cfa": state["cfa"],
        "x27_rule": state["register_rules"].get("27", {"kind": "unspecified"}),
        "sp_relative_recovery": state["sp_relative_recovery"],
        "static_unwind_metadata_not_runtime_register_capture": True,
    }



def analyze_guard_branch_path(text, fde_start, branch_target, fde_end, release_site):
    """Trace from a branch target inside a full FDE coverage window, not a tail-only window."""
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("Guard branch text must be bytes-like")
    if any(type(value) is not int for value in
           (fde_start, branch_target, fde_end, release_site)):
        raise ValueError("Guard branch CFG addresses must be integers")
    if (fde_start < 0 or branch_target < fde_start or fde_end > len(text)
            or branch_target >= fde_end or release_site < branch_target
            or release_site >= fde_end or any(
                value & 3 for value in (fde_start, branch_target, fde_end, release_site)
            )):
        raise ValueError("Guard branch CFG addresses leave aligned FDE coverage")

    cfg = analyze_window(text, fde_start, fde_end, max_reached=4096)
    by_pc = {int(row["pc"], 16): row
             for row in cfg["decoded_reachable_instructions"]}
    if branch_target not in by_pc:
        return {
            "status": "BRANCH_TARGET_NOT_REACHED_FROM_FDE_ENTRY",
            "fde_start": _hex(fde_start),
            "entry": _hex(branch_target),
            "end_exclusive": _hex(fde_end),
            "release_site": _hex(release_site),
            "window_sha256": cfg["window_sha256"],
            "reachable_instruction_count": 0,
            "release_site_syntactically_reachable": False,
            "release_site_path_pcs": [],
            "direct_call_barriers": [],
            "indirect_call_barriers": [],
            "indirect_terminators": [],
            "undecodable_edges": [],
            "out_of_window_or_unknown_edges": [],
            "negative_reachability_complete": False,
            "bounded_window_not_function_extent": True,
            "call_targets_not_walked": True,
        }

    reachable = set()
    predecessor = {branch_target: None}
    queue = [branch_target]
    cursor = 0
    direct_calls = []
    indirect_calls = []
    indirect_terminators = []
    returns = []
    undecodable_edges = []
    out_of_window_edges = []
    while cursor < len(queue):
        pc = queue[cursor]
        cursor += 1
        if pc in reachable:
            continue
        reachable.add(pc)
        row = by_pc.get(pc)
        if row is None:
            undecodable_edges.append(_hex(pc))
            continue
        mnemonic = row["mnemonic"].lower()
        for edge in row["successors"]:
            kind = edge["kind"]
            target = edge.get("target")
            if kind == "call":
                direct_calls.append({
                    "site": _hex(pc),
                    "target": target,
                })
                continue
            if kind == "indirect_call_unresolved":
                indirect_calls.append(_hex(pc))
                continue
            if kind == "return_or_indirect_terminator":
                if mnemonic in ("ret", "retaa", "retab"):
                    returns.append(_hex(pc))
                else:
                    indirect_terminators.append(_hex(pc))
                continue
            if target is None:
                undecodable_edges.append({
                    "site": _hex(pc),
                    "kind": kind,
                })
                continue
            target_pc = int(target, 16)
            if not fde_start <= target_pc < fde_end:
                out_of_window_edges.append({
                    "site": _hex(pc),
                    "kind": kind,
                    "target": target,
                })
                continue
            if target_pc not in by_pc:
                undecodable_edges.append({
                    "site": _hex(pc),
                    "kind": kind,
                    "target": target,
                })
                continue
            if target_pc not in predecessor:
                predecessor[target_pc] = pc
            if target_pc not in reachable:
                queue.append(target_pc)

    release_reachable = release_site in reachable
    path = []
    if release_reachable:
        pc = release_site
        while pc is not None:
            path.append(_hex(pc))
            pc = predecessor[pc]
        path.reverse()
    path_instructions = [
        {
            "pc": by_pc[int(pc, 16)]["pc"],
            "word_le": by_pc[int(pc, 16)]["word_le"],
            "mnemonic": by_pc[int(pc, 16)]["mnemonic"],
            "operands": by_pc[int(pc, 16)]["operands"],
        }
        for pc in path
    ]

    negative_complete = bool(
        not direct_calls and not indirect_calls and not indirect_terminators
        and not undecodable_edges and not out_of_window_edges
    )
    if release_reachable:
        status = "RELEASE_SITE_REACHABLE"
    elif negative_complete:
        status = "RELEASE_SITE_BYPASS_PROVEN_WITHIN_BOUNDED_CFG"
    else:
        status = "UNRESOLVED_OPAQUE_OR_INCOMPLETE_CFG"

    return {
        "status": status,
        "fde_start": _hex(fde_start),
        "entry": _hex(branch_target),
        "end_exclusive": _hex(fde_end),
        "release_site": _hex(release_site),
        "window_sha256": cfg["window_sha256"],
        "reachable_instruction_count": len(reachable),
        "reachable_pcs": [_hex(pc) for pc in sorted(reachable)],
        "return_sites": sorted(set(returns), key=lambda value: int(value, 16)),
        "release_site_syntactically_reachable": release_reachable,
        "release_site_path_pcs": path,
        "release_site_path_instructions": path_instructions,
        "direct_call_barriers": direct_calls,
        "indirect_call_barriers": sorted(set(indirect_calls), key=lambda value: int(value, 16)),
        "indirect_terminators": sorted(set(indirect_terminators), key=lambda value: int(value, 16)),
        "undecodable_edges": undecodable_edges,
        "out_of_window_or_unknown_edges": out_of_window_edges,
        "negative_reachability_complete": negative_complete,
        "bounded_window_not_function_extent": True,
        "call_targets_not_walked": True,
    }


def decode_dynamic_plt(text, pc):
    """Validate the generic ADRP/LDR/ADD/BR-X17 PLT thunk shape and GOT slot."""
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("PLT text must be bytes-like")
    if type(pc) is not int or pc < 0 or pc & 3 or pc + 16 > len(text):
        raise ValueError("PLT thunk is outside aligned executable text")
    words = tuple(
        int.from_bytes(text[pc + index * 4:pc + index * 4 + 4], "little")
        for index in range(4)
    )
    if (words[0] & 31) != 16 or (words[1] & 31) != 17:
        raise ValueError("PLT thunk does not materialize X16/X17")
    if words[3] != 0xD61F0220:
        raise ValueError("PLT thunk does not branch through X17")
    slot = adrp_ldr_slot(words[0], words[1], pc)
    if slot is None or adrp_add_target(words[0], words[2], pc) != slot:
        raise ValueError("PLT ADRP/LDR and ADRP/ADD targets disagree")
    return {
        "plt": _hex(pc),
        "words_le": [text[pc + index * 4:pc + index * 4 + 4].hex()
                     for index in range(4)],
        "got_slot": _hex(slot),
        "branches_through_x17": True,
    }


def resolve_nested_import(nso, text, callsite, target, initializer_fde_end, initializer_x0, rows):
    """Resolve one nested direct BL through its structurally verified PLT GOT slot."""
    if callsite + 4 > len(text):
        raise ValueError("Nested import callsite leaves text")
    word = int.from_bytes(text[callsite:callsite + 4], "little")
    if direct_branch(word, callsite) != ("BL", target):
        raise ValueError("Nested import callsite is not the expected direct BL")
    plt = decode_dynamic_plt(text, target)
    _rows, memory = _read_image(nso)
    tags = _tags(memory)
    relocations = _scan_relocations(memory, tags, int(plt["got_slot"], 16))
    if len(relocations) != 1:
        raise ValueError("Nested import GOT slot lacks one unique dynamic relocation")
    relocation = relocations[0]
    symbol = _symbol(memory, tags, relocation["symbol_index"])
    supported = relocation["type_name"] in (
        "R_AARCH64_JUMP_SLOT", "R_AARCH64_GLOB_DAT"
    )
    argument_origins = {}
    for register in ("x0", "x1", "x2"):
        try:
            argument_origins[register] = _trace_register_source_chain(
                text, 0, INITIALIZER_TARGET, initializer_fde_end,
                callsite, register, max_depth=1
            )
        except ValueError as exc:
            argument_origins[register] = {
                "status": "UNRESOLVED_BOUNDED_REGISTER_TRACE",
                "error": str(exc),
            }
    callsite_argument_flow = None
    static_c_string_argument = None
    if symbol.get("name") == "strlen":
        callsite_argument_flow = trace_strlen_argument(
            text, INITIALIZER_TARGET, callsite, target, initializer_x0
        )
        if callsite_argument_flow["call_reachable_for_input"]:
            static_c_string_argument = read_static_c_string(rows, initializer_x0)
        else:
            static_c_string_argument = {
                "status": "NOT_READ_NULL_GUARD_TAKEN",
                "address": _hex(initializer_x0),
            }
    context_start = max(INITIALIZER_TARGET, callsite - 16)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    callsite_context = []
    for instruction in decoder.disasm(bytes(text[context_start:callsite + 4]), context_start):
        reads, writes = instruction.regs_access()
        callsite_context.append({
            "pc": _hex(instruction.address),
            "word_le": text[instruction.address:instruction.address + instruction.size].hex(),
            "mnemonic": instruction.mnemonic,
            "operands": instruction.op_str,
            "read_registers": [decoder.reg_name(register) for register in reads],
            "written_registers": [decoder.reg_name(register) for register in writes],
        })
    return {
        "status": (
            "DYNAMIC_IMPORT_SYMBOL_RESOLVED_STATIC_ONLY"
            if supported and symbol.get("name")
            else "DYNAMIC_IMPORT_RELOCATION_PRESENT_SYMBOL_UNRESOLVED"
        ),
        "callsite_context_window_sha256": hashlib.sha256(
            text[context_start:callsite + 4]
        ).hexdigest(),
        "callsite_context_instructions": callsite_context,
        "callsite": _hex(callsite),
        "target": _hex(target),
        "plt": plt,
        "relocation": relocation,
        "symbol": symbol,
        "argument_origins": argument_origins,
        "callsite_argument_flow": callsite_argument_flow,
        "static_c_string_argument": static_c_string_argument,
        "runtime_import_binding_verified": False,
        "imported_implementation_or_lifecycle_verified": False,
        "x27_preserved_on_bounded_returns": False,
    }



def trace_single_nested_call(nso, text, call_rows, fdes, initializer_fde_end,
                             initializer_x0=None, rows=None):
    """Resolve one direct nested BL as a bounded code target or a PLT import."""
    calls = [
        row for row in call_rows
        if row.get("mnemonic", "").lower() in ("bl", "blr")
    ]
    witnesses = [
        {key: row.get(key) for key in ("pc", "word_le", "mnemonic", "operands")}
        for row in calls
    ]
    if not calls:
        return {
            "status": "NO_NESTED_CALLS",
            "call_sites": [],
            "x27_preserved_on_bounded_returns": None,
            "call_targets_not_followed": True,
        }
    if len(calls) != 1:
        return {
            "status": "MULTIPLE_NESTED_CALLS",
            "call_sites": witnesses,
            "x27_preserved_on_bounded_returns": False,
            "call_targets_not_followed": True,
        }

    row = calls[0]
    if row["mnemonic"].lower() != "bl":
        return {
            "status": "INDIRECT_NESTED_CALL",
            "call_sites": witnesses,
            "x27_preserved_on_bounded_returns": False,
            "call_targets_not_followed": True,
        }
    try:
        site = int(row["pc"], 16)
        raw_word = bytes.fromhex(row["word_le"])
        if len(raw_word) != 4:
            raise ValueError("Nested call instruction word must be four bytes")
        branch = direct_branch(int.from_bytes(raw_word, "little"), site)
        if branch is None or branch[0] != "BL":
            raise ValueError("Nested call row is not an AArch64 direct BL")
        target = branch[1]
    except (KeyError, TypeError, ValueError) as exc:
        return {
            "status": "NESTED_TARGET_UNRESOLVED",
            "call_sites": witnesses,
            "error": str(exc),
            "x27_preserved_on_bounded_returns": False,
            "call_targets_not_followed": True,
        }

    target_fdes = [fde for fde in fdes if fde["start"] <= target < fde["end"]]
    if not target_fdes:
        try:
            imported = resolve_nested_import(
                nso, text, site, target, initializer_fde_end, initializer_x0, rows
            )
            imported["call_sites"] = witnesses
            imported["call_targets_not_followed"] = True
            return imported
        except (KeyError, TypeError, ValueError) as exc:
            return {
                "status": "NESTED_TARGET_UNRESOLVED",
                "call_sites": witnesses,
                "target": _hex(target),
                "error": str(exc),
                "x27_preserved_on_bounded_returns": False,
                "call_targets_not_followed": True,
            }
    if len(target_fdes) != 1:
        return {
            "status": "NESTED_TARGET_FDE_AMBIGUOUS",
            "call_sites": witnesses,
            "target": _hex(target),
            "matching_fde_count": len(target_fdes),
            "x27_preserved_on_bounded_returns": False,
            "call_targets_not_followed": True,
        }

    target_fde = target_fdes[0]
    try:
        nested = analyze_bounded_callee(
            text, site, target, target_fde["start"], target_fde["end"]
        )
    except ValueError as exc:
        return {
            "status": "NESTED_CALLEE_ANALYSIS_REJECTED",
            "call_sites": witnesses,
            "target": _hex(target),
            "error": str(exc),
            "x27_preserved_on_bounded_returns": False,
            "call_targets_not_followed": True,
        }

    nested_rows = nested["bounded_cfg"].get("decoded_reachable_instructions", [])
    nested_calls = [
        {key: item.get(key) for key in ("pc", "word_le", "mnemonic", "operands")}
        for item in nested_rows
        if item.get("mnemonic", "").lower() in ("bl", "blr")
    ]
    x27_writes = nested["register_write_sites"].get("x27", [])
    returns = nested["reachable_return_sites"]
    complete = nested["control_flow_complete_within_bounded_tail"]
    preserved = bool(complete and returns and not x27_writes and not nested_calls)
    return {
        "status": (
            "BOUNDED_X27_PRESERVED_NO_NESTED_CALLS"
            if preserved else "NESTED_X27_PRESERVATION_UNRESOLVED"
        ),
        "call_sites": witnesses,
        "target": _hex(target),
        "target_fde": {
            "start": _hex(target_fde["start"]),
            "end_exclusive": _hex(target_fde["end"]),
            "fde_sha256": target_fde.get("fde_sha256"),
            "target_equals_fde_start": target_fde["start"] == target,
            "range_is_unwind_coverage_not_function_identity": True,
        },
        "reachable_instruction_count": len(nested_rows),
        "window_sha256": nested["bounded_cfg"].get("window_sha256"),
        "return_sites": returns,
        "stack_memory_operands": nested["stack_memory_operands"],
        "x27_write_sites": x27_writes,
        "nested_call_sites": nested_calls,
        "control_flow_complete_within_bounded_fde_tail": complete,
        "x27_preserved_on_bounded_returns": preserved,
        "direct_call_targets_not_followed": True,
        "function_identity_or_extent_verified": False,
    }



def inspect(nso, third_hop_report_bytes, import_report_bytes):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    if len(nso) != MAIN_BYTES or _sha256(nso) != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main byte count/SHA256 mismatch")
    if (len(third_hop_report_bytes) != THIRD_HOP_REPORT_BYTES
            or _sha256(third_hop_report_bytes) != THIRD_HOP_REPORT_SHA256):
        raise ValueError("Third-hop parent report byte count/SHA256 mismatch")
    if (len(import_report_bytes) != IMPORT_REPORT_BYTES
            or _sha256(import_report_bytes) != IMPORT_REPORT_SHA256):
        raise ValueError("PLT import parent report byte count/SHA256 mismatch")

    third_hop_report = json.loads(bytes(third_hop_report_bytes))
    import_report = json.loads(bytes(import_report_bytes))
    parent_context = validate_parent_call_context(third_hop_report)
    imported_symbols = validate_import_report(import_report)

    rows = segments(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    text_va, text, _stored = rows[0]

    callsites = [
        _verify_bl(text, ACQUIRE_CALLSITE, ACQUIRE_PLT),
        _verify_bl(text, INITIALIZER_CALLSITE, INITIALIZER_TARGET),
        _verify_bl(text, RELEASE_CALLSITE, RELEASE_PLT),
    ]

    bss_start, bss_end, bss_size = _bss_bounds(nso, rows)
    if not bss_start <= GUARD_ADDRESS < bss_end:
        raise ValueError("Guard address is not inside the original NSO BSS range")
    if TABLE_RANGE[0] <= GUARD_ADDRESS < TABLE_RANGE[1]:
        raise ValueError("Guard address unexpectedly overlaps the FileLoad table range")

    initializer_argument = _parse_hex(parent_context["initializer_x0"], "Initializer X0")
    initializer_argument_segment = _segment_for_address(rows, initializer_argument)

    metadata = discover_metadata(rows)
    selected = metadata.get("selected")
    if selected is None:
        raise ValueError("Pinned main has no unique selected CFI metadata source")
    fdes = metadata["fde_records"]

    caller_fdes = {
        site: _unique_fde(fdes, site, "Guard caller")
        for site in (ACQUIRE_CALLSITE, INITIALIZER_CALLSITE, RELEASE_CALLSITE)
    }
    caller_ranges = {
        (row["start"], row["end"]) for row in caller_fdes.values()
    }
    caller_fde_coverage = {
        _hex(site): {
            "start": _hex(fde["start"]),
            "end_exclusive": _hex(fde["end"]),
            "fde_sha256": fde["fde_sha256"],
        }
        for site, fde in caller_fdes.items()
    }

    target_fde = _unique_fde(fdes, INITIALIZER_TARGET, "Guard initializer callee")
    callee = analyze_bounded_callee(
        text, INITIALIZER_CALLSITE, INITIALIZER_TARGET,
        target_fde["start"], target_fde["end"]
    )
    callee_return_cfi = [
        _cfi_at(rows, selected, fdes, text_va, len(text), int(site, 16))
        for site in callee["reachable_return_sites"]
    ]

    guard_window = _decode_window(text, GUARD_WINDOW_START, GUARD_WINDOW_END)
    release_movs = [
        row for row in guard_window
        if INITIALIZER_CALLSITE + 4 <= int(row["pc"], 16) < RELEASE_CALLSITE
        and row["mnemonic"] == "mov"
        and row["operands"].replace(" ", "").lower() == "x0,x27"
    ]
    decoded = {int(row["pc"], 16): row for row in guard_window}
    branch_after_acquire = decoded.get(ACQUIRE_CALLSITE + 4)
    branch_is_conditional_on_w0 = bool(
        branch_after_acquire
        and branch_after_acquire["mnemonic"] in ("cbz", "cbnz")
        and branch_after_acquire["operands"].lower().startswith("w0,")
    )
    branch_edges = []
    branch_target = None
    if branch_after_acquire is not None:
        branch_edges = _edges(
            int(branch_after_acquire["pc"], 16),
            branch_after_acquire["mnemonic"],
            branch_after_acquire["operands"],
        )
        branch_target = next(
            (target for kind, target in branch_edges if kind == "conditional"),
            None,
        )
    intervening_branches = [
        row for row in guard_window
        if ACQUIRE_CALLSITE + 8 <= int(row["pc"], 16) < RELEASE_CALLSITE
        and (row["mnemonic"] in ("b", "cbz", "cbnz", "tbz", "tbnz")
             or row["mnemonic"].startswith("b."))
    ]
    no_intervening_branch = not intervening_branches
    branch_target_path = {
        "status": "NO_W0_CONDITIONAL_BRANCH",
        "entry": _hex(branch_target) if branch_target is not None else None,
        "release_site": _hex(RELEASE_CALLSITE),
        "target_shares_acquire_callsite_fde": False,
    }
    if branch_is_conditional_on_w0 and branch_target is not None:
        try:
            branch_fde = _unique_fde(fdes, branch_target, "Guard branch target")
            acquire_fde = caller_fdes[ACQUIRE_CALLSITE]
            same_fde = (
                branch_fde["start"] == acquire_fde["start"]
                and branch_fde["end"] == acquire_fde["end"]
            )
            if not same_fde:
                branch_target_path = {
                    "status": "BRANCH_TARGET_NOT_IN_ACQUIRE_CALLSITE_FDE",
                    "entry": _hex(branch_target),
                    "release_site": _hex(RELEASE_CALLSITE),
                    "target_shares_acquire_callsite_fde": False,
                    "branch_fde_start": _hex(branch_fde["start"]),
                    "branch_fde_end_exclusive": _hex(branch_fde["end"]),
                }
            else:
                branch_target_path = analyze_guard_branch_path(
                    text, branch_fde["start"], branch_target,
                    branch_fde["end"], RELEASE_CALLSITE
                )
                branch_target_path.update({
                    "branch_fde_start": _hex(branch_fde["start"]),
                    "branch_fde_end_exclusive": _hex(branch_fde["end"]),
                    "branch_fde_sha256": branch_fde["fde_sha256"],
                    "target_shares_acquire_callsite_fde": True,
                })
        except ValueError as exc:
            branch_target_path = {
                "status": "UNRESOLVED_BRANCH_TARGET_FDE_OR_CFG",
                "entry": _hex(branch_target),
                "release_site": _hex(RELEASE_CALLSITE),
                "error": str(exc),
                "target_shares_acquire_callsite_fde": False,
            }
    branch_taken_path_bypasses_release_callsite_verified = bool(
        branch_is_conditional_on_w0
        and branch_target_path["status"] == "RELEASE_SITE_BYPASS_PROVEN_WITHIN_BOUNDED_CFG"
        and no_intervening_branch
    )

    callee_decoded = callee["bounded_cfg"].get("decoded_reachable_instructions", [])
    callee_calls = [
        row for row in callee_decoded
        if row.get("mnemonic", "").lower() in ("bl", "blr")
    ]
    callee_x27_writes = callee["register_write_sites"].get("x27", [])
    nested_call_trace = trace_single_nested_call(
        nso, text, callee_calls, fdes, target_fde["end"], initializer_argument, rows
    )
    nested_call_x27_preserved = (
        not callee_calls
        or nested_call_trace.get("x27_preserved_on_bounded_returns") is True
    )
    string_bytes = bytes.fromhex(
        nested_call_trace["static_c_string_argument"]["raw_hex"]
    ) if nested_call_trace.get("static_c_string_argument", {}).get("raw_hex") is not None else None
    crc_analysis = (
        analyze_initializer_crc32(text, rows, string_bytes)
        if string_bytes is not None else None
    )
    guard_payload_sequence = validate_guard_payload_sequence(
        text, GUARD_WINDOW_START, GUARD_ADDRESS,
        INITIALIZER_TARGET, RELEASE_PLT
    )
    x27_preserved_across_initializer = bool(
        callee["control_flow_complete_within_bounded_tail"]
        and callee["reachable_return_sites"]
        and not callee_x27_writes
        and nested_call_x27_preserved
    )
    release_argument_same_guard = bool(
        release_movs and x27_preserved_across_initializer
    )

    return {
        "status": "PINNED_FILELOAD_GUARD_INITIALIZER_STATIC_ONLY",
        "original_main_sha256": _sha256(nso),
        "original_main_bytes": len(nso),
        "text_sha256": _sha256(text),
        "parent_evidence": {
            "third_hop_report_sha256": THIRD_HOP_REPORT_SHA256,
            "import_report_sha256": IMPORT_REPORT_SHA256,
            "context": parent_context,
        },
        "imports": imported_symbols,
        "call_sites": callsites,
        "guard": {
            "address": _hex(GUARD_ADDRESS),
            "storage": "NSO_BSS",
            "bss_start": _hex(bss_start),
            "bss_end_exclusive": _hex(bss_end),
            "bss_size": bss_size,
            "table_range": [_hex(TABLE_RANGE[0]), _hex(TABLE_RANGE[1])],
            "outside_fileload_table_range": True,
            "initializer_argument_segment": initializer_argument_segment,
        },
        "caller_fde_coverage": {
            "call_sites": caller_fde_coverage,
            "call_sites_share_coverage": len(caller_ranges) == 1,
            "function_identity_or_extent_verified": False,
        },
        "guard_window": {
            "start": _hex(GUARD_WINDOW_START),
            "end_exclusive": _hex(GUARD_WINDOW_END),
            "instructions": guard_window,
            "branch_after_acquire": branch_after_acquire,
            "branch_is_conditional_on_w0": branch_is_conditional_on_w0,
            "branch_edges": [
                {"kind": kind, "target": _hex(target) if target is not None else None}
                for kind, target in branch_edges
            ],
            "branch_target_after_release_in_address_order": (
                branch_target is not None and branch_target >= RELEASE_CALLSITE + 4
            ),
            "branch_target_path": branch_target_path,
            "no_intervening_branch_before_release": no_intervening_branch,
            "branch_taken_path_bypasses_release_callsite_verified": (
                branch_taken_path_bypasses_release_callsite_verified
            ),
            "initializer_and_release_are_in_window": True,
            "release_x0_mov_from_x27": release_movs,
        },
        "initializer_callee": {
            "callsite": _hex(INITIALIZER_CALLSITE),
            "target": _hex(INITIALIZER_TARGET),
            "fde_start": _hex(target_fde["start"]),
            "fde_end_exclusive": _hex(target_fde["end"]),
            "target_equals_fde_start": target_fde["start"] == INITIALIZER_TARGET,
            "fde_range_is_unwind_coverage_not_function_identity": True,
            "reachable_instruction_count": len(callee_decoded),
            "reachable_instruction_witnesses": [
                {
                    key: row.get(key) for key in (
                        "pc", "word_le", "mnemonic", "operands",
                        "read_registers", "written_registers", "successors"
                    )
                }
                for row in callee_decoded
            ],
            "return_sites": callee["reachable_return_sites"],
            "stack_memory_operands": callee["stack_memory_operands"],
            "x0_at_returns": callee["architectural_x0_at_returns"],
            "callee_x27_write_sites": callee_x27_writes,
            "callee_call_count": len(callee_calls),
            "return_cfi": callee_return_cfi,
            "nested_call_trace": nested_call_trace,
            "crc_hash_analysis": crc_analysis,
            "x27_preserved_across_initializer": x27_preserved_across_initializer,
            "x27_preservation_scope": (
                "bounded reachable CFG and one unique-FDE direct nested callee; "
                "no cross-OS ABI assumption"
            ),
            "control_flow_complete_within_bounded_fde_tail": callee["control_flow_complete_within_bounded_tail"],
            "direct_and_indirect_call_targets_remain_opaque": True,
        },
        "guard_payload_sequence": guard_payload_sequence,
        "guard_pair": {
            "acquire_dynamic_symbol_name_observed": imported_symbols["__cxa_guard_acquire"]["symbol_name_is_dynamic_relocation_evidence_only"],
            "release_dynamic_symbol_name_observed": imported_symbols["__cxa_guard_release"]["symbol_name_is_dynamic_relocation_evidence_only"],
            "acquire_guard_address_resolved": True,
            "initializer_call_target_resolved": True,
            "release_call_present": True,
            "branch_taken_path_bypasses_release_callsite_verified": (
                branch_taken_path_bypasses_release_callsite_verified
            ),
            "release_x0_from_post_initializer_x27_proven": (
                guard_payload_sequence["release_x0_transfer"]["x0_clobber_free_to_release_call_verified"]
            ),
            "release_argument_same_guard_proven": release_argument_same_guard,
            "release_argument_proof_scope": (
                "X0 is byte-proven to copy post-initializer X27 at 0x117d24c and no "
                "intervening instruction writes X0 before BL 0x117d258; whether X27 "
                "still equals the pre-initializer guard remains unresolved"
            ),
            "release_argument_unresolved_if_false": not release_argument_same_guard,
        },
        "limits": {
            "dynamic_import_implementation_proven": False,
            "runtime_import_binding_verified": False,
            "guarded_object_type_verified": False,
            "initializer_function_identity_verified": False,
            "initializer_function_extent_verified": False,
            "native_consumer_abi_verified": False,
            "callback_identity_or_invocation_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "emulated_arm64_analyzer_test": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "native_hook_added": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


def write_report(report, output_dir):
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    path = out / "native_fileload_guard_initializer.json"
    path.write_bytes(payload)
    (out / "REPORT_SHA256.txt").write_text(
        _sha256(payload) + "  " + path.name + "\n", encoding="utf-8"
    )
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True)
    parser.add_argument("--third-hop-report", required=True)
    parser.add_argument("--import-report", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = inspect(
        Path(args.main).read_bytes(),
        Path(args.third_hop_report).read_bytes(),
        Path(args.import_report).read_bytes(),
    )
    path = write_report(report, args.output)
    print(
        "PINNED_FILELOAD_GUARD_INITIALIZER_PASS "
        "guard " + report["guard"]["address"] +
        " initializer " + report["initializer_callee"]["target"] +
        " returns " + str(len(report["initializer_callee"]["return_sites"])) +
        " release_same_guard " + str(report["guard_pair"]["release_argument_same_guard_proven"]) +
        " STATIC_ONLY"
    )
    print("report_bytes", path.stat().st_size, "report_sha256", _sha256(path.read_bytes()))


if __name__ == "__main__":
    main()
