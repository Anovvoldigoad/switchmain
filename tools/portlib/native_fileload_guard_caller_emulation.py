"""Emulate the pinned FileLoad C++ guard caller block and its exact initializer.

__cxa_guard_acquire, __cxa_guard_release and strlen are modeled PLT stubs.
The original AArch64 caller/initializer instructions and original NSO data
remain byte-exact. This is not runtime import binding or a game consumer ABI.
"""
import hashlib
import json
import struct

from unicorn import (
    Uc,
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
    UC_ARM64_REG_X23,
    UC_ARM64_REG_X27,
    UC_ARM64_REG_X30,
)

from .native_fileload_guard_initializer import (
    CRC_TABLE_ADDRESS,
    CRC_TABLE_BYTES,
    INITIALIZER_TARGET,
    MAIN_BYTES,
    MAIN_SHA256,
    read_file_backed_range,
)
from .native_fileload_initializer_emulation import (
    AUX_BASE,
    INITIAL_X19,
    LOOP_SITE,
    MAX_INPUT_BYTES,
    PLT_ADDRESS as STRLEN_PLT,
    RETURN_SENTINEL,
    RET_WORD,
    STACK_POINTER,
    STRLEN_STUB,
    _bounded_strlen,
    _map_required_regions,
    _sha256,
)
from .nso_profile import segments

CALLER_BLOCK_START = 0x117D210
CALLER_BLOCK_END = 0x117D25C
ALREADY_INITIALIZED_TARGET = 0x117CCA0
ACQUIRE_PLT = 0x12F3690
RELEASE_PLT = 0x12F36A0
ACQUIRE_GOT = 0x2141EF8
RELEASE_GOT = 0x2141F00
GUARD_ADDRESS = 0x4371D98
GUARD_PAYLOAD_BYTES = 0x18
ACQUIRE_STUB = AUX_BASE + 0x10000
RELEASE_STUB = AUX_BASE + 0x12000

CALLER_WORDS = {
    0x117D210: "a08f0190",
    0x117D214: "00603691",
    0x117D218: "1ed90594",
    0x117D21C: "20d4ff34",
    0x117D220: "f74800d0",
    0x117D224: "f7863691",
    0x117D228: "bb8f0190",
    0x117D22C: "7b633691",
    0x117D230: "7f0b00b9",
    0x117D234: "7f330039",
    0x117D238: "e00317aa",
    0x117D23C: "7f0b00f9",
    0x117D240: "a4600294",
    0x117D244: "600b00b9",
    0x117D248: "28008052",
    0x117D24C: "e0031baa",
    0x117D250: "68330039",
    0x117D254: "770b00f9",
    0x117D258: "12d90594",
}


def _validate_guard_report(main, static_report):
    if len(main) != MAIN_BYTES or _sha256(main) != MAIN_SHA256:
        raise ValueError("Original main byte count/SHA256 mismatch")
    if static_report.get("original_main_sha256") != MAIN_SHA256:
        raise ValueError("Static report is not pinned to original main")
    guard = static_report.get("guard")
    if not isinstance(guard, dict):
        raise ValueError("Static report lacks guard storage evidence")
    guard_address = int(guard.get("address", "0"), 16)
    if (guard_address != GUARD_ADDRESS or guard.get("storage") != "NSO_BSS"
            or guard.get("outside_fileload_table_range") is not True):
        raise ValueError("Guard storage/address classification changed")
    imports = static_report.get("imports")
    if not isinstance(imports, dict):
        raise ValueError("Static report lacks dynamic import evidence")
    import_slots = {}
    for name, expected_plt, expected_got in (
        ("__cxa_guard_acquire", ACQUIRE_PLT, ACQUIRE_GOT),
        ("__cxa_guard_release", RELEASE_PLT, RELEASE_GOT),
    ):
        row = imports.get(name)
        if not isinstance(row, dict):
            raise ValueError("Missing guard import: " + name)
        relocation = row.get("relocation")
        if (row.get("plt") != hex(expected_plt)
                or row.get("got_slot") != hex(expected_got)
                or not isinstance(relocation, dict)
                or relocation.get("slot") != hex(expected_got)
                or relocation.get("type_name") != "R_AARCH64_JUMP_SLOT"):
            raise ValueError("Guard import PLT/GOT relocation changed: " + name)
        import_slots[name] = expected_got

    initializer = static_report.get("initializer_callee", {})
    nested = initializer.get("nested_call_trace", {})
    strlen_plt = nested.get("plt", {})
    strlen_relocation = nested.get("relocation", {})
    if (nested.get("symbol", {}).get("name") != "strlen"
            or strlen_plt.get("plt") != hex(STRLEN_PLT)
            or strlen_relocation.get("type_name") != "R_AARCH64_JUMP_SLOT"):
        raise ValueError("Static nested strlen import evidence changed")
    import_slots["strlen"] = int(strlen_plt.get("got_slot", "0"), 16)

    guard_window = static_report.get("guard_window", {})
    if (guard_window.get("start") != hex(CALLER_BLOCK_START)
            or guard_window.get("end_exclusive") != hex(CALLER_BLOCK_END)):
        raise ValueError("Guard caller block bounds changed")
    instructions = {int(row["pc"], 16): row["word_le"]
                    for row in guard_window.get("instructions", [])}
    for pc, expected_word in CALLER_WORDS.items():
        if instructions.get(pc) != expected_word:
            raise ValueError("Guard caller static witness changed at " + hex(pc))
    return guard_address, import_slots, guard


