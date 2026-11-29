# FileLoad resumed-loop next-hop trace — research and reproducible evidence

Date: 2026-11-29
Repository: Anovvoldigoad/switchmain
Branch: port/full-api-v170
Parent HEAD: 015319f1fde5916303239da2ce0903fdc575ca33
Initial state: PENDING_CI

## Research-first primary sources

All source pins below are immutable. Git blob IDs are source hashes, not SHA-256 file digests.

1. **NSC-ModManager 2.1.2.1** — release https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1; release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; inspected main `276116ebf5ba398a867793cb02ee6c33c0927645`; `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` (6,937 bytes). Header is `0x44`; BIN1 size is at `0x38`; BIN2 size is `PathCount * 0x10`; animation size is a big-endian value at `0x40`; FileSectionIndex uses the path-derived BIN2 size. Source: https://github.com/TheLeonX/NSC-ModManager/blob/276116ebf5ba398a867793cb02ee6c33c0927645/XfbinParser.cs

2. **NSC-Toolbox 2.1.2.1** — release https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1; release tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; inspected main `6f780cb6814f07e03c16b3e78d97dde4e4368983`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525` (7,480 bytes). It retains `PathCount * 0x10` but adds a big-endian u32 at `0x3C`, multiplied by four, for GetFirstChunkIndex. This differs from ModManager's FileSectionIndex; do not conflate the two offsets. Source: https://github.com/TheLeonX/NSC-Toolbox/blob/6f780cb6814f07e03c16b3e78d97dde4e4368983/XfbinParser.cs

3. **UltimateStormAPI 2.1.2.1 vs parent** — current commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`; current `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146` (113,877 bytes), parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6` (110,453 bytes). Both have commands 27/28 Start/Stop Deflect; 2.1.2.1 adds command 29 TakeOverEnemyProjectiles. The implementation uses Windows APIs, GetTickCount64, IsBadReadPtr, mutexes, PC offsets and a 250 ms stale-object window. This is PC-only evidence, not Switch ABI. Source: https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp

4. **Independent CPK references** — PyCriCodecs commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`, `cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306` (40,338 bytes): TOC uses fixed `0x800` relative base; ITOC uses ContentOffset and Align. Source: https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/cpk.py
   - cpk-runtime commit `82488818cd72f65c30328a4df6734708366d1ffe`, `cpk.c` blob `2c61775f377a3b20384566eb35b7a78293b7a939` (35,895 bytes), format doc blob `245e5696156c211025057e64885059bd1a79f3d1` (11,943 bytes): TOC base is min(TOC packet offset, ContentOffset). The independent readers differ; neither proves this game's archive precedence. Sources: https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/src/cpk.c and https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/docs/format.md

5. **REA** — latest inspected main `4dafa3a58e0b7d023798bc669142be0b3f259b43`; binary-diagnostics guide blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` (38,277 bytes). It documents offline ELF64 AArch64 structural diagnostics on an x64 host, not a live Switch tracer or ABI source. Source: https://github.com/morluto/rea/blob/4dafa3a58e0b7d023798bc669142be0b3f259b43/docs/guides/native/binary-diagnostics.md

6. **Pinned Switch bytes** — original main Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

## Authenticated parent artifacts

- Resume run [46242979043](https://github.com/Anovvoldigoad/switchmain/actions/runs/46242979043), job `141283731909`, push on `015319f1fde5916303239da2ce0903fdc575ca33`, completed success. Artifact `15302353884`; ZIP SHA-256 `06bf0427c61b3f1ede06d9e893e69dc5810b6b328d8dd0ec78a828f04ba07784`. Resume JSON 2,667,003 bytes / SHA-256 `d31f5c5f10ca865b6234d1e31b2570ceacbc260b908965312c86740e3ce89218`.
- Table-pointer run [46212118154](https://github.com/Anovvoldigoad/switchmain/actions/runs/46212118154), job `141187929661`, push on `93cb4efe8185d1d526d8c07d8f3f8d5540be24b0`, completed success. Parent JSON 202,329,303 bytes / SHA-256 `ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836`; 214 unique static pointer cells.

## Three resumed loops and child-trace hypothesis

The original 256-state parent windows were incomplete. The exact-main continuation re-ran each at 4096 states; all three remained incomplete and emitted 281 unique target/register/path signatures:

| Root | Edges | Targets |
|---|---:|---|
| `0xab42e8` | 3 | `0xab43ec`: 3 |
| `0xc14000` | 153 | `0xc14128`: 152; `0xc142a0`: 1 |
| `0xcd6574` | 125 | `0xcd6684`: 62; `0xcd66a0`: 63 |

The new analyzer validates every root, window/seed hash, edge address, branch path and register-state mapping, then traces all 281 signatures through distinct `0x100` child windows capped at 256 states. It deliberately keeps two distinct pages separate: the loop-reference page is `0x2143000`, while the 214 static pointer-cell values point into BSS page `0x4371000`. Calls remain barriers. Parent branch-path witnesses are non-exhaustive. The falsifiable question is whether any child exposes direct table accesses or further out-of-window edges; zero results still do not prove a complete writer census.

## Regressions and safety boundary

Positive/boundary tests cover writes at TABLE_START, TABLE_END-8 and TABLE_END-4; negative boundaries cover below-table and end-exclusive addresses. Malformed root, resume site, pointer page, state budget, completion flag, merge mode, window hash, edge target, branch alignment and register state are rejected. Exact-main, resume-report and table-parent bytes are SHA/size pinned; mutated bytes fail closed.

This is read-only host/static analysis. It does not prove function identity/extents, runtime values, native consumer ABI, object type, callbacks, ownership/lifetime, lock/unlock, async completion, rollback, unbind/destructor, archive precedence, emulated ARM64 execution, Uzuy or gameplay. No runtime hook is added. Keep all release flags false and preserve Sakura aura107, Event236 marker `0x4E53 + 0x2A`, and unmarked Event236.

Initial CI run [46249049375](https://github.com/Anovvoldigoad/switchmain/actions/runs/46249049375), job `141302800117`, failed after both parent artifacts and source manifests passed SHA/size checks. The raw log showed a page-domain mix-up: the analyzer compared the static pointer-cell value page `0x4371000` to the loop-reference page `0x2143000`. These are different address domains. The fix now validates `static_pointer_cells.target_page == 0x4371000` while retaining each loop's `target_page == 0x2143000`, with a synthetic regression for this exact confusion. The release-flags run [46249049294](https://github.com/Anovvoldigoad/switchmain/actions/runs/46249049294), job `141302800106`, passed and its raw log was inspected. CI state remains PENDING_CI until the corrected exact-main workflow completes successfully and its raw job log is inspected.
