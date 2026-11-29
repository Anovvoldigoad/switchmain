# FileLoad liveness-aware state merging — regression correction (2026-11-29)

## Scope and parent

- Repository: `Anovvoldigoad/switchmain`
- Branch: `port/full-api-v170`
- Parent HEAD: `5dd5b535bf8b52f6cb9731e314a021345e17b863`
- Parent tree: `f4846297dba58ddbcd56abd9af9b3af8f8fb4d9f`
- This change updates only two synthetic regression expectations and this evidence note. It does not alter the analyzer, native code, game bytes, hook behavior, or runtime configuration.

## Exact game input and local evidence

- Path: `original/atmosphere/contents/0100FA10190A0000/exefs/main`
- Git blob: `8af900db0d7003255b4ddb3cbd1289cd5a15458e`
- Size: 27,701,509 bytes
- Required SHA-256: `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`
- The source is present in the repository tree. The dedicated CI workflow re-hashes it before analysis; no local substitute or synthetic main is accepted.

## Research-first source record

1. **NSC-ModManager 2.1.2.1** — release tag `2.1.2.1` resolves to commit `502c38d3ee832509f9ee3951b7d3339826538fec`; published 2026-08-30. Release asset `NSC-ModManager.rar` SHA-256 `bb0a9eb17fef731250fc5f955e6ef526f3c059faacb8ce2ba15c4988ff8ffa7a`. Latest inspected main commit: `276116ebf5ba398a867793cb02ee6c33c0927645`. `XfbinParser.cs` Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` (6,937 bytes). It reads BIN1 size at `0x38`, computes BIN2 as path-count × `0x10`, and reads the animation-related size at `0x40`.
   - Release: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1
   - Parser: https://github.com/TheLeonX/NSC-ModManager/blob/276116ebf5ba398a867793cb02ee6c33c0927645/XfbinParser.cs

2. **NSC-Toolbox 2.1.2.1** — release tag resolves to `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; published 2026-08-30. Latest inspected main commit: `6f780cb6814f07e03c16b3e78d97dde4e4368983`. `XfbinParser.cs` Git blob `86c63708edf2698b5bc1c2a54c0480cce014b525` (7,480 bytes). In addition to the BIN1 and path-derived BIN2 sizes, Toolbox has `GetBin2SectionSize2`: a big-endian 32-bit value at `0x3C`, multiplied by four, included in `GetFirstChunkIndex`. This is a concrete parser difference from ModManager's `GetFileSectionIndex`; do not silently conflate the two offsets.
   - Release: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1
   - Parser: https://github.com/TheLeonX/NSC-Toolbox/blob/6f780cb6814f07e03c16b3e78d97dde4e4368983/XfbinParser.cs

3. **UltimateStormAPI 2.1.2.1 source** — commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; `xinput9_1_0/MovesetPlus.cpp` Git blob `d7c5dbbebd60415f8d304321f083897658a86146` (115,197 bytes). The source exposes command 27 (Start Deflect), command 28 (Stop Deflect), and command 29 (Switch Projectiles Target / `TakeOverEnemyProjectiles`). The 2.1.2.1 commit adds command 29 and its state/transfer path. This is Windows PC implementation evidence only; it does not establish a Switch consumer ABI or authorize a Switch hook.
   - Commit: https://github.com/TheLeonX/UltimateStormAPI/commit/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc

4. **PyCriCodecs** — inspected commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; `PyCriCodecs/cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, `utf.py` blob `d1662d140a48cae37a6696213ee441aed4076edb`. Its TOC extraction path uses a fixed `0x800` relative base, while ITOC extraction starts from `ContentOffset` and applies `Align`.
   - Source: https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111

5. **cpk-runtime** — inspected commit `82488818cd72f65c30328a4df6734708366d1ffe`; `src/cpk.c` blob `2c61775f377a3b20384566eb35b7a78293b7a939`, `docs/format.md` blob `245e5696156c211025057e64885059bd1a79f3d1`. Its format notes define the TOC offset base as `min(TOC packet offset, ContentOffset)`, explicitly noting tool variation. This differs from PyCriCodecs' fixed `0x800` rule. The implementation validates @UTF/TOC bounds; it does not prove this game's archive precedence.
   - Source: https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe

6. **REA** — the previously pinned REA source is retained as a reverse-engineering workflow reference, not treated as a CRI CPK format specification. CPK byte-layout claims above are grounded in the two independent parser implementations and their source/docs.

## Regression failure analysis on parent HEAD

- Continuation run `46241371644`, job `141278697847`, failed at `tests/test_native_fileload_budget_loop_continuation.py:325`: it asserted `liveness_state_merges == 0` for a register that is consumed by the synthetic STR and is dead only after that instruction.
- Resume run `46241371664`, job `141278697916`, failed at `tests/test_native_fileload_budget_loop_resume.py:168`: it required the merged and unmerged traversals to have identical total state counts, even though a dead register can be merged after its last memory use.
- Foundation run `46241371634`, job `141278697920`, completed successfully. Its log includes `RELEASE_FLAGS_FALSE_STATIC_CI_GUARD_PASS 26 NO_UZUY_PROOF`.
- Table-pointer run `46241371639`, job `141278697738`, completed successfully. Its raw log reports 61,914 ADRP references, 96 target-page out-of-window edges, 399 pointer-budget follow-up edges, and explicitly `NO_ABI_NO_OWNER_NO_ARCHIVE_PRECEDENCE_NO_UZUY_CLAIM`.
- Prior continuation baseline run `46240613817`, job `141276333881`, completed successfully with 19/19 original parent windows still budget-exhausted, 39 next edges, 33 complete / 6 exhausted next windows, and no table writes. This is bounded static evidence, not a consumer proof.

## Correct semantics and falsifiable assertions

The liveness-aware state key may omit a register only where the bounded backward CFG says it is not live-in. Conditional successors are unioned. Calls and out-of-window successors conservatively preserve every tracked register. The merge metric counts merges anywhere in the slice, including a valid merge at the RET after a register's last use; therefore a global expectation of zero merges is incorrect.

The corrected synthetic assertions require:
- the two distinct X9-derived table writes (`TABLE_START + 4` and `TABLE_START + 8`) to survive the STR where X9 is live;
- any later liveness merge to occur only without losing those two access witnesses;
- the distinct X8 case to retain the same table-write address set as the unmerged traversal, while permitting the total state count to fall after X8's final use.

No analyzer output is reclassified as native ABI, ownership, async lifecycle, archive precedence, or Uzuy runtime evidence.
