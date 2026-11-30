"""Bounded direct-address census for FileLoad registration pointer cells.

This scans straight-line ADRP-derived references to two relocation-backed data
cells. It is not a complete writer census: literal loads, indirect aliases,
other address materializations, and runtime writes remain outside this proof.
"""
import hashlib
import struct

MAIN_SHA256 = "2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9"
CELL_PAGE = 0x2143000
CELLS = {"table_base_pointer": 0x2143460, "table_limit_pointer": 0x2143468}
EXPECTED_RELOCATION_TARGET = 0x2161230
MAX_WINDOW_INSTRUCTIONS = 12


def _canonical(name):
    if not isinstance(name, str):
        return None
    name = name.lower()
    if name in ("fp", "lr"):
        return "x29" if name == "fp" else "x30"
    if len(name) > 1 and name[0] in ("x", "w") and name[1:].isdigit():
        number = int(name[1:])
        if 0 <= number <= 30:
            return "x" + str(number)
    return name if name in ("sp", "wsp") else None


def decode_adrp_page(word, pc):
    if not isinstance(word, int) or not isinstance(pc, int) or pc < 0 or (pc & 3):
        raise ValueError("ADRP word and aligned PC are required")
    if word & 0x9F000000 != 0x90000000:
        raise ValueError("Expected AArch64 ADRP")
    immlo, immhi = (word >> 29) & 3, (word >> 5) & 0x7FFFF
    imm21 = (immhi << 2) | immlo
    if imm21 & (1 << 20):
        imm21 -= 1 << 21
    return (pc & ~0xFFF) + (imm21 << 12), word & 31


def _overlap(start, width, cell_start, cell_end):
    if width is None:
        return cell_start - 16 <= start < cell_end + 16
    return start < cell_end and cell_start < start + width


