# FileLoad registration capacity-cell writer scan

Date: 2026-11-30
Branch: `port/full-api-v170`
Parent before implementation: `4e48d8483cb6555f4cfde41ff1a7aec77861df5d`
State before CI: `IMPLEMENTED_PENDING_CI`

## Research-first primary sources refreshed for this slice

| Primary source | Exact revision / identity | Finding relevant to scope |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current main `276116ebf5ba398a867793cb02ee6c33c0927645`; `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` | Release adds Switch Projectiles Target. The parser's BIN2 size remains `GetPathCount * 0x10`. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | release tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main `6f780cb6814f07e03c16b3e78d97dde4e4368983`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525` | Retains the first accessor but adds a distinct BE32-at-`0x3C` times-four size for `GetFirstChunkIndex`; do not merge these accessors. |
| [UltimateStormAPI MovesetPlus](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp) | main `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; blob `d7c5dbbebd60415f8d304321f083897658a86146` | Commands 27/28 predate 2.1.2.1; command 29 is new. Its 1.70 side offset `0xE60`, Windows `GetTickCount64`, mutex and 250 ms takeover window are PC implementation details, not Switch ABI. |
| [PyCriCodecsEx CPK](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py) | main `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`; blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c` | CPK reader uses decoded `ContentOffset` and `Align`; format parsing does not establish game archive precedence. |
| [CriFsV2Lib CpkReader](https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs) | commit `169b001c748dfffc28c9fc14fcec269dd45e6eec`; blob `eee7ad8568c9baead7d29e1be8152d1aa0f7373f` | Reader records stream ownership through an explicit `ownsStream` flag; this is not the game's async/unbind policy. |
| [CriPakTools CPK](https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs) | commit `0dbd2229f7c3b519c67d65e89055fd4e610d6dca`; blob `d77b91dde91863a54ce095eb219cdb7fe29ec688` | Independently reads TOC/ITOC offsets, `ContentOffset`, and `Align`; no Switch archive-winner claim. |
| [REA raw-binary provider](https://github.com/morluto/rea/blob/11c8de1bc1c2ab922b190117e20ee48e90671db3/docs/providers/raw-binary.md) | latest main `11c8de1bc1c2ab922b190117e20ee48e90671db3`; raw-binary doc blob `85cf12f1b60e1ebe7d68d692c1a224a4b7f7feb7` | Ghidra mapping requires caller-supplied architecture and entry point; REA is a workflow reference, not a CRI specification or live Switch register capture. |
| Pinned Switch v1.70 original `main` | repository Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`; 27,701,509 bytes | Exact-main workflow must authenticate SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9` before decoding. |

## Scope and byte-level hypothesis

The pinned registration helper call at `0x116b810` targets `0x290`. The existing exact-main lifecycle trace identifies two data pointer cells:

- base pointer cell `0x2143460`, loaded at helper PC `0x2a4`;
- limit pointer cell `0x2143468`, loaded at helper PC `0x2b4`.

Both are expected to carry one symbol-free `R_AARCH64_RELATIVE` relocation to `0x2161230`. The helper computes signed truncating `(limit - base) / 24`, compares the unsigned atomic counter against that capacity, and branches to the failure return at `0x30c` when counter >= capacity. If both runtime cells are equal, capacity is zero and the 24-byte record stores at `0x304`/`0x308` are unreachable for every unsigned counter.

The new analyzer scans all file-backed/RELA static pointer cells into page `0x2143000`, then performs a bounded exact-main ADRP/CFG reference scan for both pointer cells and records direct/indexed writes, loaded aliases, call barriers, out-of-window edges, undecodable words and budget exhaustion. The scan is deliberately fail-closed and does not promote a bounded result into a complete global writer census.

## Falsifiable outcomes

- Positive evidence: each cell has exactly one `R_AARCH64_RELATIVE`, symbol index zero, addend `0x2161230`; exact helper reads at `0x2a4` and `0x2b4` appear in the access scan.
- Negative evidence: changed cell address, missing/duplicate/wrong relocation, changed addend, missing helper reads, malformed access rows, indexed write, direct write, call barrier, out-of-window edge, ambiguous pointer load, skipped/sampled page, undecodable word, non-exhaustive branch witness or state-budget exhaustion prevents a complete bounded no-writer result.
- Even a complete bounded scan cannot prove the runtime loader applied the relocations, exclude all runtime mutation/heap aliases, prove X19 preservation, identify the callback, or authorize a hook.

## Status before CI

The implementation and tests are committed together with this evidence note. CI must authenticate the exact original-main SHA, execute the analyzer, and preserve the raw report and source hashes. No native hook or original-main modification is part of this slice. All release flags remain false.
