# FileLoad loop-control witnesses (2026-11-30)

## Research-first primary-source pins

- NSC-ModManager 2.1.2.1 release: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1 ; tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; current main commit 276116ebf5ba398a867793cb02ee6c33c0927645; XfbinParser.cs Git blob faf79d588fd8beb3f5761faebedd2252853b2f2b. The tag and current main parser blobs match. Its BIN2 section size remains GetPathCount * 0x10.
- NSC-Toolbox 2.1.2.1 release: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1 ; tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; current main commit 6f780cb6814f07e03c16b3e78d97dde4e4368983; XfbinParser.cs Git blob 86c63708edf2698b5bc1c2a54c0480cce014b525. The tag and current main parser blobs match. A separate accessor reads BE32 at offset 0x3C and multiplies by four for GetFirstChunkIndex; it is not the ModManager BIN2-size accessor.
- UltimateStormAPI 2.1.2.1 source: https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp ; commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12, MovesetPlus Git blob d7c5dbbebd60415f8d304321f083897658a86146. Commands 27/28 toggle projectile deflection; command 29 takes over enemy projectiles. The 1.70 PC path uses player-side offset 0xE60, Windows pointer probing, GetTickCount64, a mutex-protected map and a 250 ms expiry. This is PC-specific and is not a Switch ABI.
- PyCriCodecsEx CPK reader: https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py ; commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, Git blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c: 0x800-byte CPK header region, TOC parsing, and separate ITOC ContentOffset/Align handling.
- CriFsV2Lib CpkReader: https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs ; commit 169b001c748dfffc28c9fc14fcec269dd45e6eec, reader blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f, helper blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf. Its reader tracks initial stream position and explicit stream ownership; this is a library contract, not evidence of the game's archive winner.
- CriPakTools CPK parser: https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs ; commit 0dbd2229f7c3b519c67d65e89055fd4e610d6dca, Git blob d77b91dde91863a54ce095eb219cdb7fe29ec688: independently reads TocOffset, ItocOffset, ContentOffset and Align.
- REA: https://github.com/morluto/rea/commit/a3be3f429a4ed1c19d2e9b265e6920e702458419 ; README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b: a general reverse-engineering agent, not a CRI CPK specification or a runtime ownership oracle.
- Game-specific pinned input: original/atmosphere/contents/0100FA10190A0000/exefs/main, Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. The parent liveness report also pins decompressed text SHA-256 bbf6c62af46ce08c15a753c078accb2f638ad775e1f695256e452f9f197d7d21.

## Authenticated parent evidence

The liveness-aware FileLoad workflow on commit 6afed9e15551badfd60a9a1cfc89a8cfccd54df2 completed successfully:
- Run 46307987353, job 141487640934; raw job log inspected.
- Artifact 15328294075, report native_fileload_resume_next_hop_liveness.json, 16,298 bytes, SHA-256 2ce1d3336061e5725c42ac82f1079f2375cee3c5445c029c62c86ff4691e4e14.
- Exact-main liveness result: 3/3 previously exhausted groups complete; 13 seed signatures; 132 reachable states; 8 liveness merges; 13 equivalent branch histories merged; 55 dead-register facts pruned; three exact self-ADD backedge widenings; no budget-frontier states remain.
- The two x8 windows start at 0xc1422c and 0xc14228; both loop back to header 0xc14230, update at 0xc14240, backedge at 0xc1424c. The x22 window starts/loops at 0xcd6678, updates at 0xcd6678, and branches back at 0xcd6690. Parent records mark bounds, preheader value, iteration count and call preservation unverified.
- Across those bounded windows: zero direct table reads/writes/indexed candidates, zero memory-loaded aliases and ambiguous pointer loads; two opaque call barriers in the 0xcd6678 window. This is not a complete writer census.

## New implementation

native_fileload_loop_control.py first parses the pinned NSO with the already-authenticated native_fileload_table_cfg._read_image helper and analyzes only segment 0 (the decompressed text at virtual offset 0). It checks the decompressed text SHA against the parent report, then re-decodes only the three authenticated 0x100-byte windows. The exact helper blob is pinned to dd7a800b28b670b376ff7ddbdd39c19cfcec73d9 in both the parent commit and current worktree; its SHA-256 is checked from the parent artifact manifest. It verifies each recorded self-ADD instruction, direct backedge target and window SHA-256; checks the origin MOV bytes; records counter writes and calls; and pairs a counter-reading flag-setting instruction with a following conditional branch only when no intervening NZCV writer or branch breaks the pair. Direct CBZ/CBNZ/TBZ/TBNZ counter branches are also recorded.

A matching compare/backedge is labelled only a bound candidate. The analyzer does not prove dominance, all-path coverage, preheader reachability, iteration count, function extent, call preservation, runtime values, native consumer ABI, ownership/lifecycle, archive precedence, Uzuy or gameplay. It does not follow calls, add hooks or modify the original main.

Synthetic regressions include one positive CMP/B.LO backedge candidate, a compare-register mismatch, an intervening flag clobber, a changed update immediate, tampered window bytes, and short/unaligned window boundaries.

## CI state

Initial push attempts exposed three real test defects, each fixed from raw logs: the test imported a private helper under the wrong name; the synthetic assertion incorrectly required exactly one counter write instead of verifying the recorded update site; and the analyzer initially treated NSO virtual text addresses as raw file offsets. The third failure established that the parent hashes decompressed segment-0 text, not the outer NSO container. The corrected analyzer now reuses the byte-pinned NSO reader and authenticates the parent text digest.

PENDING_CI. The targeted push workflow authenticates the parent run/job, downloads the exact liveness report, checks its SHA-256/size and source manifest, re-hashes original main, and runs the synthetic plus exact-main checks. Do not treat the source slice as verified until its raw push job log is inspected.
