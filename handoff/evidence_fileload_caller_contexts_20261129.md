# FileLoad 0x116b82c caller-context evidence — 2026-11-29

## Research-first source pins

All references below were fetched from their GitHub repositories during this execution. Git object hashes are Git blob/commit SHA-1 identifiers unless explicitly labeled SHA-256.

- **NSC-ModManager**: latest public release is **2.1.2.1**, tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current `main` commit `276116ebf5ba398a867793cb02ee6c33c0927645` is one commit ahead. The release config reports `version=2.1.2.1`. `XfbinParser.cs` is unchanged between tag and main (blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`); latest `BinaryReader.cs` blob is `cc49eedef1578b37d381d23f5f09ac2567009149`.
  - Release page: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1
  - Tag: https://github.com/TheLeonX/NSC-ModManager/tree/2.1.2.1
  - Main: https://github.com/TheLeonX/NSC-ModManager/commit/276116ebf5ba398a867793cb02ee6c33c0927645
- **NSC-Toolbox**: latest release is also **2.1.2.1**, published 2026-08-30; tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current `main` commit `6f780cb6814f07e03c16b3e78d97dde4e4368983` is one commit ahead. `XfbinParser.cs` is unchanged between tag and main (blob `86c63708edf2698b5bc1c2a54c0480cce014b525`); latest `BinaryReader.cs` blob is `94e4dace4b0ab0d8f054781604f8d3399cdec411`. The Toolbox parser exposes an additional 0x3C-derived offset read that is not present in the corresponding Manager parser's inspected read path; the two readers must not be treated as byte-identical.
  - Release page: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1
  - Tag: https://github.com/TheLeonX/NSC-Toolbox/tree/2.1.2.1
  - Main: https://github.com/TheLeonX/NSC-Toolbox/commit/6f780cb6814f07e03c16b3e78d97dde4e4368983
- **PC API / MovesetPlus**: `TheLeonX/UltimateStormAPI` main commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc` (parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`); current `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`, parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6`. `SetProjectileDeflection` and `ResetProjectileDeflectionState` exist in the parent; `TakeOverEnemyProjectiles` is absent in the parent and present in the 2.1.2.1 update. Current source has the setter at line 912, takeover at 931, reset at 966, and the PC `InstallProjectileDeflectionHooksSC170` path at 1246. The implementation uses Windows/PC constructs (`__int64`, `std::mutex`, `GetTickCount64`, `plugin::hookfunc`) and PC module offsets. This verifies PC feature semantics only; it is not evidence of Switch ARM64 ABI, object layout, callback, allocator, or hook safety.
  - Current source: https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp
  - Parent source: https://github.com/TheLeonX/UltimateStormAPI/blob/1c3460573fa70b595e6bfa70e52f83f1c3f74f12/xinput9_1_0/MovesetPlus.cpp
- **CRI @UTF / CPK references**: `1F1E33-float32/PyCriCodecs` main commit `b21281365a70c4cde012c15b0bd5d59ccc3426b7`, `PyCriCodecs/utf.py` blob `d4f7cb38fbdbcf3cae6c1c0355236feccd510655`; `BogdanLask/cpk-runtime` main commit `82488818cd72f65c30328a4df6734708366d1ffe`, `include/cpkrt/cpk.h` blob `bbfd501ce847b3b419512efbe70b259db0c320a1`, `src/cpk.c` blob `2c61775f377a3b20384566eb35b7a78293b7a939`. The latter describes positional reads, absolute entry offsets, TOC plus optional ID/ITOC maps, and distinct legacy DataH/DataL behavior. These format references do not establish this game's archive winner or async lifecycle.
  - PyCriCodecs: https://github.com/1F1E33-float32/PyCriCodecs/tree/b21281365a70c4cde012c15b0bd5d59ccc3426b7
  - cpk-runtime: https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe
- The previously seen hash `21cfc809bc9465b4c39d0f14874bdbbd58159f44` resolves to `morluto/rea`'s unrelated Node/TypeScript “Reverse Engineer Anything” project, not a CRI CPK parser. It is deliberately not used as binary-format evidence.

## Pinned Switch v1.70 source

- Repository branch before this slice: `port/full-api-v170`, HEAD `99e22dcc23235942872cbb1f1eae17e3d03240fe`.
- Original Switch v1.70 `main`: SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`, 27,701,509 bytes (pinned by existing `native_cpk_graph.MAIN_SHA256` and repository source sums).
- Prior exact-main CI evidence: run `46181554033`, job `141092023096`, code head `4d24234b943c32b399cd001b9f46371616e48aa2`, raw log inspected. It proves the exact BL at `0x116b3b0 -> 0x116b82c`, unique 72-byte FDE unwind coverage `[0x116b82c,0x116b874)`, 18 bounded reachable instructions, two returns, one nested direct call, three SP-relative memory operands and 26 aligned-word direct BL candidates. It does not prove function identity or consumer ABI.

## New vertical slice

- Enumerate all 26 direct BL immediate candidates to `0x116b82c` from the exact pinned text.
- Map each candidate to zero/one/multiple FDE coverage ranges. Only a unique FDE permits X0/X1/X8 trace execution; unmapped/ambiguous candidates remain explicit and are not guessed.
- For unique mappings, decode the static CFI state at the callsite and trace bounded may-reaching definitions of X0, X1 and X8 immediately before BL. Calls are clobber barriers without a callee-saved-register assumption. Each register trace retains decode gaps, out-of-window edges, unresolved control flow, call barriers and a window SHA-256; the BL word is separately byte-hashed.
- A direct branch word scan is not proof that the callsite is reachable. FDE coverage is unwind metadata, not a function start or extent. Register definitions are not runtime values or semantic arguments.

## Falsifiable hypotheses

1. The 26 direct BL word candidates remain exactly 26 on the pinned main; a byte mutation must fail the main SHA-256 guard.
2. Each candidate maps to exactly one FDE, or the report must retain `UNMAPPED`/`AMBIGUOUS` and refuse to trace it.
3. For every unique mapping, X0/X1/X8 traces are bounded to that FDE's coverage and stop at opaque calls, undecodable words, and out-of-window control-flow edges.
4. No result from this slice can set native ABI, owner/lifetime, lock/unlock, async completion, rollback/unbind/destructor, archive precedence, emulator, Uzuy, gameplay, or release flags to true.

## Local implementation dependencies (at pre-change HEAD)

- `native_fileload_call_target.py` blob `89064a7393e985e365398136fbec55be16b35881`
- `native_fileload_br_x2_source.py` blob `8b856081e1c09be0d6e8a48a8bd3c37934f399b1`
- `fileload_x20_provenance.py` blob `5fe90dd38c2e3d29e812ba519bfa8187afaa2b67`
- `native_fileload_table_access.py` blob `c1d821eb6f280d8ae7c7a0aadd9cc8e9861279e5`
- `native_fileload_unwind.py` blob `cc6718bdce1ee173eb1cfd51e16b904c56c03a49`
- `native_fileload_registration_target.py` blob `99044155b3ddb50c4bbbae4154baac730f2187ed`

No runtime hook, original game byte, CPK archive, or release flag is changed by this analysis.

## Exact-main CI result (run 46187233478)

- Job `141109750984` completed `success`; the raw job log was inspected.
- Marker: `PINNED_FILELOAD_CALLER_CONTEXTS_PASS direct_bl 26 unique_fde 26 unmapped 0 ambiguous 0 traced 26 cfi 26`.
- All 26 BL candidates map to one FDE; all 26 CFI states decode; all 26 receive X0/X1/X8 bounded traces.
- X0: 19 unique explicit definitions, 7 opaque-call barriers. X1: 26 unique explicit definitions (19 register copies, 5 immediate copies, 2 memory loads). X8: 26 opaque-call barriers. Zero decode gaps; one out-of-window edge per register trace.
- The report's CFA SP offsets are 0x20 for 17 callsites, 0x30 for 8, and 0x90 for 1. These are per-callsite unwind facts only.
- Artifact ID `15279759015`, ZIP SHA-256 `b56fe75918fdbff3bed3838acc95f981fc5043136286d04df1d23e3adbf676ea`; JSON report size 473,235 bytes.
- Release flag guard run `46187233345`, job `141109750595`, completed success and raw log inspected. The broad foundation run `46187233311` / job `141109750569` was still in progress when recorded; do not treat it as passed without its own raw log.

## Regression hardening closeout (run 46188056319)

The exact per-register and CFI/FDE assertions passed on code head `69ae9b86b9796697c0b82082461a0e2b6a159ebb`. Caller workflow job `141112317692` completed success; raw log inspected. Marker: `PINNED_FILELOAD_CALLER_CONTEXTS_PASS direct_bl 26 unique_fde 26 unmapped 0 ambiguous 0 traced 26 cfi 26`. Artifact ID `15281095143`, ZIP SHA-256 `af4b66328c7a598c2185f029e0da3a9c62d5c9e23015c6d29d320f8c739e2f24`. Release guard run `46188056334` / job `141112317557` completed success and raw log inspected. Broad foundation run `46187233311` / job `141109750569` completed 97/97 success and raw log inspected.
