"""Isolated Unicorn execution of the pinned Switch FileLoad registration helper."""
import hashlib
import struct

from .nso_profile import segments

MAIN_SHA256 = "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
BASE = 0x7100000000
GLOBAL_PAGE = BASE + 0x2143000
TABLE_BASE = BASE + 0x3000000
STACK_BASE = BASE + 0x4000000
COUNTER = BASE + 0x21620D8
BASE_CELL = BASE + 0x2143460
LIMIT_CELL = BASE + 0x2143468
HELPER_START = 0x290
HELPER_END = 0x318
STOP = BASE + 0x400
CODE_ARG = 0x0000123456789ABC
OBJECT_ARG = 0x000023456789ABCD
CONTEXT_ARG = 0x00003456789ABCDE
X8_DECOY = 0x0000DEADBEEF1234
SENTINEL = b"\xA5" * 0x1000
RECORD = struct.Struct("<QQQ")


def _run_case(text, capacity, initial_counter, context=CONTEXT_ARG,
              race_counter=None):
    if (not isinstance(capacity, int) or isinstance(capacity, bool)
            or not 0 <= capacity <= 64):
        raise ValueError("Capacity must be an integer in [0, 64]")
    if (not isinstance(initial_counter, int) or isinstance(initial_counter, bool)
            or not 0 <= initial_counter < (1 << 64)):
        raise ValueError("Counter must be an unsigned 64-bit integer")
    if (race_counter is not None
            and (not isinstance(race_counter, int) or isinstance(race_counter, bool)
                 or not 0 <= race_counter < (1 << 64))):
        raise ValueError("Race counter must be an unsigned 64-bit integer")
    if len(text) < 0x1000:
        raise ValueError("Pinned text does not contain the complete helper window")

    try:
        import unicorn
        from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
        from unicorn.arm64_const import (
            UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X0,
            UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X8,
            UC_ARM64_REG_X30,
        )
    except ImportError as exc:
        raise RuntimeError("Unicorn 2.1.4 is required") from exc

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(BASE, 0x1000)
    uc.mem_write(BASE, text[:0x1000])
    uc.mem_map(GLOBAL_PAGE, 0x20000)
    uc.mem_map(TABLE_BASE, 0x1000)
    uc.mem_map(STACK_BASE, 0x1000)
    uc.mem_write(GLOBAL_PAGE, b"\x00" * 0x20000)
    uc.mem_write(TABLE_BASE, SENTINEL)
    uc.mem_write(BASE_CELL, struct.pack("<Q", TABLE_BASE))
    uc.mem_write(LIMIT_CELL, struct.pack("<Q", TABLE_BASE + capacity * RECORD.size))
    uc.mem_write(COUNTER, struct.pack("<Q", initial_counter))

    uc.reg_write(UC_ARM64_REG_SP, STACK_BASE + 0x800)
    # The exact entry word at 0x290 is MOV X8, X0; seed X0 and make X8 a decoy.
    uc.reg_write(UC_ARM64_REG_X0, CODE_ARG)
    uc.reg_write(UC_ARM64_REG_X8, X8_DECOY)
    uc.reg_write(UC_ARM64_REG_X1, OBJECT_ARG)
    uc.reg_write(UC_ARM64_REG_X2, context)
    uc.reg_write(UC_ARM64_REG_X30, STOP)

    hook_state = {"fired": False}
    if race_counter is not None:
        def inject_competing_reservation(machine, address, size, user_data):
            if address == BASE + 0x2E0 and not hook_state["fired"]:
                machine.mem_write(COUNTER, struct.pack("<Q", race_counter))
                hook_state["fired"] = True
        uc.hook_add(UC_HOOK_CODE, inject_competing_reservation)

    uc.emu_start(BASE + HELPER_START, STOP, count=512)
    if uc.reg_read(UC_ARM64_REG_PC) != STOP:
        raise ValueError("Helper did not reach the bounded return sentinel")

    return_value = uc.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
    counter_after = struct.unpack("<Q", uc.mem_read(COUNTER, 8))[0]
    table_after = bytes(uc.mem_read(TABLE_BASE, len(SENTINEL)))
    return {
        "return_u32": "0x%08x" % return_value,
        "counter_before": initial_counter,
        "counter_after": counter_after,
        "table_changed": table_after != SENTINEL,
        "table_after": table_after,
        "race_hook_fired": hook_state["fired"],
        "unicorn_version": unicorn.__version__,
    }


