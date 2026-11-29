# FileLoad budget-loop continuation — 2026-11-29

**State before CI:** IMPLEMENTED_PENDING_CI. Read-only, exact-main AArch64 static analysis. No runtime hook, binary patch, or native-consumer claim.

## Scope and assumptions

The previous exact-main edge-generation run produced 54 unique target/register/path windows from 6,113 authenticated incoming edges. Thirty-five windows completed under the original 256-state cap; 19 exhausted it. One completed window emitted 39 further out-of-window edges. This slice does two bounded operations only:

1. Re-run the 19 genuinely budget-exhausted windows from the same serialized register seeds, with the same 0x100-byte window and a 4096-state cap. Merge only equal register/provenance states; branch-path witnesses remain explicitly non-exhaustive.
2. Trace the 39 recorded next edges as a further generation, retaining their parent signatures and incomplete-root ancestor edges. Each child remains capped at 256 states and 0x100 bytes.

A "complete" bounded slice means its queue drained without a decode/malformed/budget stop inside that fixed window. It does not establish a whole function, all branch paths, a call target, a runtime pointer value, or a native consumer.

## Research-first primary sources

- [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), published 2026-08-30; release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`, current main commit `276116ebf5ba398a867793cb02ee6c33c0927645`. `XfbinParser.cs` Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`: BIN2 size is `(PathCount) * 0x10`.
- [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), published 2026-08-30; release tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`, current main commit `6f780cb6814f07e03c16b3e78d97dde4e4368983`. `XfbinParser.cs` Git blob `86c63708edf2698b5bc1c2a54c0480cce014b525`: it retains the PathCount calculation and adds `GetBin2SectionSize2`, reading big-endian uint32 at file offset `0x3C` and multiplying by four. These upstream parser/editor paths are not interchangeable.
- Release comparison: [NSC-ModManager 2.1.2.0](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.0) (2026-08-28) introduced Start Deflect and Stop Deflect; [2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) added Switch Projectiles Target. [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, `MovesetPlus.cpp` Git blob `d7c5dbbebd60415f8d304321f083897658a86146`: commands 27/28 call projectile-deflection start/stop; command 29 adds PC projectile takeover. The implementation uses Windows APIs, a mutex, atomics, and PC-specific player offsets. These are PC semantics, not a Switch ABI, and are not transplanted.
- [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), current main commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`: `cpk.py` Git blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, `utf.py` blob `d1662d140a48cae37a6696213ee441aed4076edb`. The source parses CPK, TOC/ITOC/HTOC/GTOC and nested @UTF tables; it is a format reference, not evidence of Switch archive precedence.
- [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe), current main commit `82488818cd72f65c30328a4df6734708366d1ffe`; `src/cpk.c` Git blob `2c61775f377a3b20384566eb35b7a78293b7a939`. Independent C11 CPK/@UTF/CRILAYLA reference; it does not establish the game's archive winner or asynchronous lifetime.
- [REA current upstream](https://github.com/morluto/rea/tree/4dafa3a58e0b7d023798bc669142be0b3f259b43), current main commit `4dafa3a58e0b7d023798bc669142be0b3f259b43`. `docs/guides/native/binary-diagnostics.md` Git blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` explicitly supports offline ELF64 little-endian AArch64 layout; `docs/reference/supported-targets.md` blob `b4fad121e917a1a6eb148e72c4ac1daef7d95265` lists Switch NSO/NRO static header parsing. REA reports linked/static addresses and a null runtime load base; it is not live register capture or consumer ABI evidence.
- Pinned Switch v1.70 original `main`: repository Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

## Exact parent evidence

- Edge-generation run [46232444664](https://github.com/Anovvoldigoad/switchmain/actions/runs/46232444664), job `141251024399`, push event, completed SUCCESS; raw job log inspected. Artifact `15298123971`, report `4,949,370` bytes, SHA-256 `df69102f2c7a57fb162e28c91db4f673bf4e8b900deb6368710d8736c90043f2`. It authenticates the 6,113-edge parent report and static-pointer report, then records 54 windows: 35 complete, 19 state-budget exhausted, 30 call barriers, 39 next edges, and zero direct table writes/reads/indexed accesses, aliases, or ambiguous pointer loads.
- Parent budget-loop next-hop run [46230621310](https://github.com/Anovvoldigoad/switchmain/actions/runs/46230621310), job `141245365667`, completed SUCCESS; raw job log inspected. It traced 343 bounded windows, found 491 call barriers and emitted 6,113 next edges, with zero direct table accesses/aliases/ambiguous loads. Its report is `14,614,349` bytes, SHA-256 `dcb70cfcfdb89f4a4f1f094c070fd9bc6d551c5d5d8a5100a308c3c43bb03493`.
- Static-pointer parent run [46212118154](https://github.com/Anovvoldigoad/switchmain/actions/runs/46212118154), job `141187929661`, completed SUCCESS; raw job log inspected. Artifact `15290381538`, ZIP SHA-256 `f03d2be3c6efbad37a88014ad7d60bc6d0d7f8d4ea0ee23fcf14a7a3eae3d8b6`; report `202,329,303` bytes, SHA-256 `ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836`, with 214 unique static pointer cells.
- The edge-generation run at commit `c5da1d2439c2478eb4fd0c99de5060ed24dc7777` initially failed because the workflow compared current files against an old source manifest. Raw failed log for run [46232311128](https://github.com/Anovvoldigoad/switchmain/actions/runs/46232311128), job `141250610541`, showed the table analyzer and workflow hashes failed while the report and original-main hashes passed. The workflow was corrected to fetch and verify the exact producing commits; run 46232444664 then completed SUCCESS. This was a workflow provenance error, not an analyzer finding.

## Byte layout and falsifiable hypotheses

- Original NSO text is segment 0 at offset 0. The selected FileLoad table remains the BSS range `[0x4371800, 0x4371A00)`; the pointer-value page is `0x2143000`.
- Parent generation used fixed `0x100`-byte windows and a 256-state cap. This continuation keeps the window unchanged and raises only the 19 exhausted windows to a hard 4096-state cap with equal-state branch-history merging.
- Hypothesis A: some of the 19 partial windows will drain under 4096 states; falsified for any row that still reaches the cap or contains undecodable/malformed successors.
- Hypothesis B: their resumed states may expose direct table reads/writes, indexed accesses, unique static aliases, call barriers, or additional out-of-window edges. Every candidate is still a static instruction/provenance observation.
- Hypothesis C: the 39 recorded edges from the completed `0xc1412c` window can be traced as 39 deduplicated target/register/path seeds while preserving root `0xc14000` ancestry. A changed count, missing source signature, or broken ancestor rejects the report.

## Safety boundary

The analyzer does not follow calls, widen windows, merge unequal register states, infer runtime pointer values, or infer function identity. Merged branch histories are explicitly non-exhaustive. Native consumer ABI, object type, callback, ownership/lifecycle, lock/unlock, async completion, rollback, unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy, and gameplay remain unresolved. No game binary is modified. Keep `full_moddingapi=false`, `ready_for_gameplay_test=false`, and `emulator_tested=false`; preserve Sakura aura107 and both Event236 forms.
