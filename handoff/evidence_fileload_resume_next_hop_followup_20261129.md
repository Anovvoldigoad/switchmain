# FileLoad resumed next-hop follow-up — research and reproducible evidence

Date: 2026-11-29
Repository: Anovvoldigoad/switchmain
Branch: port/full-api-v170
Parent code head: 10c3cd0679e90f8bf15620013f1127ae12ed1e40
Initial state: PENDING_CI_AFTER_EXACT_MAIN_NAMEERROR

## Research-first primary sources

All refs are immutable. Git blob IDs below are source hashes, not SHA-256 file digests.

1. **NSC-ModManager 2.1.2.1** — release https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1; tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; inspected main 276116ebf5ba398a867793cb02ee6c33c0927645; XfbinParser.cs blob faf79d588fd8beb3f5761faebedd2252853b2f2b (6,937 bytes). BIN2 size remains PathCount * 0x10; PathCount is the big-endian word at 0x24 minus one. Source: https://github.com/TheLeonX/NSC-ModManager/blob/276116ebf5ba398a867793cb02ee6c33c0927645/XfbinParser.cs

2. **NSC-Toolbox 2.1.2.1** — release https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1; tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; inspected main 6f780cb6814f07e03c16b3e78d97dde4e4368983; XfbinParser.cs blob 86c63708edf2698b5bc1c2a54c0480cce014b525 (7,480 bytes). It retains GetBin2SectionSize = PathCount * 0x10 and adds a separate GetBin2SectionSize2: big-endian u32 at 0x3C multiplied by four, used by GetFirstChunkIndex. This is a second accessor, not evidence that the original accessor changed. Source: https://github.com/TheLeonX/NSC-Toolbox/blob/6f780cb6814f07e03c16b3e78d97dde4e4368983/XfbinParser.cs

3. **UltimateStormAPI 2.1.2.1 vs parent** — current commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12; MovesetPlus.cpp current blob d7c5dbbebd60415f8d304321f083897658a86146 (113,877 bytes), parent blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6 (110,453 bytes). Both expose command 27/28 Start/Stop Deflect; only 2.1.2.1 adds command 29 TakeOverEnemyProjectiles. The new PC implementation uses Windows APIs, GetTickCount64, IsBadReadPtr, mutexes, PC object offsets and a 250 ms stale-object window. No PC offsets, hook signatures, atomics or ownership assumptions are transplanted to Switch. Source: https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp

4. **PyCriCodecs** — commit 755055ee7b056c9c1aefc6505a3daa3e45e2e111; cpk.py blob 2ed2cbb2c6112124013ab52755dba8a443e91306 (40,338 bytes), utf.py blob d1662d140a48cae37a6696213ee441aed4076edb (18,307 bytes). Its reader handles the 0x800-byte CPK header region and uses TOC/ITOC-specific offset logic. Source: https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111

5. **Independent cpk-runtime** — commit 82488818cd72f65c30328a4df6734708366d1ffe; cpk.c blob 2c61775f377a3b20384566eb35b7a78293b7a939 (35,895 bytes), format.md blob 245e5696156c211025057e64885059bd1a79f3d1 (11,943 bytes). It documents big-endian CPK/@UTF fields, a 16-byte packet frame, TOC base min(TOC packet offset, ContentOffset), and separate legacy ITOC layouts. PyCriCodecs and cpk-runtime use different TOC/ITOC offset strategies; neither proves the game's archive winner or native CPK lifecycle. Sources: https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/src/cpk.c and https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/docs/format.md

6. **REA binary diagnostics** — inspected main 4dafa3a58e0b7d023798bc669142be0b3f259b43; guide blob 76da9004df7abee2831a2b1d9bc32e99d0e03f1c (38,277 bytes). It supports offline ELF64 little-endian AArch64 structural diagnostics on an x64 host. It does not supply live Switch runtime values, ownership or ABI evidence. Source: https://github.com/morluto/rea/blob/4dafa3a58e0b7d023798bc669142be0b3f259b43/docs/guides/native/binary-diagnostics.md

7. **Pinned game bytes** — original/atmosphere/contents/0100FA10190A0000/exefs/main, Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

8. **Pinned analyzer dependencies** — native_fileload_table_cfg.py blob 8aa0a87c5c3eac67ab4bca0370f03956de8175cc; native_fileload_next_hop.py blob cffef2fcb18dc49e17d96e89a512adb79c3a1113 (build_pointer_cells); native_fileload_budget_loop_next_hop.py blob e4091338c6baa662a6eb0a2266134c8c7597c1a6; parent producer native_fileload_budget_loop_resume_next_hop.py blob 0a69d633098602763e3a1ce5b619d1f67c1f53b6. The follow-up workflow pins these dependency blobs at parent HEAD e86b3f078199c46e4eed7806cc9b89c1c5a5a55d.

