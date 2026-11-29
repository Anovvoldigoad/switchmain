# FileLoad caller-specific X20 reaching-definition analysis

Date: 2026-11-28  
Branch: `port/full-api-v170`  
Parent before implementation: `47cf2a1b969aea78a126a7fd930dde9172bd2df6`  
State: PENDING_CI

## Research-first primary-source refresh

| Source | Exact ref / source identity | What was checked |
|---|---|---|
| [NSC-ModManager latest release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | 2.1.2.1, tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` | Latest release API confirms 2.1.2.1. The checked parser uses a 0x44-byte header and big-endian integer reads through its BinaryReader helpers. This is PC asset-format source, not Switch FileLoad ABI. |
| [NSC-Toolbox latest release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | 2.1.2.1, tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525`; `SkillEditorModel.cs` blob `e165471682e4a7aed91094ef07f92df271f31639` | Latest release API confirms 2.1.2.1. The parser also declares a 0x44-byte header and big-endian integer helpers. SkillEditorModel is the PC editor model; it does not establish runtime consumer ownership. |
| [UltimateStormAPI PC source](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`; parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6` | Command 29 is new in 2.1.2.1; 27/28 pre-exist. Command 29 uses PC Windows mutex/time/player-pointer mechanics and is not transplanted into Switch. |
| [PyCriCodecs CPK](https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/cpk.py) | Commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; CPK blob `2ed2cbb2c6112124013ab52755dba8a443e91306` | Parses CPK's initial 0x800-byte metadata area and follows explicit TOC/ITOC/HTOC/GTOC offsets. Its 0x800 extraction base is implementation-specific, not universal game archive precedence. |
| [PyCriCodecs UTF](https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/utf.py) | Commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; UTF blob `d1662d140a48cae37a6696213ee441aed4076edb` | Confirms @UTF/EUTF parsing and big-endian field reads in this reference implementation. |
| [REA binary diagnostics](https://github.com/morluto/rea/blob/8e057e08d6e1a9590e745af39ad0d63aa46ba431/docs/guides/native/binary-diagnostics.md) | Commit `8e057e08d6e1a9590e745af39ad0d63aa46ba431`; docs blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` | Current docs support ELF64 little-endian AArch64 objects on Linux x64 hosts, but report static binary structure only. They do not provide a live Switch NSO process or engine lifecycle trace. |
| Pinned Switch v1.70 original main | Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes | Required SHA256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. The CI test reads the tracked original file and revalidates this hash before analysis. |

## Existing local evidence reused

- CFI decoder: `tools/portlib/native_fileload_unwind.py`, blob `cc6718bdce1ee173eb1cfd51e16b904c56c03a49`.
- Caller census: `tools/portlib/native_fileload_helper_callers.py`, blob `3195876aa280cf7c4f21d1e04cee4221e5df1796`.
- Existing unwind proof: run `46153330025`, job `141004487845`, COMPLETED SUCCESS; raw job log inspected. It maps 114/114 direct B/BL callers to unique unwind-coverage FDEs and derives SP-relative saved-register locations for all 114.
- Pinned main's tracked Git blob is unchanged at the current branch HEAD. The connector cannot return this binary as UTF-8; the existing Actions test is the byte-level verifier.

## New analysis

- `tools/portlib/fileload_x20_provenance.py` reuses the SHA-pinned unwind report and performs a bounded, in-window AArch64 CFG reaching-definition analysis for X20 immediately before each of the 114 direct helper branches.
- The bounded window begins at the FDE coverage start or at most 0x1000 bytes before the branch, whichever is later. Its X20 entry state is explicitly unknown. FDE start is never called a function entry.
- Direct conditional/unconditional in-window branches are followed. Out-of-window edges are recorded, not followed. Unknown decode/control-flow/register effects fail closed.
- Every direct or indirect call is an opaque X20 clobber barrier. No AAPCS64/callee-saved assumption is used, and no cross-OS ABI is inferred.
- CFI's saved-caller-X20 stack slot is reported separately from the current X20 reaching-definition set. A saved stack slot is not treated as a captured live register value.
- The output records the exact window byte SHA256, definition sites/words/operands, path merges, call barriers and unresolved edges for every caller, including `0x116b8a4` and `0x116b928`.

## Falsifiable tests and interpretation

1. A straight-line `mov x20, xzr` before the query must produce one unique bounded-window definition at that exact instruction.
2. Two CFG paths converging on one common X20 write must retain that one definition.
3. A branch bypassing the write must merge the unknown window-entry state and the explicit definition; it must not claim a unique definition.
4. Distinct branch-specific X20 writes must remain two reaching definitions.
5. A preceding `BLR X8` must replace prior X20 provenance with an opaque-call barrier. The analyzer deliberately does not assume that X20 survives the call.
6. An indirect terminal branch or out-of-window unconditional edge must not be silently treated as fallthrough.
7. Unaligned/out-of-range query addresses and invalid window bounds must be rejected.
8. The authentic run must rehash the exact 27,701,509-byte original main and enumerate all 114 direct helper callers.

This is bounded static reaching-definition evidence, not a complete function-level proof: external inbound branches are not scanned, indirect inbound edges are unresolved, FDEs are coverage ranges only, and X20's runtime value is not captured. It does not resolve the BR X2 target, callback identity, object type, ownership/lifecycle, lock/unlock, async, rollback/unbind/destructor, archive precedence or native consumer ABI. No runtime hook or game-byte change is made.


## 2026-11-28 — CMP alias write-set correction (PENDING_CI)

- Parent branch HEAD: `a29adac04614c0ae5d7e2b7b171a7c9906903c8b`. This change is a correction to the X20 may-reaching-definition scanner, not a new ABI or runtime claim.
- Reproduction from the prior pinned-main report artifact (run `46155600631`, artifact `15267561778`, ZIP SHA256 `ab01c8602958bc6614c3861b5b38437b3f30fe89088053748a0c0e1a99e3ce67`): six reaching-definition rows incorrectly classified `CMP` as an X20 write. Exact pinned sites: `0xb93dc` (`CMP X20,X8`), `0xbb2a0` (`CMP X20,X8`), `0xbc074` (`CMP X20,X8`), `0x45b694` (`CMP X20,X23`), and `0x1194140` (`CMP W20,W21,UXTH`); the first three were the only reaching definition at their query, while the latter sites merged with unknown/call or a preceding memory-load definition.
- Root cause: the current Capstone 5.0.6 `regs_access()` result treated the aliased compare source register as a general-register write in these decoded `cmp` instructions. Architecturally CMP updates condition flags only; it does not write its first source operand. The analyzer now explicitly treats mnemonic `cmp` as non-writing for X20 and leaves every other instruction's existing write-set handling unchanged.
- Synthetic regressions use the exact little-endian instruction words `0xEB08029F` (CMP X20,X8) and `0x6B35229F` (CMP W20,W21,UXTH). They prove that a preceding X20 definition survives CMP and that CMP alone leaves the bounded-window entry value unknown. The authentic report now asserts no `cmp` definition rows and the corrected caller-status census.
- The authentic test pins the corrected statuses at the five false-positive-sensitive callsites and rejects every remaining `cmp` row; the complete status-count histogram is emitted by the run from the actual pinned CFG rather than duplicated as a brittle hand-maintained expectation. This correction removes the three false-positive unique definitions at `0xb93f0`, `0xbb2b4`, and `0xbc088`; it does not claim that any current X20 runtime value is resolved.
- Workflow routing is changed from commit-message matching to source/test path matching for the X20 proof job, so future edits to the analyzer or its regression automatically rerun the authentic pinned-main proof. The build job remains skipped for FileLoad analysis commits.
- The original-main SHA256 remains `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. All FDE, bounded-window, external-inbound, indirect-edge, callback, ownership, lifecycle, native ABI, archive-precedence and runtime limitations remain unchanged. No game bytes or runtime hooks are modified.


## CI failure analysis and final invariant scope

- First rerun `46157479344` / job `141017232903` reached the pinned-main test but failed on a hard-coded expected status histogram. The expected histogram was not a stable oracle because removing CMP's false write exposes earlier definitions and call-barrier states that the old report had killed. No code-runtime claim was made.
- Second rerun `46157602215` / job `141017581790` failed on an over-specific assumption that three caller states would become window-entry-unknown. The raw log showed the assumption was invalid; a preceding write or call barrier may legitimately become the reaching state once CMP no longer kills it.
- The regression was narrowed to the actual invariant: each of the six pinned CMP sites is recorded as a non-writing compare, none is emitted as an X20 reaching definition, and synthetic CMP X20/X8 plus CMP W20/W21,UXTH preserve the incoming X20 state. The authentic status histogram remains data-derived and is emitted by the proof. This avoids replacing one false positive with a fabricated status classification.


## 2026-11-28 — Corrected pinned-main result (VERIFIED_STATIC_CI_ONLY)

- CMP implementation commit: `248d90ab827bc6cc01c2e77717a9ce48f1aec84d` (parent `a29adac04614c0ae5d7e2b7b171a7c9906903c8b`). Final regression head: `925d67ed9752858ba416de5e570c04daf74dc3d7` (parent `6d72c93ef72ea96c7b859658797f3fa2340dd939`).
- Successful authentic workflow: run [46157737764](https://github.com/Anovvoldigoad/switchmain/actions/runs/46157737764), job `141017991695`, head `6d72c93ef72ea96c7b859658797f3fa2340dd939`. Raw job log inspected; marker `PINNED_FILELOAD_X20_PROVENANCE_PASS callers 114 saved_x20_slots 84 statuses {"EXPLICIT_AND_UNKNOWN_PATHS_MERGE": 34, "MULTIPLE_EXPLICIT_DEFINITIONS_WITHIN_BOUNDED_WINDOW": 1, "OPAQUE_CALL_BARRIER_REACHES_QUERY": 52, "UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW": 9, "X20_REMAINS_UNKNOWN_FROM_WINDOW_ENTRY": 18} cmp_alias_sites 11 NO_FUNCTION_IDENTITY_NO_ABI_NO_OWNER_NO_UZUY`.
- Artifact `15268197837`, ZIP SHA256 `36ca09ac22bc91b11a300dce5af5cac6f2265a45291aac93db4c39e9d3b3fe47`; report JSON SHA256 `2344a0a331228dcd58ee6ed66c2bd81f2c92c26b92ff1f4ba346a218fa10ccca`, 437,792 bytes.
- The corrected report records 11 compare-alias occurrences at 9 unique instruction sites. The old false CMP definitions are replaced by actual preceding X20 writes where available: three `LDP X20,X8,[X0,#0x150]` sites (`0xb93d4`, `0xbb298`, `0xbc06c`); a bounded `LDR X20,[X22,#0x6da8]` at `0x45b690` still merges with unknown entry and opaque calls; and `LDRH W20,[X19,#0xf0]` at `0x1194114` remains accompanied by call barriers. These are static register definitions only; the loaded runtime values and object meanings remain unresolved.
- The status histogram remains 34 explicit+unknown merges, 1 multiple explicit definition, 52 opaque call barriers, 9 unique bounded explicit definitions, and 18 unknown window-entry states. The improvement is source correctness and recovery of the prior LDP/LDR definitions, not a numerical reduction in unknown statuses.
- The final regression now pins the nine unique ignored-CMP instruction sites and the three LDP plus two LDR/LDRH source patterns, while keeping synthetic CMP X20 and CMP W20/UXTH tests. It does not assert a guessed status histogram.
- Research sources consulted in this execution: NSC-ModManager 2.1.2.1 release (tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`); NSC-Toolbox 2.1.2.1 (tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`); PyCriCodecs CPK/UTF at commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111` (CPK blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, UTF blob `d1662d140a48cae37a6696213ee441aed4076edb`); REA offline binary-diagnostics guide at commit `8e057e08d6e1a9590e745af39ad0d63aa46ba431` (blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c`). The ModManager/Toolbox 2.1.2.1 release notes advertise Switch Projectiles Target; pinned upstream source exposes commands 27/28 for start/stop deflection and adds command 29 for TakeOverEnemyProjectiles. The command 29 implementation uses Windows mutex/timer behavior and PC-only player-side offset reads, so it is not imported as a Switch ABI.
- Pinned game evidence remains the exact 27,701,509-byte original main SHA256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. PyCriCodecs is a CRI format reference only; its 0x800 CPK header-relative TOC convention is not treated as universal game-specific archive precedence. REA documents offline ELF64 little-endian AArch64 inspection on Linux x64 hosts, not runtime ownership or Switch process behavior.


## Final regression-strengthened proof

- Final code/test head `925d67ed9752858ba416de5e570c04daf74dc3d7`, parent `6d72c93ef72ea96c7b859658797f3fa2340dd939`.
- Run [46157923589](https://github.com/Anovvoldigoad/switchmain/actions/runs/46157923589) / job `141018565245`: COMPLETED SUCCESS; raw job log inspected; same marker and status histogram as the previous successful X20 run. Artifact `15268188191`, ZIP SHA256 `263727f4f1ea567c4cd60f354e1bbdbc98ae9484d9e7e0f41af88c39bea8b5b4`; report JSON SHA256 `2344a0a331228dcd58ee6ed66c2bd81f2c92c26b92ff1f4ba346a218fa10ccca`, 437,792 bytes.
- Added authentic regression assertions for all nine unique CMP instruction addresses and exact prior LDP/LDR/LDRH source instructions. The proof therefore checks not only that CMP is non-writing, but also that previously masked memory-load definitions are preserved in the reaching set.
