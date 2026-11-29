# FileLoad X22 source-cell anchor retention and X20 BSS field census

Date: 2026-11-28
Branch: `port/full-api-v170`
Parent HEAD: `963bdb25a61a5bb0e43e2bf3f852dd040baca2d4`
State: VERIFIED_STATIC_CI_ONLY

## Research-first primary sources

| Source | Exact release/commit | Relevant source identity and result |
|---|---|---|
| [NSC-ModManager](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Release `2.1.2.1`, published 2026-08-30; tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current main commit `276116ebf5ba398a867793cb02ee6c33c0927645` | `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` declares the 0x44-byte XFBIN header; `BinaryReader.cs` blob `cc49eedef1578b37d381d23f5f09ac2567009149` contains explicit little- and big-endian readers. |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Release `2.1.2.1`, published 2026-08-30; tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main commit `6f780cb6814f07e03c16b3e78d97dde4e4368983` | `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525` independently declares the same 0x44-byte header; `SkillEditorModel.cs` blob `e165471682e4a7aed91094ef07f92df271f31639`. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12` | `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`. Command 27 enables and command 28 disables projectile deflection; command 29 is new in this commit and calls `TakeOverEnemyProjectiles`. The Windows PC implementation reads player-side offset 0xE60 for 1.70, uses `GetTickCount64`, `std::mutex`, and 250 ms freshness/expiry windows. This is not a Switch ABI or safe port recipe. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | Commit `82488818cd72f65c30328a4df6734708366d1ffe` | `docs/format.md` blob `245e5696156c211025057e64885059bd1a79f3d1` documents big-endian CPK/@UTF packet fields and little-endian CRILAYLA headers. It is a format reference, not proof of Storm archive precedence. |
| [REA](https://github.com/morluto/rea/tree/21cfc809bc9465b4c39d0f14874bdbbd58159f44) | Commit `21cfc809bc9465b4c39d0f14874bdbbd58159f44` | `docs/guides/native/binary-diagnostics.md` blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` explicitly requires a Linux x64 host for its offline ELF diagnostics; AArch64 is a target object profile, not a live Switch register or lifecycle trace. |
| Pinned Switch v1.70 original main | Repository blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`; 27,701,509 bytes | Required SHA256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`; exact-main Actions tests verify this before interpreting addresses. |

## Byte-level baseline and failure diagnosis

The pinned source chain is:
- `0x45b684`: ADRP X22, page `0x2143000`.
- `0x45b688`: LDR X22,[X22,#0x488], giving cell `0x2143488`.
- `0x45b690`: LDR X20,[X22,#0x6da8`.

The exact source cell `0x2143488` is in the data segment, has raw bytes `0000000000000000`, and has one `R_AARCH64_RELATIVE` relocation with addend `0x21a5710`. The derived link-time field address is `0x21ac4b8`, in BSS; its raw bytes are zero and it has no file-backed relocation. These are link-time/static facts only.

The prior exact-main report from failed run [46166783564](https://github.com/Anovvoldigoad/switchmain/actions/runs/46166783564), job `141045978135`, artifact `15271888393`, report SHA256 `f80934483c49201e24004f5d1a1240b496df005255620580d51224e1e9d0ef71`, showed:
- source pointer page `0x2143000`: 44,208 ADRP candidates, 4,096 evenly sampled, 40,112 omitted;
- the exact required ADRP site `0x45b684` was not in the sample;
- cross-page scan correctly remained incomplete, but the X20 field read at `0x45b690` was absent (`pinned_x20_read_reproduced=false`, zero direct reads);
- the test then incorrectly asserted `cross_page_provenance_scan_complete=true`, contradicting the deliberate non-exhaustive sampling policy.

The correction does not promote the sampled scan to complete. It adds an explicit required-reference set to the bounded scanner. For the X22 field trace it retains exact anchor `(0x45b684, X22)` while keeping the page cap at 4,096, deterministically replacing the nearest non-required interior sample where possible. The selected-site SHA256 and required anchor are emitted in the report. Global cross-page completeness remains false whenever any page is sampled.

## Falsifiable regressions and expected report semantics

- Synthetic six-reference page with a three-reference cap must retain required site `0x10/X12`, preserve first/last sample endpoints, keep exactly three references, and report one forced anchor.
- Wrong destination-register anchor and invalid site/register are rejected.
- Authentic pinned-main test requires the source page sample to contain exactly `0x45b684/X22`, retains 4,096 selected references, and reproduces the exact X20 read at `0x45b690`.
- Expected status is deliberately split: `cross_page_provenance_scan_complete=false` (sampled source page), `field_page_direct_scan_complete=true` (target BSS page fully scanned), `selected_page_cfg_complete=false`, and `pinned_x20_read_reproduced=true`.

## Scope limits

This is host-side static analysis plus synthetic regressions. It does not resolve runtime relocation or loaded register values, object identity, producer identity, function extent, the `BR X2` target, native consumer ABI, ownership/lifecycle, callback, lock/unlock, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy, or gameplay. No runtime hook or original game-byte modification is added. Preserve Sakura aura107, both Event236 variants, and all three release flags as false.


## Successful exact-main CI evidence

Implementation commit `d6e03f3a027203704e11ad55306a61da492ade5b`, parent `963bdb25a61a5bb0e43e2bf3f852dd040baca2d4`, was verified by direct push run [46167858188](https://github.com/Anovvoldigoad/switchmain/actions/runs/46167858188), job `141049311614`, COMPLETED SUCCESS. The raw job log was fetched and inspected. It contains:

- `PINNED_FILELOAD_TABLE_CFG_PASS candidate_adrp_refs 61914 traced_adrp_refs 21386 sampled_pages 2 skipped_pages 0 direct_accesses 34 indexed_accesses 9 branch_path_writes 32 static_pointer_cells 214 loaded_aliases 1617 unknown_bound_loop_widening_refs 364 unknown_bound_loop_widenings 479 copy_back_loop_widenings 2 remaining_state_budget 1`.
- `PINNED_FILELOAD_X22_X20_BSS_FIELD_TRACE_PASS x22_cell 0x2143488 x22_rela_addend 0x21a5710 x20_cell 0x21ac4b8 x20_raw 0x0 x20_relocation none x20_addends none field_reads 1 field_writes 1 field_read_sites 0x45b690 field_write_sites 0x45b6bc cross_page_trace_complete False field_page_scan_complete True`.

X22 artifact [15271434792](https://github.com/Anovvoldigoad/switchmain/actions/runs/46167858188/artifacts/15271434792): ZIP SHA256 `c71b4f8c54196edc8d482c9a871e4e24148b822df705a06ce261fb0cef3efbdb`; JSON SHA256 `e4d26a3a7e2fe65ff04fef37fa4dddf074e035ec367dd491f9d4bdba8fb2cc47`, 9,947,901 bytes. Table CFG artifact [15271554827](https://github.com/Anovvoldigoad/switchmain/actions/runs/46167858188/artifacts/15271554827): ZIP SHA256 `218630208d25160944e623cec0d6d4ef94e76637086a6df718e3fef24e945c91`; JSON SHA256 `6b95d43b9d07cced5bac23d49ea67d35d4ba6e0c278991efe058d12dc4e5ba6f`, 43,873,176 bytes. The source hash manifest SHA256 is `0c95f584f118b41ea5dc794a96e8d37226a9df0f885e3f9f7cb1eb49880b24ed`.

The reports both retain the pinned original-main SHA256. The one read/write is a bounded static access witness only; no runtime value, owner, global writer census, native consumer ABI or lifecycle is established.