def inspect(nso):
    if not isinstance(nso, (bytes, bytearray, memoryview)):
        raise ValueError("Original main must be bytes-like")
    raw = bytes(nso)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")

    rows = segments(raw)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text layout changed")
    text = rows[0][1]
    helper = text[HELPER_START:HELPER_END]
    if len(helper) != HELPER_END - HELPER_START:
        raise ValueError("Pinned registration helper window is truncated")
    if helper[:4] != bytes.fromhex("e80300aa"):
        raise ValueError("Pinned helper entry no longer copies X0 to X8")

    single = _run_case(text, 1, 0)
    single_record = single["table_after"][:RECORD.size]
    if (single["return_u32"] != "0x00000000" or single["counter_after"] != 1
            or single_record != RECORD.pack(CODE_ARG, OBJECT_ARG, CONTEXT_ARG)):
        raise ValueError("One-slot success did not write the exact record at index zero")

    single_full = _run_case(text, 1, 1)
    if (single_full["return_u32"] != "0xffffffff"
            or single_full["counter_after"] != 1 or single_full["table_changed"]):
        raise ValueError("One-slot full boundary unexpectedly reserved or wrote")

    max_capacity = _run_case(text, 64, 63)
    max_record = max_capacity["table_after"][63 * RECORD.size:64 * RECORD.size]
    if (max_capacity["return_u32"] != "0x00000000"
            or max_capacity["counter_after"] != 64
            or max_record != RECORD.pack(CODE_ARG, OBJECT_ARG, CONTEXT_ARG)):
        raise ValueError("Capacity-64 last-slot write did not preserve all 24 bytes")

    max_full = _run_case(text, 64, 64)
    if (max_full["return_u32"] != "0xffffffff"
            or max_full["counter_after"] != 64 or max_full["table_changed"]):
        raise ValueError("Capacity-64 full boundary unexpectedly reserved or wrote")

    success = _run_case(text, 2, 1)
    success_record = success["table_after"][RECORD.size:2 * RECORD.size]
    if (success["return_u32"] != "0x00000000"
            or success["counter_after"] != 2
            or success["table_after"][:RECORD.size] != SENTINEL[:RECORD.size]
            or success_record != RECORD.pack(CODE_ARG, OBJECT_ARG, CONTEXT_ARG)):
        raise ValueError("Capacity-1 reservation did not write the exact 24-byte record")

    full = _run_case(text, 2, 2)
    if (full["return_u32"] != "0xffffffff" or full["counter_after"] != 2
            or full["table_changed"]):
        raise ValueError("Preflight-full path unexpectedly reserved or wrote a record")

    zero_capacity = _run_case(text, 0, 0)
    if (zero_capacity["return_u32"] != "0xffffffff"
            or zero_capacity["counter_after"] != 0
            or zero_capacity["table_changed"]):
        raise ValueError("Equal base/limit pointers did not fail closed")

    null_context = _run_case(text, 2, 0, context=0)
    if (null_context["return_u32"] != "0xffffffff"
            or null_context["counter_after"] != 0
            or null_context["table_changed"]):
        raise ValueError("Null-context path unexpectedly reserved or wrote")

    raced = _run_case(text, 2, 1, race_counter=2)
    if (not raced["race_hook_fired"]
            or raced["return_u32"] != "0xffffffff"
            or raced["counter_after"] != 3
            or raced["table_changed"]):
        raise ValueError("Post-reservation failure/committed counter behavior changed")

    return {
        "status": "PINNED_FILELOAD_REGISTRATION_HELPER_ARM64_EMULATED",
        "original_main_sha256": digest,
        "original_main_bytes": len(raw),
        "helper_address": "0x290",
        "helper_end_exclusive": "0x318",
        "helper_bytes": len(helper),
        "helper_sha256": hashlib.sha256(helper).hexdigest(),
        "emulator": "Unicorn 2.1.4",
        "argument_transfer": {
            "helper_entry_word_le": helper[:4].hex(),
            "helper_entry_instruction": "mov x8, x0",
            "synthetic_x0": "0x%016x" % CODE_ARG,
            "initial_x8_decoy": "0x%016x" % X8_DECOY,
            "stored_record_field_0": "0x%016x" % CODE_ARG,
            "field_0_source": "helper-entry X0 copied to X8 at 0x290",
        },
        "cases": {
            "single_slot_success": {
                "return_u32": single["return_u32"],
                "counter_before": single["counter_before"],
                "counter_after": single["counter_after"],
                "record_index": 0,
                "record_hex": single_record.hex(),
            },
            "single_slot_full": {
                "return_u32": single_full["return_u32"],
                "counter_before": single_full["counter_before"],
                "counter_after": single_full["counter_after"],
                "record_written": single_full["table_changed"],
            },
            "capacity_64_last_slot_success": {
                "return_u32": max_capacity["return_u32"],
                "counter_before": max_capacity["counter_before"],
                "counter_after": max_capacity["counter_after"],
                "record_index": 63,
                "record_hex": max_record.hex(),
            },
            "capacity_64_full": {
                "return_u32": max_full["return_u32"],
                "counter_before": max_full["counter_before"],
                "counter_after": max_full["counter_after"],
                "record_written": max_full["table_changed"],
            },
            "capacity_minus_one_success": {
                "return_u32": success["return_u32"],
                "counter_before": success["counter_before"],
                "counter_after": success["counter_after"],
                "record_index": 1,
                "record_hex": success_record.hex(),
                "exact_record_fields": ["x8@+0", "x1@+8", "x2@+16"],
            },
            "preflight_full": {
                "return_u32": full["return_u32"],
                "counter_before": full["counter_before"],
                "counter_after": full["counter_after"],
                "record_written": full["table_changed"],
            },
            "zero_capacity_equal_pointers": {
                "return_u32": zero_capacity["return_u32"],
                "counter_before": zero_capacity["counter_before"],
                "counter_after": zero_capacity["counter_after"],
                "record_written": zero_capacity["table_changed"],
            },
            "null_context": {
                "return_u32": null_context["return_u32"],
                "counter_before": null_context["counter_before"],
                "counter_after": null_context["counter_after"],
                "record_written": null_context["table_changed"],
            },
            "post_reservation_race_failure": {
                "return_u32": raced["return_u32"],
                "counter_before_call": raced["counter_before"],
                "counter_injected_before_ldaxr": 2,
                "counter_after": raced["counter_after"],
                "record_written": raced["table_changed"],
                "counter_increment_persisted_after_failure": True,
                "rollback_store_observed": False,
            },
        },
        "scope": {
            "exact_original_main_guarded": True,
            "original_helper_instructions_emulated": True,
            "synthetic_pointer_cell_values": True,
            "synthetic_competing_reservation": True,
            "native_consumer_abi_verified": False,
            "runtime_pointer_values_verified": False,
            "pointer_cell_writer_census_complete": False,
            "object_type_verified": False,
            "callback_identity_or_invocation_verified": False,
            "ownership_lifecycle_verified": False,
            "lock_unlock_semantics_verified": False,
            "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "native_hook_added": False,
            "original_main_modified": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }
