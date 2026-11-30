# FileLoad atomic-release caller CFG and X0 argument provenance

Date: 2026-11-30
Branch: port/full-api-v170
Implementation parent: 96a987b213af12fe40ea1daf0b3f4a1f7150c016
Diagnostic attempts: 2e69768945e6b35e82208fc228424f8089490aad; 957bb38cbe3b620a8662df5d03c139bdeee0723a
Scope: read-only bounded AArch64 CFG and register provenance from the SHA-pinned Switch v1.70 original main. No hook, no main mutation, no call-target execution.

## Research-first source refresh

- NSC-ModManager 2.1.2.1: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1; parser commit 276116ebf5ba398a867793cb02ee6c33c0927645, XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b. Its 0x44-byte XFBIN header parser computes BIN2 size as max(path_count,0)*0x10.
- NSC-Toolbox 2.1.2.1: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1; parser commit 6f780cb6814f07e03c16b3e78d97dde4e4368983, XfbinParser.cs Git blob 86c63708edf2698b5bc1c2a54c0480cce014b525. Toolbox adds GetBin2SectionSize2 reading BE32 at 0x3C and multiplying by four for first-chunk indexing; this differs from ModManager.
- UltimateStormAPI: https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp; commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, MovesetPlus.cpp Git blob d7c5dbbebd60415f8d304321f083897658a86146. Commands 27/28 call SetProjectileDeflection(player,true/false); command 29 calls TakeOverEnemyProjectiles(player). The latter reads a PC player side field at offset 0xE60 (1.70), uses GetTickCount64, a std::mutex and maps of raw skillObject pointers with 250 ms freshness/expiry windows. Reset clears these maps. This is PC-specific state and lifetime logic, not Switch ABI evidence.
- PyCriCodecsEx: https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py; commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c. CPK parsing distinguishes 0x800 header region, TOC/ITOC, ContentOffset and Align.
- CriFsV2Lib: https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs; commit 169b001c748dfffc28c9fc14fcec269dd45e6eec, blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f.
- CriPakTools: https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs; commit 0dbd2229f7c3b519c67d65e89055fd4e610d6dca, blob d77b91dde91863a54ce095eb219cdb7fe29ec688. It reads TocOffset, ItocOffset, ContentOffset and Align independently.
- REA: https://github.com/morluto/rea/tree/2dea2c203870bbdbde8d0eefef8aadae10e91c44; commit 2dea2c203870bbdbde8d0eefef8aadae10e91c44, README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b. REA is an offline reverse-engineering workflow reference, not a CRI format specification or live register capture.
- Original Switch v1.70 main: Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, required SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. CI hashes this exact file before analysis.

## Authenticated parent evidence

The caller fragment is tied to run 46216566565, job 141201927092, artifact 15291739745 and source commit c9042ac17769bccd3339e6126ceadaa06b43f8af. The 4,992-byte fixture is pinned by Git blob SHA-1 36af14336dba9806f13c46fc3b13b17fd6ba51cb and embeds report SHA-256 600ae393b07ee547b95bb5a38e4ced81d6e954e217a05b9d330029798305bf8e.

The parent fragment records:
- direct BL at 0xCD6694 to 0xD53ED8, instruction word 11f60194 and four observations;
- caller X0 explicit definition at 0xCD6688: LDR X0, [X9, X22, LSL #3], word 207976f8;
- caller unwind-coverage range [0xCD6368,0xCD6704), FDE hash 20f0434509294c615a4e5782733647c3763839e57717ac8faa0e22071cfee6ad;
- compare/non-writing sites include 0xCD668C; parent report marks it as non-writing rather than a GPR definition.

## CI failures and exact root causes

1. Run 46332483366 / job 141565242323: starting at 0xCD6678 was too narrow; the parent X0 definition at 0xCD6688 did not dominate the child-window state model. The seed was corrected to the authenticated unwind-coverage range [0xCD6368,0xCD6704), without claiming it is a function.
2. Run 46332711906 / job 141565984037: Capstone regs_access exposed a compare alias at 0xCD668C as an X0 write, while the authenticated parent trace classifies 0xCD668C as a non-writing compare. The corrected register-access layer treats CMP/CMN/TST/CCMP/CCMN as flag-only GPR reads; a synthetic CMP X0,#0 regression now proves that it cannot clobber the preceding LDR definition.

Both failures remain preserved in the CI history and are not relabeled PASS.

## Falsifiable caller hypothesis

The corrected analyzer uses the authenticated unwind-coverage range [0xCD6368,0xCD6704), follows both conditional edges and direct in-range branches, and treats BL/BLR as opaque barriers with only a possible fallthrough. It never follows call targets or indirect BR targets.

The exact-main proof requires:
1. original main SHA-256 and byte count match;
2. parent FDE start/end/hash match;
3. BL at 0xCD6694 still targets 0xD53ED8;
4. a syntactic bounded CFG path from 0xCD6368 reaches the callsite;
5. all bounded reaching X0 states agree on the 0xCD6688 indexed LDR, with flag-only compare at 0xCD668C not treated as a GPR write;
6. conditional feasibility and loaded pointer value remain unknown.

X9 and X22 source states are reported separately. The path is a may-reach witness, not proof of runtime execution or function identity.

## Safety limits

The loaded X0 pointer, X9/X22 runtime values, object type, vtable contents, BR X1 target, destructor identity, refcount contract, callback, lock/unlock, async completion, rollback, unbind, destructor, archive precedence, native consumer ABI, Uzuy and gameplay remain unresolved. No hook is installed and original main is never modified. Preserve Sakura aura107 and Event236 marker/no-marker variants; keep all three release flags false.

## CI

Corrected implementation pending the next exact-main push workflow. The previous failures remain recorded and must not be relabeled PASS.
