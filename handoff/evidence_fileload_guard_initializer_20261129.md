# FileLoad-reachable C++ guard and initializer — research/evidence note

Date: 2026-11-29  
Branch: `port/full-api-v170`  
Implementation status at authoring: `PENDING_EXACT_MAIN_CI`  
Scope: read-only exact-main AArch64 analysis; no runtime patch or hook.

## Pinned game input and authenticated parent evidence

- Original Switch v1.70 `main`: Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.
- Target-page third-hop exact-main report: run [46282583784](https://github.com/Anovvoldigoad/switchmain/actions/runs/46282583784), job `141407889950`, head `078f97f6ea135184acbe76ab80725d3ce5fb5402`, artifact `15318861750`; report 333,510 bytes, SHA-256 `aa5dc3c207beaa933e33bc6c4e4a7c2ac4b04d1d05035f414a80fd9f4861ca25`; artifact ZIP SHA-256 `21a73a8755e1bc547c9ace3da04fb9c8712507aa776ceda225295bc50c64ec99`.
- PLT/GOT import report: run [46220506011](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220506011), job `141213867024`, head `9a7621fae0688c98ee19a82c6cf86238b7588da5`, artifact `15293881479`; report 532,712 bytes, SHA-256 `80cf529b59fecc6ae7dc9e9153ec03ee51b0051f33275b11ecc2e8d530893efe`; artifact ZIP SHA-256 `d8d9f3609f26ee7e35ef58b7cc5234747e1914f87192f12272d7385861846716`.
- Parent third-hop lineage is pinned to second-hop report SHA-256 `0d157c67195b4fe421ef2e2584c2c288b00f052ac9e707c47dbcfa275569e898` and table report SHA-256 `b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367`.

The third-hop report records 75 source edges, 18 unique target/register/path signatures, 18 completed bounded windows, 64 call barriers and 47 out-of-window edges. This analysis consumes only the two authenticated observations for the `0x117d210` window; it does not rerun the prior scan.

The parent import artifact's `SOURCE_SHA256SUMS.txt` is pinned by its own SHA-256. Its code/workflow dependencies are revalidated against this branch; the historical `handoff/evidence_fileload_import_resolution_20261129.md` line is excluded because that documentation file was updated after the parent run. The authenticated parent run/head and report digest remain the authority for that historical evidence. The first guard workflow attempt stopped at this mutable-document hash mismatch before running the new analyzer; no analyzer result was produced by that attempt.

## Exact call/relocation hypothesis to falsify

The authenticated parent report records:
- `0x117d218`: direct `BL 0x12f3690`, caller X0 = `0x4371d98`; its address chain is ADRP at `0x117d210` plus ADD immediate `0xD98`.
- `0x117d240`: direct `BL 0x12154d0`, caller X0 = `0x1A9BDA1`, X27 = `0x4371d98`.
- `0x117d258`: direct `BL 0x12f36a0`; parent bounded trace does **not** resolve X0 at this call.

The independent PLT/GOT report resolves:
- PLT `0x12f3690`, GOT `0x2141EF8`, dynamic symbol `__cxa_guard_acquire`, relocation `DT_JMPREL / R_AARCH64_JUMP_SLOT`.
- PLT `0x12f36A0`, GOT `0x2141F00`, dynamic symbol `__cxa_guard_release`, relocation `DT_JMPREL / R_AARCH64_JUMP_SLOT`.

Falsifiable hypothesis: the three callsites form a C++-guarded initializer sequence for an 8-byte-aligned BSS guard candidate at `0x4371D98`, with initializer call target `0x12154D0`. The new analyzer rechecks the three direct BL encodings against original text, verifies the guard address is in NSO BSS and outside the FileLoad table range `[0x4371800, 0x4371A00)`, resolves the two import names from authenticated dynamic relocation evidence, maps caller/callee PCs to unique FDE coverage, and records the callee's reachable CFG, stack operands, return CFI and X27 writes/calls.

The branch after the acquire call is recorded exactly; it is not assumed to be a W0 test or to gate the initializer. The analyzer sets `guarded_initializer_sequence_verified` only when the decoded branch is a W0 conditional that skips beyond the release call and no intervening branch splits the path. If those conditions do not hold, the path relation remains unresolved. The release argument is only marked as the same guard if the exact post-call instructions move X27 to X0 **and** the bounded initializer analysis proves X27 preservation without opaque nested calls. Otherwise it remains explicitly unresolved. FDE coverage is not function identity; dynamic symbol names do not prove imported implementation semantics. The first exact-main code attempt falsified the simple W0-gating hypothesis; the current implementation records that fact instead of failing or promoting the claim.

## Independent primary-source refresh

- [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; `XfbinParser.cs` Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`. Its `GetBin2SectionSize` remains `GetPathCount(fileBytes) * 0x10`.
- [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525`. It retains that accessor and adds `GetBin2SectionSize2`: BE32 at offset `0x3C` multiplied by four, used by `GetFirstChunkIndex`. This parser difference is not used to infer native Switch ABI.
- [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI), update commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`; current `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`, parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6`. Parent already contains commands 27/28 (`SetProjectileDeflection`); command 29 (`TakeOverEnemyProjectiles`) is newly added in 2.1.2.1. Its current implementation uses PC-only `IsBadReadPtr`, `GetTickCount64`, `std::mutex`, PC offsets and cached projectile bookkeeping; it is not transplanted or treated as Switch ABI evidence.
- [PyCriCodecsEx](https://github.com/YumYummity/PyCriCodecsEx), commit `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`; `cpk.py` blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c`. The reader consumes the 0x800-byte header region, seeks TOC files relative to 0x800, and handles ITOC `ContentOffset` and `Align` separately.
- [CriFsV2Lib](https://github.com/Sewer56/CriFsV2Lib), commit `169b001c748dfffc28c9fc14fcec269dd45e6eec`; `CpkReader.cs` blob `eee7ad8568c9baead7d29e1be8152d1aa0f7373f`, `CpkHelper.cs` blob `8689eb8e5dff59f4cd8764483fc610c4fe5e41cf`. Its stream reader uses a captured initial position and resolves TOC through a separate `basePos + tocOffset` path.
- [CriPakTools](https://github.com/esperknight/CriPakTools), commit `0dbd2229f7c3b519c67d65e89055fd4e610d6dca`; `CPK.cs` blob `d77b91dde91863a54ce095eb219cdb7fe29ec688`. It separately reads TOC/ITOC and applies ContentOffset/Align logic. These independent implementations do not establish this game's archive precedence.
- [REA](https://github.com/morluto/rea), latest head `7025845302900848770182c18828d81b41921421`; pinned README commit `21cfc809bc9465b4c39d0f14874bdbbd58159f44`, blob `d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b`. It describes a general reverse-engineering agent, not a CRI CPK format specification.

## Safety and limits

This is a static host-side analysis only. It does not prove function identity/extent, native consumer ABI, object type, callback invocation, ownership/destructor, lock/unlock behavior, async completion, rollback/unbind, archive precedence, emulated ARM64 execution, Uzuy or gameplay. No runtime hook, no original-main modification, and no release flag promotion.


## 2026-11-30 — Branch-target release reachability and nested X27 clobber trace

The previous exact-main report found the acquire-result CBZ W0 target at 0x117cca0, which is before the release callsite 0x117d258 in address order. The old address-order heuristic therefore left the path relation unresolved. This change does not assume that a lower address skips the release: it starts a bounded CFG at the branch target, restricted to the same unique unwind-coverage record as the three callsites, and asks whether the release callsite is syntactically reachable.

A negative reachability result is promoted only when the branch-target CFG has returns and has no undecodable words, direct/indirect call barriers, indirect terminators, or out-of-window/unknown edges. Otherwise it remains unresolved. A positive result records the exact PC path. The FDE is still unwind coverage, not a function identity or extent.

The initializer at 0x12154d0 has one reachable nested call in its bounded CFG. The new read-only trace follows that one direct BL only when the target has unique FDE coverage. It records the nested target, reachable words, stack operands, return sites, X27 writes, further calls, and a byte-window digest. X27 is considered preserved across this single nested call only when its bounded CFG is complete, has a return, has no X27 writes, and has no further direct or indirect calls. No AAPCS64 or cross-OS callee-saved-register assumption is used. If the nested call is indirect, ambiguous, incomplete, or calls again, X27 preservation remains unresolved.

### Primary-source refresh used for this slice

- NSC-ModManager 2.1.2.1 tag 502c38d3ee832509f9ee3951b7d3339826538fec, XfbinParser.cs blob faf79d588fd8beb3f5761faebedd2252853b2f2b: GetBin2SectionSize is GetPathCount(fileBytes) * 0x10.
- NSC-Toolbox 2.1.2.1 tag 789fe96f99cdaa77f952b90b563c6e3f49b6d697, XfbinParser.cs blob 86c63708edf2698b5bc1c2a54c0480cce014b525: it retains the same accessor and adds GetBin2SectionSize2, reading BE32 at 0x3C and multiplying by four for first-chunk calculation.
- UltimateStormAPI 2.1.2.1 commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146: command 29 TakeOverEnemyProjectiles is a PC implementation and is not treated as Switch ABI.
- PyCriCodecsEx commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51, cpk.py blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c: reads the 0x800-byte CPK header region, seeks TOC offsets, and handles ITOC ContentOffset/Align.
- CriPakTools commit 0dbd2229f7c3b519c67d65e89055fd4e610d6dca, CPK.cs blob d77b91dde91863a54ce095eb219cdb7fe29ec688: independently parses TOC/ITOC and ContentOffset/Align.
- REA head 7025845302900848770182c18828d81b41921421, README blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b: general reverse-engineering workflow, not a CPK specification.
- Original Switch v1.70 main: Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e, 27,701,509 bytes, SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9.

These upstream sources are used only to keep PC parser/API and CRI archive-format assumptions distinct from the Switch main's static code evidence. No parser-to-consumer binding or archive winner is inferred.


## 2026-11-30 — Full-FDE branch path and nested PLT import resolution

The first branch-target CFG correctly remained unresolved: starting the analysis at 0x117cca0 excluded two backward edges to 0x117cc54, even though those addresses are inside the same unwind-coverage record 0x117ca50..0x117d2e8. The analyzer now decodes from the full FDE coverage start, then performs a second reachability walk seeded specifically at 0x117cca0. This preserves the branch-target path semantics while allowing backward edges inside the coverage range. Calls, indirect calls, indirect terminators and edges outside the FDE remain explicit barriers.

The nested call at 0x12154dc targets 0x12f36d0, which has no FDE. Instead of treating that as an ordinary code function or guessing its identity, the analyzer now validates the four-word ADRP/LDR/ADD/BR-X17 thunk, resolves the computed GOT slot through the original NSO dynamic relocation tables, and reports the exact symbol and X0/X1/X2 reaching-definition evidence. Imported implementation, runtime binding, destructor invocation, object ownership and callback lifecycle remain false unless separately proven.



## Exact-main result from CI run 46291225874

- Original main SHA-256 remained 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9 (27,701,509 bytes).
- The full-FDE CFG now proves the branch target 0x117cca0 can syntactically reach the release callsite 0x117d258. The shortest witness contains 52 instruction PCs; the full branch-target reachable set contains 422 instructions. It includes 24 direct-call barriers, 14 indirect-call barriers, one return at 0x117d2e4, and no out-of-FDE edges. Therefore the branch is NOT classified as bypassing release. This is a syntactic CFG possibility, not proof that all runtime paths take it; opaque callees and branch predicates remain unresolved.
- The nested initializer call at 0x12154dc targets PLT 0x12f36d0. The four words are 707200d0 118e47f9 10623c91 20021fd6, yielding GOT slot 0x2141f18. One DT_JMPREL R_AARCH64_JUMP_SLOT relocation (record offset 0x198f620, symbol index 16) resolves the dynamic symbol name to strlen.
- The argument reaching-definition windows for X0/X1/X2 remain unknown at the bounded entry because the conditional edge at 0x12154d4 leaves the pre-call query window. The report now includes the exact 0x12154d0..0x12154dc instruction context and register read/write sets. No argument value, imported implementation, runtime binding, object lifetime, or destructor callback is claimed.
- The initializer's release X0 equality remains unresolved because the one nested call is an imported strlen implementation with no Switch runtime implementation evidence. No AAPCS64 callee-save assumption is substituted.

