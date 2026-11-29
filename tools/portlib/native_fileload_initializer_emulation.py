"""Bounded AArch64 execution of the pinned FileLoad initializer.

The only imported function is a deliberately modeled strlen PLT target. This
executes the original initializer instructions and original table/string bytes;
it does not execute Switch libc or establish a game-engine consumer ABI.
"""
import hashlib
import json
import struct

from unicorn import (
    Uc,
    UcError,
    UC_ARCH_ARM64,
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    UC_MODE_ARM,
    UC_PROT_ALL,
)
from unicorn.arm64_const import (
    UC_ARM64_REG_PC,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X9,
    UC_ARM64_REG_X10,
    UC_ARM64_REG_X19,
    UC_ARM64_REG_X30,
)

from .native_fileload_guard_initializer import (
    CRC_TABLE_ADDRESS,
    CRC_TABLE_BYTES,
    INITIALIZER_TARGET,
    MAIN_BYTES,
    MAIN_SHA256,
    compute_table_driven_crc32,
    read_file_backed_range,
)
from .nso_profile import segments

PAGE = 0x1000
PLT_ADDRESS = 0x12F36D0
PLT_WORDS = ("707200d0", "118e47f9", "10623c91", "20021fd6")
LOOP_SITE = 0x12154F8
CODE_BYTES = 0x58
PLT_BYTES = 0x10
MAX_INPUT_BYTES = 4096

AUX_BASE = 0x70000000
AUX_SIZE = 0x30000
STACK_BASE = AUX_BASE
STACK_POINTER = STACK_BASE + 0x8000
STRLEN_STUB = AUX_BASE + 0x10000
RETURN_SENTINEL = AUX_BASE + 0x20000
INITIAL_X19 = 0x123456789ABCDEF0
RET_WORD = bytes.fromhex("c0035fd6")


