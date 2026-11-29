# FileLoad initializer strlen argument — pinned static evidence

Date: 2026-11-30  
Branch: `port/full-api-v170`  
Initial implementation parent: `24137a58990576a03e16e53596b61727a0c6d8ef`  
Scope: read-only AArch64 register-flow and file-backed string extraction; no runtime patch or hook.

## Research sources consulted in this execution

- [NSC-ModManager 2.1.2.1 release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), latest release published 2026-08-30; tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`, current main `276116ebf5ba398a867793cb02ee6c33c0927645`, parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`. `GetBin2SectionSize` remains `GetPathCount * 0x10`.
- [NSC-Toolbox 2.1.2.1 release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), latest release published 2026-08-30; tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`, current main `6f780cb6814f07e03c16b3e78d97dde4e4368983`, parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`. It retains the old accessor and adds BE32-at-`0x3C` multiplied by four for first-chunk calculation. Neither parser is treated as a Switch consumer ABI.
- [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI), latest main commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; MovesetPlus source blob `d7c5dbbebd60415f8d304321f083897658a86146`. The new PC projectile-takeover path uses Windows process APIs, PC offsets, mutexes and timed ownership windows; no PC ABI is reused.
- [PyCriCodecsEx](https://github.com/YumYummity/PyCriCodecsEx), latest main commit `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`; CPK source blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c`. It reads the 0x800-byte CPK header region, then TOC/ITOC and ITOC ContentOffset/Align paths.
- [CriFsV2Lib](https://github.com/Sewer56/CriFsV2Lib), latest main commit `169b001c748dfffc28c9fc14fcec269dd45e6eec`; CpkReader blob `eee7ad8568c9baead7d29e1be8152d1aa0f7373f`. It captures the stream's initial position and resets to it for extraction; CpkHelper owns TOC/ITOC parsing.
- [CriPakTools](https://github.com/esperknight/CriPakTools), latest main commit `0dbd2229f7c3b519c67d65e89055fd4e610d6dca`; CPK blob `d77b91dde91863a54ce095eb219cdb7fe29ec688`. It independently parses CPK/TOC/ITOC and applies ContentOffset/Align handling. These references do not prove the game's archive precedence.
- [REA](https://github.com/morluto/rea), latest main `6f36de3012febe22e43ceea9ca9820d4b9437d19`; pinned README blob `d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b`. REA is a general reverse-engineering workflow, not a CRI CPK format specification.
- Game-specific source: original Switch v1.70 `main`, Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, expected SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. The exact bytes are reauthenticated by the targeted push workflow before analysis.

## Falsifiable argument-flow hypothesis

The authenticated parent report supplies initializer-call X0 = `0x1A9BDA1`. The initializer's exact first four words are:

| PC | Little-endian bytes | AArch64 instruction |
|---|---|---|
| `0x12154D0` | `fe4fbfa9` | `stp x30, x19, [sp, #-0x10]!` |
| `0x12154D4` | `000200b4` | `cbz x0, #0x1215514` |
| `0x12154D8` | `f30300aa` | `mov x19, x0` |
| `0x12154DC` | `7d780394` | `bl 0x12f36d0` |

The nested target is a four-word PLT thunk whose computed GOT slot is `0x2141F18`; one `DT_JMPREL / R_AARCH64_JUMP_SLOT` relocation names dynamic symbol `strlen`. The analyzer verifies each instruction, verifies the conditional target, and confirms none of the four instructions writes X0. Because the parent-proven incoming X0 is nonzero, the CBZ is not taken on that input and the same architectural X0 value reaches the BL. The analyzer then reads a bounded NUL-terminated byte string from exactly one file-backed NSO segment at that address and emits its raw bytes, length and SHA-256.

This is a narrow register/byte proof for one imported callsite. It does not prove runtime relocation binding, the implementation behind `strlen`, initializer function identity/extent, a FileLoad consumer ABI, ownership, callback invocation, teardown, archive precedence, or gameplay. No call target is followed and no hook is installed.

## Regression scope

Synthetic positive/negative/boundary cases cover the nonzero fallthrough, null-guard taken path, X0 clobber, changed branch target, changed BL target, truncated instruction window, valid NUL-terminated strings, bounded missing terminator, unmapped pointer, ambiguous segment overlap and null pointer. Exact-main CI additionally verifies parent artifact hashes/lineage and the pinned original-main SHA/size before producing the machine-readable report.

## CI result

Pending exact-main push workflow.
