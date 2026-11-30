# FileLoad RELA capacity model — 2026-11-30

## Research pins consulted before implementation

All source identities below are immutable commit/blob pins fetched during this execution. Blob IDs are Git blob SHA-1 values; the game binary is authenticated by SHA-256.

| Source | Exact pin | Relevant observation |
|---|---|---|
| [NSC-ModManager 2.1.2.1 release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | release tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`; current main \`276116ebf5ba398a867793cb02ee6c33c0927645\`; parser blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\` | Latest published release is 2.1.2.1 (published 2026-08-30). |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox) | release tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; current main \`6f780cb6814f07e03c16b3e78d97dde4e4368983\`; parser blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\` | Source contains both legacy BIN2 size and \`GetBin2SectionSize2\`; \`GetFileSectionIndex\` still calls the legacy accessor in the inspected source. Do not globally substitute the new size helper without byte-level XFBIN proof. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI) | current main \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`; MovesetPlus blob \`d7c5dbbebd60415f8d304321f083897658a86146\`; parent commit \`1c3460573fa70b595e6bfa70e52f83f1c3f74f12\`; parent blob \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\` | Command 29 \`TakeOverEnemyProjectiles\` is new relative to the parent. It is PC/Windows API evidence, not proof of a Switch engine consumer. |
| [PyCriCodecsEx](https://github.com/t-wy/PyCriCodecs) | commit \`e4e28137f3c9516272f2d0e34fdf83bb7e820a51\`; blob \`b09c4ec36c47fd5c230b2336a4bfe28a9917470c\` | Independent CRI codec/CPK reference. It does not establish this game's archive precedence or async lifetime. |
| [CriPakTools](https://github.com/esperknight/CriPakTools) | commit \`0dbd2229f7c3b519c67d65e89055fd4e610d6dca\`; blob \`d77b91dde91863a54ce095eb219cdb7fe29ec688\` | Independent CPK directory/payload reference; not a game-specific consumer ABI. |
| [CriFsV2Lib](https://github.com/esperknight/CriFsV2Lib) | commit \`169b001c748dfffc28c9fc14fcec269dd45e6eec\`; blob \`eee7ad8568c9baead7d29e1be8152d1aa0f7373f\` | Additional CRI filesystem reference; not used to infer FileLoad ownership. |
| [REA](https://github.com/Black-Star-Pen/REA) | main commit \`244147a2a015961273b62853cc840e5cfa5b74b7\`; raw-binary document blob \`85cf12f1b60e1ebe7d68d692c1a224a4b7f7feb7\` | Consulted as a reverse-engineering reference; no REA claim is used as proof of game runtime behavior. |
| [Atmosphere Switch kernel loader](https://github.com/Atmosphere-NX/Atmosphere/tree/3e8915011e1de89f595462d929c1cc3294470896) | commit \`3e8915011e1de89f595462d929c1cc3294470896\`; \`kern_init_elf.cpp\` blob \`a9ef3666dce8c4c403dac2882264796ef63e9f94\`; enum header blob \`ba6eb228cb7794810455ebb0db16b5b54653a5ab\`; ARM64 entry blob \`27a31472180b8fe8acaf4eb0d8bd735b6b0b7cd9\` | The Switch kernel loader defines AArch64 RELATIVE as 0x403 and applies \`*target_address = base_address + rela.GetAddend()\`; ARM64 startup calls \`ApplyRelocations\`. This is a Switch reference implementation, **not** the game's exact NSO loader. |

## Game-specific bytes and helper facts

- Original Switch v1.70 \`main\`: 27,701,509 bytes; SHA-256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`. No game bytes were changed.
- FileLoad table base cell \`0x2143460\` and limit cell \`0x2143468\` are file-backed data cells with raw u64 zero. Each has exactly one symbol-zero \`DT_RELA\` \`R_AARCH64_RELATIVE\` record (type 1027); both addends are \`0x2161230\`. Relocation record offsets are \`0x1929398\` and \`0x19293b0\`.
- The helper is called at \`0x116b810 -> 0x290\`. Its 24-byte capacity arithmetic uses signed truncation of \`(limit - base) / 24\`; the preflight compare is at \`0x2d0\`, followed by unsigned \`b.hs 0x30c\` at \`0x2d4\`. The taken target \`0x30c\` is \`ret\`.
- The atomic store-exclusive at \`0x2e8\` and record stores at \`0x304\` and \`0x308\` are on the fallthrough/success path. If both cells are relocated by the same \`load_base + addend\` formula and are not subsequently mutated, capacity is zero and the preflight branch is taken for every unsigned counter, bypassing all three writes.
- This conclusion is deliberately **conditional**. The game's exact loader behavior, post-relocation writes, runtime cell values, and invocation are not verified.

## Why this slice was selected

The prior exact-main X19 dispatch proof had a single unresolved callee at \`0x116b810 -> 0x290\`: the analyzer could not exclude three unknown-memory alias writes at \`0x2e8\`, \`0x304\`, and \`0x308\`. The new model tests whether those stores are conditionally unreachable under a source-backed Switch RELATIVE relocation equation. It reduces one static blocker without treating the reference loader as the game's loader and without installing a hook.

The prior dispatch source/test Git blobs are still exactly \`5203ef7156fe3356650f261951ccefb4833e6a74\` and \`724d2aa4d43672550d96ebe58b62caf8d30a7022\`. Their push run 46344751096/job 141604343900 completed successfully; the raw job log says 2 X19 callee proofs pass, 1 remains unresolved, and X1 at the indirect dispatch is **not** proven to equal helper-entry X0. The new test re-hashes those blobs before reusing that historical result.

## Explicit limits

This is host/static byte analysis only. It does not prove the target game loader, runtime pointer equality, mutation absence, complete writer census, X19 preservation across the entire caller, BR X2 target, object type, callback identity, ownership/lifetime, lock/unlock, async completion, rollback/unbind/destructor, archive precedence, native consumer ABI, Uzuy, or gameplay. No hook was added; all release flags remain false.
