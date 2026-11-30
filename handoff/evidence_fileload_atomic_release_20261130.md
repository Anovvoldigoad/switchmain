# FileLoad atomic-decrement and indirect-dispatch candidate

Date: 2026-11-30
Branch: port/full-api-v170
Parent branch HEAD before implementation: 2386439bc13e0659acbbb324a4574a5472632fb4
State at code commit: PENDING_CI
Scope: read-only exact-main static analysis plus bounded Unicorn AArch64 fragment execution. No hook or game-byte modification.

## Research-first primary sources consulted in this execution

- [NSC-ModManager release 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1): tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; current main 276116ebf5ba398a867793cb02ee6c33c0927645; XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b. The parser uses a 0x44-byte header, BE32 fields at 0x24/0x28/0x2C/0x30/0x38/0x40 and BIN2 size max(path_count,0) * 0x10.
- [NSC-Toolbox release 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1): tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; current main 6f780cb6814f07e03c16b3e78d97dde4e4368983; XfbinParser.cs blob 86c63708edf2698b5bc1c2a54c0480cce014b525; BinaryReader.cs blob 94e4dace4b0ab0d8f054781604f8d3399cdec411. The Toolbox parser adds a distinct BE32-at-0x3C times four BIN2 size calculation and uses it for first-chunk indexing; this is not present in the ModManager parser. The two parsers must not be treated as interchangeable.
- [UltimateStormAPI source](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc): commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12; MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146. Numeric PC meTest commands 27/28 are Start/Stop Deflect and existed in the parent; command 29 TakeOverEnemyProjectiles is new in 2.1.2.1. Its implementation uses Windows-specific player offsets, GetTickCount64, std::mutex and 250 ms projectile tracking. It is not Switch ABI and was not transplanted.
- [PyCriCodecsEx CPK parser](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py): commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51; blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c. It parses the 0x800-byte CPK header region, follows TOC/ITOC offsets, and uses ContentOffset/Align for ITOC payload traversal.
- [CriPakTools CPK parser](https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs): commit 0dbd2229f7c3b519c67d65e89055fd4e610d6dca; blob d77b91dde91863a54ce095eb219cdb7fe29ec688. It reads TocOffset, ItocOffset, ContentOffset and Align, and applies a min(TocOffset,ContentOffset) base rule in its TOC path.
- [cpk-runtime C reference](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe): commit 82488818cd72f65c30328a4df6734708366d1ffe; docs/format.md blob 245e5696156c211025057e64885059bd1a79f3d1; src/cpk.c blob 2c61775f377a3b20384566eb35b7a78293b7a939. Its format notes distinguish BE CPK/@UTF from LE CRILAYLA and document the TOC base rule. These independent readers differ in some offset handling; none establishes Storm's archive precedence.
- [REA](https://github.com/morluto/rea/tree/2dea2c203870bbdbde8d0eefef8aadae10e91c44): current main 2dea2c203870bbdbde8d0eefef8aadae10e91c44; README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b; raw-binary provider guide blob 85cf12f1b60e1ebe7d68d692c1a224a4b7f7feb7. REA documents offline AArch64 raw-binary inspection through Ghidra; it is a reverse-engineering workflow reference, not a CRI format specification or runtime register capture.
- Pinned Switch v1.70 original main: repository Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes; required SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

## Parent call-barrier evidence

The parent call-barrier artifact was downloaded and inspected in this execution. The committed 4,992-byte fragment is pinned by Git blob SHA-1 36af14336dba9806f13c46fc3b13b17fd6ba51cb:
- Run 46216566565, job 141201927092, commit c9042ac17769bccd3339e6126ceadaa06b43f8af, push event, COMPLETED SUCCESS.
- Artifact 15291739745, ZIP SHA-256 5841f9d42c8604ae5f69ee70877a48e1cea3b5bc219d1b415948a20fd0d9a06a.
- Extracted report native_fileload_call_barrier_targets.json: 976,851 bytes, SHA-256 600ae393b07ee547b95bb5a38e4ced81d6e954e217a05b9d330029798305bf8e.
- The report records 4 observations and 2 caller-state variants for direct BL 0xCD6694 -> 0xD53ED8. It explicitly leaves callsite reachability unverified.
- Caller X0 has a unique bounded explicit definition at 0xCD6688: LDR X0, [X9, X22, LSL #3]; the loaded runtime value is unresolved and the caller CFG is incomplete.

## Exact-main byte witness

Unique DWARF unwind coverage for target 0xD53ED8 is [0xD53ED8,0xD53F08), FDE SHA-256 7d54e05699d0d55da1bfe502bca73f1876345710569e1e814f672c0d96fefb1c. This is unwind coverage, not proof of function identity or extent.

The 12 reachable instruction words are:

| PC | Little-endian word | Instruction |
|---|---|---|
| 0xD53ED8 | 09200091 | ADD X9, X0, #8 |
| 0xD53EDC | 28fd5f88 | LDAXR W8, [X9] |
| 0xD53EE0 | 0a050051 | SUB W10, W8, #1 |
| 0xD53EE4 | 2afd0b88 | STLXR W11, W10, [X9] |
| 0xD53EE8 | abffff35 | CBNZ W11, 0xD53EDC |
| 0xD53EEC | c00000b4 | CBZ X0, 0xD53F04 |
| 0xD53EF0 | 1f050071 | CMP W8, #1 |
| 0xD53EF4 | 81000054 | B.NE 0xD53F04 |
| 0xD53EF8 | 080040f9 | LDR X8, [X0] |
| 0xD53EFC | 010540f9 | LDR X1, [X8, #8] |
| 0xD53F00 | 20001fd6 | BR X1 |
| 0xD53F04 | c0035fd6 | RET |

The exact memory operations are a 32-bit exclusive read and write at X0+8, followed on the dispatch path by 64-bit pointer loads from [X0] and [loaded_pointer+8]. There are no stack-relative memory operations or nested direct calls in the bounded reachable subset. The bounded CFG is intentionally incomplete at BR X1.

## Falsifiable hypothesis and safety boundary

Observed bytes implement a 32-bit exclusive decrement at X0+8, retry on nonzero STLXR status, and conditional indirect dispatch when the loaded pre-decrement W8 equals one. This is consistent with a release-like/reference-count finalization path, but the semantic identity, object type, destructor identity, and ownership contract remain unverified. The CBZ X0 occurs after the exclusive access; it is not proof of entry null-safety.

The regression rejects any change to the callsite BL, unique FDE range/hash, any of the 12 instruction words, the parent fragment hash/provenance, memory widths/offsets, or bounded return/indirect-terminator inventory. Unicorn tests execute the exact 48-byte AArch64 fragment against synthetic object/vtable memory for pre-decrement counts 2, 1 and the zero-counter wrap boundary. They do not execute the caller, resolve the BR X1 target, bind a game pointer, or test Uzuy.

No hook is installed and original main is never modified. Preserve Sakura aura107 and Event236 marker 0x4E53 + 0x2A plus the unmarked Event236 case. Keep full_moddingapi=false, ready_for_gameplay_test=false and emulator_tested=false.

## CI

PENDING_CI at initial code commit. Do not promote this slice until the targeted workflow, full foundation workflow and release-flag guard for the relevant HEAD have completed successfully and their original job logs have been inspected.
