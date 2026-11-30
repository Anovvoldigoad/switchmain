"""Read-only proof of a FileLoad atomic-decrement/indirect-dispatch candidate."""
import hashlib
import json

from .native_cpk_graph import MAIN_SHA256
from .native_fileload_call_barrier_targets import decode_callsite, map_fde_coverage
from .native_fileload_call_target import analyze_bounded_callee
from .native_fileload_unwind import discover_metadata
from .nso_profile import segments

MAIN_BYTES = 27701509
CALLSITE = 0xCD6694
CALL_TARGET = 0xD53ED8
CALL_WORD_LE = "11f60194"
CALL_WORD_SHA256 = "5e59d6ca7cc0e14bce1644370796123eb3324a4212d687461cfe0e11f1e1a520"
FDE_START = 0xD53ED8
FDE_END = 0xD53F08
FDE_SHA256 = "7d54e05699d0d55da1bfe502bca73f1876345710569e1e814f672c0d96fefb1c"
PARENT_FRAGMENT_GIT_BLOB_SHA1 = "36af14336dba9806f13c46fc3b13b17fd6ba51cb"
PARENT_REPORT_SHA256 = "600ae393b07ee547b95bb5a38e4ced81d6e954e217a05b9d330029798305bf8e"
PARENT_RUN_ID = 46216566565
PARENT_JOB_ID = 141201927092
PARENT_ARTIFACT_ID = 15291739745
RELEASE_BYTES = FDE_END - FDE_START

EXPECTED_INSTRUCTIONS = (
    ("0xd53ed8", "09200091", "add", "x9, x0, #8"),
    ("0xd53edc", "28fd5f88", "ldaxr", "w8, [x9]"),
    ("0xd53ee0", "0a050051", "sub", "w10, w8, #1"),
    ("0xd53ee4", "2afd0b88", "stlxr", "w11, w10, [x9]"),
    ("0xd53ee8", "abffff35", "cbnz", "w11, #0xd53edc"),
    ("0xd53eec", "c00000b4", "cbz", "x0, #0xd53f04"),
    ("0xd53ef0", "1f050071", "cmp", "w8, #1"),
    ("0xd53ef4", "81000054", "b.ne", "#0xd53f04"),
    ("0xd53ef8", "080040f9", "ldr", "x8, [x0]"),
    ("0xd53efc", "010540f9", "ldr", "x1, [x8, #8]"),
    ("0xd53f00", "20001fd6", "br", "x1"),
    ("0xd53f04", "c0035fd6", "ret", ""),
)
EXPECTED_MEMORY_SIGNATURE = (
    ("0xd53edc", "x9", 0, 4, "read"),
    ("0xd53ee4", "x9", 0, 4, "write"),
    ("0xd53ef8", "x0", 0, 8, "read"),
    ("0xd53efc", "x8", 8, 8, "read"),
)


