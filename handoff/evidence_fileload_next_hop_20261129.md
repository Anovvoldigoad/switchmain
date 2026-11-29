# FileLoad pointer-page next-hop edge continuation — research and falsifiable proof

Date: 2026-11-29
Branch: port/full-api-v170
Pre-change branch HEAD: e8f8fe7bfd71537ed0b714c6d55b61617821a42a

## Research-first primary sources

- NSC-ModManager release 2.1.2.1, published 2026-08-30: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1
  - Release tag commit: 502c38d3ee832509f9ee3951b7d3339826538fec
  - Current main commit: 276116ebf5ba398a867793cb02ee6c33c0927645
  - XfbinParser.cs blob: faf79d588fd8beb3f5761faebedd2252853b2f2b (6,937 bytes)
  - Release 2.1.2.1 adds Switch Projectiles Target. Its parser still computes BIN2 size from path count multiplied by 0x10.
- NSC-ModManager 2.1.2.0 release: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.0
  - Published 2026-08-28; release notes add Start Deflect and Stop Deflect.
- NSC-Toolbox release 2.1.2.1: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1
  - Release tag commit: 789fe96f99cdaa77f952b90b563c6e3f49b6d697
  - Current main commit: 6f780cb6814f07e03c16b3e78d97dde4e4368983
  - XfbinParser.cs blob: 86c63708edf2698b5bc1c2a54c0480cce014b525 (7,480 bytes)
  - SkillEditorModel.cs blob: e165471682e4a7aed91094ef07f92df271f31639 (34,444 bytes)
  - Toolbox adds GetBin2SectionSize2, which reads four bytes at offset 0x3C and multiplies the decoded integer by four; GetFirstChunkIndex uses this size. This differs from ModManager's path-count-derived BIN2 size. The parser/editor discrepancy is source-grounded and must not be silently normalized.
- UltimateStormAPI 2.1.2.1: https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc
  - Commit: a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc; parent: 1c3460573fa70b595e6bfa70e52f83f1c3f74f12
  - MovesetPlus.cpp blob: d7c5dbbebd60415f8d304321f083897658a86146 (115,197 bytes); parent blob: e96af51210e96926a7bdaa70c44b6645f1a2b2b6
  - Cases 27/28 (Start/Stop Deflect) exist in the parent; case 29 (TakeOverEnemyProjectiles) is the 2.1.2.1 source delta. The new implementation uses Windows x64 object offsets, Win32 timing, mutexes, and projectile maps. It is not Switch v1.70 ABI evidence and is not transplanted.
- PyCriCodecs: https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111
  - Commit: 755055ee7b056c9c1aefc6505a3daa3e45e2e111
  - cpk.py blob: 2ed2cbb2c6112124013ab52755dba8a443e91306 (40,338 bytes)
  - utf.py blob: d1662d140a48cae37a6696213ee441aed4076edb (18,307 bytes)
  - The reference parses the 0x800-byte CPK @UTF header region and follows CPK TOC/ITOC offsets into @UTF tables. It establishes format geometry only, not Switch archive registration, async completion, or precedence.
- REA binary diagnostics: https://github.com/Black-Star-Pen/REA/blob/0386efd1e1dfa41af41f804a6be56c6f5b7615d4/docs/binary-diagnostics.md
  - Commit: 0386efd1e1dfa41af41f804a6be56c6f5b7615d4
  - binary-diagnostics.md blob: b58b8d04dc799813d0ebe0dcd4889560c707553c (27,828 bytes)
  - Its verified binary-layout profiles are Linux x64 / ELF x86, i386, ARM32 and MIPS variants; AArch64 is unsupported. It is methodology and not a Switch runtime tracer.
- Pinned Switch v1.70 original main:
  - Repository path: original/atmosphere/contents/0100FA10190A0000/exefs/main
  - Git blob: 8af900db0d7003255b4ddb3cbd1289cd5a15458e
  - Size: 27,701,509 bytes
  - SHA-256: 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9

## Exact parent evidence reused without rerunning the global scan

- Parent push run 46212118154, job 141187929661, completed SUCCESS; its raw job log was inspected.
- Artifact 15290381538, ZIP SHA-256 f03d2be3c6efbad37a88014ad7d60bc6d0d7f8d4ea0ee23fcf14a7a3eae3d8b6.
- Parent report native_fileload_table_cfg.json: 202,329,303 bytes, SHA-256 ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836.
- The artifact was produced at commit 93cb4efe8185d1d526d8c07d8f3f8d5540be24b0. Its historical workflow SHA-256 is 925946bea1aad491581e2d4807ea995372d135ba636715ad2986e5e57c0cd6b2. The current workflow later added the call-barrier trace, so its current bytes intentionally differ; the new workflow fetches the historical file from the producing commit and verifies the artifact's recorded hash. The unchanged parent analyzer, test, and exact original-main hashes are verified directly from the artifact.
- The new workflow downloads this existing artifact and verifies its source pins; it does not rerun the 61,914-reference scan or the 97-step foundation workflow. The foundation workflow's broad filename globs now explicitly exclude this standalone follow-up analyzer/test.

The parent report records 37 completed bounded follow-up windows, 399 outgoing edges, 43 unique target/register-state/branch-path signatures across seven target PCs, and 33 call barriers. It recorded zero direct table writes, reads, indexed accesses, memory-loaded aliases, or ambiguous pointer loads in those first-hop windows. Three parent state-budget loops remain incomplete, so neither the 37 windows nor their descendants can be called exhaustive.

## Implemented next-hop slice

The new analyzer reconstructs the 37 parent slices and the 214 uniquely source-labelled static pointer cells from the pinned parent report. It then calls the existing bounded state-slice engine once for each unique target/register-state/path signature in the 399-edge inventory, with the same 0x100-byte window, 256-state budget, table range [0x4371800, 0x4371A00), and pointer-value page 0x4371000.

Calls remain clobber barriers. The analyzer records direct table reads/writes, indexed accesses, static pointer-cell aliases, ambiguous loads, call barriers, outgoing edges, and parent lineage. It does not follow a call target, dereference a runtime pointer, propagate caller state into a callee, infer function extent, or complete the three parent loops.

Synthetic regressions include:
- Positive direct write at the table start.
- Negative writes below the table and exactly at the end-exclusive boundary.
- Partial overlap at end minus four bytes.
- Rejection of missing lineage, unaligned parent pages, ambiguous or duplicate static pointer cells.
- An unaligned next-hop target is recorded as invalid and is not followed.
- Exact-main and parent-report SHA/size mismatch rejection.

## Falsifiable result and safety boundary

The exact-main workflow must report the 43 selected unique seeds, 399 input edges, all result arrays consistent with their counters, and explicit completeness flags. Any direct table access or new alias is preserved in the JSON artifact rather than assumed absent. The parent loops remain incomplete unless independently proven.

This is VERIFIED_STATIC_CI_ONLY when the dedicated push workflow succeeds and its raw job log is inspected. It does not establish a native consumer ABI, object identity, ownership/lifetime, callback contract, lock/unlock, async completion, rollback/unbind/destructor, CPK archive precedence, emulated ARM64 analyzer execution, Uzuy, gameplay, or Switch compatibility. No runtime hook and no original-main modification.