The repository pin is not older than the current PC API release: PORT_STATUS.json already pins UltimateStormAPI commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc (2.1.2.1). Commands 27/28 were already present in parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12; command 29 is the new TakeOverEnemyProjectiles command. The project pin is current, but no Switch consumer is inferred from this PC implementation.

The latest inspected REA guide also corrects an older status note: it documents offline ELF64 little-endian AArch64 structural diagnostics on a Linux x64 host. That is not an AArch64 live target, NSO runtime tracer or source of game object ownership/ABI facts.

## Authenticated parent evidence

- Resume parent: run 46242979043, job 141283731909, push on 015319f1fde5916303239da2ce0903fdc575ca33, completed success; report 2,667,003 bytes / SHA-256 d31f5c5f10ca865b6234d1e31b2570ceacbc260b908965312c86740e3ce89218.
- Table parent: run 46212118154, job 141187929661, push on 93cb4efe8185d1d526d8c07d8f3f8d5540be24b0, completed success; report 202,329,303 bytes / SHA-256 ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836; 214 static pointer cells.
- First next-hop parent: run 46249270558, job 141303513335, push on e86b3f078199c46e4eed7806cc9b89c1c5a5a55d, completed success; report 14,527,192 bytes / SHA-256 0595f446df98d2b322920c95f40d48b64cb37c457de12833676afa28a58e5ddf. Its raw log was inspected; it records 281 unique parent edges, 6053 next-hop edges, 429 call barriers and no direct table read/write candidate.

## Implementation slice and falsifiable hypothesis

The previous exact-main report retained 6053 next-hop edges. The new analyzer validates every edge's target, source, branch path, serialized register state and original parent-loop lineage. It deduplicates only identical (target PC, register address/dynamic-term/provenance state, branch-path signature) tuples. The authenticated parent yields 42 unique signatures and 6011 duplicate edge records; all 6053 source records remain attached to their deduplicated seed.

Each of the 42 seeds is traced through a 0x100-byte AArch64 text window with a 256-state cap. The analyzer reuses the authenticated 214-cell static pointer inventory, keeps loop-reference page 0x2143000 distinct from static pointer-value page 0x4371000, and preserves calls as clobber barriers. It does not follow call targets, infer function extents or claim exhaustive branch histories.

The falsifiable output is the exact set of direct table reads/writes, indexed accesses, static aliases, ambiguous loads, call barriers and outgoing branch/fallthrough edges from those 42 windows. If any window exhausts its state cap, it remains explicitly incomplete. If no table access appears, that still does not prove a complete writer census.

## Regressions and safety boundary

Synthetic tests cover identical-state/path dedup with retained multi-edge lineage, distinct branch paths, distinct register provenance, aligned/end-exclusive text boundaries, invalid parent roots/pages/budgets, malformed registers, and exact table-write overlap boundaries (TABLE_START, TABLE_END-8, partial TABLE_END-4, below-table and end-exclusive).

The exact-main test verifies the pinned main, both parent report sizes and SHA-256 values, parent summary distributions, all 6053 edge records and the 42 reconstructed signatures. All runtime/ABI flags remain false. No hook, game-byte mutation, Uzuy run or gameplay test is part of this slice.


## 2026-11-29 upstream refresh and exact-main failure repair

The research gate was rechecked against live primary repositories before this repair:

