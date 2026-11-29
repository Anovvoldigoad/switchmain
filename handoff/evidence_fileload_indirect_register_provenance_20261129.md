# FileLoad indirect dispatch-register provenance — 2026-11-29

## Research and byte-source pins

This follow-up uses the immutable primary-source pins recorded in [the PLT import evidence](evidence_fileload_import_resolution_20261129.md):

- NSC-ModManager 2.1.2.1 release tag `502c38d3ee832509f9ee3951b7d3339826538fec`, current main `276116ebf5ba398a867793cb02ee6c33c0927645`, XfbinParser Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`.
- NSC-Toolbox 2.1.2.1 release tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`, current main `6f780cb6814f07e03c16b3e78d97dde4e4368983`, XfbinParser Git blob `86c63708edf2698b5bc1c2a54c0480cce014b525`; parser differs from Mod Manager by the Toolbox-only 0x3C-derived BIN2 size path.
- UltimateStormAPI 2.1.2.1 commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; its PC-only `TakeOverEnemyProjectiles` implementation is not a Switch ABI.
- PyCriCodecs commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`, CPK Git blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, UTF blob `d1662d140a48cae37a6696213ee441aed4076edb`; format reference only.
- REA commit `0386efd1e1dfa41af41f804a6be56c6f5b7615d4`; evidence methodology only.
- Original Switch v1.70 `main`: Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

The immediately preceding PLT slice resolved the 0xC1415C -> 0x12F37D0 stub to dynamic symbol `memset`, GOT slot `0x2141F98`, with exact-main workflow run `46220506011` / job `141213867024` SUCCESS and raw log inspected. This is relocation metadata only, not runtime import binding or an engine consumer.

## Reproducible hypotheses and bounds

1. Direct caller `0xC1413C` is decoded from original bytes as `BL 0xC16E88`. Its unique unwind-coverage range is expected to be `[0xC16E88,0xC16FE8)`. The analyzer reruns a bounded CFG from the direct target and requires the four observed indirect-call PCs `0xC16F48`, `0xC16F6C`, `0xC16F90`, and `0xC16FC4` to match exactly.
2. Each indirect-call instruction is re-decoded from original bytes. Its target register is traced backward only within that unique FDE coverage window, with calls treated as opaque clobber barriers and no callee-saved-register assumption.
3. At `0xCD66B4`, the pinned word is `080140f9` (`LDR X8,[X8]`). At `0xCD66B8`, the pinned instruction is `BLR X8`. X8 is traced immediately before the load and immediately before the indirect call; the load must appear as a bounded reaching definition before the call, while the loaded memory value and target remain unresolved.
4. Every FDE is unwind coverage, not a proven function entry or extent. Bounded CFG reachability is not runtime call reachability. Unknown incoming edges, call barriers, branch targets and runtime values are preserved as unresolved.

## Regression design

Synthetic positive: `MOV X8,X9; LDR X8,[X8]; BLR X8` demonstrates the pre-load base definition, loaded-register definition before BLR, and recursive source-chain linkage. Negative/boundary: wrong BLR register, direct/non-call instruction, unaligned/out-of-range site, wrong load instruction, ambiguous/unmapped FDE coverage, and original-main byte mutation are rejected.

## Implementation and CI

- Analyzer: `tools/portlib/native_fileload_indirect_targets.py`
- Test: `tests/test_native_fileload_indirect_targets.py`
- Dedicated workflow: `.github/workflows/verify-fileload-indirect-targets.yml`
- Broad foundation excludes this targeted analyzer/test pair to avoid replaying unrelated already-verified foundation stages.
- CI result: pending at initial implementation commit; record run/job, raw-log marker, artifact and source hashes in synchronized checkpoint/progress after completion.
