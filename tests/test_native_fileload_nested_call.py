"""Synthetic and exact-main regressions for nested FileLoad call/branch evidence."""
import argparse
import json
import struct
from pathlib import Path
from portlib.native_cpk_graph import MAIN_SHA256
from portlib.native_fileload_nested_call import (
    BRANCH_SITES, CALLSITE, CALL_TARGET, CORRIDOR_END, CORRIDOR_START,
    MAX_FDE_TAIL_BYTES, analyze_corridor, analyze_nested_target,
    correlate_return_branch_partition, decode_conditional_edge, inspect,
)


def put_word(code, offset, word):
    struct.pack_into("<I", code, offset, word)


def encode_bl(site, target):
    delta = target - site
    if delta & 3:
        raise ValueError("Branch target must be word aligned")
    immediate = delta >> 2
    if not -(1 << 25) <= immediate < (1 << 25):
        raise ValueError("Branch target outside AArch64 BL range")
    return 0x94000000 | (immediate & 0x03FFFFFF)


def expect_reject(fn, label):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(label + " was accepted")


def synthetic_nested_target():
    code = bytearray(0x80)
    put_word(code, 0x00, encode_bl(0x00, 0x20))
    put_word(code, 0x20, 0xA9BF7BFD)
    put_word(code, 0x24, 0xAA0103E0)
    put_word(code, 0x28, encode_bl(0x28, 0x60))
    put_word(code, 0x2C, 0xAA1F03E0)
    put_word(code, 0x30, 0xA8C17BFD)
    put_word(code, 0x34, 0xD65F03C0)
    report = analyze_nested_target(code, 0x00, 0x20, 0x20, 0x40)
    assert report["callsite"]["branch_kind"] == "BL"
    assert report["callsite"]["target"] == "0x20"
    assert report["reachable_return_sites"] == ["0x34"]
    assert report["bounded_cfg"]["direct_calls_not_walked"] == [{"site": "0x28", "target": "0x60"}]
    assert report["control_flow_complete_within_bounded_tail"] is True
    assert len(report["stack_memory_operands"]) == 2
    assert {x["direction"] for x in report["stack_memory_operands"]} == {"read", "write"}
    x0 = report["architectural_x0_at_returns"][0]["trace"]["trace"]
    assert x0["reaching_definitions"][0]["site"] == "0x2c"
    assert x0["reaching_definitions"][0]["mnemonic"] == "mov"
    assert report["limits"]["native_consumer_abi_verified"] is False
    expect_reject(lambda: analyze_nested_target(code, 0x00, 0x24, 0x20, 0x40), "wrong BL target")
    expect_reject(lambda: analyze_nested_target(code, 0x01, 0x20, 0x20, 0x40), "unaligned callsite")
    expect_reject(lambda: analyze_nested_target(code, 0x00, 0x20, 0x24, 0x40), "target outside FDE")
    expect_reject(lambda: analyze_nested_target(
        bytearray(MAX_FDE_TAIL_BYTES + 0x40), 0x00, 0x20, 0x20,
        0x20 + MAX_FDE_TAIL_BYTES + 4), "oversized FDE tail")
    expect_reject(lambda: analyze_nested_target(code, 0x00, 0x20, 0x20, 0x84), "FDE outside text")


def synthetic_conditional_edges_and_join():
    code = bytearray(0x40)
    put_word(code, 0x10, 0x54000080)
    for offset in range(0x14, 0x30, 4):
        put_word(code, offset, 0xD503201F)
    edge = decode_conditional_edge(code, 0x10)
    assert (edge["mnemonic"], edge["predicate_kind"], edge["target"], edge["fallthrough"]) == (
        "b.eq", "NZCV_CONDITION", "0x20", "0x14")
    report = analyze_corridor(code, 0x10, 0x30, (0x10,))
    assert report["both_successors_traced"] is True
    assert "0x20" in report["conditional_edges"][0]["common_bounded_path_joins"]
    expect_reject(lambda: decode_conditional_edge(code, 0x14), "non-conditional instruction")
    expect_reject(lambda: decode_conditional_edge(code, 0x11), "unaligned branch site")
    outside = bytearray(0x40)
    put_word(outside, 0x10, 0x54000780)
    expect_reject(lambda: decode_conditional_edge(outside, 0x10), "target outside text")
    cbz = bytearray(0x40)
    put_word(cbz, 0x18, 0xB4000080)
    for offset in range(0x1C, 0x34, 4):
        put_word(cbz, offset, 0xD503201F)
    cbz_edge = decode_conditional_edge(cbz, 0x18)
    assert (cbz_edge["predicate_kind"], cbz_edge["predicate"], cbz_edge["target"]) == (
        "REGISTER_ZERO_TEST", "cbz", "0x28")


