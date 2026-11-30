"""Synthetic falsifiers plus exact-main AAPCS64 guard-import supplement."""
import argparse
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from portlib.native_cpk_graph import MAIN_SHA256
from portlib.fileload_aapcs64_contract import EXPECTED_IMPORTS, _validate_profile, load_profile, summarize, inspect


def synthetic_import_report():
    imports = {}
    for role, expected in EXPECTED_IMPORTS.items():
        imports[role] = {
            "callsite": expected["callsite"], "callsite_kind": "BL",
            "plt": expected["plt"], "plt_words_le": list(expected["plt_words_le"]),
            "got_slot": expected["got_slot"],
            "relocation": {"slot": expected["got_slot"], "type_name": "R_AARCH64_JUMP_SLOT"},
            "symbol": {"name": expected["symbol"]},
            "resolution": "DYNAMIC_SYMBOL_NAME_RESOLVED",
            "plt_add_and_ldr_address_agree": True, "branches_through_x17": True,
        }
    return {"original_main_sha256": MAIN_SHA256, "imports": imports}


def synthetic_dispatch_report():
    nested = [
        {"site":"0x116b7e0","target":"0x12f3690","preserved":False,"reason":"NO_REACHABLE_RETURN","unknown_memory_write_count":0},
        {"site":"0x116b810","target":"0x290","preserved":False,"reason":"UNKNOWN_MEMORY_ALIAS_STORE","unknown_memory_write_count":3,
         "unknown_memory_writes_while_saved":[{"pc":"0x2e8","base_register":"x9"},{"pc":"0x304","base_register":"x9"},{"pc":"0x308","base_register":"x9"}]},
        {"site":"0x116b818","target":"0x12f36a0","preserved":False,"reason":"NO_REACHABLE_RETURN","unknown_memory_write_count":0},
    ]
    return {
        "original_main_sha256": MAIN_SHA256,
        "x19_preservation_summary":{"required":3,"proven":2,"unresolved":1,"complete":False},
        "direct_call_x19_preservation":[
            {"call_site":"0x116b39c","target":"0x116b7b0","proof":{"preserved":False,"stack_restore_analysis":{
                "local_restore_on_all_returns":True,"nested_call_stack_effects_proven":False,"nested_call_proofs":nested}}},
            {"call_site":"0x116b3a4","target":"0x116d380","proof":{"preserved":True}},
            {"call_site":"0x116b3b0","target":"0x116b82c","proof":{"preserved":True}},
        ],
        "second_callee_x20_preservation":{"preserved":True},
        "argument_sources":{"indirect_branch_x1":{"source_proven":False}},
        "limits":{"native_consumer_abi_verified":False},
    }


