# FileLoad liveness-merged exhausted-window evidence — 2026-11-29

## Research-first primary sources

- NSC-ModManager release 2.1.2.1, tag commit 502c38d3ee832509f9ee3951b7d3339826538fec, current main 276116ebf5ba398a867793cb02ee6c33c0927645, XfbinParser.cs blob faf79d588fd8beb3f5761faebedd2252853b2f2b. Release: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1. GetPathCount reads BE32 at 0x24 minus one; ordinary BIN2 size is PathCount * 0x10 (lines 66, 144–146).
- NSC-Toolbox release 2.1.2.1, tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697, current main 6f780cb6814f07e03c16b3e78d97dde4e4368983, XfbinParser.cs blob 86c63708edf2698b5bc1c2a54c0480cce014b525. Release: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1. It retains the ordinary calculation and adds BE32 at 0x3C multiplied by four in GetBin2SectionSize2, consumed by GetFirstChunkIndex (lines 148–156). This is an editor/parser distinction, not Switch runtime evidence.
- UltimateStormAPI 2.1.2.1 commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc (parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12): https://github.com/TheLeonX/UltimateStormAPI/commit/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc. MovesetPlus.cpp changed from blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6 to d7c5dbbebd60415f8d304321f083897658a86146. The release note adds Switch Projectiles Target; commands 27/28 (Start/Stop Deflect) were already present in the parent, while command 29 TakeOverEnemyProjectiles is new. Its implementation uses Windows process-memory probes, PC-version player offsets 0xE60/0xC88, GetTickCount64, mutex-protected maps and a 250 ms pending-takeover window. This is PC behavior; no Switch ABI is inferred or transplanted.
- PyCriCodecsEx current main commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, cpk.py blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c. Source: https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py. It reads the CPK header table through 0x800, applies a 0x800 base to TOC file offsets, and separately lays out ITOC content with ContentOffset and Align (lines 85–102, 144–180).
- cpk-runtime current main commit 82488818cd72f65c30328a4df6734708366d1ffe, src/cpk.c blob 2c61775f377a3b20384566eb35b7a78293b7a939. Source: https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/src/cpk.c. Its independent parser aligns ITOC content starts and documents TOC file offsets relative to whichever of TOC/content comes first (lines 570–590, 624–654). This differs in implementation detail from PyCriCodecsEx and is format evidence only.
- CriFsV2Lib commit 169b001c748dfffc28c9fc14fcec269dd45e6eec, CpkHelper.cs blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf. Source: https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/Utilities/Parsing/CpkHelper.cs. It separates tocOffset and contentOffset, reads at basePos + tocOffset, and passes content offset to the TOC reader (lines 108–115). This is another format implementation, not Storm archive precedence.
- REA current main commit 4dafa3a58e0b7d023798bc669142be0b3f259b43, README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b. Source: https://github.com/morluto/rea/blob/4dafa3a58e0b7d023798bc669142be0b3f259b43/README.md. It describes a general reverse-engineering agent and local analysis tooling, not a CRI format specification.
- Pinned Switch v1.70 original main is repository blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. The producing CI job re-hashed these exact bytes.

## Authenticated parent evidence

- Deep parent run 46258750012 / job 141333334546, artifact 15308868600: report 286,335 bytes, SHA-256 a9cf817ef4717f0fe033e45f442457f0d647045658d453a9447e27fc18259a61; artifact ZIP SHA-256 79a2e57eb6192e3e18543e7ae714882a9c5331509638f538a87bdac891bbba1f.
- Follow-up parent run 46254944467 / job 141321361300, artifact 15307476876: report 4,297,494 bytes, SHA-256 5dbf019d72b713df2afc5ee6f88c8d4e04293f7c3ff739550476dad10352dedb.
- Pointer-table parent run 46212118154 / job 141187929661, artifact 15290381538: report 202,329,303 bytes, SHA-256 ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836.
- The deep report records seven exhausted resume signatures (six at 0xc14228, one at 0xcd6678), both grouped windows exhausted at 4,096 states; and 39 outgoing edge/path records grouped into five targets, with four complete at 256 states and one group (six signatures at 0xc1422c) exhausted at 256. It records zero direct table reads/writes/indexed candidates, zero loaded aliases/ambiguous pointer loads, two call barriers and zero out-of-window edges.

