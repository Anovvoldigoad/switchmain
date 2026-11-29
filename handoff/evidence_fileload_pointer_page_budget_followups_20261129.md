# FileLoad pointer-page state-budget edge follow-ups — 2026-11-29

**State at implementation:** IMPLEMENTED_PENDING_CI. The analyzer consumes only the pinned Switch v1.70 original main and remains static evidence, not a runtime consumer or ABI proof.

## Research-first source pins and corrections

- [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), tag `502c38d3ee832509f9ee3951b7d3339826538fec`; current upstream main `276116ebf5ba398a867793cb02ee6c33c0927645`. `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`. Release notes add Switch Projectiles Target.
- [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current upstream main `6f780cb6814f07e03c16b3e78d97dde4e4368983`. `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525`, `SkillEditorModel.cs` blob `e165471682e4a7aed91094ef07f92df271f31639`.
- [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`; `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`, parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6`. Cases 27/28 (Start/Stop Deflect) predate 2.1.2.1; case 29 (TakeOverEnemyProjectiles) is the 2.1.2.1 delta. Its Windows x64 mutex/time/object assumptions are not Switch ABI and were not transplanted.
- [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`: `cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, `utf.py` blob `d1662d140a48cae37a6696213ee441aed4076edb`. It parses a CPK chunk header, the 0x800-byte CPK @UTF header area, and TOC/ITOC @UTF metadata. Format reference only.
- [REA binary diagnostics](https://github.com/Black-Star-Pen/REA/blob/0386efd1e1dfa41af41f804a6be56c6f5b7615d4/docs/binary-diagnostics.md), commit `0386efd1e1dfa41af41f804a6be56c6f5b7615d4`, blob `1e6ce267a1f6e46e5ff22901c2ae37a216858f1a`. Its current verified binary-layout profile is Linux x64 / ELF64 x86-64, not an AArch64 runtime tracer.
- Pinned original main Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

## Exact input geometry and prior evidence

The candidate table is BSS `[0x4371800,0x4371A00)`: 0x200 bytes, 64 slots, 8-byte stride. Earlier exact-main evidence verified two 512-byte writer sweeps, 32 direct writes, two direct reads and nine indexed-read candidates, but not a complete writer/alias census.

Three pointer-page references to page `0x2143000` exhausted the existing 256-state budget:
- ADRP `0xab42e8`; stateful window `0xab42ec`, SHA-256 `edd41e270f5bdae308937e45232619296a05ab7fa11e0381eccd806e63f83e63`.
- ADRP `0xc14000`; stateful window `0xc14004`, SHA-256 `43a163c48cb9f2fcb95c6db2ce4a8aba5a4f0fe3ea1dbae3485040119e808606`.
- ADRP `0xcd6574`; stateful window `0xcd6578`, SHA-256 `e303c54e2707bbff4d0bd87455e892ab04f10183b1f9ee85df43435643355db2`.

Those three bounded windows retained 37 out-of-window edge-state rows: 13 from `0xab42e8` to `0xab43ec`; 11 from `0xc14000` to `0xc14128` / `0xc142a0`; 13 from `0xcd6574` to `0xcd66a0` / `0xcd6684`. Their initial windows showed no direct table accesses or memory-loaded aliases.

## Implemented follow-up

`_summarize_pointer_page_budget_edge_followups` deduplicates by exact target + register-state provenance + branch path, retains all parent-edge lineage, and traces one additional 0x100-byte stateful window per selected seed. Bounds remain 256 states/window and 64 seeds. Calls remain barriers; no call targets or function extents are inferred. The prior failed global 1,024-state retry is not repeated. Incomplete parents remain incomplete even if every child window completes.

Synthetic positive/negative/boundary regressions cover a direct write witness, duplicate lineage, missing and unaligned targets, seed-budget truncation, malformed register state and invalid seed budget.

## Falsifiable hypothesis and safety boundary

The 37 edge-state windows may reveal direct table accesses or static pointer-cell aliases beyond the original 0x100-byte windows. If no access appears, or if calls/out-of-window edges/state budgets remain, those are reported without an exhaustive-path claim. A complete selected child-window set cannot resolve the three incomplete parent loops or establish a complete writer census.

No runtime hook, native consumer ABI, ownership/lifetime, callback, lock/unlock, async teardown, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay proof. All three release flags remain false.
