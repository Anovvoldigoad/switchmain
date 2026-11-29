# FileLoad direct callee 0x116b82c — bounded CFG, CFI and return-register trace

Date: 2026-11-29
Branch: port/full-api-v170
State: VERIFIED_STATIC_CI_ONLY
Implementation commit: a8b0d9cec10c36533ee9b728540ed6dee7833c0b
Corrective code commit: 4d24234b943c32b399cd001b9f46371616e48aa2
Parent before implementation: 6508905a7fcc12d5c519e33a5f5d01aa04d862d9

## Research-first primary sources

- NSC-ModManager 2.1.2.1 latest release, published 2026-08-30; tag commit 502c38d3ee832509f9ee3951b7d3339826538fec, latest main 276116ebf5ba398a867793cb02ee6c33c0927645. XfbinParser.cs is 6,937 bytes at both refs; blob faf79d588fd8beb3f5761faebedd2252853b2f2b. It declares a 0x44-byte header and explicit big-endian section-size/count reads.
- NSC-Toolbox 2.1.2.1 latest release, published 2026-08-30; tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697, latest main 6f780cb6814f07e03c16b3e78d97dde4e4368983. XfbinParser.cs is 7,480 bytes at both refs; blob 86c63708edf2698b5bc1c2a54c0480cce014b525. It independently uses the 0x44-byte header and BE section sizes; its general reader also has LE helpers, so endianness is field-specific.
- UltimateStormAPI commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12. MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146; parent blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6. Commands 27/28 existed in the parent. New command 29 TakeOverEnemyProjectiles uses PC Windows GetTickCount64, std::mutex, active projectile maps and a 250 ms takeover window. It is not Switch ABI.
- PyCriCodecs commit 755055ee7b056c9c1aefc6505a3daa3e45e2e111: cpk.py blob 2ed2cbb2c6112124013ab52755dba8a443e91306; utf.py blob d1662d140a48cae37a6696213ee441aed4076edb. Its CPK parser reads the header at 0x800 and follows decoded table offsets.
- cpk-runtime commit 82488818cd72f65c30328a4df6734708366d1ffe: docs/format.md blob 245e5696156c211025057e64885059bd1a79f3d1. It describes BE CPK/@UTF, LE CRILAYLA and TOC base min(TocOffset, ContentOffset), differing from PyCriCodecs' observed fixed 0x800 base. Neither source establishes Storm archive precedence.
- REA commit 21cfc809bc9465b4c39d0f14874bdbbd58159f44: diagnostics guide blob 76da9004df7abee2831a2b1d9bc32e99d0e03f1c. Offline ELF64 little-endian AArch64 inspection on Linux x64 only.
- Pinned original main blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes; required SHA256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

## Exact call edge and bounded method

The earlier byte trace proves a direct BL at 0x116b3b0 to 0x116b82c. This analyzer verifies the BL encoding and requires exactly one FDE unwind-coverage record containing the target. It starts CFG traversal at the target and ends at the FDE's exclusive end. The FDE is never treated as a function boundary. Direct calls are opaque; indirect calls/branches and external paths remain unresolved. At each reachable RET, it traces architectural X0 reaching definitions without assuming a platform ABI or claiming a C++ return value.

The analyzer records memory operands, SP-relative accesses, register-write sites, direct B/BL inbound sites and CFI at the caller site, callee target and each reachable RET.

## Exact pinned-main result

- FDE coverage: [0x116b82c, 0x116b874), 72 bytes; target equals FDE start, but function identity/extent is not proven.
- Reachable CFG: 18 decoded instructions; two returns at 0x116b858 and 0x116b870; 26 direct BL inbound sites; one nested direct call at 0x116b864 -> 0x12155a0; three SP-relative memory operands; zero undecodable words, unresolved indirect calls, indirect terminators or out-of-window edges in this bounded tail.
- Caller CFI at 0x116b3b0: CFA=SP+0x20; X19 recovered at SP+0x18, X20 at SP+0x10, X30 at SP+0x0. This is static unwind metadata, not runtime register capture.
- Target CFI at 0x116b82c: CFA=SP+0x0.
- Both return-site CFI rows: CFA=SP+0x10; X30 recovered at SP+0x0.
- Return 0x116b858: architectural X0's last bounded definition is LDR X0,[X8,#0x28] at 0x116b844. X8 is formed by ADD X8,X8,W1,UXTW #3 at 0x116b840, but the incoming X8 base and loaded value remain unresolved.
- Return 0x116b870: architectural X0 is written from XZR by MOV X0,XZR at 0x116b868 after the opaque direct call at 0x116b864. This is a static register write, not proof of a null/error return contract.
- Direct inbound sites include 0x116b3b0 plus 25 others. This is not proof of a callback, vtable slot or invocation.

## Regression and CI

Synthetic positives cover a direct BL to a bounded target, stack-pair memory effects, a nested direct-call barrier, a return-site X0 definition and an indirect-call clobber. Negative/boundary tests reject a changed BL target, unaligned callsite, target outside FDE coverage, FDE end outside text and a tail above the 64 KiB analysis bound. Exact-main regression pins the original SHA256/size, callsite/target, unique FDE coverage, direct inbound evidence, return/X0 trace cardinality and false ABI/lifecycle flags.

First run 46181506220/job 141091883071 failed on a NameError in the stack-memory list comprehension; the raw log was inspected and the comprehension was corrected in commit 4d24234b943c32b399cd001b9f46371616e48aa2.

Final targeted run 46181554033/job 141092023096 on code head 4d24234b943c32b399cd001b9f46371616e48aa2: COMPLETED SUCCESS; raw job log inspected. Marker: PINNED_FILELOAD_CALL_TARGET_PASS target 0x116b82c fde 0x116b82c 0x116b874 reachable 18 returns 2 direct_calls 1 stack_ops 3 cfg_complete True NO_FUNCTION_ID_NO_ABI_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY. Artifact 15277063354, ZIP SHA256 33382fa5dcdd44498061a68d73cc73ffde7776350eda3231759baaf2cd6d234e; report JSON SHA256 00d60f055bd55369c644870582311d55bfb2fd728021e924d7fc1e87df18ce88 (35,996 bytes); SOURCE_SHA256SUMS SHA256 4558dc0a1109d4d292b0326b4f7eaa97a5fdc30ca80e64cab4061eae3abf5f72. Source SHA256 4404cabff430f083dc3d96f8a9fbaa5f26e98db3ec61ad024cfeff272dff496c; test SHA256 f796314f40038f7e544dd7eb33009876aa4e5c12db2473c3295e511d5d836b52.

## Limits and next work

This is read-only host/static analysis of the exact pinned main plus synthetic instruction fixtures. It does not resolve the BR X2 target, loaded values, object type, function identity, callback identity/invocation, ownership/lifetime, lock/unlock semantics, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy or gameplay. No hook or game-byte modification. Next trace all 26 direct caller contexts (especially X0/X1/X8 at 0x116b3b0), follow 0x12155a0 and both conditional edges around the dispatch corridor, then resume the incomplete BSS writer census. Preserve Sakura aura107, Event236 marker 0x4E53 +0x2A and unmarked Event236; keep full_moddingapi=false, ready_for_gameplay_test=false and emulator_tested=false.
