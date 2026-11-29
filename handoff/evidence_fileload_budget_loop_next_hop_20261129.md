# FileLoad state-budget loop edge continuation — 2026-11-29

**State:** IMPLEMENTED_PENDING_CI at parent code head \`fbf3c81c874997cec5cb456b86aa10f3666a6374\`. This slice is read-only AArch64 static provenance; no runtime consumer or ABI claim.

## Research-first primary-source check

- [NSC-ModManager 2.1.2.1 release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), published 2026-08-30. Tag resolves to \`502c38d3ee832509f9ee3951b7d3339826538fec\`; current main is \`276116ebf5ba398a867793cb02ee6c33c0927645\`. Root \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\` (6,939 bytes); \`GetBin2SectionSize\` returns \`GetPathCount(fileBytes) * 0x10\`.
- [NSC-Toolbox 2.1.2.1 release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), published 2026-08-30. Tag resolves to \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; current main is \`6f780cb6814f07e03c16b3e78d97dde4e4368983\`. Root \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\` (7,482 bytes); it retains PathCount*0x10 and adds \`GetBin2SectionSize2\`, reading a big-endian 32-bit value at offset \`0x3C\` and multiplying by four. The two parser/editor rules still differ; no normalization is inferred here.
- [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`; \`xinput9_1_0/MovesetPlus.cpp\` blob \`d7c5dbbebd60415f8d304321f083897658a86146\`. Commands 27/28 call SetProjectileDeflection(true/false); command 29 calls TakeOverEnemyProjectiles. The latter uses Windows APIs, a mutex, a 250 ms observation/queue window and PC-specific player offsets. None of these PC assumptions are transplanted to Switch.
- [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), current main commit \`755055ee7b056c9c1aefc6505a3daa3e45e2e111\`; \`cpk.py\` blob \`2ed2cbb2c6112124013ab52755dba8a443e91306\` (40,338 bytes). Its CPK parser reads the fixed 0x800-byte CPK header region and then TOC/ITOC @UTF tables.
- [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe), current main commit \`82488818cd72f65c30328a4df6734708366d1ffe\`; independent C11 CPK/@UTF and CRILAYLA format reference, not game archive precedence evidence.
- [REA binary diagnostics](https://github.com/Black-Star-Pen/REA/blob/0386efd1e1dfa41af41f804a6be56c6f5b7615d4/docs/binary-diagnostics.md), commit \`0386efd1e1dfa41af41f804a6be56c6f5b7615d4\`, blob \`1e6ce267a1f6e46e5ff22901c2ae37a216858f1a\`. Its verified ELF profiles exclude AArch64; it is not used as an AArch64 decoder/tracer.
- Pinned Switch v1.70 original main: \`original/atmosphere/contents/0100FA10190A0000/exefs/main\`, Git blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`, 27,701,509 bytes, SHA-256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`.

## Exact parent evidence and corrections

- Three parent budget windows were reconstructed from the pinned original main and the already-authenticated table-CFG report. Each remained incomplete at 4,096 states; the windows were not widened.
- Parent budget run [46228223215](https://github.com/Anovvoldigoad/switchmain/actions/runs/46228223215), job \`141237954605\`, completed SUCCESS; raw log inspected. Artifact \`15296641642\`, ZIP SHA-256 \`98c69a60d0a99445e56751532d3c5a742b1e2287d5f3812c5b35c8e97f514504\`; JSON report \`2,129,014\` bytes, SHA-256 \`d27307d85cb0654aae6f4c62f0b6fef5d1fc5c012dfb8dd9e8573e82dc0b0de1\`.
- Parent table-CFG run [46212118154](https://github.com/Anovvoldigoad/switchmain/actions/runs/46212118154), job \`141187929661\`, completed SUCCESS; raw log inspected. Artifact \`15290381538\`, ZIP SHA-256 \`f03d2be3c6efbad37a88014ad7d60bc6d0d7f8d4ea0ee23fcf14a7a3eae3d8b6\`; JSON report \`202,329,303\` bytes, SHA-256 \`ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836\`.
- The first 4,096-state continuation run [46228093929](https://github.com/Anovvoldigoad/switchmain/actions/runs/46228093929), job \`141237559105\`, failed its parent analyzer hash check because the current table-CFG analyzer had changed from the historical producer. Its raw log was inspected. Commit \`fbf3c81c874997cec5cb456b86aa10f3666a6374\` corrected the workflow to fetch and verify the historical analyzer and workflow at their producing commit. Follow-up run 46228223215 succeeded and its raw log was inspected.

## Implemented slice

The new analyzer authenticates:
1. The exact original main SHA-256 and byte length.
2. The 2,129,014-byte budget-loop JSON report by SHA-256.
3. The 202,329,303-byte table-CFG parent report by SHA-256.
4. The three parent references, their 4,096-state exhaustion, their seed/window hashes, and exact per-loop edge/target distributions.
5. The unique 214-cell static pointer inventory from the table-CFG parent report.

It then traces every parent edge-state into a separate 0x100-byte child window, using a fixed 256-state cap and batches of at most 128 seeds. The 343 edge-state signatures are processed once, without widening the windows or merging different register states. Calls remain clobber barriers; no call target is followed. Parent incompleteness is retained in every descendant lineage and the output always marks path exhaustiveness false.

Expected parent inventory:
- \`0xab42e8\`: 3 edges to \`0xab43ec\`.
- \`0xc14000\`: 152 edges to \`0xc14128\`, one to \`0xc142a0\`.
- \`0xcd6574\`: 92 edges to \`0xcd6684\`, 95 to \`0xcd66a0\`.

## Falsifiable checks

Synthetic regressions cover direct table writes at TABLE_START and TABLE_END-8, the end-exclusive boundary, a wrong pointer page, preserved incomplete-parent lineage, 129-seed chunking across the 128 cap, exact duplicate-state/path deduplication, unaligned/out-of-text targets, malformed state/path and invalid budgets. The exact-main test rejects mutated main/report bytes and asserts all 343 unique state/path windows were consumed.

## Safety boundary

This is host/static AArch64 analysis only. It does not prove function identity/extent, runtime pointer values, native consumer ABI, object type, callback, ownership/lifetime, lock/unlock, async completion, rollback, unbind/destructor, CPK archive precedence, emulated ARM64 analyzer execution, Uzuy or gameplay. No runtime hook or game binary modification is made. Keep \`full_moddingapi=false\`, \`ready_for_gameplay_test=false\`, \`emulator_tested=false\`; preserve Sakura aura107 and both Event236 forms.
