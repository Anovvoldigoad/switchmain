# FileLoad 39-edge continuation: bounded no-resume integration (2026-11-30)

## Research-first source pins

- [NSC-ModManager 2.1.2.1 release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current main commit `276116ebf5ba398a867793cb02ee6c33c0927645`; `XfbinParser.cs` Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`. Its 0x44-byte XFBIN header uses BE32 PathCount at 0x24 (minus one) and BIN2 section size `PathCount * 0x10`.
- [NSC-Toolbox 2.1.2.1 release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main commit `6f780cb6814f07e03c16b3e78d97dde4e4368983`; parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`. It retains that accessor and adds a separate BE32-at-0x3C times four accessor for GetFirstChunkIndex; these are not interchangeable.
- [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp), commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, MovesetPlus blob `d7c5dbbebd60415f8d304321f083897658a86146`. Commands 27/28 toggle projectile deflection; 29 calls TakeOverEnemyProjectiles. The 1.70 PC path uses offset 0xE60, IsBadReadPtr, GetTickCount64, a mutex-protected map and 250 ms expiry. No Windows/PC pointer, lock or timer ABI is transplanted to Switch.
- [PyCriCodecsEx](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py), commit `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`, CPK blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c`: 0x800-byte CPK header region, TOC file offsets from a 0x800 base, and ITOC ContentOffset/Align handling.
- [CriFsV2Lib](https://github.com/Sewer56/CriFsV2Lib/blob/169b001c748dfffc28c9fc14fcec269dd45e6eec/CriFsV2Lib/CpkReader.cs), commit `169b001c748dfffc28c9fc14fcec269dd45e6eec`, reader blob `eee7ad8568c9baead7d29e1be8152d1aa0f7373f`, helper blob `8689eb8e5dff59f4cd8764483fc610c4fe5e41cf`.
- [CriPakTools](https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs), commit `0dbd2229f7c3b519c67d65e89055fd4e610d6dca`, CPK blob `d77b91dde91863a54ce095eb219cdb7fe29ec688`.
- [REA](https://github.com/morluto/rea/commit/8e62e1c7ae2a9ec7c4ba7c00679ce0b81dcc63a8), current main commit at research time; README blob `d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b`. It is a general reverse-engineering agent using local analysis providers, not a CRI CPK format specification or live Switch ownership oracle.
- Game-specific input: `original/atmosphere/contents/0100FA10190A0000/exefs/main`, Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. The targeted workflows re-hash the tracked bytes before running.

## Exact-main liveness evidence consumed

The current branch already contains the deterministic frontier validator and exact self-ADD/copy-back backedge recognizer in `tools/portlib/native_fileload_table_cfg.py` (current Git blob `dd7a800b28b670b376ff7ddbdd39c19cfcec73d9`). The exact-main liveness workflow on the restored branch HEAD `6afed9e15551badfd60a9a1cfc89a8cfccd54df2` completed SUCCESS:

- Workflow run [46307987353](https://github.com/Anovvoldigoad/switchmain/actions/runs/46307987353), job `141487640934`, raw job log inspected.
- Marker: `PINNED_FILELOAD_LIVENESS_MERGE_TEST_PASS synthetic_dead_merge 1 synthetic_live_states 2 budget_groups 3 seed_signatures 13 merged_paths 13 STATIC_ONLY`.
- Artifact `15328294075`, 4,202 bytes; report `native_fileload_resume_next_hop_liveness.json` is 16,298 bytes, SHA-256 `2ce1d3336061e5725c42ac82f1079f2375cee3c5445c029c62c86ff4691e4e14`.
- Exact-main metrics: 3/3 budget groups complete; 13 parent seed signatures; 132 reachable states; 8 liveness-state merges; 13 equivalent branch histories merged; 55 dead-register facts pruned; 3 exact self-ADD backedge widenings with unknown bounds; 0 remaining budget-exhausted groups; 0 direct table reads/writes/indexed candidates, loaded aliases or ambiguous pointer loads; 2 call barriers; 0 out-of-window edges.
- Targets: 0xc1422c (six signatures), 0xc14228 (six), 0xcd6678 (one). The completed 0xcd6678 slice remains bounded; its two calls are not followed.

This improves the previous 1/3-group result without raising the 4,096-state cap. It still does not establish loop bounds, iteration counts, call preservation, function identity or a complete writer census.

## Implementation in this slice

The legacy 39-edge continuation previously raised `ValueError: No 256-state next-generation windows require resumption` when the bounded trace produced no budget-exhausted children. The old code assumed that a resume group must always exist.

The new behavior is fail-closed and explicit:

1. Every already-complete child must have a valid aligned target/site, fixed 0x100-byte window extent, original-text window SHA-256, and a reachable-state count in 1..256.
2. A non-budget child that is not marked complete is rejected; it cannot silently disappear from the analysis.
3. If all 39 children are complete at the 256-state cap, the resume stage emits a `NO_RESUME_REQUIRED` result with 39 authenticated complete inputs and zero resumed/budget-exhausted windows.
4. If budget-exhausted children exist, the existing exact-signature grouping and 4,096-state resume path remains active.

Synthetic regressions cover a completed positive window, tampered window hash, inconsistent completion marker, and the 256/4096 budget boundaries. The exact-main test requires all 39 children to be complete before accepting the no-resume result.

## Historical parent-source pin repair

Four older push workflows were checking mutable current helper files against source manifests emitted by immutable historical producer runs. The shared table-CFG helper has since evolved; the parent artifacts remain valid, but the old workflow comparison was against the wrong checkout. Each workflow now excludes only the evolved helper from the current-worktree checksum pass and verifies the historical producer object explicitly:

- Table parent run 46212118154 / commit `93cb4efe8185d1d526d8c07d8f3f8d5540be24b0`: helper blob `87f4b43172829ce8cf871e16eec0f1877eeb88fd`.
- Budget-resume parent run 46242979043 / commit `015319f1fde5916303239da2ce0903fdc575ca33`: helper blob `8aa0a87c5c3eac67ab4bca0370f03956de8175cc`.
- Follow-up parent run 46254944467 / commit `9e1de536a87ac5ecca409d745f6b91d05d197fce`: helper blob `8aa0a87c5c3eac67ab4bca0370f03956de8175cc`.

The budget-edge workflow also authenticates the historical `tests/test_native_fileload_budget_loop_resume.py` object at commit 015319f (blob `b7b67a2e8db30e29021e09cd13bb9cbb39339cee`). The original parent artifacts and original-main SHA-256 remain independently checked.

## CI state and safety boundary

The code/test/workflow change is pending its targeted push CI. Do not mark this slice verified until the continuation workflow and the four repaired historical workflows complete successfully and their raw job logs are inspected.

No call target is followed; no function extent, runtime pointer value, native consumer ABI, object type, ownership/lifetime, callback, lock/unlock semantics, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64 execution, Uzuy or gameplay is claimed. No runtime hook is added and the original main is not modified. Keep:

- `full_moddingapi=false`
- `ready_for_gameplay_test=false`
- `emulator_tested=false`