def _synthetic_x0_return(site, mnemonic, operands, kind):
    return {
        "ret_site": site,
        "architectural_x0_reaching_definitions": {
            "trace": {
                "status": "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW",
                "reaching_definitions": [{
                    "site": operands[0]["site"],
                    "mnemonic": mnemonic,
                    "operand_shape": operands[1],
                    "kind": kind,
                }],
            },
        },
    }


def synthetic_return_branch_partition():
    zero_operands = [
        {"site": "0x20c"},
        [
            {"kind": "register", "name": "x0"},
            {"kind": "register", "name": "xzr"},
        ],
    ]
    memory_operands = [
        {"site": "0x210"},
        [
            {"kind": "register", "name": "x0"},
            {"kind": "memory", "base": "x8", "index": None, "displacement": 40},
        ],
    ]
    outer = {
        "callsite": {"address": "0x100", "branch_kind": "BL", "target": "0x200"},
        "fde_coverage": {"start": "0x200", "end_exclusive": "0x220"},
        "control_flow_complete_within_bounded_tail": True,
        "reachable_return_sites": ["0x210", "0x214"],
        "architectural_x0_at_returns": [
            _synthetic_x0_return("0x210", "mov", zero_operands, "REGISTER_COPY"),
            _synthetic_x0_return("0x214", "ldr", memory_operands, "MEMORY_LOAD_DEFINITION"),
        ],
    }
    edges = [
        {
            "site": "0x104", "mnemonic": "cbz", "predicate_registers": ["x19"],
            "target": "0x120", "fallthrough": "0x108",
            "predicate_register_traces": {"x19": {"trace": {
                "status": "OPAQUE_CALL_BARRIER_REACHES_QUERY",
                "call_barrier_sites": ["0x102"],
            }}},
        },
        {
            "site": "0x108", "mnemonic": "cbz", "predicate_registers": ["x0"],
            "target": "0x130", "fallthrough": "0x10c",
            "predicate_register_traces": {"x0": {"trace": {
                "status": "OPAQUE_CALL_BARRIER_REACHES_QUERY",
                "call_barrier_sites": ["0x102"],
            }}},
        },
    ]
    report = correlate_return_branch_partition(outer, edges, expected_target=0x200)
    assert report["all_bounded_returns_partitioned"] is True
    assert report["first_guard"]["value_resolved"] is False
    assert report["first_guard"]["opaque_call_barriers"] == ["0x102"]
    assert report["return_paths"][0]["x0_value_class"] == "ARCHITECTURAL_ZERO_FROM_XZR"
    assert report["return_paths"][0]["cbz_x0_outcome"] == "TAKEN_TO_TARGET"
    assert report["return_paths"][0]["dispatch_fallthrough"] == "BLOCKED_BY_CBZ_X0_ON_THIS_RETURN"
    assert report["return_paths"][1]["x0_value_class"] == "MEMORY_LOADED_VALUE_UNKNOWN"
    assert report["return_paths"][1]["cbz_x0_outcome"] == "UNRESOLVED_ZERO_OR_NONZERO"
    assert "POSSIBLE_ONLY_IF_X19_NONZERO" in report["return_paths"][1]["dispatch_fallthrough"]

    bad_register = [dict(edges[0]), dict(edges[1])]
    bad_register[1]["predicate_registers"] = ["x1"]
    expect_reject(
        lambda: correlate_return_branch_partition(outer, bad_register, expected_target=0x200),
        "wrong second guard register",
    )
    bad_target = dict(outer)
    bad_target["callsite"] = dict(outer["callsite"], target="0x204")
    expect_reject(
        lambda: correlate_return_branch_partition(bad_target, edges, expected_target=0x200),
        "wrong outer BL target",
    )
    missing_return = dict(outer)
    missing_return["architectural_x0_at_returns"] = outer["architectural_x0_at_returns"][:1]
    expect_reject(
        lambda: correlate_return_branch_partition(missing_return, edges, expected_target=0x200),
        "missing return-site X0 row",
    )
    duplicate_return = dict(outer)
    duplicate_return["architectural_x0_at_returns"] = [
        outer["architectural_x0_at_returns"][0],
        dict(outer["architectural_x0_at_returns"][0]),
    ]
    expect_reject(
        lambda: correlate_return_branch_partition(duplicate_return, edges, expected_target=0x200),
        "duplicate return-site X0 row",
    )
    incomplete = dict(outer, control_flow_complete_within_bounded_tail=False)
    partial = correlate_return_branch_partition(incomplete, edges, expected_target=0x200)
    assert partial["all_bounded_returns_partitioned"] is False


