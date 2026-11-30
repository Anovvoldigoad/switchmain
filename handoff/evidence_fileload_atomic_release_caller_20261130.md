# FileLoad atomic-release caller CFG and X0 argument provenance

Date: 2026-11-30
Branch: port/full-api-v170
Implementation parent before first attempt: 96a987b213af12fe40ea1daf0b3f4a1f7150c016
First implementation commit: 2e69768945e6b35e82208fc228424f8089490aad
Scope: read-only bounded AArch64 CFG and register provenance from the SHA-pinned Switch v1.70 original main. No hook, no main mutation, no call-target execution.

## Research-first source refresh

- NSC-ModManager release 2.1.2.1: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1. GitHub release metadata reports tag 2.1.2.1, published 2026-08-30; parser commit 276116ebf5ba398a867793cb02ee6c33c0927645, XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b. Its 0x44-byte XFBIN header parser computes BIN2 size as max(path_count,0)*0x10.
- NSC-Toolbox release 2.1.2.1: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1. GitHub release metadata reports tag 2.1.2.1, published 2026-08-30; parser commit 6f780cb6814f07e03c16b3e78d97dde4e4368983, XfbinParser.cs Git blob 86c63708edf2698b5bc1c2a54c0480cce014b525. Toolbox adds GetBin2SectionSize2 reading BE32 at 0x3C and multiplying by four for first-chunk indexing; this differs from the ModManager parser.
- UltimateStormAPI 2.1.2.1: https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc; MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146. Commands 27/28 are Start/Stop Deflect; command 29 TakeOverEnemyProjectiles is Windows/PC-specific and uses PC object offsets, IsBadReadPtr, GetTickCount64, mutex-protected tracking and a 250 ms window. No PC ABI is transplanted into Switch.
- PyCriCodecsEx: https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py; commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c. Its CPK reader handles the 0x800-byte header region, TOC/ITOC and separate ContentOffset/Align fields.
- CriFsV2Lib: https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs; commit 169b001c748dfffc28c9fc14fcec269dd45e6eec, reader blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f and helper blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf.
- CriPakTools: https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs; commit 0dbd2229f7c3b519c67d65e89055fd4e610d6dca, blob d77b91dde91863a54ce095eb219cdb7fe29ec688. It reads TocOffset, ItocOffset, ContentOffset and Align independently of PyCriCodecsEx.
- REA: https://github.com/morluto/rea/tree/2dea2c203870bbdbde8d0eefef8aadae10e91c44; commit 2dea2c203870bbdbde8d0eefef8aadae10e91c44, README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b. REA is an offline reverse-engineering workflow reference, not a CRI format specification or live register capture.
- Original Switch v1.70 main in this repository: Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, required SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. CI verifies this exact file before analysis.

## Authenticated parent evidence

The caller fragment is tied to run 46216566565, job 141201927092, artifact 15291739745 and source commit c9042ac17769bccd3339e6126ceadaa06b43f8af. The 4,992-byte fixture is pinned by Git blob SHA-1 36af14336dba9806f13c46fc3b13b17fd6ba51cb and embeds report SHA-256 600ae393b07ee547b95bb5a38e4ced81d6e954e217a05b9d330029798305bf8e.

The parent fragment records:
- direct BL at 0xCD6694 to 0xD53ED8, instruction word 11f60194 and four observations;
- caller X0 has one explicit bounded definition at 0xCD6688: LDR X0, [X9, X22, LSL #3], word 207976f8;
- caller unwind-coverage range [0xCD6368,0xCD6704), FDE hash 20f0434509294c615a4e5782733647c3763839e57717ac8faa0e22071cfee6ad;
- the parent did not prove callsite reachability or runtime pointer values.

## First attempt and correction

The first attempt incorrectly started the caller CFG at 0xCD6678, a later child-window seed. Exact-main CI run 46332483366/job 141565242323 rejected the assumption because the reaching X0 definition from that seed did not match the parent witness at 0xCD6688. This is a real falsification, not a fixture bypass. The corrected analyzer starts at the parent caller's full bounded unwind-coverage range [0xCD6368,0xCD6704), while explicitly not treating that FDE range as a function identity or extent.

## Falsifiable caller hypothesis

The corrected analyzer follows both edges of conditional branches, follows direct in-range branches, treats BL/BLR as opaque barriers with only a possible fallthrough, and never follows call targets or indirect BR targets.

The proof is accepted only if:
1. the exact original main SHA-256 and byte count match;
2. the parent FDE coverage start/end/hash match the authenticated fixture;
3. the direct BL at 0xCD6694 still targets 0xD53ED8;
4. a syntactic bounded CFG path from 0xCD6368 reaches that callsite;
5. every bounded reaching state at the callsite agrees that X0 was last explicitly defined by the exact 0xCD6688 indexed LDR, with no later call-clobber or X0 write;
6. branch feasibility and the loaded pointer value remain explicitly unknown.

X9 and X22 are separately reported as bounded source states. The path is a may-reach witness over-approximating conditional branches, not proof of runtime execution or function identity.

## Safety limits

This slice does not resolve the X0 loaded pointer, X9/X22 runtime values, object class, vtable contents, BR X1 destination, destructor identity, refcount ownership contract, callback, lock/unlock semantics, async completion, rollback, unbind, destructor, archive precedence, native consumer ABI, Uzuy or gameplay. No hook is installed and the original main is never modified. Preserve Sakura aura107 and both Event236 marker variants. Keep all three release flags false.

## CI

Corrected implementation pending a new exact-main push workflow. The failed first attempt remains recorded and must not be relabeled PASS.
