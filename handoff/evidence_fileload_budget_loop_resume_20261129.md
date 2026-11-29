# FileLoad original state-budget loop continuation — research and falsifiable proof

Date: 2026-11-29
Branch: port/full-api-v170
Pre-change branch HEAD: c50cbe400aa771eabab43ce462829bd9657f67b4

## Research-first primary sources

- NSC-ModManager latest release 2.1.2.1 (2026-08-30): https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1
  - Release tag commit: 502c38d3ee832509f9ee3951b7d3339826538fec; current main: 276116ebf5ba398a867793cb02ee6c33c0927645.
  - XfbinParser.cs blob: faf79d588fd8beb3f5761faebedd2252853b2f2b (6,937 bytes). Its BIN2 size is PathCount * 0x10.
- NSC-Toolbox latest release 2.1.2.1 (2026-08-30): https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1
  - Release tag commit: 789fe96f99cdaa77f952b90b563c6e3f49b6d697; current main: 6f780cb6814f07e03c16b3e78d97dde4e4368983.
  - XfbinParser.cs blob: 86c63708edf2698b5bc1c2a54c0480cce014b525 (7,480 bytes). It retains PathCount * 0x10 and adds GetBin2SectionSize2 reading a big-endian word at 0x3C and multiplying by four. This is a real parser/editor disagreement; do not normalize the two rules without fixture evidence.
- UltimateStormAPI 2.1.2.1: https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc
  - Current commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc; parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12.
  - MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146; parent blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6.
  - Cases 27/28 implement Start/Stop Deflect; case 29 adds TakeOverEnemyProjectiles. The 2.1.2.1 delta uses Windows APIs, Win32 timing, IsBadReadPtr, mutexes and PC object offsets. No cross-OS Switch ABI is inferred or transplanted.
- PyCriCodecs current main commit 755055ee7b056c9c1aefc6505a3daa3e45e2e111:
  https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111
  - cpk.py blob 2ed2cbb2c6112124013ab52755dba8a443e91306 (40,338 bytes); utf.py blob d1662d140a48cae37a6696213ee441aed4076edb (18,307 bytes).
  - CPK reader validates the 0x800-byte CPK @UTF header region and follows TOC/ITOC tables. Format evidence only; not native Switch archive lifecycle or precedence.
- cpk-runtime current main commit 82488818cd72f65c30328a4df6734708366d1ffe:
  https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe
  - Format note documents big-endian CPK/@UTF values, little-endian CRILAYLA headers, a 16-byte CPK packet frame and TOC/ITOC offsets. Independent format reference only.
- REA current main commit 0386efd1e1dfa41af41f804a6be56c6f5b7615d4:
  https://github.com/Black-Star-Pen/REA/blob/0386efd1e1dfa41af41f804a6be56c6f5b7615d4/docs/binary-diagnostics.md
  - Its documented verified ELF profiles are x86-64, i386, ARM32 and MIPS. AArch64 is explicitly unsupported; this is not a Switch runtime tracer.
- Pinned Switch v1.70 original main:
  - Repository path original/atmosphere/contents/0100FA10190A0000/exefs/main; Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e.
  - Size 27,701,509 bytes; SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

## Authenticated parent evidence reused

- Parent exact-main workflow run 46212118154, job 141187929661, COMPLETED SUCCESS; its raw job log was inspected.
- Parent artifact 15290381538, ZIP SHA-256 f03d2be3c6efbad37a88014ad7d60bc6d0d7f8d4ea0ee23fcf14a7a3eae3d8b6.
- Parent native_fileload_table_cfg.json: 202,329,303 bytes, SHA-256 ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836.
- Parent artifact source checksums pin native_fileload_table_cfg.py, its test and the historical workflow at the producing commit. The current follow-up workflow verifies those checksums and separately fetches the historical workflow bytes from commit 93cb4efe8185d1d526d8c07d8f3f8d5540be24b0.

The parent report contains exactly three original pointer-page references whose 256-state bounded windows were incomplete: 0xab42e8 (seed x21), 0xc14000 (seed x8), and 0xcd6574 (seed x24). Their original resume sites are reference+4. Their recorded 0x100-byte window hashes and reconstructed ADRP seed-state hashes are the authentication anchors for this continuation.

## Implemented targeted continuation

The new analyzer re-decodes only those three pinned ADRP seeds from the original main, verifies each seed-state hash and the exact original 0x100-byte window hash, and reruns the existing bounded register-provenance engine with a per-reference state cap of 4096 instead of 256. It reuses the parent's 214 uniquely source-labelled static pointer cells; it does not repeat the global 61,914-reference scan or the 399-edge/43-signature next-hop analysis.

It reports direct table reads/writes, indexed accesses, static pointer-cell aliases, ambiguous loads, call barriers and out-of-window edges separately for each reference. Calls remain clobber barriers. The three windows remain bounded to their original 0x100 bytes. No call target is followed and no runtime pointer is dereferenced.

## Falsifiable hypothesis

Increasing only the three per-reference state budgets from 256 to 4096, while keeping their original seed bytes, pointer-cell inventory and 0x100-byte windows fixed, may resolve some state-budget exhaustion or expose additional table accesses/edges. The test records exact counts and completeness for each loop. If a loop still reaches 4096 states, it remains unresolved; no PASS flag is synthesized.

## Regression coverage

Synthetic AArch64 cases cover:
- Direct table write at TABLE_START.
- Last fully in-range 8-byte write at TABLE_END - 8.
- Negative write below TABLE_START.
- End-exclusive write at TABLE_END.
- Partial overlap at TABLE_END - 4.
- Wrong pointer page.
- One-state budget exhaustion.
- Invalid zero budget and a non-ADRP seed.
- Exact original-main and parent-report SHA/size mismatch rejection.

## Safety boundary

This is a read-only host/static proof. It does not establish function identity/extent, runtime pointer values, native consumer ABI, object type, callbacks, ownership/lifetime, lock/unlock, async completion, rollback, unbind/destructor, CPK archive precedence, emulated ARM64 analyzer execution, Uzuy or gameplay. No runtime hook is added. Keep full_moddingapi=false, ready_for_gameplay_test=false and emulator_tested=false. Preserve Sakura aura107, Event236 marker 0x4E53 +0x2A and unmarked Event236.


## Iteration 1 result — higher state cap without history merge

- Code head 1fc7daf189d284ad82340d82f7bd19425ca04575; run 46227530695, job 141235830428, COMPLETED SUCCESS; raw log inspected.
- The three 4096-state slices still exhausted their budgets: 12,288 states total, zero direct table reads/writes, seven call barriers and 647 out-of-window edges. Artifact 15297190016, ZIP SHA-256 797a9b48070dbbc0b4afa39bbb75d3108481efeda340f902d25820f611f1629c.
- This falsifies the hypothesis that a larger per-loop cap alone closes the three windows. The 647 edge records show repeated path-history variants (notably 226 identical 0xab43e8 -> 0xab43ec fallthrough records with the same X8 state), motivating a semantics-preserving exact-state branch-history join.

## Iteration 2 — exact-state branch-history join

The bounded CFG helper now has an opt-in merge mode. It merges only states with identical PC, register address/dynamic-term values, exact provenance chains, and branch-reachable class; different register values or provenance chains remain separate. Branch history is diagnostic only, so one concrete path witness is retained and the output explicitly marks branch-path enumeration as non-exhaustive. The default remains false, preserving all existing analyzers and reports. This mode is used only by the three targeted budget-loop continuations.
