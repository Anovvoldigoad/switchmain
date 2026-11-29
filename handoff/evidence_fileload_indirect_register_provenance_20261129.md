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
## Exact-main findings and CI result

The four target-register traces produce these bounded memory-load chains (all loaded values remain unknown):

- `0xC16F48 BLR X9`: X9 from `LDR X9,[X9,#0x60]` at `0xC16F40`; base chain continues through `0xC16F3C LDR X9,[X0]`, `0xC16F38 LDR X0,[X9]`, and `0xC16F34 LDR X9,[X9,#0xDC0]`.
- `0xC16F6C BLR X9`: X9 from `0xC16F64 LDR X9,[X9,#0x68]`; chain `0xC16F60 LDR X9,[X0]`, `0xC16F5C LDR X0,[X9]`, `0xC16F58 LDR X9,[X9,#0xDC0]`.
- `0xC16F90 BLR X8`: X8 from `0xC16F8C LDR X8,[X8,#0x68]`; chain `0xC16F88 LDR X8,[X0]`, `0xC16F84 LDR X0,[X8]`, `0xC16F80 LDR X8,[X8,#0xDC0]`.
- `0xC16FC4 BLR X8`: two reaching definitions, `0xC16EF4` and `0xC16FB8`, both `LDR X8,[X8,#0x70]`; each path has a corresponding `[X0]`, `[X8]`, and `[X8,#0xDC0]` chain. The merge remains explicit rather than selecting one path.

For the separate `0xCD66B8 BLR X8` site, X8 immediately before the call is loaded by `0xCD66B4 LDR X8,[X8]`. Immediately before that load, X8 came from `0xCD66AC LDR X8,[X19]`. X19's bounded reaching set merges `0xCD63C4 MOV X19,X0` with opaque call barriers at `0xCD64C4`, `0xCD6564`, `0xCD660C`, `0xCD663C`, `0xCD6664`, and `0xCD6694`; X0 remains unknown from the bounded window entry at `0xCD6368`.

- Run [46220845965](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220845965), job `141214946735`, failed because a synthetic assertion expected `runtime_value_resolved` instead of the actual `register_value_resolved` field. Raw log inspected.
- Run [46220897219](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220897219), job `141215118321`, exposed the same schema mismatch in the exact-main assertion. Raw log inspected.
- Corrected in `9f29e44eee268650ece5a7324dc43f18fe39509f`. Final exact-main run [46220938056](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220938056), job `141215251146`, completed SUCCESS; raw job log inspected. Marker: `PINNED_FILELOAD_INDIRECT_REGISTER_PROVENANCE_PASS callee_indirect_calls 4 x8_load 0xcd66b4 x8_blr 0xcd66b8 load_reaches_call True NO_ABI_NO_TARGET_VALUE_NO_OWNER_NO_ASYNC_NO_ARCHIVE_PRECEDENCE_NO_UZUY`.
- Artifact [FILELOAD_INDIRECT_REGISTER_PROVENANCE_STATIC_EVIDENCE](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220938056/artifacts/15293562935), ID `15293562935`, ZIP SHA-256 `b2a5e4c6a2d1096b60c81c59e4452d551d4ea9f43b11499f2412239622f7ece0`; report JSON SHA-256 `0cc08efe9cbcef7e3af22036a4006ae03aeca0c1aa76e8f4db41a882041f3b1a` (213,903 bytes).
- Source SHA-256: analyzer `9bf2b8a338ecdaed055b2390c7d29a7987db86285234cf0efcf09de7b7844705`; test `602ca5e3ba79b5229c96701ae14fec3ffb5752cf0872da9e1655d69b62be9b58`; workflow `38d51a90c732e1794d11c7cdfe36f63bab068eec150f87abde867cb3e2b94965`; evidence `52f4523bdffca1a4e181d614623ab5534bd7f2e09a4bb9423dac1ff752b0b093d`.

The source chains are not object-type or callback identification. FDE coverage is not function identity. No runtime values, native consumer ABI, ownership/lifecycle, lock semantics, async, rollback, unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay proof.
