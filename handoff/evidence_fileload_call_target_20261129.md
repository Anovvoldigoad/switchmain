# FileLoad direct callee 0x116b82c — bounded CFG, CFI and return-register trace

Date: 2026-11-29
Branch: port/full-api-v170
State: IMPLEMENTED_PENDING_CI

## Research-first primary sources

| Source | Exact ref | Source identity / result |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; latest main 276116ebf5ba398a867793cb02ee6c33c0927645 | XfbinParser.cs is 6,937 bytes at both refs; blob faf79d588fd8beb3f5761faebedd2252853b2f2b. The parser declares a 0x44-byte header and explicit big-endian section-size/count reads. No parser bump is indicated by the pinned source. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; latest main 6f780cb6814f07e03c16b3e78d97dde4e4368983 | XfbinParser.cs is 7,480 bytes at both refs; blob 86c63708edf2698b5bc1c2a54c0480cce014b525. It independently uses the 0x44-byte header and BE section sizes; its general reader also has LE helpers, so endianness is field-specific. |
| [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12 | MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146; parent blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6. Commands 27/28 existed in the parent. New command 29 TakeOverEnemyProjectiles uses PC Windows GetTickCount64, std::mutex, active projectile maps and a 250 ms takeover window. These PC object/lock/time mechanics are not Switch ABI. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111) | Commit 755055ee7b056c9c1aefc6505a3daa3e45e2e111 | cpk.py blob 2ed2cbb2c6112124013ab52755dba8a443e91306; utf.py blob d1662d140a48cae37a6696213ee441aed4076edb. The observed parser reads the CPK header at the 0x800 boundary and follows table offsets from the decoded CPK metadata. |
| [cpk-runtime format notes](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | Commit 82488818cd72f65c30328a4df6734708366d1ffe | docs/format.md blob 245e5696156c211025057e64885059bd1a79f3d1. It describes BE CPK/@UTF fields, LE CRILAYLA headers, and TOC base min(TocOffset, ContentOffset), which differs from PyCriCodecs' observed fixed 0x800 TOC base. Neither source proves Storm archive precedence. |
| [REA binary diagnostics](https://github.com/morluto/rea/blob/21cfc809bc9465b4c39d0f14874bdbbd58159f44/docs/guides/native/binary-diagnostics.md) | Commit 21cfc809bc9465b4c39d0f14874bdbbd58159f44 | Guide blob 76da9004df7abee2831a2b1d9bc32e99d0e03f1c. It supports offline ELF64 little-endian AArch64 inspection on Linux x64 hosts; it does not establish live Switch registers or object lifecycle. |
| Pinned Switch v1.70 original main | Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes | Required SHA256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. The workflow re-hashes this exact checked-in binary before analysis. |

## Pinned call edge and falsifiable scope

- The prior exact-main trace establishes BL 0x116b82c at 0x116b3b0 as the opaque call barrier before LDR X8,[X0] at 0x116b3bc.
- The analyzer validates that exact direct BL, then requires exactly one FDE unwind-coverage range containing 0x116b82c.
- CFG traversal starts at the call target and ends at that FDE's exclusive end. The FDE is not treated as a function boundary. Calls are recorded but not followed; indirect calls and branches remain unresolved. Out-of-window edges and undecodable instructions remain explicit.
- At each reachable RET, the analyzer records bounded architectural X0 reaching definitions without claiming a C++ return value or applying a platform calling convention.
- It records reachable memory operations, SP-relative memory operands, register-write sites, direct inbound B/BL references, and static CFI at the callsite, target and return sites. CFI is unwind metadata, not a runtime register capture.

## Regression plan

Synthetic positives cover a direct BL to a bounded target, stack-pair memory effects, a nested direct-call barrier, a return-site X0 definition, and an indirect-call clobber. Negative/boundary cases reject a changed BL target, unaligned callsite, target outside FDE coverage, FDE end outside text, and an FDE tail above the fixed analysis budget. The exact-main test pins original-main SHA256/size, callsite/target, unique FDE coverage, direct inbound evidence, return/X0 trace cardinality and false ABI/lifecycle flags.

## Limits

This is read-only host/static analysis of the exact pinned original main plus synthetic instruction fixtures. It does not resolve the BR X2 target, loaded values, object type, function identity, callback identity/invocation, ownership/lifetime, lock/unlock semantics, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy or gameplay. No hook or game-byte modification is made. Preserve Sakura aura107, Event236 marker 0x4E53 +0x2A and unmarked Event236; keep full_moddingapi=false, ready_for_gameplay_test=false, emulator_tested=false.