def scan_address_window(rows, cells=CELLS, max_gap=MAX_WINDOW_INSTRUCTIONS):
    """Resolve local ADRP/ADD/MOV chains and record direct cell accesses."""
    if not isinstance(rows, (list, tuple)) or not isinstance(cells, dict) or not cells:
        raise ValueError("Address-window rows and target cells are required")
    if not isinstance(max_gap, int) or max_gap < 1:
        raise ValueError("Address-window instruction budget must be positive")
    ranges = {}
    for label, start in cells.items():
        if not isinstance(label, str) or not isinstance(start, int) or start < 0:
            raise ValueError("Malformed target-cell map")
        ranges[label] = (start, start + 8)

    addresses, accesses, unresolved = {}, {}, {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed decoded instruction row")
        site = row.get("pc")
        if not isinstance(site, str) or not isinstance(row.get("mnemonic"), str):
            raise ValueError("Decoded instruction lacks PC or mnemonic")
        writes, memories = row.get("written_registers", []), row.get("memory_operands", [])
        if not isinstance(writes, list) or not isinstance(memories, list):
            raise ValueError("Decoded register or memory observations are malformed")

        for mem in memories:
            if not isinstance(mem, dict):
                raise ValueError("Malformed memory operand")
            base, index = _canonical(mem.get("base_register")), _canonical(mem.get("index_register"))
            if base not in addresses:
                continue
            origin = addresses[base]
            if index is not None:
                for label, (start, _end) in ranges.items():
                    if (origin["value"] & ~0xFFF) == (start & ~0xFFF):
                        key = (site, label, "indexed", origin["site"])
                        unresolved[key] = {
                            "site": site, "word_le": row.get("word_le"),
                            "instruction": row.get("operands"), "cell": label,
                            "base_register": base, "index_register": index,
                            "address_source_site": origin["site"],
                            "reason": "INDEX_REGISTER_VALUE_UNRESOLVED",
                        }
                continue

            effective = origin["value"] + int(mem.get("displacement", 0))
            width = mem.get("access_size_bytes")
            if width is not None and (not isinstance(width, int) or width <= 0):
                width = None
            if mem.get("writeback"):
                for label, (start, end) in ranges.items():
                    if _overlap(effective, width, start, end):
                        key = (site, label, "writeback", origin["site"])
                        unresolved[key] = {
                            "site": site, "word_le": row.get("word_le"),
                            "instruction": row.get("operands"), "cell": label,
                            "base_register": base, "effective_address_candidate": hex(effective),
                            "address_source_site": origin["site"],
                            "reason": "WRITEBACK_ADDRESS_SEMANTICS_NOT_FOLLOWED",
                        }
                continue

            direction = mem.get("direction")
            if direction not in ("read", "write"):
                continue
            for label, (start, end) in ranges.items():
                if not _overlap(effective, width, start, end):
                    continue
                key = (site, label, direction, origin["site"])
                accesses[key] = {
                    "site": site, "word_le": row.get("word_le"),
                    "instruction": row.get("operands"), "cell": label,
                    "direction": direction, "effective_address": hex(effective),
                    "access_size_bytes": width, "address_register": base,
                    "address_source_site": origin["site"],
                    "address_source_value": hex(origin["value"]),
                    "overlap": "exact_or_bounded" if width is not None else "possible_unknown_width",
                }

        definition = row.get("address_definition")
        next_value, next_origin, dest = None, None, None
        if isinstance(definition, dict):
            kind, dest = definition.get("kind"), _canonical(definition.get("dest"))
            if kind == "page":
                value = definition.get("value")
                if isinstance(value, int):
                    next_value, next_origin = value, site
            elif kind in ("add", "sub", "move"):
                source = _canonical(definition.get("source"))
                prior = addresses.get(source)
                if prior is not None:
                    if kind == "move":
                        next_value = prior["value"]
                    else:
                        immediate = definition.get("immediate")
                        if isinstance(immediate, int):
                            next_value = prior["value"] + immediate if kind == "add" else prior["value"] - immediate
                    if next_value is not None:
                        next_origin = prior["site"]

        for raw in writes:
            name = _canonical(raw)
            if name is not None:
                addresses.pop(name, None)
        if dest is not None and next_value is not None:
            addresses[dest] = {"value": next_value, "site": next_origin, "age": 0}
        for name in list(addresses):
            addresses[name]["age"] += 1
            if addresses[name]["age"] > max_gap:
                addresses.pop(name, None)
        if row.get("control_transfer") is True:
            addresses.clear()

    return {"accesses": [accesses[k] for k in sorted(accesses)],
            "unresolved": [unresolved[k] for k in sorted(unresolved)]}


def _register_width(name):
    name = (name or "").lower()
    if name.startswith("x") or name in ("fp", "lr"):
        return 8
    if name.startswith("w") or name.startswith("s"):
        return 4
    if name.startswith("b"):
        return 1
    if name.startswith("h"):
        return 2
    if name.startswith("d"):
        return 8
    if name.startswith(("q", "v")):
        return 16
    return None


def _memory_width(ins, mem_index):
    from capstone.arm64_const import ARM64_OP_REG
    mnemonic = ins.mnemonic.lower()
    if mnemonic in ("strb", "sturb", "stlrb", "ldrb", "ldurb", "ldarb", "ldrsb", "ldursb"):
        return 1
    if mnemonic in ("strh", "sturh", "stlrh", "ldrh", "ldurh", "ldarh", "ldrsh", "ldursh"):
        return 2
    if mnemonic in ("ldrsw", "ldursw"):
        return 4
    registers = [op for op in ins.operands[:mem_index] if op.type == ARM64_OP_REG]
    if mnemonic in ("stxr", "stlxr", "stxp", "stlxp"):
        registers = registers[1:]
    if mnemonic in ("stp", "stnp", "ldp", "ldnp", "stxp", "stlxp", "ldxp", "ldaxp"):
        widths = [_register_width(ins.reg_name(op.reg)) for op in registers[:2]]
        return sum(widths) if len(widths) == 2 and all(widths) else None
    return _register_width(ins.reg_name(registers[0].reg)) if registers else None


def _decode_window(text, start):
    try:
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
        from capstone.arm64_const import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG
    except ImportError as exc:
        raise RuntimeError("Capstone 5.0.6 is required for exact-main decoding") from exc
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    decoder.detail = True
    end = min(len(text), start + MAX_WINDOW_INSTRUCTIONS * 4)
    rows = []
    for ins in decoder.disasm(text[start:end], start):
        if ins.size != 4:
            break
        reads, writes = ins.regs_access()
        read_names = sorted({_canonical(ins.reg_name(x)) for x in reads} - {None})
        write_names = sorted({_canonical(ins.reg_name(x)) for x in writes} - {None})
        memories = []
        for index, op in enumerate(ins.operands):
            if op.type != ARM64_OP_MEM:
                continue
            base = _canonical(ins.reg_name(op.mem.base)) if op.mem.base else None
            offset = _canonical(ins.reg_name(op.mem.index)) if op.mem.index else None
            mnemonic = ins.mnemonic.lower()
            direction = "write" if mnemonic.startswith("st") else "read" if mnemonic.startswith("ld") else None
            memories.append({
                "base_register": base, "index_register": offset,
                "displacement": op.mem.disp, "access_size_bytes": _memory_width(ins, index),
                "direction": direction, "writeback": bool(getattr(ins, "writeback", False)),
            })

        definition, ops = None, ins.operands
        mnemonic = ins.mnemonic.lower()
        if (mnemonic == "adrp" and len(ops) == 2
                and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_IMM):
            definition = {"kind": "page", "dest": _canonical(ins.reg_name(ops[0].reg)),
                          "value": ops[1].imm}
        elif (mnemonic in ("add", "sub") and len(ops) == 3
              and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_REG
              and ops[2].type == ARM64_OP_IMM):
            shift = getattr(ops[2], "shift", None)
            shift_value = getattr(shift, "value", 0) if shift is not None else 0
            if shift_value == 0:
                definition = {"kind": mnemonic, "dest": _canonical(ins.reg_name(ops[0].reg)),
                              "source": _canonical(ins.reg_name(ops[1].reg)),
                              "immediate": ops[2].imm}
        elif (mnemonic == "mov" and len(ops) == 2
              and ops[0].type == ARM64_OP_REG and ops[1].type == ARM64_OP_REG):
            definition = {"kind": "move", "dest": _canonical(ins.reg_name(ops[0].reg)),
                          "source": _canonical(ins.reg_name(ops[1].reg))}
        control = (mnemonic in {"b", "bl", "br", "blr", "ret", "retaa", "retab",
                                "cbz", "cbnz", "tbz", "tbnz"} or mnemonic.startswith("b."))
        rows.append({
            "pc": hex(ins.address), "word_le": text[ins.address:ins.address + 4].hex(),
            "mnemonic": mnemonic, "operands": ins.op_str,
            "read_registers": read_names, "written_registers": write_names,
            "memory_operands": memories, "address_definition": definition,
            "control_transfer": control,
        })
        if control:
            break
    return rows


def inspect(nso):
    raw = bytes(nso)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256 mismatch")
    from .native_fileload_guard_state import inspect as inspect_guard_state
    from .nso_profile import segments
    guard = inspect_guard_state(raw)
    helper = guard["registration_helper_candidate"]["helper_observed"]
    cells = {"table_base_pointer": helper["table_base_pointer_cell"],
             "table_limit_pointer": helper["table_limit_pointer_cell"]}
    cell_facts = {}
    for label, expected_address in CELLS.items():
        fact = cells[label]
        relocations = fact.get("relocations")
        if (fact.get("address") != hex(expected_address) or fact.get("raw_u64") != "0x0"
                or fact.get("relocation_status") != "one_record"
                or not isinstance(relocations, list) or len(relocations) != 1):
            raise ValueError("Pinned FileLoad pointer-cell evidence changed: " + label)
        relocation = relocations[0]
        if (relocation.get("type_name") != "R_AARCH64_RELATIVE"
                or relocation.get("symbol_index") != 0
                or relocation.get("addend") != EXPECTED_RELOCATION_TARGET):
            raise ValueError("Pinned FileLoad pointer-cell relocation changed: " + label)
        cell_facts[label] = {
            "address": fact["address"], "region": fact["region"],
            "raw_u64_before_relocation": fact["raw_u64"],
            "relocation": relocation, "runtime_relocated_value_verified": False,
        }
    bss = guard["original_main_bss"]
    bss_start, bss_end = int(bss["start"], 16), int(bss["end_exclusive"], 16)
    rows = segments(raw)
    if len(rows) != 3 or rows[0][0] != 0:
        raise ValueError("Pinned NSO text segment layout changed")
    data_start = rows[-1][0]
    data_end = data_start + len(rows[-1][1])
    if data_end != bss_start or not data_start <= EXPECTED_RELOCATION_TARGET < data_end:
        raise ValueError("Registration-table relocation target left the original data segment")
    record_stride = helper.get("record_stride_bytes")
    if not isinstance(record_stride, int) or record_stride != 24:
        raise ValueError("Pinned registration record stride changed")
    candidate_record_end = EXPECTED_RELOCATION_TARGET + record_stride
    if candidate_record_end > bss_end:
        raise ValueError("Candidate first record exceeds the mapped data+BSS image")
    target_region = ("data_segment_tail_before_bss" if candidate_record_end > data_end
                     else "data")
    text = rows[0][1]
    candidates = []
    for pc in range(0, len(text) - 3, 4):
        word = struct.unpack_from("<I", text, pc)[0]
        if word & 0x9F000000 == 0x90000000:
            page, _register = decode_adrp_page(word, pc)
            if page == CELL_PAGE:
                candidates.append(pc)
    accesses, unresolved = {}, {}
    for pc in candidates:
        result = scan_address_window(_decode_window(text, pc))
        for row in result["accesses"]:
            accesses[(row["site"], row["cell"], row["direction"], row["address_source_site"])] = row
        for row in result["unresolved"]:
            unresolved[(row["site"], row["cell"], row["reason"], row["address_source_site"])] = row
    ordered_accesses = [accesses[k] for k in sorted(accesses)]
    ordered_unresolved = [unresolved[k] for k in sorted(unresolved)]
    reads = [row for row in ordered_accesses if row["direction"] == "read"]
    writes = [row for row in ordered_accesses if row["direction"] == "write"]
    if not {"0x2a4", "0x2b4"}.issubset({row["site"] for row in reads}):
        raise ValueError("Pinned registration pointer-cell reads were not reproduced")
    return {
        "status": "PINNED_FILELOAD_REGISTRATION_CELL_WRITER_SCAN_STATIC_ONLY",
        "original_main_sha256": digest, "original_main_bytes": len(raw),
        "pointer_cells": cell_facts, "initial_relocation_addends_equal": True,
        "relocation_target": {
            "address": hex(EXPECTED_RELOCATION_TARGET), "region": target_region,
            "data_segment_start": hex(data_start), "data_segment_end_exclusive": hex(data_end),
            "data_tail_bytes_before_bss": data_end - EXPECTED_RELOCATION_TARGET,
            "bss_start": bss["start"], "bss_end_exclusive": bss["end_exclusive"],
            "candidate_first_record_extent": {
                "start": hex(EXPECTED_RELOCATION_TARGET),
                "end_exclusive": hex(candidate_record_end),
                "stride_bytes": record_stride,
                "data_bytes": max(0, data_end - EXPECTED_RELOCATION_TARGET),
                "bss_bytes": max(0, candidate_record_end - data_end),
                "crosses_data_bss_boundary": candidate_record_end > data_end,
                "actual_store_invocation_verified": False,
            },
            "runtime_pointer_values_verified": False,
        },
        "direct_address_scan": {
            "page": hex(CELL_PAGE), "adrp_reference_count": len(candidates),
            "adrp_reference_sites": [hex(x) for x in candidates],
            "straight_line_window_instructions": MAX_WINDOW_INSTRUCTIONS,
            "access_count": len(ordered_accesses), "read_count": len(reads),
            "write_count": len(writes), "reads": reads, "writes": writes,
            "unresolved_access_count": len(ordered_unresolved),
            "unresolved_accesses": ordered_unresolved,
        },
        "scope": {
            "exact_main_sha256_guarded": True, "relocation_records_reproduced": True,
            "all_aligned_text_ADRP_words_scanned_for_target_page": True,
            "only_local_straight_line_ADRP_ADD_MOV_chains_followed": True,
            "branch_and_call_boundaries_stop_address_propagation": True,
            "literal_loads_and_non_ADRP_address_materialization_scanned": False,
            "indirect_pointer_aliases_scanned": False, "complete_pointer_cell_writer_census": False,
            "runtime_relocated_pointer_values_verified": False,
            "native_consumer_abi_verified": False, "ownership_lifecycle_verified": False,
            "callback_lock_async_rollback_unbind_destructor_verified": False,
            "archive_precedence_verified": False, "native_hook_added": False,
            "original_main_modified": False, "full_moddingapi": False,
            "ready_for_gameplay_test": False, "emulator_tested": False,
        },
    }
