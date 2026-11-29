# FileLoad initializer: bounded AArch64 execution

Date: 2026-11-30  
Branch: \`port/full-api-v170\`  
Implementation parent: \`b1be1d667a25fe4d7435115310bf64fca7b500ca\`  
Scope: execute the original initializer instructions under Unicorn with one modeled import; no game patch, hook, or engine consumer integration.

## Research-first source pins

- [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1): tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`; parser blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`. The release adds Switch Projectiles Target; it does not establish Switch runtime ABI.
- [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1): tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; parser blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`. Its additional BE32-at-\`0x3C\` × 4 BIN2-size calculation remains distinct from ModManager's \`GetPathCount * 0x10\`.
- [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI): latest checked commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`; MovesetPlus blob \`d7c5dbbebd60415f8d304321f083897658a86146\`. The PC-only projectile takeover path is not transplanted.
- [PyCriCodecsEx](https://github.com/YumYummity/PyCriCodecsEx): checked commit \`e4e28137f3c9516272f2d0e34fdf83bb7e820a51\`; CPK source blob \`b09c4ec36c47fd5c230b2336a4bfe28a9917470c\`.
- [CriFsV2Lib](https://github.com/Sewer56/CriFsV2Lib): checked commit \`169b001c748dfffc28c9fc14fcec269dd45e6eec\`; CpkReader blob \`eee7ad8568c9baead7d29e1be8152d1aa0f7373f\`.
- [CriPakTools](https://github.com/esperknight/CriPakTools): checked commit \`0dbd2229f7c3b519c67d65e89055fd4e610d6dca\`; CPK source blob \`d77b91dde91863a54ce095eb219cdb7fe29ec688\`.
- [REA](https://github.com/morluto/rea): current main checked at \`4170a4ce40084c83a06c0d9b983805ce11aa0352\`; general reverse-engineering workflow only, not a CRI CPK specification.
- Game-specific input: repository file \`original/atmosphere/contents/0100FA10190A0000/exefs/main\`, Git blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`, 27,701,509 bytes; expected SHA-256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`. Exact-main CI rechecks the file bytes before execution.

## Pinned instruction and data layout

The authenticated static report binds the initializer entry to \`0x12154D0\`, the nested \`strlen\` PLT call to \`0x12154DC\`, the GOT slot to \`0x2141F18\`, the NUL-terminated rodata string to \`0x1A9BDA1\`, and the 1,024-byte CRC table to \`0x1B97C84\`.

| Address | Little-endian word | Instruction / data role |
|---|---|---|
| \`0x12154D0\` | \`fe4fbfa9\` | save X30/X19, allocate 16-byte stack pair |
| \`0x12154D4\` | \`000200b4\` | null-pointer fast path |
| \`0x12154D8\` | \`f30300aa\` | copy input pointer X0 to X19 |
| \`0x12154DC\` | \`7d780394\` | BL to \`0x12F36D0\` |
| \`0x12154E8\` | \`097c4092\` | seed X9 from the low 32 bits of returned length |
| \`0x12154F0\` | \`0a4c00d0\` | ADRP X10 for CRC table |
| \`0x12154F4\` | \`4a113291\` | ADD X10, X10, \`0xC84\` |
| \`0x12154F8\` | \`6b164038\` | LDRB W11, [X19], #1 |
| \`0x1215500\` | \`4b596bb8\` | indexed 32-bit table load |
| \`0x1215508\` | \`290500f1\` | decrement X9 |
| \`0x121550C\` | \`61ffff54\` | loop while X9 != 0 |
| \`0x1215510\` | \`e003282a\` | complement W8 into W0 |
| \`0x1215514\` / \`0x1215520\` | \`fe4fc1a8\` | restore X30/X19 and SP |
| \`0x1215518\` / \`0x1215524\` | \`c0035fd6\` | return |

The exact file-backed string is ASCII \`1efc_dmy01\` (10 bytes, SHA-256 \`119d29ffaee2722d7684376adf9f8a86707a4f879c7a62b8c1519217df670ab8\`). The exact table bytes match the canonical CRC-32/BZIP2 big-endian table for polynomial \`0x04C11DB7\` (1,024 bytes, SHA-256 \`0053f121cdcaf9f510a940ba891fb2bccd41487953c5a4c0048c4a3ccdec782e\`). The independently computed candidate is \`0x4EB9C732\`.

## Emulation contract

The test maps only the required original NSO code/data pages, writes the exact original code, string and CRC-table bytes, and redirects the emulator's GOT slot to a four-byte \`RET\` stub. That stub models bounded C-string length and returns its byte count in X0. It is not the Switch libc implementation and is not evidence that the dynamic relocation has been bound at runtime.

The original initializer instructions execute under Unicorn AArch64 for seven cases: pinned original string, null pointer, non-null empty string, one byte, all nonzero byte values, embedded NUL, and the 4,096-byte test bound. The test checks:
- exact return CRC against an independent Python table recurrence;
- actual loop count, X19 input-pointer progression, X9 countdown and X10 table base at each loop iteration;
- X19, SP and X30 restoration on return;
- all observed memory writes remain inside the 16-byte stack save area;
- original main SHA-256 and static report identity.

This is emulated AArch64 execution with a modeled import, not Switch libc execution, a consumer-engine ABI proof, ownership/lifecycle proof, archive precedence proof, Uzuy test or gameplay test.

## Regression and CI

Exact-main workflow result is pending when this evidence note is first committed. The post-run checkpoint must record the final run/job IDs, raw-log inspection, artifact ID and report SHA-256 before this slice is marked verified.


## Guard caller extension (same bounded vertical slice)

The exact original caller block at \`0x117D210..0x117D25C\` is now also emulated. The static report pins its 19 little-endian instruction words, including:
- \`BL 0x12F3690\` to the dynamic \`__cxa_guard_acquire\` PLT;
- \`CBZ W0, 0x117CCA0\` bypass;
- \`BL 0x12154D0\` to the exact CRC initializer;
- post-call stores \`STR W0,[X27,#8]\`, \`STRB W8,[X27,#0xC]\`, and \`STR X23,[X27,#0x10]\`;
- \`BL 0x12F36A0\` to the dynamic \`__cxa_guard_release\` PLT.

The emulation redirects only those three GOT slots to modeled stubs. With acquire returning 1, the original instructions store CRC \`0x4EB9C732\`, initialized flag \`1\`, and string pointer \`0x1A9BDA1\` into BSS payload at \`0x4371D98\`; the release stub receives \`X0=X27=0x4371D98\`. The write footprint is exactly the three 4/1/8-byte payload fields (zeroing then final store) plus the initializer's 16-byte stack save. With acquire returning 0, the exact conditional branch reaches \`0x117CCA0\` without calling the initializer or release stub and without memory writes.

This narrows the caller-side payload dataflow and confirms the same guard pointer reaches the modeled release import for this bounded execution. It still does not identify the BSS object's C++ type or establish real \`__cxa_guard_*\`/libc binding, full function extent, engine ownership, callback, lock semantics, async completion, rollback/unbind/destructor, archive precedence, or Switch gameplay.


## Static release-argument register transfer (2026-11-30)

The caller's post-initializer release sequence is now represented as a separate, falsifiable register-source proof. The original words are pinned at:

| PC | Little-endian word | Meaning |
|---|---|---|
| 0x117D24C | e0031baa | MOV X0, X27 |
| 0x117D250 | 68330039 | STRB W8, [X27, #0xC] |
| 0x117D254 | 770b00f9 | STR X23, [X27, #0x10] |
| 0x117D258 | 12d90594 | BL 0x12F36A0 (dynamic relocation symbol name __cxa_guard_release) |

The exact two intervening store words do not write X0, so X0 at the release call is statically sourced from the post-initializer X27. The regression rejects a changed MOV source, an intervening X0-clobber word, and a truncated release BL. This is narrower than proving that X27 still equals the guard pointer established before the initializer call: the nested imported strlen implementation/runtime binding is not executed or proven by static analysis. Accordingly, release_x0_from_post_initializer_x27_proven is true while release_argument_same_guard_proven remains false. The separate Unicorn run observes the same value only with modeled PLT stubs; it is not real Switch import execution.

## Revalidated primary-source pins (2026-11-30)

- NSC-ModManager release 2.1.2.1: tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; current main 276116ebf5ba398a867793cb02ee6c33c0927645; parser blob faf79d588fd8beb3f5761faebedd2252853b2f2b. GetBin2SectionSize remains GetPathCount * 0x10; GetPathCount reads BE32 at 0x24 then subtracts one.
- NSC-Toolbox release 2.1.2.1: tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; current main 6f780cb6814f07e03c16b3e78d97dde4e4368983; parser blob 86c63708edf2698b5bc1c2a54c0480cce014b525. It retains the same GetPathCount * 0x10 accessor and additionally reads BE32 at 0x3C, multiplies by four, and uses that in GetFirstChunkIndex. The two sizes are distinct.
- UltimateStormAPI current main a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc; MovesetPlus blob d7c5dbbebd60415f8d304321f083897658a86146. Command 29 calls TakeOverEnemyProjectiles; this PC path uses Windows-specific process/locking/timer state and remains unported.
- PyCriCodecsEx e4e28137f3c9516272f2d0e34fdf83bb7e820a51, CPK source blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c: ITOC extraction uses CPK ContentOffset and advances entries by Align.
- CriFsV2Lib 169b001c748dfffc28c9fc14fcec269dd45e6eec, CpkReader blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f, helper blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf: captures initial stream position and derives TOC/content offsets through its table helper.
- CriPakTools 0dbd2229f7c3b519c67d65e89055fd4e610d6dca, CPK source blob d77b91dde91863a54ce095eb219cdb7fe29ec688: independently parses CPK/TOC/ITOC and reads ContentOffset/Align from CPK metadata.
- REA current main at inspection a3be3f429a4ed1c19d2e9b265e6920e702458419; it is a general reverse-engineering agent, not a CRI CPK specification.
- Original Switch v1.70 main remains Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, expected SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9; exact-main workflow checks the full file before producing the evidence report.


## Command 27/28/29 source verification (2026-11-30)

In UltimateStormAPI commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146 dispatches command 27 to SetProjectileDeflection(a1, true), command 28 to SetProjectileDeflection(a1, false), and command 29 to TakeOverEnemyProjectiles(a1). The command-29 body rejects null/unsupported players, uses offset 0xE60 for GameVersion 1.70 (0xC88 otherwise), checks with IsBadReadPtr, obtains time via GetTickCount64, and under std::lock_guard<std::mutex> moves recently active projectile IDs into a pending takeover map with a 250ms expiry. These are PC-specific pointer, Win32 and synchronization assumptions; no Switch command mapping or ABI is inferred.

Primary source URLs and exact pins:
- NSC-ModManager 2.1.2.1 release: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1 ; parser at https://github.com/TheLeonX/NSC-ModManager/blob/276116ebf5ba398a867793cb02ee6c33c0927645/XfbinParser.cs (Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b).
- NSC-Toolbox 2.1.2.1 release: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1 ; parser at https://github.com/TheLeonX/NSC-Toolbox/blob/6f780cb6814f07e03c16b3e78d97dde4e4368983/XfbinParser.cs (Git blob 86c63708edf2698b5bc1c2a54c0480cce014b525).
- UltimateStormAPI: https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp (Git blob d7c5dbbebd60415f8d304321f083897658a86146).
- PyCriCodecsEx: https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py (Git blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c).
- CriFsV2Lib: https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs (Git blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f) and CpkHelper.cs (Git blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf).
- CriPakTools: https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs (Git blob d77b91dde91863a54ce095eb219cdb7fe29ec688).
- REA current main: https://github.com/morluto/rea/commit/a3be3f429a4ed1c19d2e9b265e6920e702458419; general reverse-engineering agent only, not a CRI CPK specification.
- Pinned game main: https://github.com/Anovvoldigoad/switchmain/blob/181ad1341ae3c77901178f7b5eec8eb2e28bb8e9/original/atmosphere/contents/0100FA10190A0000/exefs/main ; Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.
