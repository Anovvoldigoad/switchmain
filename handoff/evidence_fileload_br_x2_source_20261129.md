# FileLoad X8 + 0x58 -> BR X2 source trace

Date: 2026-11-29
Branch: \`port/full-api-v170\`
State: VERIFIED_STATIC_CI_ONLY; final evidence-note hash refresh is being tested by the current workflow.
Implementation/test commit: \`30170dc4a16fff479b593834fac4707abd8bb463\`
Source implementation commit: \`3dcbb6560e0fc969bc494b98d3e350fb0f695d2c\`

## Research-first primary sources

| Source | Exact release / commit | Source hash and result |
|---|---|---|
| [NSC-ModManager](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Latest release 2.1.2.1, published 2026-08-30; tag \`502c38d3ee832509f9ee3951b7d3339826538fec\`; latest main \`276116ebf5ba398a867793cb02ee6c33c0927645\` | \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`; \`BinaryReader.cs\` blob \`cc49eedef1578b37d381d23f5f09ac2567009149\`. Main and tag resolve to the same parser/reader blobs. Parser declares a 0x44-byte header and explicit big-endian section-size/count reads. |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Latest release 2.1.2.1, published 2026-08-30; tag \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; latest main \`6f780cb6814f07e03c16b3e78d97dde4e4368983\` | \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`; \`BinaryReader.cs\` blob \`94e4dace4b0ab0d8f054781604f8d3399cdec411\`. Independent parser/editor also declares the 0x44-byte header and explicit big-endian section sizes; its general binary reader also contains little-endian helpers, so endianness is field-specific rather than global. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Latest commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`, parent \`1c3460573fa70b595e6bfa70e52f83f1c3f74f12\` | \`MovesetPlus.cpp\` blob \`d7c5dbbebd60415f8d304321f083897658a86146\`, parent blob \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\`. Commands 27/28 already existed in the parent. New command 29 \`TakeOverEnemyProjectiles\` uses Windows \`GetTickCount64\`, \`std::mutex\`, a 250 ms pending window and PC 1.70 player offset 0xE60. This is PC Windows implementation evidence, not Switch ABI or a hook recipe. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | Latest commit \`82488818cd72f65c30328a4df6734708366d1ffe\` | \`docs/format.md\` blob \`245e5696156c211025057e64885059bd1a79f3d1\`; \`src/cpk.c\` blob \`2c61775f377a3b20384566eb35b7a78293b7a939\`. The implementation explicitly treats @UTF contents as big-endian and parses TOC/ITOC packets; CRILAYLA headers have separate little-endian rules. This is a format reference, not proof of Storm archive winner/precedence. |
| [REA](https://github.com/morluto/rea/tree/21cfc809bc9465b4c39d0f14874bdbbd58159f44) | Latest main commit \`21cfc809bc9465b4c39d0f14874bdbbd58159f44\` | \`docs/guides/native/binary-diagnostics.md\` blob \`76da9004df7abee2831a2b1d9bc32e99d0e03f1c\`. Its verified profile is Linux x64 hosts inspecting ELF64 little-endian AArch64 targets; it does not establish live Switch registers, object ownership or lifecycle. |
| Pinned Switch v1.70 original main | Repository blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`; 27,701,509 bytes | Required SHA256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`. The workflow reads this exact checked-in binary and rejects any byte mismatch. |

## Reproduced FileLoad dispatch bytes and source chain

The exact pinned-main result is:

- \`0x116b3c4\`: little-endian bytes \`02 2d 40 f9\`, instruction \`LDR X2,[X8,#0x58]\`; 8-byte load.
- \`0x116b3d0\`: little-endian bytes \`40 00 1f d6\`, instruction \`BR X2\`.
- The four-byte-pair SHA256 is \`1a8b0e17d85031e7ab93d3ad37636a5ba2595e4eb8da5704502984015ca3dbba\`.
- X2 has one explicit reaching definition at \`0x116b3c4\` in the 64-byte bounded window \`[0x116b390,0x116b3d0)\`; there are zero unknown paths inside that bounded CFG.
- X8 has one explicit bounded-window definition at \`0x116b3bc\`: \`LDR X8,[X0]\`, bytes \`08 00 40 f9\`. Its address-base register X0 is unresolved because the reaching definition is an opaque call clobber at \`0x116b3b0\`: \`BL #0x116b82c\`. Other opaque call barriers are at \`0x116b39c\` and \`0x116b3a4\`.
- The X8 trace is not CFG-complete: conditional edges leave the window at \`0x116b3b4 -> 0x116b3d4\` and \`0x116b3b8 -> 0x116b3e0\`. The report has no decode gaps or unresolved in-window control-flow edges, but external inbound edges and indirect branches are not resolved.

The analyzer discovers the LDR site from the X2 reaching-definition set and validates the BR at 0x116b3d0. It does not hardcode the load PC. Calls remain opaque register-clobber barriers; no AAPCS64/callee-saved assumption is used. The bounded window begins at a previously observed direct-call target and is not treated as a function entry or function extent.

## Regression design and CI history

- Synthetic positive: MOV X8,X1 -> LDR X2,[X8,#0x58] -> BR X2.
- Synthetic call barrier: BLR X9 between the X8 definition and target load; the tracer must stop at an opaque call-clobber.
- Negative/boundary: wrong displacement, base register, branch register, 32-bit W2 load, unaligned/out-of-range PCs, negative displacement and mutated original main are rejected.
- The exact-main test pins SHA256 and asserts the actual load/branch words, X8 definition at 0x116b3bc, X0 call barrier at 0x116b3b0, and the two out-of-window conditional edges.

Earlier targeted runs failed for concrete harness/API assumptions and were corrected from the raw logs: 46178770661 (wrong Capstone constant import), 46178862392 (no \`Arm64Op.memory.size\`), 46179054204 (memory operand key is \`base\`, not \`base_register\`), 46179116993 (nested trace object shape), 46179185809 (the guessed load site 0x116b3cc was actually \`LDR X30,[SP],#0x20\`), and 46179329550 (trace nesting path). The corrected source/test then passed.

Baseline exact-main run [46179385002](https://github.com/Anovvoldigoad/switchmain/actions/runs/46179385002), job \`141085267417\`, completed SUCCESS; its raw job log and artifact were inspected. The tightened exact-byte regression run [46179558171](https://github.com/Anovvoldigoad/switchmain/actions/runs/46179558171), job \`141085799212\`, also completed SUCCESS; raw job log and artifact were inspected. Artifact ID \`15276744212\`, ZIP SHA256 \`fbf4a00ed18c7ccb6545fba10f35d18fef1d8cc7c76e995b53cdc9d1a0a1613f\`; report JSON SHA256 \`3bf244e467705d237656adae5b5773cb0da5a81c1b2d947086d943e7aedc2f75\`; source-manifest SHA256 \`c0e311b7a0a26e51fb9efe957c96097ebcff0a00b1ee3a099226ad400fd3188d\`. The evidence-only refresh in this commit reruns the same exact test so the next artifact manifest also pins this final evidence file.

## Next falsifiable step

Trace the return-value and memory effects of the opaque callee at \`0x116b82c\`, including its FDE/range, all return sites, X0 reaching definitions, callers, and any stack/lock/async cleanup. Separately follow the two out-of-window conditional edges. Do not call X8 an object pointer or X2 a callback until the callee, object layout, owner/lifetime and full control-flow path are proven.

## Scope limits

The BR X2 destination/value remains unresolved. Function identity/extent, object type, callback identity, native consumer ABI, owner/lifetime, lock/unlock, async completion, rollback/unbind/destructor and archive precedence are unverified. No runtime hook or game-byte modification is made. No emulated ARM64 analyzer execution, Uzuy launch or gameplay test is claimed. Preserve Sakura aura107, Event236 marker 0x4E53 +0x2A and unmarked Event236; keep \`full_moddingapi=false\`, \`ready_for_gameplay_test=false\`, and \`emulator_tested=false\`.
