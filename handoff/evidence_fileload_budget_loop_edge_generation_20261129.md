# FileLoad budget-loop edge generation — 2026-11-29

**State:** IMPLEMENTED_PENDING_CI. This is a bounded, read-only AArch64 static trace from the exact pinned Switch v1.70 original main. It does not follow call targets or claim a native consumer.

## Research-first primary-source check

- [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), release published 2026-08-30, tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`; current source commit \`276116ebf5ba398a867793cb02ee6c33c0927645\`. \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`: BIN2 size is \`(PathCount) * 0x10\`.
- [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), published 2026-08-30, tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; current source commit \`6f780cb6814f07e03c16b3e78d97dde4e4368983\`. \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`: it retains the PathCount calculation and adds \`GetBin2SectionSize2\`, reading big-endian uint32 at file offset \`0x3C\` and multiplying by four. The two upstream parser/editor paths are not interchangeable. The release delta was cross-checked against [2.1.2.0](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.0): Start/Stop Deflect predates 2.1.2.1; 2.1.2.1 adds Switch Projectiles Target, corresponding to PC numeric meTest command 29.
- [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`; \`MovesetPlus.cpp\` blob \`d7c5dbbebd60415f8d304321f083897658a86146\`. Commands 27/28 call projectile-deflection start/stop; command 29 adds PC projectile takeover. The source uses Windows APIs, a mutex, atomics and PC-specific player offsets. These are PC semantics, not a Switch ABI, and are not transplanted.
- [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), commit \`755055ee7b056c9c1aefc6505a3daa3e45e2e111\`: \`PyCriCodecs/cpk.py\` blob \`2ed2cbb2c6112124013ab52755dba8a443e91306\` and \`PyCriCodecs/utf.py\` blob \`d1662d140a48cae37a6696213ee441aed4076edb\`. These are CRI CPK/@UTF format references only.
- [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe), commit \`82488818cd72f65c30328a4df6734708366d1ffe\`; \`src/cpk.c\` blob \`2c61775f377a3b20384566eb35b7a78293b7a939\`. Independent C11 CPK/@UTF/CRILAYLA reference; not evidence of Switch archive winner or async lifetime.
- [REA current upstream](https://github.com/morluto/rea/tree/4dafa3a58e0b7d023798bc669142be0b3f259b43), latest inspected commit `4dafa3a58e0b7d023798bc669142be0b3f259b43`; `docs/guides/native/binary-diagnostics.md` blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` explicitly supports ELF64 little-endian AArch64, and `docs/reference/supported-targets.md` blob `b4fad121e917a1a6eb148e72c4ac1daef7d95265` lists static Switch NSO/NRO header parsing. The binary-diagnostics contract still reports linked/static addresses, null runtime load base, and no runtime library resolution; it is an independent offline ELF/NSO reference, not live register capture or a consumer ABI.
- Pinned Switch v1.70 original \`main\`: Git blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`, 27,701,509 bytes, SHA-256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`.

## Exact parent evidence

- Parent budget-loop next-hop run [46230621310](https://github.com/Anovvoldigoad/switchmain/actions/runs/46230621310), job \`141245365667\`, completed SUCCESS; raw job log inspected. It traced 343 edge-state windows (all bounded windows complete), found 491 call barriers and emitted 6,113 next-hop edges, with zero direct table writes/reads/indexed accesses, zero loaded aliases and zero ambiguous pointer loads. Calls were not followed. Artifact \`15297638463\`, ZIP SHA-256 \`6bf1a8b7fc7d9ca491370ff07cd2ff080d66f7d41d3b15022982608736568550\`; report \`14,614,349\` bytes, SHA-256 \`dcb70cfcfdb89f4a4f1f094c070fd9bc6d551c5d5d8a5100a308c3c43bb03493\`.
- Parent static-pointer run [46212118154](https://github.com/Anovvoldigoad/switchmain/actions/runs/46212118154), job \`141187929661\`, completed SUCCESS; raw job log inspected. Artifact \`15290381538\`, ZIP SHA-256 \`f03d2be3c6efbad37a88014ad7d60bc6d0d7f8d4ea0ee23fcf14a7a3eae3d8b6\`; table-CFG report \`202,329,303\` bytes, SHA-256 \`ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836\`.
- The 343-window parent report is bound to the three incomplete root loops \`0xab42e8\`, \`0xc14000\`, and \`0xcd6574\`. The 6,113 outgoing edges are represented by 54 unique target/register/path signatures over seven PCs (seed targets: 0xC1412C=1, 0xC14228=6, 0xC14254=3, 0xC1425C=3, 0xC14268=6, 0xC1427C=21, 0xCD6678=14); their root edge counts are \`0xc14000: 5929\` and \`0xcd6574: 184\`. Root \`0xab42e8\` remains explicitly unrepresented in this outgoing-edge generation.

## Implemented generation

- Authenticates the exact parent report, exact table-CFG report, original main SHA-256 and NSO BSS range.
- Validates every parent edge target, branch site, register-state record and incomplete-root lineage.
- Deduplicates 6,113 edges to 54 unique signatures using the same address/provenance signature semantics as the existing bounded FileLoad tracer; it preserves every incoming edge witness and ancestor edge in the output.
- Traces one 0x100-byte window per signature with a 256-state cap and batches no larger than 128 seeds.
- Reports direct writes/reads, indexed accesses, aliases, ambiguous loads, call barriers and next edges; it never follows a call or widens a parent window.

## Falsifiable regressions

Synthetic tests cover positive direct table write, below-range/end-exclusive/partial-overlap boundaries, same-signature dedup with complete lineage retention, distinct register-state separation, unaligned target and malformed lineage rejection, 128-seed batch boundary (128+1), fixed window/state-budget rejection, and byte mutation rejection for original main and both authenticated reports.

## Safety boundary

This is host/static exact-main analysis only. FDE/function identity, runtime pointer values, native consumer ABI, object type, callback, ownership/lifecycle, lock/unlock, async completion, rollback, unbind/destructor, CPK archive precedence, emulated ARM64 analyzer execution, Uzuy and gameplay remain unverified. No runtime hook or game-byte modification is made. Keep \`full_moddingapi=false\`, \`ready_for_gameplay_test=false\`, and \`emulator_tested=false\`; preserve Sakura aura107 and both Event236 forms.
