# FileLoad resumed next-hop follow-up — research and reproducible evidence

Date: 2026-11-29
Repository: Anovvoldigoad/switchmain
Branch: port/full-api-v170
Parent code head: e86b3f078199c46e4eed7806cc9b89c1c5a5a55d
Initial state: PENDING_CI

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
