"""Exact-main read-only probe for the X22 source cell and its X20 BSS field."""
import hashlib
import struct

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_guard_state import (
    _cell_evidence,
    _classify_range,
    _decode_adrp_ldr_words,
)
from .native_fileload_table_cfg import (
    collect_static_pointer_cells,
    scan_address_pages_cfg,
)
from .native_fileopen_import import _read_image, _tags

SOURCE_ADRP_PC = 0x45B684
SOURCE_LDR_PC = 0x45B688
SOURCE_X20_LOAD_PC = 0x45B690
SOURCE_CELL = 0x2143488
SOURCE_REGISTER = 22
SOURCE_X20_REGISTER = 20
SOURCE_X20_DISPLACEMENT = 0x6DA8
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


def decode_ldr64(word):
    if not isinstance(word, int) or word < 0 or word > 0xFFFFFFFF:
        raise ValueError("Invalid AArch64 instruction word")
    if word & 0xFFC00000 != 0xF9400000:
        raise ValueError("Expected 64-bit unsigned-offset LDR")
    target = word & 31
    base = (word >> 5) & 31
    displacement = ((word >> 10) & 0xFFF) * 8
    return target, base, displacement


def derive_field_cell(relative_addend, displacement):
    if (not isinstance(relative_addend, int) or relative_addend < 0
            or not isinstance(displacement, int) or displacement < 0
            or relative_addend > 0xFFFFFFFFFFFFFFFF - displacement):
        raise ValueError("Invalid link-time base/addend or field displacement")
    address = relative_addend + displacement
    if address & 7:
        raise ValueError("Derived 64-bit field address is unaligned")
    return address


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


def _cell_report(evidence, memory, address, regions):
    raw_bytes = bytes(memory[address:address + 8])
    addends = sorted({row["addend"] for row in evidence["relocations"]})
    return {
        **evidence,
        "raw_bytes_hex": raw_bytes.hex(),
        "raw_bytes_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "relocation_addends": [hex(value) for value in addends],
        "relocation_addend_regions": [
            {
                "value": hex(row["addend"]),
                "type_name": row["type_name"],
                "symbol_index": row["symbol_index"],
                "region": _classify_range(row["addend"], 1, regions),
            }
            for row in evidence["relocations"]
        ],
    }


def _one_relative_addend(cell):
    rows = cell["relocations"]
    if (len(rows) != 1 or rows[0]["type_name"] != "R_AARCH64_RELATIVE"
            or rows[0]["symbol_index"] != 0):
        raise ValueError("X22 source cell lacks one unambiguous RELATIVE relocation")
    return rows[0]["addend"]


def _merge_pointer_cells(rows, memory, tags, pages):
    merged = {}
    for page in sorted(pages):
        found = collect_static_pointer_cells(
            rows, memory, tags, target_start=page, target_end=page + 0x1000
        )
        for cell, entries in found.items():
            destination = merged.setdefault(cell, [])
            for entry in entries:
                if entry not in destination:
                    destination.append(entry)
    for entries in merged.values():
        entries.sort(key=lambda row: (row["value"], row["source"]))
    return merged


def _trace_bss_field(text, rows, memory, tags, field_address, base_addend):
    source_page = SOURCE_CELL & ~0xFFF
    object_page = base_addend & ~0xFFF
    field_page = field_address & ~0xFFF
    pointer_value_pages = {source_page, object_page}
    pointer_cells = _merge_pointer_cells(
        rows, memory, tags, {object_page, field_page}
    )
    source_entries = pointer_cells.get(SOURCE_CELL, [])
    if not any(
        row["value"] == base_addend
        and row["source"].endswith("R_AARCH64_RELATIVE")
        for row in source_entries
    ):
        raise ValueError("X22 source relocation is absent from pointer-cell map")

    # Keep this targeted cross-page probe on its original bounded budget.
    # The broader table CFG has a separate exhaustive candidate-selection budget.
    cross_scan = scan_address_pages_cfg(
        text,
        {source_page, object_page},
        pointer_cells,
        target_start=field_address,
        target_end=field_address + 8,
        pointer_value_pages=pointer_value_pages,
        required_reference_sites={(SOURCE_ADRP_PC, SOURCE_REGISTER)},
        max_references=32768,
        max_references_per_page=4096,
    )
    try:
        field_scan = scan_address_pages_cfg(
            text,
            {field_page},
            pointer_cells,
            target_start=field_address,
            target_end=field_address + 8,
            pointer_value_pages={field_page},
            max_references=32768,
            max_references_per_page=4096,
        )
        field_scan_error = None
    except ValueError as exc:
        field_scan = {
            "status": "INCOMPLETE_BOUNDED_FIELD_PAGE_SCAN",
            "target_page": hex(field_page),
            "direct_accesses": [],
            "pages_skipped": [],
            "pages_sampled": [],
        }
        field_scan_error = str(exc)

    access_map = {}
    for scan in (cross_scan, field_scan):
        for row in scan["direct_accesses"]:
            key = (
                row["site"], row["operand_index"], row["direction"],
                row["effective_address"], row["width_bytes"],
            )
            access_map.setdefault(key, row)
    field_accesses = sorted(access_map.values(), key=lambda row: (
        int(row["site"], 16), row["operand_index"], row["direction"]
    ))
    field_reads = [row for row in field_accesses if row["direction"] == "read"]
    field_writes = [row for row in field_accesses if row["direction"] == "write"]
    cross_scan_complete = (
        cross_scan["pointer_alias_trace_complete"]
        and not cross_scan["pages_skipped"]
        and not cross_scan["pages_sampled"]
    )
    field_scan_complete = (
        field_scan.get("target_page_cfg_complete", False)
        and not field_scan.get("pages_skipped")
        and not field_scan.get("pages_sampled")
    )
    return {
        "target_cell": hex(field_address),
        "target_page": hex(field_page),
        "selected_pages": [
            hex(page) for page in sorted({source_page, object_page, field_page})
        ],
        "pointer_cell_count": len(pointer_cells),
        "x22_source_pointer_cell_entries": source_entries,
        "cross_page_pointer_aliasing_enabled": cross_scan[
            "cross_page_pointer_aliasing_enabled"
        ],
        "cross_page_provenance_scan_complete": cross_scan_complete,
        "field_page_direct_scan_complete": field_scan_complete,
        "selected_page_cfg_complete": cross_scan_complete and field_scan_complete,
        "direct_access_count": len(field_accesses),
        "direct_read_count": len(field_reads),
        "direct_write_count": len(field_writes),
        "direct_read_sites": sorted({row["site"] for row in field_reads},
                                    key=lambda value: int(value, 16)),
        "direct_write_sites": sorted({row["site"] for row in field_writes},
                                     key=lambda value: int(value, 16)),
        "direct_accesses": field_accesses,
        "branch_path_write_sites": sorted({
            row["site"]
            for scan in (cross_scan, field_scan)
            for row in scan.get("branch_path_table_writes", [])
        }, key=lambda value: int(value, 16)),
        "cross_page_provenance_scan": cross_scan,
        "field_page_direct_scan": field_scan,
        "field_page_scan_error": field_scan_error,
        "complete_global_writer_census": False,
        "runtime_store_execution_verified": False,
    }