def _sha256(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def _align_down(value):
    return value & ~(PAGE - 1)


def _align_up(value):
    return (value + PAGE - 1) & ~(PAGE - 1)


def _merge_ranges(ranges):
    ordered = sorted(ranges)
    merged = []
    for start, end in ordered:
        if start < 0 or end <= start:
            raise ValueError("Invalid emulation memory range")
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def _range_is_file_backed(rows, start, size):
    end = start + size
    return sum(
        1 for va, data, _stored in rows
        if va <= start and end <= va + len(data)
    ) == 1


def _map_required_regions(uc, main, rows, ranges, bss_start, bss_end):
    page_ranges = []
    for label, start, size in ranges:
        if type(start) is not int or type(size) is not int or size <= 0:
            raise ValueError("Invalid required range: " + label)
        end = start + size
        file_backed = _range_is_file_backed(rows, start, size)
        in_bss = bss_start <= start and end <= bss_end
        if not file_backed and not in_bss:
            raise ValueError("Required emulation range is not uniquely mapped: " + label)
        page_ranges.append((_align_down(start), _align_up(end)))

    aux_range = (AUX_BASE, AUX_BASE + AUX_SIZE)
    page_ranges.append(aux_range)
    merged = _merge_ranges(page_ranges)
    if len(merged) != len(page_ranges):
        # Adjacent page ranges are fine; overlapping ranges are merged. The
        # auxiliary stack/stub range must remain its own isolated mapping.
        if not any(start == AUX_BASE and end == AUX_BASE + AUX_SIZE for start, end in merged):
            raise ValueError("Auxiliary emulation mapping was unexpectedly merged")
    if any(start < AUX_BASE + AUX_SIZE and end > AUX_BASE for start, end in merged if (start, end) != aux_range):
        raise ValueError("Pinned image mapping overlaps emulator stack/stub region")

    for start, end in merged:
        uc.mem_map(start, end - start, UC_PROT_ALL)

    for va, data, _stored in rows:
        segment_end = va + len(data)
        for start, end in merged:
            left = max(va, start)
            right = min(segment_end, end)
            if left < right:
                uc.mem_write(left, data[left - va:right - va])

    return merged


def _bounded_strlen(uc, pointer):
    if type(pointer) is not int or pointer <= 0:
        raise ValueError("Modeled strlen received a null/invalid pointer")
    result = bytearray()
    for offset in range(MAX_INPUT_BYTES + 1):
        try:
            value = uc.mem_read(pointer + offset, 1)[0]
        except UcError as exc:
            raise ValueError("Modeled strlen crossed an unmapped memory boundary") from exc
        if value == 0:
            return bytes(result)
        if offset == MAX_INPUT_BYTES:
            raise ValueError("Modeled strlen exceeded its 4096-byte test bound")
        result.append(value)
    raise ValueError("Modeled strlen failed to terminate")


def _validate_static_report(main, static_report):
    if not isinstance(static_report, dict):
        raise ValueError("Static initializer report must be an object")
    if len(main) != MAIN_BYTES or _sha256(main) != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main byte count/SHA256 mismatch")
    if static_report.get("status") != "PINNED_FILELOAD_GUARD_INITIALIZER_STATIC_ONLY":
        raise ValueError("Unexpected static initializer report status")
    if static_report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("Static report is not bound to pinned original main")

    initializer = static_report.get("initializer_callee")
    if not isinstance(initializer, dict) or initializer.get("target") != hex(INITIALIZER_TARGET):
        raise ValueError("Static report initializer target changed")
    nested = initializer.get("nested_call_trace")
    if not isinstance(nested, dict):
        raise ValueError("Static report lacks nested strlen call evidence")
    symbol = nested.get("symbol")
    relocation = nested.get("relocation")
    plt = nested.get("plt")
    if not isinstance(symbol, dict) or symbol.get("name") != "strlen":
        raise ValueError("Nested PLT symbol is not statically identified as strlen")
    if not isinstance(relocation, dict) or relocation.get("type_name") != "R_AARCH64_JUMP_SLOT":
        raise ValueError("Nested strlen relocation type changed")
    if not isinstance(plt, dict) or plt.get("plt") != hex(PLT_ADDRESS):
        raise ValueError("Nested strlen PLT address changed")
    got_slot = int(plt.get("got_slot", "0"), 16)
    if got_slot <= 0 or relocation.get("slot") != hex(got_slot):
        raise ValueError("Nested strlen GOT slot and relocation disagree")
    if tuple(plt.get("words_le", ())) != PLT_WORDS:
        raise ValueError("Nested strlen PLT instruction bytes changed")

    static_string = nested.get("static_c_string_argument")
    if not isinstance(static_string, dict) or static_string.get("status") != "NUL_TERMINATED_FILE_BACKED_STRING":
        raise ValueError("Static report lacks the bounded file-backed string")
    input_address = int(static_string.get("address", "0"), 16)
    raw = bytes.fromhex(static_string.get("raw_hex", ""))
    if (input_address <= 0 or len(raw) != static_string.get("byte_length")
            or _sha256(raw) != static_string.get("sha256")):
        raise ValueError("Static string bytes/length/SHA256 disagree")
    crc = initializer.get("crc_hash_analysis")
    if not isinstance(crc, dict) or crc.get("table_address") != hex(CRC_TABLE_ADDRESS):
        raise ValueError("Static CRC table address changed")
    return got_slot, input_address, raw, crc


def emulate_initializer(main, static_report, input_bytes=None, null_pointer=False, label="case"):
    """Execute the exact initializer bytes with only the imported strlen modeled."""
    got_slot, input_address, static_raw, crc_report = _validate_static_report(main, static_report)
    if null_pointer and input_bytes is not None:
        raise ValueError("Null-pointer case cannot also supply input bytes")
    if input_bytes is not None and not isinstance(input_bytes, (bytes, bytearray, memoryview)):
        raise ValueError("Emulation input must be bytes-like")
    supplied = bytes(input_bytes) if input_bytes is not None else None
    if supplied is not None and len(supplied) > MAX_INPUT_BYTES:
        raise ValueError("Emulation input exceeds the 4096-byte bound")

    rows = segments(main)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO segment layout changed")
    text = rows[0][1]
    if text[INITIALIZER_TARGET:INITIALIZER_TARGET + CODE_BYTES] == b"":
        raise ValueError("Initializer code range is missing")
    actual_plt = tuple(
        text[PLT_ADDRESS + index * 4:PLT_ADDRESS + index * 4 + 4].hex()
        for index in range(4)
    )
    if actual_plt != PLT_WORDS:
        raise ValueError("Original main PLT bytes differ from the authenticated report")

    table_bytes, _table_location = read_file_backed_range(
        rows, CRC_TABLE_ADDRESS, CRC_TABLE_BYTES
    )
    table_sha256 = _sha256(table_bytes)
    if table_sha256 != crc_report.get("table_sha256"):
        raise ValueError("Original main CRC table bytes differ from static report")

    if null_pointer:
        memory_bytes = b""
        effective_input = b""
        input_range_size = 0
        start_x0 = 0
    else:
        source = static_raw if supplied is None else supplied
        memory_bytes = source + b"\x00"
        effective_input = memory_bytes.split(b"\x00", 1)[0]
        input_range_size = len(memory_bytes)
        start_x0 = input_address
        if supplied is not None:
            if input_address < CRC_TABLE_ADDRESS + CRC_TABLE_BYTES and input_address + input_range_size > CRC_TABLE_ADDRESS:
                raise ValueError("Test input would overlap the original CRC table")
        else:
            original, _ = read_file_backed_range(rows, input_address, len(memory_bytes))
            if original != memory_bytes:
                raise ValueError("Original main string bytes differ from static report")

    data_va, data_bytes, _stored = rows[2]
    bss_size = struct.unpack_from("<I", main, 60)[0]
    bss_start = data_va + len(data_bytes)
    bss_end = bss_start + bss_size
    required = [
        ("initializer", INITIALIZER_TARGET, CODE_BYTES),
        ("strlen_plt", PLT_ADDRESS, PLT_BYTES),
        ("crc_table", CRC_TABLE_ADDRESS, CRC_TABLE_BYTES),
        ("strlen_got_slot", got_slot, 8),
    ]
    if input_range_size:
        required.append(("input_string", input_address, input_range_size))
    _map_required_regions(
        Uc(UC_ARCH_ARM64, UC_MODE_ARM), main, rows, required, bss_start, bss_end
    )
    # Build a fresh instance after range validation so the returned emulator
    # owns exactly one deterministic memory image.
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    _map_required_regions(uc, main, rows, required, bss_start, bss_end)

    if supplied is not None:
        uc.mem_write(input_address, memory_bytes)
    uc.mem_write(got_slot, struct.pack("<Q", STRLEN_STUB))
    uc.mem_write(STRLEN_STUB, RET_WORD)

    initial_sp = STACK_POINTER
    initial_x19 = INITIAL_X19
    strlen_calls = []
    loop_trace = []
    memory_writes = []
    hook_errors = []

    def on_strlen(emu, address, size, user_data):
        try:
            pointer = emu.reg_read(UC_ARM64_REG_X0)
            if pointer != input_address:
                raise ValueError("Modeled strlen received an unexpected X0 pointer")
            value = _bounded_strlen(emu, pointer)
            strlen_calls.append({
                "pointer": hex(pointer),
                "return_length": len(value),
                "input_sha256": _sha256(value),
            })
            emu.reg_write(UC_ARM64_REG_X0, len(value))
        except Exception as exc:
            hook_errors.append(exc)
            emu.emu_stop()

    def on_loop(emu, address, size, user_data):
        loop_trace.append({
            "pc": hex(address),
            "x19": emu.reg_read(UC_ARM64_REG_X19),
            "x9": emu.reg_read(UC_ARM64_REG_X9),
            "x10": emu.reg_read(UC_ARM64_REG_X10),
        })

    def on_memory_write(emu, access, address, size, value, user_data):
        memory_writes.append({"address": address, "size": size})

    uc.hook_add(UC_HOOK_CODE, on_strlen, begin=STRLEN_STUB, end=STRLEN_STUB)
    uc.hook_add(UC_HOOK_CODE, on_loop, begin=LOOP_SITE, end=LOOP_SITE)
    uc.hook_add(UC_HOOK_MEM_WRITE, on_memory_write)
    uc.reg_write(UC_ARM64_REG_SP, initial_sp)
    uc.reg_write(UC_ARM64_REG_X0, start_x0)
    uc.reg_write(UC_ARM64_REG_X19, initial_x19)
    uc.reg_write(UC_ARM64_REG_X30, RETURN_SENTINEL)

    try:
        uc.emu_start(INITIALIZER_TARGET, RETURN_SENTINEL, count=100000)
    except UcError as exc:
        raise ValueError("Pinned initializer AArch64 emulation failed") from exc
    if hook_errors:
        raise ValueError("Modeled strlen hook failed") from hook_errors[0]
    if uc.reg_read(UC_ARM64_REG_PC) != RETURN_SENTINEL:
        raise ValueError("Initializer did not return to the emulation sentinel")

    actual_crc = uc.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
    expected_crc = 0 if null_pointer else compute_table_driven_crc32(effective_input, table_bytes)
    if actual_crc != expected_crc:
        raise ValueError("Emulated initializer CRC differs from independent table recurrence")
    expected_calls = 0 if null_pointer else 1
    if len(strlen_calls) != expected_calls:
        raise ValueError("Unexpected modeled strlen call count")
    if not null_pointer and strlen_calls[0]["return_length"] != len(effective_input):
        raise ValueError("Modeled strlen result differs from first-NUL input length")
    if len(loop_trace) != len(effective_input):
        raise ValueError("Initializer loop iteration count differs from modeled strlen result")
    for index, row in enumerate(loop_trace):
        if (row["x19"] != input_address + index
                or row["x9"] != len(effective_input) - index
                or row["x10"] != CRC_TABLE_ADDRESS):
            raise ValueError("Initializer loop pointer/counter/table-base trace changed")
    if (uc.reg_read(UC_ARM64_REG_X19) != initial_x19
            or uc.reg_read(UC_ARM64_REG_SP) != initial_sp
            or uc.reg_read(UC_ARM64_REG_X30) != RETURN_SENTINEL):
        raise ValueError("Initializer did not restore X19/SP/X30 on return")
    if not memory_writes:
        raise ValueError("Emulator did not observe the initializer stack save")
    if any(not (initial_sp - 16 <= row["address"]
                and row["address"] + row["size"] <= initial_sp)
           for row in memory_writes):
        raise ValueError("Initializer wrote outside its 16-byte stack save area")

    trace_bytes = json.dumps(loop_trace, sort_keys=True, separators=(",", ":")).encode()
    return {
        "case": label,
        "status": "PASS_EMULATED_AARCH64_WITH_MODELED_STRLEN_IMPORT",
        "original_main_sha256": MAIN_SHA256,
        "initializer_pc": hex(INITIALIZER_TARGET),
        "plt_address": hex(PLT_ADDRESS),
        "got_slot": hex(got_slot),
        "got_slot_overridden_only_in_emulator": True,
        "strlen_implementation": "MODELED_BOUNDED_C_STRING_LENGTH_STUB",
        "actual_switch_strlen_executed": False,
        "input_pointer": hex(start_x0),
        "input_length_before_first_nul": len(effective_input),
        "input_sha256": _sha256(effective_input),
        "strlen_stub_calls": strlen_calls,
        "loop_iterations": len(loop_trace),
        "loop_trace_sha256": _sha256(trace_bytes),
        "loop_trace_first": loop_trace[:2],
        "loop_trace_last": loop_trace[-2:],
        "crc_table_address": hex(CRC_TABLE_ADDRESS),
        "crc_table_sha256": table_sha256,
        "crc32_emulated": hex(actual_crc),
        "crc32_independent_expected": hex(expected_crc),
        "x19_restored": uc.reg_read(UC_ARM64_REG_X19) == initial_x19,
        "sp_restored": uc.reg_read(UC_ARM64_REG_SP) == initial_sp,
        "lr_restored": uc.reg_read(UC_ARM64_REG_X30) == RETURN_SENTINEL,
        "stack_memory_writes": memory_writes,
        "writes_outside_stack_save": False,
        "native_import_binding_verified": False,
        "native_consumer_abi_verified": False,
        "ownership_lifecycle_verified": False,
        "archive_precedence_verified": False,
        "uzuy_tested": False,
        "gameplay_tested": False,
    }


def run_cases(main, static_report):
    cases = [
        emulate_initializer(main, static_report, label="pinned_original_string"),
        emulate_initializer(main, static_report, null_pointer=True, label="null_pointer_fast_path"),
        emulate_initializer(main, static_report, input_bytes=b"", label="nonnull_empty_string"),
        emulate_initializer(main, static_report, input_bytes=b"A", label="one_byte"),
        emulate_initializer(main, static_report, input_bytes=bytes(range(1, 256)), label="all_nonzero_byte_values"),
        emulate_initializer(main, static_report, input_bytes=b"A\x00ignored", label="embedded_nul"),
        emulate_initializer(
            main, static_report,
            input_bytes=bytes((index % 255) + 1 for index in range(MAX_INPUT_BYTES)),
            label="maximum_4096_byte_bound",
        ),
    ]
    return {
        "status": "PASS_EMULATED_AARCH64_FILELOAD_INITIALIZER_STATIC_ONLY",
        "original_main_sha256": MAIN_SHA256,
        "case_count": len(cases),
        "cases": cases,
        "modeled_import": "strlen",
        "real_switch_libc_executed": False,
        "native_consumer_abi_verified": False,
        "ownership_lifecycle_verified": False,
        "archive_precedence_verified": False,
        "uzuy_tested": False,
        "gameplay_tested": False,
        "full_moddingapi": False,
        "ready_for_gameplay_test": False,
        "emulator_tested": False,
    }