class Aapcs64GuardContractTests(unittest.TestCase):
    def setUp(self):
        self.imports=synthetic_import_report()
        self.dispatch=synthetic_dispatch_report()
        self.profile=load_profile()

    def test_source_pin_and_register_boundaries(self):
        p=_validate_profile(self.profile)
        self.assertEqual(p["source_commit"],"9f9e067e6c6a5d3c5c8326756500cdbd940b8ff7")
        self.assertEqual(p["source_blob_sha1"],"ab395cd999a2708b32cdcf69a743eae0db2a5b7e")
        self.assertEqual(p["callee_saved_x_registers"],list(range(19,30)))
        self.assertNotIn(18,p["callee_saved_x_registers"])
        self.assertNotIn(30,p["callee_saved_x_registers"])
        self.assertTrue(p["callee_saved_sp"] and p["x19_64bit_preserved"])

    def test_positive_conditional_classification_keeps_helper_unresolved(self):
        r=summarize(self.imports,self.dispatch,self.profile)
        self.assertEqual(r["status"],"CONDITIONAL_AAPCS64_CALLEE_SAVED_CONTRACT_ONLY")
        self.assertEqual([x["symbol"] for x in r["conditional_imports"]],["__cxa_guard_acquire","__cxa_guard_release"])
        self.assertTrue(all(x["x19_preserved_if_aapcs64_conforming"] and not x["runtime_binding_verified"] and not x["implementation_body_verified"] for x in r["conditional_imports"]))
        c=r["dispatch_context"]
        self.assertEqual(c["x19_machine_code_summary"],{"required":3,"proven":2,"unresolved":1,"complete":False})
        self.assertEqual(c["remaining_unresolved_call"]["target"],"0x290")
        self.assertEqual(c["remaining_unresolved_call"]["unknown_memory_write_count"],3)
        self.assertFalse(c["x1_from_helper_entry_x0_proven"])
        self.assertFalse(r["limits"]["native_consumer_abi_verified"])

    def test_wrong_guard_symbol_rejected(self):
        b=copy.deepcopy(self.imports); b["imports"]["fileload_nested_import_0x116b7e0"]["symbol"]["name"]="pthread_mutex_lock"
        with self.assertRaisesRegex(ValueError,"symbol name changed"): summarize(b,self.dispatch,self.profile)

    def test_wrong_relocation_type_rejected(self):
        b=copy.deepcopy(self.imports); b["imports"]["fileload_nested_import_0x116b818"]["relocation"]["type_name"]="R_AARCH64_RELATIVE"
        with self.assertRaisesRegex(ValueError,"relocation type changed"): summarize(b,self.dispatch,self.profile)

    def test_wrong_got_slot_or_plt_rejected(self):
        for k,v in (("got_slot","0x2141ef0"),("plt","0x12f3694")):
            b=copy.deepcopy(self.imports); b["imports"]["fileload_nested_import_0x116b7e0"][k]=v
            with self.subTest(key=k),self.assertRaises(ValueError): summarize(b,self.dispatch,self.profile)

    def test_changed_plt_bytes_rejected(self):
        b=copy.deepcopy(self.imports); b["imports"]["fileload_nested_import_0x116b818"]["plt_words_le"][1]="118247f8"
        with self.assertRaisesRegex(ValueError,"PLT bytes changed"): summarize(b,self.dispatch,self.profile)

    def test_missing_import_rejected(self):
        b=copy.deepcopy(self.imports); del b["imports"]["fileload_nested_import_0x116b7e0"]
        with self.assertRaisesRegex(ValueError,"Missing pinned guard import"): summarize(b,self.dispatch,self.profile)

    def test_runtime_unresolved_import_rejected(self):
        b=copy.deepcopy(self.imports); b["imports"]["fileload_nested_import_0x116b7e0"]["resolution"]="NO_DYNAMIC_RELOCATION_FOUND"
        with self.assertRaisesRegex(ValueError,"not relocation-resolved"): summarize(b,self.dispatch,self.profile)

    def test_nested_call_target_mismatch_rejected(self):
        b=copy.deepcopy(self.dispatch); b["direct_call_x19_preservation"][0]["proof"]["stack_restore_analysis"]["nested_call_proofs"][0]["target"]="0x12f3694"
        with self.assertRaisesRegex(ValueError,"nested-call witness changed"): summarize(self.imports,b,self.profile)

    def test_helper_alias_barrier_cannot_be_dropped(self):
        b=copy.deepcopy(self.dispatch); b["direct_call_x19_preservation"][0]["proof"]["stack_restore_analysis"]["nested_call_proofs"][1]["unknown_memory_write_count"]=0
        with self.assertRaisesRegex(ValueError,"alias barrier changed"): summarize(self.imports,b,self.profile)

    def test_x19_or_x1_cannot_be_promoted(self):
        b=copy.deepcopy(self.dispatch); b["x19_preservation_summary"]["complete"]=True
        with self.assertRaisesRegex(ValueError,"X19 baseline changed"): summarize(self.imports,b,self.profile)
        b=copy.deepcopy(self.dispatch); b["argument_sources"]["indirect_branch_x1"]["source_proven"]=True
        with self.assertRaisesRegex(ValueError,"X1 provenance was promoted"): summarize(self.imports,b,self.profile)

    def test_modified_contract_excerpt_rejected(self):
        b=copy.deepcopy(self.profile); b["register_contract_excerpt"]+=" changed"
        with self.assertRaisesRegex(ValueError,"excerpt hash mismatch"): _validate_profile(b)


def run_exact_main(main_path, output_path):
    report=inspect(main_path.read_bytes())
    assert report["original_main_sha256"]==MAIN_SHA256
    assert len(report["conditional_imports"])==2
    assert report["dispatch_context"]["x19_machine_code_summary"]["unresolved"]==1
    assert report["dispatch_context"]["remaining_unresolved_call"]["target"]=="0x290"
    assert report["dispatch_context"]["x1_from_helper_entry_x0_proven"] is False
    assert all(not row["runtime_binding_verified"] for row in report["conditional_imports"])
    output_path.mkdir(parents=True,exist_ok=True)
    (output_path/"fileload_aapcs64_contract.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print("FILELOAD_AAPCS64_GUARD_CONTRACT_PASS conditional_imports=2 x19_machine_code_proven=2 helper_0x290_unresolved=3 x19_complete=false x1_entry_x0=false NO_RUNTIME_BINDING_NO_CONSUMER_ABI_NO_UZUY")


def main():
    p=argparse.ArgumentParser(); p.add_argument("--main",required=True,type=Path); p.add_argument("--output",required=True,type=Path); a=p.parse_args()
    suite=unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful(): raise SystemExit(1)
    run_exact_main(a.main,a.output)


if __name__=="__main__":
    main()