## New falsifiable strategy

Only those three budget-exhausted execution groups are retraced. The four already-complete next-hop groups and all prior complete scans are not rerun. The new pass uses the existing liveness-aware state merge (merge_branch_histories=True) at a hard 4,096-state cap and the same 0x100-byte windows. It preserves all thirteen parent seed-signature hashes while deduplicating only equivalent live register/provenance states. Calls remain barriers. Branch-path witnesses are explicitly non-exhaustive.

Success criteria: exact original main and all three parent reports pass byte/size/SHA validation; exactly the three expected exhausted groups and thirteen signatures are retained; at least one group completes under liveness merging; equivalent branch histories are actually merged; distinct live register addresses remain separate in synthetic positive/negative regressions.

## Boundaries

This is host/static exact-main evidence. It does not prove a function extent, native consumer ABI, object type, runtime pointer value, ownership/lifetime, callback, lock/unlock, async completion, rollback/unbind/destructor, CPK archive precedence, Switch runtime hook, Uzuy, or gameplay. No game byte is modified and no runtime hook is added. Keep full_moddingapi=false, ready_for_gameplay_test=false, and emulator_tested=false.


## Synthetic regression correction after first push — 2026-11-29

The first liveness-merge push, commit `215211642bbed1755e17d9aba52ad433a41b73db`, failed in the synthetic positive test before exact-main analysis. Run [46261426104](https://github.com/Anovvoldigoad/switchmain/actions/runs/46261426104), job `141341781697`, had already passed authenticated parent run/job checks, downloaded all three parent artifacts, validated their byte counts/SHA-256 manifests, and verified the pinned original-main SHA-256. The raw job log identifies the only failure as `synthetic_dead_register_histories_merge()` asserting that an eight-state cap was sufficient.

Code-path accounting shows nine distinct reachable instruction addresses in that fixture: `0x00, 0x04, 0x08, 0x0c, 0x10, 0x20, 0x24, 0x28, 0x2c`. The fixture had incorrectly budgeted eight and ended with a zero word rather than a known terminator. That left the liveness proof window open at its boundary; the liveness pass intentionally treats undecodable/out-of-window successors conservatively and can keep otherwise-dead registers live. The regression now places an AArch64 `RET` at `0x2c`, gives the positive case the exact nine-state cap, and adds an eight-state negative boundary case that must report budget exhaustion. The distinct-live-register fixture additionally asserts that differing live states are not merged.

This changes only the synthetic proof fixture, not the analyzer's conservative merge policy or original game bytes. The exact-main rerun remains pending until a push workflow completes and its raw log is inspected. The existing workflow already compiles/runs this test and authenticates the parent artifacts, so its definition is intentionally unchanged.

Research pins rechecked for this correction: NSC-ModManager 2.1.2.1 commit `502c38d3ee832509f9ee3951b7d3339826538fec`, parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`; NSC-Toolbox 2.1.2.1 commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`, parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`; UltimateStormAPI 2.1.2.1 commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; PyCriCodecsEx CPK parser blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c`; cpk-runtime CPK parser blob `2c61775f377a3b20384566eb35b7a78293b7a939`; REA README blob `d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b`. These remain format/tooling references only, not Switch consumer ABI evidence.


## 2026-11-29 — FileLoad liveness-aware exhausted-window merge (VERIFIED_STATIC_CI_ONLY)

- Code commit `bea7ce2b3aafa8d7b69667b8ce63869fc0f2e2fd`, parent `215211642bbed1755e17d9aba52ad433a41b73db`; analyzer source blob `c63d77336cbb50bd7396e26ecad8318cd05105ec`; corrected regression test blob `4fcb114d73357f7a54a802f9403167e7288dd62b`. Existing workflow blob `32368fe9ecbcfc7038cf8dbff993a4416e691150` already compiles/runs the tests and authenticates parent artifacts; no workflow change was needed.
- The first push `215211642bbed1755e17d9aba52ad433a41b73db` failed before exact-main analysis because its synthetic positive fixture used an 8-state cap for 9 reachable PCs and ended with an open zero-word boundary. Raw log from run `46261426104`/job `141341781697` was inspected. The regression now closes the CFG with RET at 0x2c, uses the exact 9-state positive cap, requires the 8-state negative cap to fail closed, and asserts distinct live-register states are not merged.
- Exact-main push run [46262349327](https://github.com/Anovvoldigoad/switchmain/actions/runs/46262349327), job `141344649711`, COMPLETED SUCCESS; raw job log inspected. Marker: `PINNED_FILELOAD_LIVENESS_MERGE_TEST_PASS synthetic_dead_merge 1 synthetic_live_states 2 budget_groups 3 seed_signatures 13 merged_paths 825 STATIC_ONLY`.
- Artifact [15311130326](https://github.com/Anovvoldigoad/switchmain/actions/runs/46262349327/artifacts/15311130326): ZIP 3,478 bytes, SHA-256 `d98d80c8fa1d27fa0b2ee05df85877a7b11406cc140d8f2178df41710c838712`; JSON 10,077 bytes, SHA-256 `ebe23e1610798e508f47c7c8f0134830fe78ecba80325674e73633831cb3d9cc`.
- Source SHA-256s: analyzer `44e70c61cb4b751737fa827a8f3bf78e0cdd5092d6c1ddd9ce142489e99521c2`; test `bbc80ec695ae1c6f56451e71973d8a2b1fcdc0592f34ae3a3119cb5ab2ce461a`; workflow `c39c44441ab726ec2fcdc44bee9aab5ffaa5da3ac660daa7afa1455ffbcf701d`; original main `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.
- Metrics: 3 groups / 13 seed signatures; 8,260 visited states; 1,633 liveness-state merges; 825 equivalent branch histories merged; 867 dead-register facts pruned. One group completed (0xcd6678, 68 states); two remain capped at 4,096 (0xc14228 and 0xc1422c, six signatures each). Across these bounded windows: zero direct table reads/writes/indexed candidates, loaded aliases, ambiguous pointer loads or out-of-window edges. The completed 0xcd6678 group has two opaque barriers: direct BL 0xcd6694 -> 0xd53ed8 and indirect BLR at 0xcd66b8. No call target was followed.
- This is host/static exact-main evidence only. It is not a complete table-writer census, function identity, native consumer ABI, ownership/lifecycle, callback, lock/unlock, async, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay proof. No hook and no original-main modification.
- Next: export and test deterministic state-budget frontiers for only 0xc14228 and 0xc1422c; do not rerun the completed 0xcd6678 group or previous PASS windows. Preserve all three release flags as false.


## 2026-11-29 — Deterministic FileLoad budget-frontier export (IMPLEMENTED_PENDING_CI)

### Research-first source refresh

The current public upstreams were queried directly before this change:

- NSC-ModManager release 2.1.2.1, tag 502c38d3ee832509f9ee3951b7d3339826538fec, inspected main 276116ebf5ba398a867793cb02ee6c33c0927645. XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b, 6,937 bytes: GetBin2SectionSize = (BE32[0x24] - 1) * 0x10.
- NSC-Toolbox release 2.1.2.1, tag 789fe96f99cdaa77f952b90b563c6e3f49b6d697, inspected main 6f780cb6814f07e03c16b3e78d97dde4e4368983. XfbinParser.cs Git blob 86c63708edf2698b5bc1c2a54c0480cce014b525, 7,480 bytes: retains the PathCount calculation and separately adds GetBin2SectionSize2 = BE32[0x3C] * 4 for first-chunk indexing. This is a distinct accessor, not a changed Switch contract.
- UltimateStormAPI current a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc vs parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12; MovesetPlus.cpp blobs d7c5dbbebd60415f8d304321f083897658a86146 / e96af51210e96926a7bdaa70c44b6645f1a2b2b6 (113,877 / 110,453 bytes). The current source adds command 29 TakeOverEnemyProjectiles; commands 27/28 Start/Stop Deflect already exist in the parent. The new path uses Windows APIs, mutex-protected maps, GetTickCount64, PC object offsets and 250 ms tracking. No PC hook/offset/ownership model is imported into Switch.
- PyCriCodecsEx cpk.py at commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, Git blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c, 37,383 bytes: reads the 0x800-byte CPK header region, seeks TOC FileOffset from a 0x800 base and handles ITOC through ContentOffset/alignment.
- cpk-runtime format reference at commit 82488818cd72f65c30328a4df6734708366d1ffe, C source blob 2c61775f377a3b20384566eb35b7a78293b7a939, format document blob 245e5696156c211025057e64885059bd1a79f3d1. It documents a 16-byte packet frame and a TOC base of min(TocOffset, ContentOffset), unlike the PyCriCodecsEx 0x800 TOC base. Neither reader proves the game’s archive winner or async ownership.
- REA binary diagnostics at commit 4dafa3a58e0b7d023798bc669142be0b3f259b43, guide blob 76da9004df7abee2831a2b1d9bc32e99d0e03f1c, 38,277 bytes: supports offline ELF64 little-endian AArch64 diagnostics on x64; not a live Switch runtime tracer or object-lifetime oracle.
- Pinned game evidence: original/atmosphere/contents/0100FA10190A0000/exefs/main, Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. The targeted workflow re-hashes the exact tracked bytes before analysis.
- Existing local CFG helper at the parent HEAD was Git blob 8aa0a87c5c3eac67ab4bca0370f03956de8175cc; the parent deep and follow-up commits both resolve to that exact blob. The new helper change is isolated to optional frontier capture; default callers retain their previous return shape and behavior.

### Implementation and falsifiable output

The two liveness-merged windows still capped at 4,096 states (0xc14228, six seed signatures; 0xc1422c, six seed signatures) now export their unvisited pending frontier instead of only reporting the budget exhaustion. The completed 0xcd6678 window remains a zero-row frontier and is not reinterpreted.

Each deterministic frontier row records:
- aligned PC and exact four instruction bytes from the pinned text segment;
- conservative live-register set and the live address/provenance state;
- ordered branch-site witnesses with the exact original instruction bytes;
- SHA-256 for the state/provenance payload, branch witness, row and ordered frontier.

The queue is filtered to pending unvisited states, duplicate (PC, state/provenance, branch-path) rows are collapsed, and output is sorted by PC, branch-path witness and state digest. The row bound is derived as 4 * state_budget; overflow fails closed rather than truncating. The validator rechecks PC/window bounds, original instruction bytes, branch-witness bytes, register schema, provenance digest, deterministic ordering and aggregate digest. The capture option is rejected unless liveness-aware merging is enabled.

The new test adds deterministic replay, exact byte/state digests, tampered instruction/state/branch/aggregate rejection, no-capture compatibility and a fail-closed mode boundary. The workflow verifies the parent helper at both immutable producer commits before checking the new helper, so the source update does not weaken historical parent artifact authentication.

Expected exact-main acceptance: the same 13 authenticated parent seed signatures are retained; only the two incomplete groups may contain frontier rows; the completed 0xcd6678 group has no pending frontier; all 4,096-state caps remain unchanged; original-main SHA-256 remains pinned. No call target is followed, no runtime hook is added, and all release flags remain false. Exact-main CI is pending; do not claim frontier results until its push job log is inspected.

### Source object pins

- New CFG helper Git blob: 26116ebadec40689f053e2cd61fd40d042e8cbfc.
- New liveness analyzer Git blob: 35345c58807ecce892992b137f38cfd09ff6874a.
- New test Git blob (frontier positive uses a 7-state boundary to keep a live register in the pending row): 02599d5912e319106d6df57831b07eed9792c863.
- New workflow Git blob: d6458b2000656657207b504b486a73f6b833513a.


## 2026-11-29 — Unknown-bound FileLoad backedge widening (IMPLEMENTED_PENDING_CI)

The exact-main liveness artifact from run 46266030067/job 141356084557 exposed a repeatable loop recurrence in only the two remaining exhausted groups. The original main is 27,701,509 bytes with SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

- Frontier group 0xc1422c: two pending rows, at 0xc14240 (word LE 08050091, ADD X8,X8,#1) and 0xc14278; both preserve live X8 provenance with 408 identical ADD-immediate steps. Branch witness 0xc1424c has word LE 21ffff54, a backward B.NE edge to 0xc14230.
- Frontier group 0xc14228: one pending row at 0xc1423c, with the same live X8 state and backedge witness at 0xc1424c.
- The completed 0xcd6678 group remains untouched. The repeated X8 update and backward branch are sufficient to test an exact self-ADD recurrence; they do not prove X9's runtime value, loop bound, exact iteration count, function identity, or callee preservation.

The bounded state-slice now reuses the existing exact-provenance _detect_backedge_induction recognizer. It widens only when a backward branch reaches a previously observed, non-ambiguous header state and the changed register's final provenance is an exact self-ADD or copy-back ADD with a nonzero stride. The widened term is explicitly LOOP_INDUCTION_UNKNOWN_BOUND; the counter remains unresolved for memory-address purposes, so the regression proves a direct first-iteration read and an unresolved indexed candidate on the widened iteration. Calls remain opaque barriers. No loop bound, iteration count, call preservation, runtime value, consumer ABI, ownership, or archive precedence is claimed.

Synthetic regressions cover self-ADD, copy-back ADD, a reinitialized counter that must not widen, and a state budget reached before the first backedge. The existing exact-main workflow is reused because it already authenticates the three parent artifacts and the original main; the shared table-CFG analyzer change also triggers its existing pointer-table and budget-loop regressions.

### Independent primary-source refresh

- NSC-ModManager release 2.1.2.1 (2026-08-30), tag commit 502c38d3ee832509f9ee3951b7d3339826538fec, parser XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b: 0x44-byte header and original BIN2 section-size accessor.
- NSC-Toolbox release 2.1.2.1 (2026-08-30), tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697, parser blob 86c63708edf2698b5bc1c2a54c0480cce014b525: retains the same 0x44 header and adds a separate BIN2 size accessor reading BE32 at offset 0x3C and multiplying by four. This is a distinct parser path, not a reason to silently replace the ModManager accessor.
- UltimateStormAPI commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc: MovesetPlus blob d7c5dbbebd60415f8d304321f083897658a86146 and ProjectileManager blob a7ebabb6cd0745d01883e772b106720d4ee405ac. The new projectile-target/deflect code uses Windows headers, PC-specific offsets/hooks, atomics, mutex-protected maps and timed tracking; it is not a Switch ABI specification.
- PyCriCodecsEx commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, CPK parser blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c: confirms 0x800-byte CPK header region, TOC/ITOC variants, and ITOC addressing through ContentOffset and Align. It is a format reference, not evidence of Switch runtime archive precedence.
- REA current commit 4dafa3a58e0b7d023798bc669142be0b3f259b43, README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b: general reverse-engineering tooling, not a CRI format specification.
- Pinned Switch v1.70 main remains Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 above; the parent workflow revalidates the byte hash before analysis.

CI for this change is pending. Do not mark the slice verified until the exact-main workflow and all workflows triggered by the shared analyzer change complete successfully and their raw job logs are inspected.
