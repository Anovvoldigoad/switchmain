# FileLoad X8 + 0x58 -> BR X2 source trace

Date: 2026-11-29
Branch: \`port/full-api-v170\`
State: VERIFIED_STATIC_CI_ONLY (baseline run 46179385002 succeeded; exact assertions strengthened in this follow-up)_AFTER_IMPORT_FIX
Implementation parent: \`1c3de4a0d752d7643deae6650adab98551dca38b\`

## Research-first primary sources

| Source | Exact release / commit | Pinned source identity and relevant result |
|---|---|---|
| [NSC-ModManager](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Latest release 2.1.2.1, published 2026-08-30; tag \`502c38d3ee832509f9ee3951b7d3339826538fec\`; latest main \`276116ebf5ba398a867793cb02ee6c33c0927645\` | \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`; \`BinaryReader.cs\` blob \`cc49eedef1578b37d381d23f5f09ac2567009149\`. Main and tag resolve to the same blobs. Parser uses a 0x44-byte header and explicit big-endian section-size/count reads. |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Latest release 2.1.2.1, published 2026-08-30; tag \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; latest main \`6f780cb6814f07e03c16b3e78d97dde4e4368983\` | \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`; \`BinaryReader.cs\` tag blob \`94e4dace4b0ab0d8f054781604f8d3399cdec411\`. Independent parser also declares the 0x44-byte header and big-endian section sizes. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Latest commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`, parent \`1c3460573fa70b595e6bfa70e52f83f1c3f74f12\` | \`MovesetPlus.cpp\` blob \`d7c5dbbebd60415f8d304321f083897658a86146\`, parent blob \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\`. Commands 27/28 already existed in the parent. New command 29 \`TakeOverEnemyProjectiles\` uses Windows \`GetTickCount64\`, \`std::mutex\`, a 250 ms pending window and PC 1.70 player offset 0xE60. This is PC implementation evidence, not Switch ABI or a hook recipe. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | Latest commit \`82488818cd72f65c30328a4df6734708366d1ffe\` | \`docs/format.md\` blob \`245e5696156c211025057e64885059bd1a79f3d1\`; \`src/cpk.c\` is the independent CRI CPK/@UTF implementation. Documented packet/@UTF fields are big-endian while CRILAYLA headers are little-endian. Format reference only; no Storm archive precedence claim. |
| [REA](https://github.com/morluto/rea/tree/21cfc809bc9465b4c39d0f14874bdbbd58159f44) | Latest main commit \`21cfc809bc9465b4c39d0f14874bdbbd58159f44\` | \`docs/guides/native/binary-diagnostics.md\` blob \`76da9004df7abee2831a2b1d9bc32e99d0e03f1c\`. Verified profile is Linux x64 host inspecting ELF64 little-endian AArch64 targets; not live Switch memory, runtime registers or ownership/lifecycle. |
| Pinned Switch v1.70 original main | Repository blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`; 27,701,509 bytes | Required SHA256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`; the Actions test rejects different bytes. |

## Local baseline and falsifiable target

Existing exact-main registration evidence establishes a direct call-target candidate at \`0x116b390\`, not a function extent. The byte hypothesis is:

- \`0x116b3d0\`: \`LDR X2,[X8,#0x58]\`.
- \`0x116b3d4\`: \`BR X2\`.

The analyzer fails closed unless both instructions decode exactly, the load is 64-bit, its base is X8, its displacement is 0x58 and the branch consumes X2. It then reuses the bounded GPR may-reaching-definition tracer to follow X2 to the load and X8 to its bounded address-base definitions. Every call remains an opaque register-clobber barrier; no AAPCS64/callee-saved assumption is introduced. The window starts at the previously observed direct-call target and is not treated as a function entry or function extent.

## Regression design

- Synthetic positive: MOV X8,X1 -> LDR X2,[X8,#0x58] -> BR X2; preserve the X8 source dependency and keep runtime values unresolved.
- Synthetic call barrier: BLR X9 between the X8 definition and target load; X8 becomes an opaque call-clobber, not a value carried across the call.
- Negative/boundary: wrong displacement, base register, branch register, unaligned/out-of-range instruction PCs, negative displacement and mutated original main are rejected.
- Authentic exact-main test pins the 27,701,509-byte main SHA256 and exact instruction pair before writing JSON.

## Scope limits

This static trace does not resolve the value loaded from \`[X8,#0x58]\`, the BR X2 destination, function identity/extent, object type, callback identity, native consumer ABI, owner/lifetime, lock/unlock, async completion, rollback/unbind/destructor or archive precedence. No runtime hook or game-byte modification is made. No emulated ARM64 analyzer run, Uzuy launch or gameplay test is claimed. Preserve Sakura aura107, Event236 marker 0x4E53 +0x2A and unmarked Event236; keep all three release flags false.


## First CI attempt and correction

- Run 46178770661 / job 141083384612 failed at module import before reading the pinned main. The raw job log shows `ImportError: cannot import name 'ARM64_OP_MEM' from 'capstone'`.
- Root cause: Capstone 5.0.6 exports these operand constants from `capstone.arm64_const`. The import is corrected in the follow-up code commit. No binary hypothesis was tested by the failed run; the exact-main trace remains pending.


## CI evidence

- Baseline exact-main run: [Actions run 46179385002](https://github.com/Anovvoldigoad/switchmain/actions/runs/46179385002), job `141085267417`, conclusion SUCCESS; raw job log inspected.
- Artifact: `FILELOAD_BR_X2_SOURCE_STATIC_EVIDENCE`, ID `15277190762`; ZIP SHA256 `f96725972bc7794c728fde015f350a1d989a94b6e05628571e377f27b1fb4949`.
- Baseline report JSON SHA256 `3bf244e467705d237656adae5b5773cb0da5a81c1b2d947086d943e7aedc2f75`; source-manifest SHA256 `2ac0f6940baaecf00ae48018d32e0873e8bf97430ab1cddf57b8f2092bcaff13`.
- The raw log emitted `PINNED_FILELOAD_BR_X2_SOURCE_PASS load 0x116b3c4 branch 0x116b3d0 x8_status UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW x8_defs 0x116b3bc x8_cfg_complete False`.
- The report and source manifest were downloaded and inspected. This follow-up adds exact pinned assertions for the load/branch words, X8 definition and X0 opaque call; its own CI rerun is pending.