def emulate_guard_caller(main, static_report, acquire_result, label):
    if acquire_result not in (0, 1):
        raise ValueError("Only falsifiable acquire return values 0 and 1 are supported")
    guard_address, import_slots, guard_report = _validate_guard_report(main, static_report)
    rows = segments(main)
    text = rows[0][1]
    for pc, expected_word in CALLER_WORDS.items():
        if text[pc:pc + 4].hex() != expected_word:
            raise ValueError("Original caller instruction bytes changed at " + hex(pc))

    nested = static_report["initializer_callee"]["nested_call_trace"]
    static_string = nested["static_c_string_argument"]
    input_address = int(static_string["address"], 16)
    raw_string = bytes.fromhex(static_string["raw_hex"])
    string_memory, _ = read_file_backed_range(rows, input_address, len(raw_string) + 1)
    if string_memory != raw_string + b"\x00":
        raise ValueError("Original initializer argument bytes differ from static report")
    table_bytes, _ = read_file_backed_range(rows, CRC_TABLE_ADDRESS, CRC_TABLE_BYTES)
    if _sha256(table_bytes) != static_report["initializer_callee"]["crc_hash_analysis"]["table_sha256"]:
        raise ValueError("Original CRC table bytes differ from static report")

    data_va, data_bytes, _stored = rows[2]
    bss_size = struct.unpack_from("<I", main, 60)[0]
    bss_start = data_va + len(data_bytes)
    bss_end = bss_start + bss_size
    guard_bss_start = int(guard_report["bss_start"], 16)
    guard_bss_end = int(guard_report["bss_end_exclusive"], 16)
    if guard_bss_start != bss_start or guard_bss_end != bss_end:
        raise ValueError("Guard BSS bounds differ from original NSO header")

    required = [
        ("guard_caller_block", CALLER_BLOCK_START, CALLER_BLOCK_END - CALLER_BLOCK_START),
        ("already_initialized_target", ALREADY_INITIALIZED_TARGET, 4),
        ("initializer", INITIALIZER_TARGET, 0x58),
        ("acquire_plt", ACQUIRE_PLT, 0x10),
        ("release_plt", RELEASE_PLT, 0x10),
        ("strlen_plt", STRLEN_PLT, 0x10),
        ("acquire_got", ACQUIRE_GOT, 8),
        ("release_got", RELEASE_GOT, 8),
        ("strlen_got", import_slots["strlen"], 8),
        ("input_string", input_address, len(string_memory)),
        ("crc_table", CRC_TABLE_ADDRESS, CRC_TABLE_BYTES),
        ("guard_payload_bss", guard_address, GUARD_PAYLOAD_BYTES),
    ]
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    _map_required_regions(uc, main, rows, required, bss_start, bss_end)

    for slot, stub in (
        (ACQUIRE_GOT, ACQUIRE_STUB),
        (RELEASE_GOT, RELEASE_STUB),
        (import_slots["strlen"], STRLEN_STUB),
    ):
        uc.mem_write(slot, struct.pack("<Q", stub))
        uc.mem_write(stub, RET_WORD)

    guard_before = bytes(uc.mem_read(guard_address, GUARD_PAYLOAD_BYTES))
    if guard_before != bytes(GUARD_PAYLOAD_BYTES):
        raise ValueError("Fresh emulated BSS guard payload is not zero initialized")

    acquire_calls = []
    strlen_calls = []
    release_calls = []
    loop_trace = []
    memory_writes = []
    stop_reasons = []
    hook_errors = []

    def on_acquire(emu, address, size, user_data):
        argument = emu.reg_read(UC_ARM64_REG_X0)
        acquire_calls.append({"guard_argument": hex(argument), "return_value": acquire_result})
        emu.reg_write(UC_ARM64_REG_X0, acquire_result)

    def on_strlen(emu, address, size, user_data):
        try:
            pointer = emu.reg_read(UC_ARM64_REG_X0)
            if pointer != input_address:
                raise ValueError("Guard caller passed an unexpected string pointer to strlen")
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

    def on_release(emu, address, size, user_data):
        release_calls.append({
            "guard_argument": hex(emu.reg_read(UC_ARM64_REG_X0)),
            "x27_at_release": hex(emu.reg_read(UC_ARM64_REG_X27)),
            "x23_at_release": hex(emu.reg_read(UC_ARM64_REG_X23)),
        })
        emu.reg_write(UC_ARM64_REG_X0, 0)

    def on_loop(emu, address, size, user_data):
        loop_trace.append({
            "pc": hex(address),
            "x19": emu.reg_read(UC_ARM64_REG_X19),
            "x9": emu.reg_read(UC_ARM64_REG_X9),
            "x10": emu.reg_read(UC_ARM64_REG_X10),
        })

    def on_write(emu, access, address, size, value, user_data):
        memory_writes.append({"address": address, "size": size})

    def stop_at(emu, address, size, user_data):
        stop_reasons.append(address)
        emu.emu_stop()

    uc.hook_add(UC_HOOK_CODE, on_acquire, begin=ACQUIRE_STUB, end=ACQUIRE_STUB)
    uc.hook_add(UC_HOOK_CODE, on_strlen, begin=STRLEN_STUB, end=STRLEN_STUB)
    uc.hook_add(UC_HOOK_CODE, on_release, begin=RELEASE_STUB, end=RELEASE_STUB)
    uc.hook_add(UC_HOOK_CODE, on_loop, begin=LOOP_SITE, end=LOOP_SITE)
    uc.hook_add(UC_HOOK_CODE, stop_at, begin=CALLER_BLOCK_END, end=CALLER_BLOCK_END)
    uc.hook_add(UC_HOOK_CODE, stop_at, begin=ALREADY_INITIALIZED_TARGET, end=ALREADY_INITIALIZED_TARGET)
    uc.hook_add(UC_HOOK_MEM_WRITE, on_write)
    uc.reg_write(UC_ARM64_REG_SP, STACK_POINTER)
    uc.reg_write(UC_ARM64_REG_X19, INITIAL_X19)
    uc.reg_write(UC_ARM64_REG_X30, RETURN_SENTINEL)

    try:
        uc.emu_start(CALLER_BLOCK_START, RETURN_SENTINEL, count=100000)
    except Exception as exc:
        raise ValueError("Pinned guard caller AArch64 emulation failed") from exc
    if hook_errors:
        raise ValueError("Modeled strlen failed in guard caller") from hook_errors[0]
    if len(stop_reasons) != 1:
        raise ValueError("Guard caller did not reach exactly one bounded stop point")

    stop_address = stop_reasons[0]
    guard_after = bytes(uc.mem_read(guard_address, GUARD_PAYLOAD_BYTES))
    crc_value = int.from_bytes(guard_after[8:12], "little")
    initialized_flag = guard_after[12]
    string_pointer = int.from_bytes(guard_after[16:24], "little")
    guard_writes = [row for row in memory_writes
                    if guard_address <= row["address"] < guard_address + GUARD_PAYLOAD_BYTES]
    stack_writes = [row for row in memory_writes
                    if STACK_POINTER - 16 <= row["address"]
                    and row["address"] + row["size"] <= STACK_POINTER]
    unexpected_writes = [row for row in memory_writes
                         if row not in guard_writes and row not in stack_writes]

    if acquire_result == 1:
        if stop_address != CALLER_BLOCK_END:
            raise ValueError("Acquire-success path did not reach post-release block boundary")
        if (len(acquire_calls) != 1 or acquire_calls[0]["guard_argument"] != hex(guard_address)
                or len(strlen_calls) != 1 or len(release_calls) != 1):
            raise ValueError("Acquire-success path did not execute acquire/strlen/release exactly once")
        if (release_calls[0]["guard_argument"] != hex(guard_address)
                or release_calls[0]["x27_at_release"] != hex(guard_address)
                or release_calls[0]["x23_at_release"] != hex(input_address)):
            raise ValueError("Release stub did not receive the same emulated guard and string registers")
        if (crc_value != 0x4EB9C732 or initialized_flag != 1
                or string_pointer != input_address):
            raise ValueError("Guard payload fields do not contain the original CRC/flag/string pointer")
        expected_guard_writes = {
            (guard_address + 8, 4): 2,
            (guard_address + 0xC, 1): 2,
            (guard_address + 0x10, 8): 2,
        }
        observed_guard_writes = {}
        for row in guard_writes:
            key = (row["address"], row["size"])
            observed_guard_writes[key] = observed_guard_writes.get(key, 0) + 1
        if observed_guard_writes != expected_guard_writes:
            raise ValueError("Guard payload write footprint differs from the three observed fields")
        if len(stack_writes) != 2 or any(row["size"] != 8 for row in stack_writes):
            raise ValueError("Initializer stack save/restore footprint changed")
        if unexpected_writes:
            raise ValueError("Guard caller wrote outside its payload and initializer stack save")
        if (len(strlen_calls) != 1 or strlen_calls[0]["return_length"] != len(raw_string)
                or len(loop_trace) != len(raw_string)):
            raise ValueError("Guard caller's CRC loop length differs from the original string")
        if (uc.reg_read(UC_ARM64_REG_X19) != INITIAL_X19
                or uc.reg_read(UC_ARM64_REG_X23) != input_address
                or uc.reg_read(UC_ARM64_REG_X27) != guard_address
                or uc.reg_read(UC_ARM64_REG_SP) != STACK_POINTER):
            raise ValueError("Guard caller register/stack state differs after initializer")
        stop_reason = "post_release_block_boundary"
    else:
        if stop_address != ALREADY_INITIALIZED_TARGET:
            raise ValueError("Acquire-zero path did not take the bounded bypass branch")
        if acquire_calls != [{"guard_argument": hex(guard_address), "return_value": 0}]:
            raise ValueError("Acquire-zero path argument/result changed")
        if strlen_calls or release_calls or memory_writes:
            raise ValueError("Acquire-zero path unexpectedly ran initializer/release or wrote memory")
        if guard_after != guard_before:
            raise ValueError("Acquire-zero path modified the guard payload")
        stop_reason = "acquire_zero_bypass_target"

    return {
        "case": label,
        "status": "PASS_EMULATED_AARCH64_GUARD_CALLER_WITH_MODELED_CXA_AND_STRLEN",
        "acquire_return_value": acquire_result,
        "stop_reason": stop_reason,
        "stop_pc": hex(stop_address),
        "guard_address": hex(guard_address),
        "guard_storage": "NSO_BSS",
        "guard_outside_fileload_table_range": True,
        "guard_payload_before_hex": guard_before.hex(),
        "guard_payload_after_hex": guard_after.hex(),
        "guard_crc32": hex(crc_value),
        "guard_initialized_flag": initialized_flag,
        "guard_string_pointer": hex(string_pointer),
        "acquire_calls": acquire_calls,
        "strlen_calls": strlen_calls,
        "release_calls": release_calls,
        "loop_iterations": len(loop_trace),
        "loop_trace_first": loop_trace[:2],
        "loop_trace_last": loop_trace[-2:],
        "guard_memory_writes": guard_writes,
        "initializer_stack_writes": stack_writes,
        "unexpected_memory_writes": unexpected_writes,
        "guard_control_word_unchanged_by_caller_block": guard_after[:8] == guard_before[:8],
        "actual_cxa_guard_acquire_executed": False,
        "actual_cxa_guard_release_executed": False,
        "actual_switch_strlen_executed": False,
        "dynamic_import_binding_verified": False,
        "guard_object_type_verified": False,
        "function_extent_verified": False,
        "native_consumer_abi_verified": False,
        "ownership_lifecycle_verified": False,
        "lock_unlock_semantics_verified": False,
        "async_completion_verified": False,
        "rollback_unbind_destructor_verified": False,
        "archive_precedence_verified": False,
        "uzuy_tested": False,
        "gameplay_tested": False,
    }


def run_guard_cases(main, static_report):
    return [
        emulate_guard_caller(main, static_report, 1, "acquire_success_initializes_and_releases"),
        emulate_guard_caller(main, static_report, 0, "acquire_zero_bypasses_initializer_and_release"),
    ]
