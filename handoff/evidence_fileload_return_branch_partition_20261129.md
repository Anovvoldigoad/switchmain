# FileLoad return-to-CBZ-X0 branch partition

Date: 2026-11-29
Branch: `port/full-api-v170`
Code parent: `bb4b9a825ffcf006955968c47ef68c29d42ae50e`
Implementation / verified code head: `985b189beef1306b413dced9263d0bd88733d5ab`
State: `VERIFIED_STATIC_CI_ONLY`

## Research-first primary-source refresh

The upstream sources below were fetched at the listed immutable commits during this execution. Git blob IDs are the source identities reported by GitHub's object database.

| Source | Release / immutable commit | Exact source identity and relevant observation |
|---|---|---|
| [NSC-ModManager](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | 2.1.2.1 tag `502c38d3ee832509f9ee3951b7d3339826538fec`; current main `276116ebf5ba398a867793cb02ee6c33c0927645` | `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`, 6,939 bytes. Declares a 0x44-byte XFBIN header and explicitly reverses section count/size bytes for big-endian values. |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | 2.1.2.1 tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main `6f780cb6814f07e03c16b3e78d97dde4e4368983` | `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525`, 7,482 bytes. Independently retains the 0x44-byte header and big-endian section-size/count reads; general BinaryReader helpers are field-specific, not a global-endian rule. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc` | `xinput9_1_0/MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`. Current source contains command 29 `TakeOverEnemyProjectiles`; its Windows implementation uses `GetTickCount64`, `std::mutex`, projectile maps and a 250 ms takeover window. This is PC Windows behavior, not a Switch consumer ABI. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111) | commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111` | `PyCriCodecs/cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306`; `utf.py` blob `d1662d140a48cae37a6696213ee441aed4076edb`. The CPK parser uses the 0x800 header/table boundary and follows decoded table offsets; @UTF values are field-typed and big-endian. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | commit `82488818cd72f65c30328a4df6734708366d1ffe` | `src/cpk.c` blob `2c61775f377a3b20384566eb35b7a78293b7a939`; `docs/format.md` blob `245e5696156c211025057e64885059bd1a79f3d1`. Documents BE CPK/@UTF fields, LE CRILAYLA headers, absolute offsets and a TOC base of min(TocOffset, ContentOffset). This differs from PyCriCodecs' observed fixed 0x800 base. Neither implementation establishes Storm's archive winner or async lifetime. |
| [REA](https://github.com/morluto/rea) | inspected immutable commit `21cfc809bc9465b4c39d0f14874bdbbd58159f44` | README identifies REA as “Reverse Engineer Anything”, a general reverse-engineering agent. It is not a CRI CPK format specification; it is not used to infer archive precedence or Switch runtime behavior. |
| Pinned Switch v1.70 original main | repository blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e` | 27,701,509 bytes; exact SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. The dedicated workflow re-hashes this exact checked-in binary before analysis. |

No upstream PC parser or CPK reference is used as evidence of Switch runtime ABI, ownership, callback semantics or archive precedence.

## Exact-main path partition

The new analyzer composes the already bounded outer direct callee at `0x116b82c` with the two caller guards immediately after its direct BL at `0x116b3b0`:

- Outer target `0x116b82c` has unique FDE unwind coverage `[0x116b82c, 0x116b874)` (72 bytes), 18 reachable instructions and two bounded return sites: `0x116b858` and `0x116b870`. The CFG is complete within this FDE tail; the FDE is not treated as function identity or extent.
- Return `0x116b858` reaches X0 from `LDR X0,[X8,#0x28]` at `0x116b844`. The loaded value is not known, so the caller's `CBZ X0` outcome remains unresolved.
- Return `0x116b870` reaches X0 from `MOV X0,XZR` at `0x116b868`. This architectural zero makes the caller's `CBZ X0` at `0x116b3b8` take target `0x116b3e0`; that return path cannot fall through to the indirect dispatch.
- The first guard `CBZ X19` at `0x116b3b4` remains unresolved. Its bounded X19 trace stops at opaque calls `0x116b39c`, `0x116b3a4` and `0x116b3b0`. No callee-saved-register or platform ABI assumption is applied.
- Therefore the `LDR X2,[X8,#0x58]` at `0x116b3c4` and `BR X2` at `0x116b3d0` are only conditionally reachable from the memory-loaded return, and only if both X19 and loaded X0 are nonzero. Their runtime values and BR destination remain unresolved.

The separate nested target `0x12155a0` remains bounded to FDE coverage `[0x12155a0,0x12155cc)`: 11 decoded instructions, one RET, eight SP-relative writes, no direct calls and no indirect terminators. This does not establish function identity, a callback, or an engine consumer.

## Falsifiable hypotheses and regression

1. Changing any original-main byte fails the pinned SHA-256 guard.
2. The outer direct BL remains `0x116b3b0 -> 0x116b82c`; both return rows must match the bounded CFG's return-site set exactly.
3. Only an explicit `MOV X0,XZR` definition is classified as architectural zero. A memory load remains unknown; it is never treated as nonzero.
4. A zero return must map to the CBZ X0 target, never the BR X2 fallthrough. The memory-loaded return remains unresolved until a real value source is proven.
5. The X19 guard remains opaque when its trace encounters calls; no ABI preservation is inferred.
6. The report must keep function identity, native consumer ABI, ownership/lifecycle, lock/unlock, async, rollback/unbind/destructor, archive precedence, Uzuy, gameplay and hook flags false.

Synthetic regressions cover the zero-return and memory-return positive partition, wrong guard register, wrong BL target, missing/duplicate return rows and incomplete-CFG status. Exact-main assertions pin both return sites, both guard PCs, X19's opaque-call status, the zero-return target and the memory-return unknown state. A mutated-main negative test remains enabled.

## CI and immutable evidence

- Code commit: `985b189beef1306b413dced9263d0bd88733d5ab`; parent: `bb4b9a825ffcf006955968c47ef68c29d42ae50e`.
- Workflow: [Verify pinned FileLoad nested callee and conditional edges](https://github.com/Anovvoldigoad/switchmain/actions/runs/46191683169).
- Run `46191683169`, job `141123666493`: **COMPLETED SUCCESS**; raw job log inspected.
- Log marker: `PINNED_FILELOAD_NESTED_CALL_PASS nested_target 0x12155a0 ... outer_zero_return 0x116b870 cbz_x0 TAKEN_TO_TARGET memory_return 0x116b858 ...`.
- Artifact [FILELOAD_NESTED_CALL_STATIC_EVIDENCE](https://github.com/Anovvoldigoad/switchmain/actions/runs/46191683169/artifacts/15282266507), ID `15282266507`, ZIP SHA-256 `c79f2744b77096eb2d2a551ee060b79588b0f02e367a08f410917ce7d76e50c7`.
- Report JSON SHA-256 `3f3f37657fee9af2115b9556e685529acffef110e4a678952ea059b3cb9b7773`, 886,212 bytes.
- `SOURCE_SHA256SUMS.txt` SHA-256 `908ae662ac77e4c4924002bcd82ef6669171e26aecdfd8e06bcf58f81a268ec5`.
- Analyzer SHA-256 `28853087064bf3ed1460d8a62f262c80f2f5b462b20798f0f5fa75b3150e6ba6`; test SHA-256 `86b713069442aef18e8a32852f7289e3707af34009eb88afb2ccffb99a9d9a8e`; workflow SHA-256 `49caf3590240d508b4c43e3b879743b31cde45a38a4108cd5248ea81306ccc9e`.

The parent code head `bb4b9a825ffcf006955968c47ef68c29d42ae50e` also had its push workflow checked directly: run `46190484468`, job `141119893561`, completed success; its raw log marker was inspected. No pending run remains for that parent.

## Limits and next engineering slice

This is host-side static AArch64 analysis of exact pinned Switch bytes plus synthetic regressions. It is not emulated ARM64 execution, runtime register capture, Uzuy, gameplay, or proof of a native engine consumer. No game bytes, runtime hooks, release flags, Sakura aura107 or Event236 data were modified.

Next: continue the incomplete BSS writer census for `[0x4371800,0x4371A00)` (61,914 ADRP candidates; unknown-bound loop states and copy-back/state-budget widenings remain), then trace the memory source feeding `[X8,#0x58]` and `BR X2`. Keep all unresolved aliases, indirect edges and call barriers explicit.
