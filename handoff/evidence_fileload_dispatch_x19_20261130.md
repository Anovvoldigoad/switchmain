# FileLoad BR X2 argument provenance — X19 preservation slice

Date: 2026-11-30
Branch: port/full-api-v170
Implementation state after corrected regression: IMPLEMENTED_PARTIAL_PENDING_CI
Parent HEAD: 40eac45e9848e304251cb4acffc9f350be45cd7d

## Research-first source refresh

The upstream sources were fetched independently before selecting this slice:

| Primary source | Exact pin | Relevant source identity / finding |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | tag 502c38d3ee832509f9ee3951b7d3339826538fec; main 276116ebf5ba398a867793cb02ee6c33c0927645 | XfbinParser.cs blob faf79d588fd8beb3f5761faebedd2252853b2f2b. The pinned parser retains the 0x44-byte header and GetBin2SectionSize based on GetPathCount * 0x10. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | tag 789fe96f99cdaa77f952b90b563c6e3f49b6d697; main 6f780cb6814f07e03c16b3e78d97dde4e4368983 | XfbinParser.cs blob 86c63708edf2698b5bc1c2a54c0480cce014b525. It independently keeps the 0x44-byte header and BE section sizes, and adds a distinct GetBin2SectionSize2 reading BE32 at offset 0x3C then multiplying by four. This is not interchangeable with the ModManager accessor. |
| [UltimateStormAPI MovesetPlus](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp) | main a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc; blob d7c5dbbebd60415f8d304321f083897658a86146 | Commands 27/28 enable/disable projectile deflection; command 29 takeover uses Windows GetTickCount64, std::mutex, a 250 ms pending window and PC 1.70 offset 0xE60. This is PC-only behavior, not Switch ABI. |
| [PyCriCodecsEx CPK parser](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py) | main e4e28137f3c9516272f2d0e34fdf83bb7e820a51; blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c | CPK parser reads ContentOffset and Align from decoded metadata; do not treat this as proof of Storm archive precedence. |
| [CriFsV2Lib CpkReader](https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs) | main 169b001c748dfffc28c9fc14fcec269dd45e6eec; blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f | Independent reader derives table offsets through its own helper path; it is not treated as a substitute for the game implementation. |
| [CriPakTools CPK](https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs) | main 0dbd2229f7c3b519c67d65e89055fd4e610d6dca; blob d77b91dde91863a54ce095eb219cdb7fe29ec688 | Independent CRI CPK implementation; it does not establish the Switch game's archive winner or async unbind policy. |
| [REA](https://github.com/morluto/rea/commit/8306fba96094653ebd617b58d455d79154979e6a) | latest main 8306fba96094653ebd617b58d455d79154979e6a (2026-11-30) | Current REA commit updates Ghidra/JDK remediation; REA remains a general reverse-engineering agent, not a CRI CPK specification or live Switch debugger. |
| Pinned Switch v1.70 original main | Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e; 27,701,509 bytes | SHA256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. Exact-main CI re-hashes these bytes. |

## Falsifiable hypothesis and exact instruction chain

The helper entry is 0x116b390. The exact pinned words are:

- 0x116b394: f4 4f 01 a9 — STP X20,X19,[SP,#0x10].
- 0x116b398: f3 03 00 aa — MOV X19,X0.
- 0x116b39c: 05 01 00 94 — BL 0x116b7b0.
- 0x116b3a0: f4 03 00 aa — MOV X20,X0.
- 0x116b3a4: f7 07 00 94 — BL 0x116d380.
- 0x116b3a8: e1 03 00 2a — MOV W1,W0.
- 0x116b3ac: e0 03 14 aa — MOV X0,X20.
- 0x116b3b0: 1f 01 00 94 — BL 0x116b82c.
- 0x116b3c0: e1 03 13 aa — MOV X1,X19.
- 0x116b3c4: 02 2d 40 f9 — LDR X2,[X8,#0x58].
- 0x116b3d0: 40 00 1f d6 — BR X2.

The hypothesis is deliberately falsifiable: X1 at the indirect branch is the helper-entry X0 only if the existing recursive machine-code/stack-alias proof establishes X19 preservation across all three exact direct callees (0x116b7b0, 0x116d380, 0x116b82c). X20 preservation across 0x116d380 is separately required to retain the first callee's X0 result for the third direct call. Any unresolved indirect call, out-of-window edge, unknown stack alias or unbalanced restore must fail closed.

## Scope and non-claims

This is a bounded 0x200-byte-per-callee static proof using exact original-main bytes and the existing recursive register-preservation analyzer. It does not assume a Windows PC calling convention or any custom engine ABI. A bounded callee window is not promoted to a function extent. Even if the X1 source is proven, the BR X2 loaded target value, object type, callback/vtable identity, ownership/lifetime, lock/unlock, async completion, rollback/unbind/destructor and archive precedence remain unresolved. No runtime hook, original-main modification, emulated ARM64 execution, Uzuy launch or gameplay claim is permitted.


## Exact-main failure analysis and corrected proof boundary

The first targeted push was run directly from the Actions runs API on commit 40eac45e9848e304251cb4acffc9f350be45cd7d: run 46339859416, job 141588695363, COMPLETED FAILURE. The raw job log was inspected. The failure was the test's overly strong assertion that all three direct callees preserve X19; the pinned bytes do not yet prove that assertion.

The first callee 0x116b7b0 has a local X19 save at 0x116b7b0 and restores at 0x116b7cc / 0x116b824; its bounded stack analysis reports local_restore_on_all_returns=true. However, the nested call stack proof remains false:
- 0x116b7e0 BL 0x12f3690 reaches a four-word PLT thunk ending in BR X17; the already-verified relocation resolver names the import __cxa_guard_acquire at GOT slot 0x2141ef8. This is relocation metadata only; runtime binding and the imported implementation remain unverified.
- 0x116b810 BL 0x290 reaches a bounded code window with three memory writes while X19's save slot is protected. The target base for two record stores comes from a pointer loaded at 0x2143460; its runtime value is unavailable, so aliasing with the caller stack cannot be excluded. The analyzer correctly returns UNKNOWN_MEMORY_ALIAS_STORE.
- 0x116b818 BL 0x12f36a0 reaches a PLT thunk ending in BR X17; its relocation names __cxa_guard_release at GOT slot 0x2141f00. Again, this does not prove runtime binding or implementation behavior.

The other two direct callees (0x116d380 and 0x116b82c) preserve X19 in their bounded machine-code windows, and X20 is preserved across 0x116d380. Therefore the corrected result is deliberately partial: 2/3 X19 call paths are proven; the first remains unresolved; X1 at 0x116b3c0 is sourced from current X19 but is not attributed to helper-entry X0. The implementation attaches relocation-backed names to the two PLT barriers while retaining runtime_binding_verified=false.

## Research refresh — 2026-11-30

- NSC-ModManager latest release API confirms tag 2.1.2.1 (tag commit 502c38d3ee832509f9ee3951b7d3339826538fec); current main is 276116ebf5ba398a867793cb02ee6c33c0927645, parser blob faf79d588fd8beb3f5761faebedd2252853b2f2b.
- NSC-Toolbox latest release API confirms tag 2.1.2.1, published 2026-08-30T15:00:53Z, tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; current main is 6f780cb6814f07e03c16b3e78d97dde4e4368983. Parser blob 86c63708edf2698b5bc1c2a54c0480cce014b525; SkillEditorModel.cs blob e165471682e4a7aed91094ef07f92df271f31639; SkillEditorViewModel.cs blob 870af492c41f26c2aab07c216b6fa5fd00ac2cbf. The 2.1.2.1 release notes explicitly add Switch Projectiles Target; the editor model/view-model expose projectile fields but do not define Switch runtime ownership semantics.
- UltimateStormAPI MovesetPlus.cpp current main a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, blob d7c5dbbebd60415f8d304321f083897658a86146; parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12, blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6. Commands 27/28 (SetProjectileDeflection true/false) already exist in the parent; command 29 (TakeOverEnemyProjectiles) is new in 2.1.2.1. The implementation uses PC 1.70 player offset 0xE60, Windows IsBadReadPtr / GetTickCount64, mutex-protected maps and a 250 ms pending window; it is not a Switch ABI or portable hook.
- PyCriCodecsEx current source e4e28137f3c9516272f2d0e34fdf83bb7e820a51, CPK blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c; ITOC extraction reads ContentOffset and Align, and TOC file offsets are based on ContentOffset.
- CriFsV2Lib current source 169b001c748dfffc28c9fc14fcec269dd45e6eec, CpkReader.cs blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f, helper blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf. CpkReader records stream ownership and CpkHelper seeks using CpkFile.FileOffset; it is an independent parser, not the Switch engine's archive precedence.
- CriPakTools current pinned source 0dbd2229f7c3b519c67d65e89055fd4e610d6dca, CPK blob d77b91dde91863a54ce095eb219cdb7fe29ec688; it independently reads ContentOffset and Align for TOC/ITOC processing.
- Pinned original main remains Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

The corrected test now asserts the two proven X19 callees, the X20 preservation, the exact first-callee nested barriers and the unresolved X1 origin. Synthetic positive/negative tests cover complete summaries, partial summaries, mismatched PLT targets and empty proof sets. This is a read-only static proof slice; it does not change any game bytes or install hooks.