def inspect(nso):
    digest = hashlib.sha256(nso).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    rows, memory = _read_image(nso)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Original NSO segment layout changed")
    text = rows[0][1]
    if SOURCE_X20_LOAD_PC + 4 > len(text):
        raise ValueError("Pinned X22/X20 source instructions are outside text")

    adrp_word = struct.unpack_from("<I", text, SOURCE_ADRP_PC)[0]
    ldr_word = struct.unpack_from("<I", text, SOURCE_LDR_PC)[0]
    cell_address = derive_source_cell(SOURCE_ADRP_PC, adrp_word, ldr_word)
    if cell_address != SOURCE_CELL:
        raise ValueError("Pinned X22 source cell address changed")

    x20_word = struct.unpack_from("<I", text, SOURCE_X20_LOAD_PC)[0]
    x20_target, x20_base, x20_displacement = decode_ldr64(x20_word)
    if (x20_target, x20_base, x20_displacement) != (
        SOURCE_X20_REGISTER, SOURCE_REGISTER, SOURCE_X20_DISPLACEMENT
    ):
        raise ValueError("Pinned X20 load register or displacement changed")

    regions = _regions(nso, rows)
    tags = _tags(memory)
    source_evidence = probe_cell(memory, tags, cell_address, regions)
    source_cell = _cell_report(source_evidence, memory, cell_address, regions)
    if source_cell["region"] in (
        "outside_main_image", "crosses_image_region_boundary"
    ):
        raise ValueError("X22 source cell is not wholly inside a mapped image region")

    relative_addend = _one_relative_addend(source_cell)
    derived_address = derive_field_cell(relative_addend, x20_displacement)
    derived_evidence = probe_cell(memory, tags, derived_address, regions)
    derived_cell = _cell_report(
        derived_evidence, memory, derived_address, regions
    )
    if derived_cell["region"] in (
        "outside_main_image", "crosses_image_region_boundary"
    ):
        raise ValueError("Derived X20 field is not wholly inside a mapped image region")

    field_census = _trace_bss_field(
        text, rows, memory, tags, derived_address, relative_addend
    )
    return {
        "status": "PINNED_FILELOAD_X22_X20_BSS_FIELD_TRACE_STATIC_ONLY",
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
            "x20_load_site": hex(SOURCE_X20_LOAD_PC),
            "x20_load_word_le": text[SOURCE_X20_LOAD_PC:SOURCE_X20_LOAD_PC + 4].hex(),
            "x20_load_target_register": "x20",
            "x20_load_base_register": "x22",
            "x20_load_displacement": hex(x20_displacement),
        },
        "x22_source_cell": source_cell,
        "x20_derived_field": {
            "link_time_base_addend": hex(relative_addend),
            "link_time_base_addend_region": _classify_range(
                relative_addend, 1, regions
            ),
            "field_displacement": hex(x20_displacement),
            "derived_link_time_cell": hex(derived_address),
            "runtime_base_addition_verified": False,
            "cell": derived_cell,
        },
        "bss_field_access_census": field_census,
        "pinned_x20_read_reproduced": hex(SOURCE_X20_LOAD_PC) in field_census["direct_read_sites"],
        "cross_reference": {
            "registration_record_base_candidate": hex(
                REGISTRATION_RECORD_BASE_CANDIDATE
            ),
            "x22_addend_matches_registration_record_base_candidate": (
                relative_addend == REGISTRATION_RECORD_BASE_CANDIDATE
            ),
            "x20_cell_raw_matches_registration_record_base_candidate": (
                int(derived_cell["raw_u64"], 16)
                == REGISTRATION_RECORD_BASE_CANDIDATE
            ),
            "x20_cell_relocation_matches_registration_record_base_candidate": (
                REGISTRATION_RECORD_BASE_CANDIDATE
                in [row["addend"] for row in derived_cell["relocations"]]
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
            "complete_global_writer_census": False,
            "runtime_store_execution_verified": False,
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