def run(main, output):
    synthetic_nested_target()
    synthetic_conditional_edges_and_join()
    synthetic_return_branch_partition()
    raw = main.read_bytes()
    report = inspect(raw)
    assert report["original_main_sha256"] == MAIN_SHA256
    assert report["original_main_bytes"] == 27701509
    nested = report["nested_callee"]
    assert nested["callsite"]["address"] == hex(CALLSITE)
    assert nested["callsite"]["branch_kind"] == "BL"
    assert nested["callsite"]["target"] == hex(CALL_TARGET)
    assert nested["direct_B_BL_inbound"]
    assert nested["caller_fde"]["start"] == "0x116b82c"
    assert nested["caller_fde"]["end_exclusive"] == "0x116b874"
    assert nested["caller_fde"]["range_is_unwind_coverage_not_function_identity"] is True
    assert nested["callsite_cfi"]["status"] not in ("UNMAPPED", "AMBIGUOUS")
    assert nested["target_cfi"]["status"] not in ("UNMAPPED", "AMBIGUOUS")
    assert len(nested["return_site_cfi"]) == len(nested["reachable_return_sites"])
    callee_cfg = nested["bounded_cfg"]
    assert nested["fde_coverage"]["start"] == "0x12155a0"
    assert nested["fde_coverage"]["end_exclusive"] == "0x12155cc"
    assert nested["fde_coverage"]["tail_bytes"] == 44
    assert callee_cfg["reachable_decoded_words"] == 11
    assert callee_cfg["return_sites"] == ["0x12155c8"]
    assert callee_cfg["direct_calls_not_walked"] == []
    assert callee_cfg["indirect_terminators"] == []
    assert callee_cfg["out_of_window_or_unknown_edges"] == []
    assert [x["mnemonic"] for x in callee_cfg["decoded_reachable_instructions"]] == [
        "sub", "stp", "str", "stp", "stp", "stp", "stp", "stp", "stp", "add", "ret"
    ]
    assert len(nested["stack_memory_operands"]) == 8
    assert all(x["direction"] == "write" for x in nested["stack_memory_operands"])
    x0_return = nested["architectural_x0_at_returns"][0]["trace"]["trace"]
    assert x0_return["status"] == "REGISTER_REMAINS_UNKNOWN_FROM_BOUNDED_WINDOW_ENTRY"
    assert nested["callsite_cfi"]["cfa"]["offset"] == 16
    assert nested["target_cfi"]["cfa"]["offset"] == 0
    assert nested["return_site_cfi"][0]["cfa"]["offset"] == 192
    assert nested["nested_callsite_registers"]["x0"]["trace"]["reaching_definitions"][0]["site"] == "0x116b860"
    assert nested["nested_callsite_registers"]["x1"]["trace"]["status"] == "REGISTER_REMAINS_UNKNOWN_FROM_BOUNDED_WINDOW_ENTRY"
    assert nested["nested_callsite_registers"]["x8"]["trace"]["reaching_definitions"][0]["site"] == "0x116b848"
    assert set(nested["nested_callsite_registers"]) == {"x0", "x1", "x8"}
    assert len(report["dispatch_corridor"]["conditional_edges"]) == len(BRANCH_SITES)
    assert report["dispatch_corridor"]["window"]["window_start"] == hex(CORRIDOR_START)
    assert report["dispatch_corridor"]["window"]["window_end_exclusive"] == hex(CORRIDOR_END)
    corridor = report["dispatch_corridor"]
    assert corridor["fde_coverage"]["start"] == "0x116b390"
    assert corridor["fde_coverage"]["end_exclusive"] == "0x116b3f0"
    assert corridor["fde_coverage"]["range_is_unwind_coverage_not_function_identity"] is True
    assert corridor["window"]["reachable_decoded_words"] == 24
    assert corridor["window"]["return_sites"] == ["0x116b3dc"]
    assert corridor["window"]["indirect_terminators"] == ["0x116b3d0"]
    assert corridor["control_flow_complete_within_fde_tail"] is False
    assert corridor["window"]["out_of_window_or_unknown_edges"] == [
        {"from": "0x116b3ec", "kind": "unconditional", "target": "0x116d820"}
    ]
    assert set(corridor["dispatch_register_traces"]) == {"x2_at_br", "x8_at_ldr"}
    assert corridor["dispatch_register_traces"]["x2_at_br"]["register"] == "x2"
    assert corridor["dispatch_register_traces"]["x8_at_ldr"]["register"] == "x8"
    edges = corridor["conditional_edges"]
    assert [x["site"] for x in edges] == [hex(x) for x in BRANCH_SITES]
    assert [x["target"] for x in edges] == ["0x116b3d4", "0x116b3e0"]
    assert [x["word_le"] for x in edges] == ["130100b4", "400100b4"]
    assert [x["mnemonic"] for x in edges] == ["cbz", "cbz"]
    assert [x["predicate_registers"] for x in edges] == [["x19"], ["x0"]]
    assert [x["target_first_instruction"]["mnemonic"] for x in edges] == ["ldp", "mov"]
    assert edges[1]["fallthrough_first_instruction"]["mnemonic"] == "ldr"
    assert all(x["fallthrough"] == hex(int(x["site"], 16) + 4) for x in edges)
    assert all(x["predicate_register_traces"] for x in edges)
    assert [x["common_bounded_path_joins"] for x in edges] == [[], []]
    assert [x["predicate_register_traces"][r]["trace"]["status"]
            for x, r in zip(edges, ("x19", "x0"))] == [
        "OPAQUE_CALL_BARRIER_REACHES_QUERY", "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    ]
    assert all("0x116b3b0" in x["predicate_register_traces"][r]["trace"]["call_barrier_sites"]
               for x, r in zip(edges, ("x19", "x0")))
    assert corridor["dispatch_register_traces"]["x2_at_br"]["trace"]["reaching_definitions"][0]["site"] == "0x116b3c4"
    assert corridor["dispatch_register_traces"]["x8_at_ldr"]["trace"]["reaching_definitions"][0]["site"] == "0x116b3bc"
    assert all(not x["predicate_evaluated"] and not x["runtime_path_feasibility_resolved"] for x in edges)
    assert report["dispatch_corridor"]["both_successors_traced"] is True
    partition = report["call_return_branch_partition"]
    assert partition["outer_callsite"] == "0x116b3b0"
    assert partition["outer_call_target"] == "0x116b82c"
    assert partition["caller_return_address"] == "0x116b3b4"
    assert partition["first_guard"]["site"] == "0x116b3b4"
    assert partition["first_guard"]["predicate_register"] == "x19"
    assert partition["first_guard"]["value_resolved"] is False
    assert partition["first_guard"]["value_trace_status"] == "OPAQUE_CALL_BARRIER_REACHES_QUERY"
    assert partition["second_guard"]["site"] == "0x116b3b8"
    assert partition["second_guard"]["predicate_register"] == "x0"
    assert partition["second_guard"]["zero_target"] == "0x116b3e0"
    assert partition["second_guard"]["nonzero_fallthrough"] == "0x116b3bc"
    assert partition["all_bounded_returns_partitioned"] is True
    assert [x["return_site"] for x in partition["return_paths"]] == ["0x116b858", "0x116b870"]
    assert partition["return_paths"][0]["x0_value_class"] == "MEMORY_LOADED_VALUE_UNKNOWN"
    assert partition["return_paths"][0]["cbz_x0_outcome"] == "UNRESOLVED_ZERO_OR_NONZERO"
    assert partition["return_paths"][1]["x0_definition_site"] == "0x116b868"
    assert partition["return_paths"][1]["x0_value_class"] == "ARCHITECTURAL_ZERO_FROM_XZR"
    assert partition["return_paths"][1]["cbz_x0_outcome"] == "TAKEN_TO_TARGET"
    assert partition["return_paths"][1]["dispatch_fallthrough"] == "BLOCKED_BY_CBZ_X0_ON_THIS_RETURN"
    assert partition["native_consumer_abi_verified"] is False
    assert report["limits"]["native_consumer_abi_verified"] is False
    assert report["limits"]["ownership_lifecycle_verified"] is False
    assert report["limits"]["archive_precedence_verified"] is False
    assert report["limits"]["native_hook_added"] is False
    mutated = bytearray(raw)
    mutated[0] ^= 1
    expect_reject(lambda: inspect(bytes(mutated)), "mutated original main")
    output.mkdir(parents=True, exist_ok=True)
    (output / "native_fileload_nested_call.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PINNED_FILELOAD_NESTED_CALL_PASS",
          "nested_target", nested["call_target"],
          "nested_fde", nested["fde_coverage"]["start"], nested["fde_coverage"]["end_exclusive"],
          "nested_reachable", nested["bounded_cfg"]["reachable_decoded_words"],
          "nested_returns", len(nested["reachable_return_sites"]),
          "conditional_edges", len(edges),
          "joins", sum(len(x["common_bounded_path_joins"]) for x in edges),
          "outer_zero_return", partition["return_paths"][1]["return_site"],
          "cbz_x0", partition["return_paths"][1]["cbz_x0_outcome"],
          "memory_return", partition["return_paths"][0]["return_site"],
          "NO_FUNCTION_ID_NO_ABI_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.main, args.output)
