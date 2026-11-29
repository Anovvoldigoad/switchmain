# FileLoad next-generation budget resume — 2026-11-29

**State at implementation commit:** IMPLEMENTED_PENDING_CI. Read-only exact-main AArch64 static analysis. No runtime hook, binary patch, native-consumer claim, or Uzuy claim.

## Research-first source verification

The following primary sources were fetched directly on 2026-11-29; Git blob IDs are content-addressed source identities.

- [NSC-ModManager latest release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), release API confirms 2.1.2.1 is latest, published 2026-08-30. Tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`. Its BIN2 section size is `PathCount * 0x10`.
- [NSC-Toolbox latest release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), release API confirms 2.1.2.1 is latest, published 2026-08-30. Tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525`. In addition to `PathCount * 0x10`, Toolbox adds a second BIN2 size read: big-endian uint32 at file offset `0x3C`, multiplied by four. The two upstream parser implementations are not interchangeable.
- [ModManager 2.1.2.0 release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.0) predates 2.1.2.1. [UltimateStormAPI pinned source](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp), commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, blob `d7c5dbbebd60415f8d304321f083897658a86146`, confirms numeric commands 27/28 (Start/Stop Deflect) already existed in parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`; command 29 (Switch Projectiles Target / `TakeOverEnemyProjectiles`) appears only in 2.1.2.1. The implementation uses Windows `std::mutex`, `GetTickCount64`, PC player offsets and a 250 ms pending-takeover window. It is PC source semantics, not a Switch ABI and is not transplanted.
- [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`: CPK blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, @UTF blob `d1662d140a48cae37a6696213ee441aed4076edb`. This is an independent format/parser reference for TOC/ITOC/HTOC/GTOC and nested @UTF, not proof of Storm archive precedence.
- [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe), commit `82488818cd72f65c30328a4df6734708366d1ffe`, C source blob `2c61775f377a3b20384566eb35b7a78293b7a939`. Independent C11 CPK/@UTF/CRILAYLA reference, not proof of game archive winner or async lifetime.
- [REA binary diagnostics](https://github.com/morluto/rea/blob/4dafa3a58e0b7d023798bc669142be0b3f259b43/docs/guides/native/binary-diagnostics.md), current head `4dafa3a58e0b7d023798bc669142be0b3f259b43`, blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c`; [supported targets](https://github.com/morluto/rea/blob/4dafa3a58e0b7d023798bc669142be0b3f259b43/docs/reference/supported-targets.md), blob `b4fad121e917a1a6eb148e72c4ac1daef7d95265`. REA is a general reverse-engineering agent with offline AArch64/NSO support, not a CRI CPK specification or live register capture.

## Exact pinned input and parent evidence

- Switch v1.70 original `main`: Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.
- Parent exact-main continuation run [46236219624](https://github.com/Anovvoldigoad/switchmain/actions/runs/46236219624), job `141262728863`, push event, COMPLETED SUCCESS; raw log inspected. Artifact `15299667451`, report `native_fileload_budget_loop_continuation.json`, 1,840,067 bytes, SHA-256 `112e2682686be512e7ebf4cfb5fb3ab9515b6b31c77811902f05d4897ac1e32b`; artifact ZIP SHA-256 `e5a3bca34dd4a6d30bed3962162ef767c062a9529606cb5f723ae2a2fe4dcfd1`.
- Parent report's 39 next-generation seeds include six 256-state budget-exhausted rows. All six target `0xc1422c`, use the same fixed window `[0xc1422c,0xc1432c)` (0x100 bytes; SHA-256 `df3e4240922844e752686d0be8ba0e8e7d699987db0a7baf87808dcb7aa4bd20`), and have the same register/provenance seed hash `97d4a60b4e86a475ef2908f6c689087feb85a64a1d955d359d1d53f42a1b3fb8` (the only known register is XZR). Their six distinct signed branch paths are:
  - `d111f049864906801939ae3f311bef333d8280cb4171f12ca6d64f703a162301`: `0xc14144, 0xc14174, 0xc141c8`
  - `825471016344589d568a17beb41a65f831468b13773a2f0aaab8c775ce6b9ad6`: `0xc14144, 0xc14174, 0xc141d0`
  - `3764a40b781f03d6f6186130721941a95dcfa4936144c2a0d027285ffdf5b1ff`: `0xc14148, 0xc14174, 0xc141c8`
  - `bcb5297d09fefe0da57917f597b3781c8ed4c2601240eb8e464b3ce087479b92`: `0xc14148, 0xc14174, 0xc141d0`
  - `32fab9803d7fe33fd3d2e7197e925343dcbc08ea6b13fb183079baec738aebb8`: `0xc14174, 0xc141c8`
  - `233e3734577cfdd3790fd7a7f3b60df33596140dcf60ab5fc6fb70a69fbb3f9e`: `0xc14174, 0xc141d0`

## Implemented vertical slice

The prior next-generation pass traced each target/register/path signature separately with a 256-state cap, so the six branch-history variants exhausted despite identical target, register/provenance seed and code window.

The new bounded continuation:
1. Revalidates each parent's 256-state exhaustion, fixed 0x100 window bytes, source-signature digest, seed-state digest, branch-site bounds, incoming edge witnesses and root ancestry.
2. Groups only exact-equal `(target, canonical register/provenance seed, window SHA-256, seed-state SHA-256)`. It never groups different register/provenance seeds.
3. Runs one bounded 4096-state traversal for each equivalence group with branch-history merging enabled.
4. Retains every original source signature, branch path, incoming witness and ancestor row separately in the output. It explicitly marks branch-path witnesses non-exhaustive.

Falsifiable hypothesis: the six `0xc1422c` paths are path-only duplicates in this analyzer abstraction and collapse to one completed bounded traversal. The exact-main run must reject a changed source signature, window hash, seed state, lineage, path or group count. If the merged traversal still exhausts 4096 states, it remains explicitly unresolved; no completion is inferred.

## Safety boundary

The analyzer does not follow calls, widen beyond 0x100 bytes, infer function identity, infer runtime pointer values, or infer object/consumer semantics. Native consumer ABI, ownership/lifecycle, callback, lock/unlock, async completion, rollback, unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy and gameplay remain unresolved. No game binary is modified. Preserve Sakura aura107, Event236 marker `0x4E53 + 0x2A`, unmarked Event236, and keep `full_moddingapi=false`, `ready_for_gameplay_test=false`, `emulator_tested=false`.
