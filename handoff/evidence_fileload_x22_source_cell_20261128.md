# FileLoad X22 source-cell probe

Date: 2026-11-28
Branch: port/full-api-v170
Parent HEAD: bdd94cf4db30309bcc6055d96bd924b15c21bce7
State before CI: IMPLEMENTED_PENDING_CI

## Research-first primary sources

| Source | Exact release/ref | Source hash / identity | Relevant finding |
|---|---|---|---|
| [NSC-ModManager](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Release 2.1.2.1, published 2026-08-30; tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; main commit 276116ebf5ba398a867793cb02ee6c33c0927645 | XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b | PC XFBIN parser uses a 0x44-byte header. This is source-format evidence, not Switch consumer ABI. |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Release 2.1.2.1, published 2026-08-30; tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; main commit 6f780cb6814f07e03c16b3e78d97dde4e4368983 | XfbinParser.cs Git blob 86c63708edf2698b5bc1c2a54c0480cce014b525 | Independently confirms the 0x44-byte header; its Bin2 size helper differs from ModManager's parser surface and must not be collapsed into an assumed universal decoder. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12 | Current MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146; parent blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6 | Current source adds command 29 TakeOverEnemyProjectiles; the parent already has commands 27/28 SetProjectileDeflection. Command 29 uses PC 1.70 offset 0xE60, GetTickCount64, std::mutex and 250 ms windows. These Windows mechanics are not Switch ABI. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111) | Commit 755055ee7b056c9c1aefc6505a3daa3e45e2e111 | cpk.py blob 2ed2cbb2c6112124013ab52755dba8a443e91306; utf.py blob d1662d140a48cae37a6696213ee441aed4076edb; chunk.py blob aab0cf82b7ce599811762bda3a089cb0f8aa41b4 | Independent CPK/@UTF implementation reference. Its TOC path uses a fixed 0x800 offset base in the observed code. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | Commit 82488818cd72f65c30328a4df6734708366d1ffe | docs/format.md blob 245e5696156c211025057e64885059bd1a79f3d1 | Independent CPK notes describe BE CPK/@UTF framing and TOC base min(TocOffset, ContentOffset), conflicting with PyCriCodecs' fixed 0x800 TOC base. No universal CPK offset rule or Storm archive precedence is inferred. |
| [REA](https://github.com/morluto/rea/tree/21cfc809bc9465b4c39d0f14874bdbbd58159f44) | Latest repository commit 21cfc809bc9465b4c39d0f14874bdbbd58159f44 (2026-11-28) | binary-diagnostics.md blob 76da9004df7abee2831a2b1d9bc32e99d0e03f1c | Current offline diagnostics support ELF64 little-endian AArch64 on a Linux x64 host with pinned pwntools/pyelftools/Unicorn. This is offline object analysis, not live Switch register or lifecycle evidence. |
| Pinned Switch v1.70 original main | Repository blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e; 27,701,509 bytes | SHA256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9 | Exact byte input is enforced by the new CI test before any address claim. |

## Pinned byte hypothesis

The prior X20 provenance report found:

- 0x45b684: ADRP X22, page 0x2143000.
- 0x45b688: LDR X22, [X22, #0x488].
- The effective source cell is 0x2143000 + 0x488 = 0x2143488.
- 0x45b690: LDR X20, [X22, #0x6da8].

Separate FileLoad registration evidence records a 24-byte registration-record base candidate at 0x2161230; the 64-slot cleanup table is [0x4371800, 0x4371A00). These are distinct structures unless an exact cell/relocation proves a connection.

Falsifiable hypothesis: the file-backed or relocated 64-bit cell at 0x2143488 may contain or relocate to the registration-record base candidate 0x2161230. The probe reads the exact eight bytes, segment/BSS region, and only RELA records whose destination is exactly 0x2143488. A raw match or RELATIVE addend match is link-time evidence only; it does not establish runtime relocation, object identity, ownership, or consumer ABI. A mismatch falsifies this proposed link.

## Implementation and regressions

- Source: tools/portlib/native_fileload_x22_source_cell.py.
- Test: tests/test_native_fileload_x22_source_cell.py.
- ADRP/LDR decoding is delegated to the already-tested bit-level decoder; the new test adds wrong-register, wrong-destination, wrong-opcode and unaligned-PC negatives.
- Cell probing is bounded to one aligned eight-byte mapped address and validates DT_RELA/DT_JMPREL tag pairs.
- Synthetic coverage includes plain bytes, one R_AARCH64_RELATIVE row, ambiguous duplicate relocation rows, unaligned/out-of-range cells and incomplete dynamic-tag pairs.
- Authentic input is the pinned original main SHA256 above. No main bytes are changed.

## CI and result

CI evidence is pending for this first implementation commit. The test will print the exact source-cell bytes, segment region, raw 64-bit value, relocation status and addends so the final checkpoint can pin the byte-level result.

## Limits

Static host analysis only. The probe does not resolve runtime relocation, loaded X22/X20 values, object identity, function identity, BR X2 target, native consumer ABI, ownership/lifecycle, callback, lock/unlock, async, rollback/unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy or gameplay. No runtime hook is installed. Preserve original main SHA, Sakura aura107 and both Event236 variants; all gameplay release flags remain false.