- NSC-ModManager latest release remains [2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), published 2026-08-30. Tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current main `276116ebf5ba398a867793cb02ee6c33c0927645`; parser Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`. The release notes explicitly add **Switch Projectiles Target**. Its XFBIN parser keeps BIN2 size as `(BE32[0x24] - 1) * 0x10`.
- NSC-Toolbox latest release is also [2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main `6f780cb6814f07e03c16b3e78d97dde4e4368983`; parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`. It retains the PathCount accessor and separately adds `BE32[0x3C] * 4` for `GetFirstChunkIndex`. This is a real PC parser divergence, not a Switch runtime contract.
- The pinned PC API source was directly re-read at [UltimateStormAPI commit a2d0f220](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp), blob `d7c5dbbebd60415f8d304321f083897658a86146`, against parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`, blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6`. Commands 27/28 (Start/Stop Deflect via `SetProjectileDeflection(player, true/false)`) pre-exist in the parent; command 29 (`TakeOverEnemyProjectiles`) is new in 2.1.2.1. The new implementation uses Windows APIs, PC object offsets, `GetTickCount64`, mutex-protected containers and a 250 ms stale-object window. None is evidence for a Switch hook or portable ABI. Repository `pc_api_source_commit` is already the 2.1.2.1 commit; do not mislabel it as an older pin.
- REA was checked at [morluto/rea main](https://github.com/morluto/rea), commit `4dafa3a58e0b7d023798bc669142be0b3f259b43`, README blob `d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b`. It is a general reverse-engineering agent, not a CRI CPK format authority.
- An independent CRI reader was inspected at [PyCriCodecsEx cpk.py](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py), commit `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`, Git blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c`. It parses the 0x800-byte CPK header/UTF region, seeks TOC offsets from file start, applies a 0x800 base to TOC FileOffset values, and uses ContentOffset plus Align for ITOC streams. This reference does not prove this game's runtime archive precedence.
- Game input remains the tracked Switch v1.70 `main`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`, Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`. The targeted workflow re-hashes this exact file before analysis.

### Exact-main failure and minimal repair

The latest branch head before repair was `10c3cd0679e90f8bf15620013f1127ae12ed1e40`. Push run [46254010192](https://github.com/Anovvoldigoad/switchmain/actions/runs/46254010192), job `141318425455`, completed FAILURE. The raw log confirms that all producer run/job checks, artifact downloads, source manifests, parent-report byte/SHA checks, pinned dependency blob checks and original-main SHA/size checks passed. The analysis then stopped at `inspect()` with `NameError: TABLE_END is not defined`: the analyzer used the upper table bound but imported only `TABLE_START`.

Repair: import `TABLE_END` from the same pinned `native_fileload_table_cfg` module and add a direct regression that imports `TABLE_END` through the follow-up analyzer and compares it to the canonical table bound. Existing synthetic write-overlap boundary tests remain in place. The corrected exact-main run must still determine the 42 child-window metrics; no outcome is predeclared.

Falsifiable next result: the exact-main test either completes all 42 deduplicated target/register/path windows while retaining all 6,053 source edges, or fails with a new concrete trace/test error. This remains bounded host/static analysis only; it does not prove ABI, ownership, callbacks, lifecycle, archive winner, Uzuy or gameplay.


## 2026-11-29 — Corrected exact-main run completed

The repair commit is `9e1de536a87ac5ecca409d745f6b91d05d197fce`, parent `10c3cd0679e90f8bf15620013f1127ae12ed1e40`. Targeted run [46254944467](https://github.com/Anovvoldigoad/switchmain/actions/runs/46254944467), job `141321361300`, completed SUCCESS and its raw log was inspected. The log confirms all parent run/job checks, authenticated downloads, report SHA/size checks, source manifest, helper blob pins and original-main SHA passed, then the exact-main test emitted `PINNED_FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_TEST_PASS synthetic_groups 4 edges 6053 seeds 42 STATIC_ONLY`.

Artifact ID `15307476876`, name `FILELOAD_RESUME_NEXT_HOP_FOLLOWUP_STATIC_EVIDENCE`; ZIP 57,142 bytes / SHA-256 `4643509029b1082d7ab90f47558debce01706fd2b12d3cf429df320c39a74960`. Report `native_fileload_resume_next_hop_followup.json`: 4,297,494 bytes / SHA-256 `5dbf019d72b713df2afc5ee6f88c8d4e04293f7c3ff739550476dad10352dedb`. `SOURCE_SHA256SUMS.txt` pins analyzer `be303d9755804d3ba277b42c8232b0fe317d16edf6eaf850db1b9bfe82585186`, test `8cb0736bfccd4352e514500b532084ff7584fa0c784a84152ae16b2a72e21c7b`, workflow `ea5a895f68a684dddfba81065e253a7d3b011ea2c8d2a0e890339ee7732b275e`, and original main `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

Measured summary: 6,053 parent edges; 42 unique target/register/path signatures; 6,011 duplicate records preserved; 35 complete child windows; 7 state-budget-exhausted windows; 39 next-hop edges; zero direct table reads/writes/indexed accesses, zero memory-loaded aliases, zero ambiguous pointer loads, six call barriers and zero undecodable words. The 7 incomplete windows are six distinct branch paths at `0xc14228` and one at `0xcd6678`. The 39 edges target `0xc1422c` (6), `0xc14254` (3), `0xc1425c` (3), `0xc14268` (6), and `0xc1427c` (21).

The separate release-flag guard [46254944498](https://github.com/Anovvoldigoad/switchmain/actions/runs/46254944498), job `141321361495`, also completed SUCCESS; raw log inspected; all three release flags remain false. Static results do not prove runtime values, function identity, native consumer ABI, object ownership/lifecycle, archive precedence, ARM64 execution or Uzuy.

Next: resume the 7 exhausted windows with a 4096-state cap and trace the 39 outgoing edges; do not repeat the 35 completed windows.
