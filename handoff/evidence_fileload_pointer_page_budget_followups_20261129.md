# FileLoad pointer-page state-budget edge follow-ups — 2026-11-29

**State:** VERIFIED_STATIC_CI_ONLY. Code head `93cb4efe8185d1d526d8c07d8f3f8d5540be24b0` passed exact-main CI run `46212118154` / job `141187929661`; this is static evidence, not a runtime consumer or ABI proof. The analyzer consumes only the pinned Switch v1.70 original main and remains static evidence, not a runtime consumer or ABI proof.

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


## Exact-main CI and results (verified)

The first implementation run `46211460964` / job `141185920698` failed only because the new assertion required every edge seed to have at least one non-zero meaningful register. Authentic edge states include XZR-only/zero-meaningful-register seeds. Raw log was inspected; commit `e0b1c786165790dbb3479377adb9f01ba6863e19` changed the assertion to match the analyzer's explicit `register_state_propagated` contract and added an XZR-only regression.

- Follow-up run [46211789392](https://github.com/Anovvoldigoad/switchmain/actions/runs/46211789392), job `141186917700`, completed SUCCESS; raw log inspected. Artifact `15289478806`, ZIP SHA-256 `01d5a3bed1c03472e84f95861e09bb6397180f454f07a622fb6bff569fb3cb5a`, report SHA-256 `650a562cd7aaf0d3150886e75ab4447c7f74f9aab77062fd1cbfcc6860e734cf`.
- Caller-state commit `93cb4efe8185d1d526d8c07d8f3f8d5540be24b0` adds callsite address-state snapshots to call barriers (pre-call state only; no callee propagation). Run [46212118154](https://github.com/Anovvoldigoad/switchmain/actions/runs/46212118154), job `141187929661`, completed SUCCESS; raw log inspected. Artifact `15290381538`, ZIP SHA-256 `f03d2be3c6efbad37a88014ad7d60bc6d0d7f8d4ea0ee23fcf14a7a3eae3d8b6`, report SHA-256 `ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836`. Analyzer SHA-256 `d23e399f2ee4ee4db5a52da2794554f99cf20f2f9bd9a5f411cf8e4a5dc704b9`; test SHA-256 `30ce72a3ff8dbadb70bb3b5b9fe16a770c548365986b9c37b37ac4308b45f91a`; workflow SHA-256 `925946bea1aad491581e2d4807ea995372d135ba636715ad2986e5e57c0cd6b2`; pinned main SHA-256 unchanged.

Measured result: all 37 follow-up windows complete; 0 direct table reads, 0 direct writes, 0 indexed table accesses, 0 memory-loaded aliases and 0 ambiguous pointer loads. The parent state-budget slices remain incomplete (3). The child windows produce 33 call barriers and 399 outgoing edges, deduplicated to 43 target/state/path signatures across seven target PCs. Callsite groups: 10 calls `0xc1413c -> 0xc16e88`, 10 `0xc1415c -> 0x12f37d0`, 4 `0xcd6694 -> 0xd53ed8`, and 9 unresolved indirect calls at `0xcd66b8`.

Caller snapshots retain only address provenance and instruction register read/write names. They do not recover scalar values or stack arguments and are not an ABI map. Across the 33 callsites, tracked registers are `x2,x9,x22,x23,x25,x27,xzr`; no tracked address points into the table range or any of the 214 static pointer cells. The five static pointer cells in page `0x2143000` have values `0x43715d0`, `0x4371d60`, `0x43715e8`, `0x43713c0`, and `0x4371450`, none inside `[0x4371800,0x4371A00)`.

The third-hop slice itself passed run [46207328855](https://github.com/Anovvoldigoad/switchmain/actions/runs/46207328855), job `141172912168`, raw log inspected; artifact `15287884328`, ZIP SHA-256 `4e376fb92ace217c3750c51d710e16d44211ef46d1a4002de2746b387cfbdaaa`, report SHA-256 `98bb51924f9ab01ab4b229414763edada92db1874c9750140ae77a9f502c81a0`. Six windows completed with zero table reads/writes/indexed accesses, two call barriers, one next edge and one incomplete parent.

## Remaining blockers and next falsifiable work

The 399 outgoing edges are concentrated at `0xc1427c` (210), `0xc14268` (60), `0xc14228` (60), `0xc14254` (30), `0xc1425c` (30), `0xcd6678` (8), and `0xc1412c` (1). Next inspect the unresolved indirect call at `0xcd66b8` and bounded read-only windows for direct targets `0xc16e88`, `0x12f37d0`, `0xd53ed8`. Do not propagate caller snapshots into callees. Then continue the 96 table-page out-of-window edges and the three incomplete parent loops using targeted CFG only; do not repeat the failed global 1,024-state retry.

No native consumer ABI, producer identity, object type, ownership/lifetime, callback, lock/unlock, async teardown, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay proof. No hook or original-main modification. All three release flags remain false.