def _sha256(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def _git_blob_sha1(data):
    raw = bytes(data)
    return hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()


def validate_instruction_window(text, start=CALL_TARGET):
    if not isinstance(text, (bytes, bytearray, memoryview)):
        raise ValueError("Instruction window must be bytes-like")
    if type(start) is not int or start != CALL_TARGET or (start & 3):
        raise ValueError("Instruction window must start at the pinned aligned target")
    raw = bytes(text)
    if len(raw) != RELEASE_BYTES:
        raise ValueError("Instruction window length differs from the pinned FDE tail")
    actual = tuple(raw[i * 4:(i + 1) * 4].hex() for i in range(len(EXPECTED_INSTRUCTIONS)))
    expected = tuple(row[1] for row in EXPECTED_INSTRUCTIONS)
    if actual != expected:
        raise ValueError("Atomic-release instruction bytes differ from pinned evidence")
    return {"start": hex(start), "end_exclusive": hex(start + len(raw)),
            "bytes": len(raw), "sha256": _sha256(raw), "instruction_words": list(actual)}


def validate_parent_fragment(fragment_bytes):
    raw = bytes(fragment_bytes)
    if len(raw) != 4992 or _git_blob_sha1(raw) != PARENT_FRAGMENT_GIT_BLOB_SHA1:
        raise ValueError("Parent evidence fragment size/SHA256 mismatch")
    try:
        fragment = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Parent evidence fragment is not valid UTF-8 JSON") from exc
    provenance = fragment.get("provenance", {})
    expected_provenance = {
        "source_commit": "c9042ac17769bccd3339e6126ceadaa06b43f8af",
        "source_run_id": PARENT_RUN_ID, "source_job_id": PARENT_JOB_ID,
        "source_artifact_id": PARENT_ARTIFACT_ID, "source_report_bytes": 976851,
        "source_report_sha256": PARENT_REPORT_SHA256,
        "source_main_bytes": MAIN_BYTES, "source_main_sha256": MAIN_SHA256,
    }
    for key, expected in expected_provenance.items():
        if provenance.get(key) != expected:
            raise ValueError("Parent evidence provenance mismatch: " + key)
    callsite = fragment.get("callsite", {})
    if any((
        callsite.get("site") != hex(CALLSITE), callsite.get("kind") != "call",
        callsite.get("target") != hex(CALL_TARGET), callsite.get("word_le") != CALL_WORD_LE,
        callsite.get("word_sha256") != CALL_WORD_SHA256, callsite.get("observations") != 4,
        callsite.get("caller_address_state_variant_count") != 2,
        callsite.get("callsite_reachability_verified") is not False,
    )):
        raise ValueError("Parent callsite fragment does not match the pinned BL witness")
    caller_x0 = callsite.get("caller_x0", {})
    if any((
        caller_x0.get("status") != "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW",
        caller_x0.get("definition_site") != "0xcd6688", caller_x0.get("word_le") != "207976f8",
        caller_x0.get("instruction") != "ldr x0, [x9, x22, lsl #3]",
        caller_x0.get("memory_base") != "x9", caller_x0.get("memory_index") != "x22",
        caller_x0.get("memory_scale") != 8, caller_x0.get("runtime_value_verified") is not False,
        caller_x0.get("window_cfg_complete") is not False,
    )):
        raise ValueError("Parent X0 reaching-definition fragment changed")
    callee = fragment.get("callee", {})
    fde = callee.get("fde_coverage", {})
    expected_rows = [
        {"pc": pc, "word_le": word, "mnemonic": mnemonic, "operands": operands}
        for pc, word, mnemonic, operands in EXPECTED_INSTRUCTIONS
    ]
    if any((
        fde.get("start") != hex(FDE_START), fde.get("end_exclusive") != hex(FDE_END),
        fde.get("fde_sha256") != FDE_SHA256,
        fde.get("function_identity_or_extent_verified") is not False,
        callee.get("reachable_words") != len(EXPECTED_INSTRUCTIONS),
        callee.get("return_sites") != [hex(FDE_END - 4)],
        callee.get("indirect_terminators") != [hex(FDE_END - 8)],
        callee.get("direct_calls_not_walked") != [], callee.get("stack_memory_ops") != 0,
        callee.get("control_flow_complete_within_bounded_tail") is not False,
        callee.get("instruction_words") != expected_rows,
    )):
        raise ValueError("Parent bounded-callee fragment changed")
    if not isinstance(fragment.get("limits"), dict) or any(
        value is not False for value in fragment["limits"].values()
    ):
        raise ValueError("Parent fragment must retain all unresolved safety limits")
    return fragment


def inspect(main_bytes, parent_fragment_bytes):
    main = bytes(main_bytes)
    digest = _sha256(main)
    if len(main) != MAIN_BYTES or digest != MAIN_SHA256:
        raise ValueError("Original Switch v1.70 main SHA256/size mismatch")
    parent = validate_parent_fragment(parent_fragment_bytes)
    image_segments = segments(main)
    if len(image_segments) != 3 or image_segments[0][0] != 0:
        raise ValueError("Pinned NSO text-segment layout changed")
    text = image_segments[0][1]
    if CALL_TARGET + RELEASE_BYTES > len(text):
        raise ValueError("Pinned callee leaves the decompressed text segment")
    decoded_call = decode_callsite(text, CALLSITE, "call", CALL_TARGET)
    if decoded_call["word_le"] != CALL_WORD_LE or decoded_call["word_sha256"] != CALL_WORD_SHA256:
        raise ValueError("Pinned FileLoad callsite bytes changed")
    metadata = discover_metadata(image_segments)
    if metadata.get("selected") is None:
        raise ValueError("Original main has no unique selected CFI metadata source")
    mapping = map_fde_coverage(CALL_TARGET, metadata["fde_records"])
    if mapping["status"] != "UNIQUE_FDE_COVERAGE":
        raise ValueError("Atomic-release target has no unique unwind-coverage record")
    fde = mapping["fde"]
    if fde["start"] != FDE_START or fde["end"] != FDE_END or fde["fde_sha256"] != FDE_SHA256:
        raise ValueError("Pinned target unwind-coverage bytes changed")
    analysis = analyze_bounded_callee(text, CALLSITE, CALL_TARGET, fde["start"], fde["end"])
    decoded_rows = analysis["bounded_cfg"]["decoded_reachable_instructions"]
    actual = tuple((r["pc"], r["word_le"], r["mnemonic"], r["operands"]) for r in decoded_rows)
    if actual != EXPECTED_INSTRUCTIONS:
        raise ValueError("Capstone CFG decode differs from the pinned instruction witness")
    if analysis["reachable_return_sites"] != [hex(FDE_END - 4)]:
        raise ValueError("Pinned bounded return-site inventory changed")
    if analysis["bounded_cfg"]["indirect_terminators"] != [hex(FDE_END - 8)]:
        raise ValueError("Pinned indirect-dispatch terminator changed")
    if analysis["bounded_cfg"]["direct_calls_not_walked"] != [] or analysis["stack_memory_operands"]:
        raise ValueError("Unexpected nested call or stack-relative memory operand appeared")
    memory_signature = tuple(
        (r["pc"], r["base_register"], r["displacement"], r["access_size_bytes"], r["direction"])
        for r in analysis["memory_operands"]
    )
    if memory_signature != EXPECTED_MEMORY_SIGNATURE:
        raise ValueError("Pinned atomic/dispatch memory operand layout changed")
    inbound = [r for r in analysis["direct_B_BL_inbound"]
               if r.get("site") == hex(CALLSITE) and r.get("target") == hex(CALL_TARGET)]
    if len(inbound) != 1:
        raise ValueError("Exact main no longer contains the expected direct inbound BL")
    writes = analysis["register_write_sites"]
    return {
        "status": "PINNED_FILELOAD_ATOMIC_RELEASE_CANDIDATE_STATIC_ONLY",
        "original_main_sha256": digest, "original_main_bytes": len(main),
        "text_sha256": _sha256(text),
        "callsite": {
            "address": hex(CALLSITE), "word_le": decoded_call["word_le"],
            "word_sha256": decoded_call["word_sha256"], "target": hex(CALL_TARGET),
            "parent_observations": parent["callsite"]["observations"],
            "parent_state_variants": parent["callsite"]["caller_address_state_variant_count"],
            "callsite_reachability_verified": False,
            "caller_x0": parent["callsite"]["caller_x0"],
            "direct_inbound_byte_witness_count": len(inbound),
        },
        "callee": {
            "target": hex(CALL_TARGET), "fde_coverage": mapping["fde_coverage"],
            "fde_range_is_function_identity": False, "reachable_instruction_count": len(decoded_rows),
            "instruction_window_sha256": _sha256(text[CALL_TARGET:CALL_TARGET + RELEASE_BYTES]),
            "instruction_words": [
                {"pc": pc, "word_le": word, "mnemonic": mnemonic, "operands": operands}
                for pc, word, mnemonic, operands in EXPECTED_INSTRUCTIONS
            ],
            "memory_operands": analysis["memory_operands"],
            "stack_memory_operands": analysis["stack_memory_operands"],
            "register_write_sites": writes, "x19_write_sites_in_bounded_cfg": writes.get("x19", []),
            "x19_nonwrite_is_not_a_preservation_proof": True,
            "return_sites": analysis["reachable_return_sites"],
            "indirect_terminators": analysis["bounded_cfg"]["indirect_terminators"],
            "direct_calls_not_walked": analysis["bounded_cfg"]["direct_calls_not_walked"],
            "control_flow_complete_within_bounded_tail": False,
        },
        "atomic_decrement_candidate": {
            "base_register": "x0", "object_relative_offset": 8, "access_width_bytes": 4,
            "address_materialization": "0xd53ed8 ADD X9, X0, #8",
            "exclusive_load": "0xd53edc LDAXR W8, [X9]",
            "decrement": "0xd53ee0 SUB W10, W8, #1",
            "exclusive_store": "0xd53ee4 STLXR W11, W10, [X9]",
            "retry": {"site": "0xd53ee8", "condition": "W11 != 0", "target": "0xd53edc"},
            "old_value_register": "W8", "new_value_register": "W10", "store_status_register": "W11",
        },
        "conditional_dispatch_candidate": {
            "condition": "W8 == 1 after successful exclusive store",
            "compare": "0xd53ef0 CMP W8, #1", "skip_dispatch": "0xd53ef4 B.NE 0xd53f04",
            "pointer_load_0": "0xd53ef8 LDR X8, [X0]",
            "pointer_load_1": "0xd53efc LDR X1, [X8, #8]",
            "indirect_branch": "0xd53f00 BR X1", "branch_target_resolved": False,
            "return": "0xd53f04 RET",
        },
        "null_pointer_note": {
            "cbz_x0_site": "0xd53eec", "cbz_occurs_after_exclusive_load_and_store": True,
            "entry_null_safety_verified": False,
        },
        "interpretation": {
            "observed_pattern": "32-bit exclusive decrement at X0+8 followed by conditional indirect dispatch when the loaded pre-decrement W8 equals one",
            "semantic_hypothesis": "release-like/refcount-finalization candidate",
            "semantic_identity_verified": False, "object_type_verified": False,
            "destructor_identity_verified": False,
        },
        "parent_evidence": {
            "source_commit": parent["provenance"]["source_commit"],
            "source_run_id": parent["provenance"]["source_run_id"],
            "source_job_id": parent["provenance"]["source_job_id"],
            "source_artifact_id": parent["provenance"]["source_artifact_id"],
            "source_report_sha256": parent["provenance"]["source_report_sha256"],
            "source_fragment_git_blob_sha1": PARENT_FRAGMENT_GIT_BLOB_SHA1,
        },
        "limits": {
            "callsite_reachability_verified": False, "function_identity_or_extent_verified": False,
            "runtime_register_values_verified": False, "object_type_verified": False,
            "native_consumer_abi_verified": False, "ownership_lifecycle_verified": False,
            "destructor_identity_verified": False, "callback_identity_or_invocation_verified": False,
            "lock_unlock_semantics_verified": False, "async_completion_verified": False,
            "rollback_unbind_destructor_verified": False, "archive_precedence_verified": False,
            "emulated_arm64_fragment_test": False, "uzuy_runtime_tested": False,
            "gameplay_tested": False, "native_hook_added": False, "full_moddingapi": False,
            "ready_for_gameplay_test": False, "emulator_tested": False,
        },
    }
