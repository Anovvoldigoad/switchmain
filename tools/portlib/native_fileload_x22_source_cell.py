"""Exact-main read-only probe for the X22 source cell at 0x2143488.

The report records file-backed bytes and matching dynamic RELA rows only. It
does not treat a link-time addend as a runtime pointer or identify an object.
"""
import hashlib
import struct

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_guard_state import _cell_evidence, _decode_adrp_ldr_words
from .native_fileopen_import import _read_image, _tags

SOURCE_ADRP_PC = 0x45B684
SOURCE_LDR_PC = 0x45B688
SOURCE_CELL = 0x2143488
SOURCE_REGISTER = 22
REGISTRATION_RECORD_BASE_CANDIDATE = 0x2161230


def derive_source_cell(adrp_pc, adrp_word, ldr_word):
    if (not isinstance(adrp_pc, int) or adrp_pc < 0 or (adrp_pc & 3)):
        raise ValueError("Invalid ADRP instruction address")
    cell, target_register = _decode_adrp_ldr_words(
        adrp_pc, adrp_word, ldr_word, SOURCE_REGISTER
    )
    if target_register != SOURCE_REGISTER:
        raise ValueError("LDR destination register changed")
    return cell


def probe_cell(memory, tags, address, regions):
    if not isinstance(memory, (bytes, bytearray, memoryview)):
        raise ValueError("Mapped NSO memory must be bytes-like")
    if not isinstance(tags, dict):
        raise ValueError("Dynamic tags must be a dictionary")
    if (not isinstance(address, int) or address < 0 or (address & 7)
            or address + 8 > len(memory)):
        raise ValueError("Pointer cell must be aligned and fully mapped")
    if (7 in tags) != (8 in tags):
        raise ValueError("Incomplete DT_RELA tag pair")
    if (23 in tags) != (2 in tags):
        raise ValueError("Incomplete DT_JMPREL tag pair")
    return _cell_evidence(memory, tags, address, regions)


def _regions(nso, rows):
    bss_size = struct.unpack_from("<I", nso, 60)[0]
    bss_start = rows[2][0] + len(rows[2][1])
    bss_end = bss_start + bss_size
    regions = [
        ("text", rows[0][0], rows[0][0] + len(rows[0][1])),
        ("rodata", rows[1][0], rows[1][0] + len(rows[1][1])),
        ("data", rows[2][0], rows[2][0] + len(rows[2][1])),
    ]
    if bss_size:
        regions.append(("bss", bss_start, bss_end))
    return regions


def inspect(nso):
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    rows, memory = _read_image(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = rows[0][1]
    if SOURCE_LDR_PC + 4 > len(text):
        raise ValueError("Pinned X22 source instructions are outside text")

    adrp_word = struct.unpack_from("<I", text, SOURCE_ADRP_PC)[0]
    ldr_word = struct.unpack_from("<I", text, SOURCE_LDR_PC)[0]
    cell_address = derive_source_cell(SOURCE_ADRP_PC, adrp_word, ldr_word)
    if cell_address != SOURCE_CELL:
        raise ValueError("Pinned X22 source cell address changed")

    regions = _regions(nso, rows)
    evidence = probe_cell(memory, _tags(memory), cell_address, regions)
    raw_bytes = bytes(memory[cell_address:cell_address + 8])
    if evidence["region"] in ("outside_main_image", "crosses_image_region_boundary"):
        raise ValueError("X22 source cell is not wholly inside a mapped image region")

    relocation_addends = sorted({row["addend"] for row in evidence["relocations"]})
    raw_value = int(evidence["raw_u64"], 16)
    return {
        "status": "PINNED_FILELOAD_X22_SOURCE_CELL_STATIC_ONLY",
        "original_main_sha256": digest,
        "original_main_bytes": len(nso),
        "source": {
            "adrp_site": hex(SOURCE_ADRP_PC),
            "adrp_word_le": text[SOURCE_ADRP_PC:SOURCE_ADRP_PC + 4].hex(),
            "adrp_page": hex(SOURCE_CELL & ~0xFFF),
            "ldr_site": hex(SOURCE_LDR_PC),
            "ldr_word_le": text[SOURCE_LDR_PC:SOURCE_LDR_PC + 4].hex(),
            "ldr_base_register": "x22",
            "ldr_destination_register": "x22",
            "ldr_displacement": hex(SOURCE_CELL & 0xFFF),
            "computed_cell": hex(cell_address),
            "instruction_pair_sha256": hashlib.sha256(
                text[SOURCE_ADRP_PC:SOURCE_LDR_PC + 4]
            ).hexdigest(),
        },
        "cell": {
            **evidence,
            "raw_bytes_hex": raw_bytes.hex(),
            "raw_bytes_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "relocation_addends": [hex(value) for value in relocation_addends],
            "raw_value_matches_registration_record_base_candidate": (
                raw_value == REGISTRATION_RECORD_BASE_CANDIDATE
            ),
            "relocation_addend_matches_registration_record_base_candidate": (
                REGISTRATION_RECORD_BASE_CANDIDATE in relocation_addends
            ),
        },
        "cross_reference": {
            "registration_record_base_candidate": hex(
                REGISTRATION_RECORD_BASE_CANDIDATE
            ),
            "candidate_match_is_link_time_evidence_only": True,
            "registration_table_or_object_identity_verified": False,
        },
        "limits": {
            "runtime_relocated_value_verified": False,
            "runtime_register_value_verified": False,
            "object_identity_verified": False,
            "function_identity_or_extent_verified": False,
            "native_consumer_abi_verified": False,
            "ownership_lifecycle_verified": False,
            "callback_lock_async_rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False,
            "native_hook_added": False,
            "emulated_arm64_analyzer_test": False,
            "uzuy_runtime_tested": False,
            "gameplay_tested": False,
            "full_moddingapi": False,
            "ready_for_gameplay_test": False,
            "emulator_tested": False,
        },
    }


if __name__ == "__main__":
    raise SystemExit("Use tests/test_native_fileload_x22_source_cell.py")
