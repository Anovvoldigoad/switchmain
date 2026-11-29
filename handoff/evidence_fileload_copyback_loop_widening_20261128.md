# FileLoad copied-register induction widening

Date: 2026-11-28
Branch: `port/full-api-v170`
Parent HEAD: `6706822dc892730eec37c0a271eb5a0602db2ab2`
State: PENDING_CI

## Research-first primary sources

| Source | Exact ref | Evidence consulted |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | tag `502c38d3ee832509f9ee3951b7d3339826538fec`; parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` | The 0x44-byte XFBIN header and big-endian section fields remain PC-tooling format evidence. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525` | Its parser is a separate namespaced source from ModManager; neither parser establishes Switch consumer ABI. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; MovesetPlus blob `d7c5dbbebd60415f8d304321f083897658a86146` | PC command 29 TakeOverEnemyProjectiles uses Windows mutex/timing and PC player state; do not transplant it to Switch. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111) | commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; CPK blob `2ed2cbb2c6112124013ab52755dba8a443e91306` | Independent CPK/UTF parser reference; its observed TOC offset convention is not assumed universal. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | commit `82488818cd72f65c30328a4df6734708366d1ffe`; format blob `245e5696156c211025057e64885059bd1a79f3d1` | Format notes describe BE CPK/@UTF fields and a TOC base based on `min(TOC packet offset, ContentOffset)`, differing from PyCriCodecs' fixed 0x800 base. |
| [REA](https://github.com/morluto/rea/tree/0c7ebd68c4818a55cdd013ac73ccd9b41e141e07) | commit `0c7ebd68c4818a55cdd013ac73ccd9b41e141e07`; binary diagnostics blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` | Offline diagnostics methodology; Linux x64 host evidence only, not a live Switch AArch64 lifecycle trace. |
| Pinned Switch v1.70 original main | Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes | SHA256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`; rechecked by the parent targeted CI. |

## Byte-backed hypothesis

The current bounded trace for ADRP at `0x3c1f0` has window `[0x3c1f0,0x3c2f0)`, SHA256 `bfb96b226527da38f0927d85e34f7eb4e66e9b10ca73103005d959522105a0f2`. Within that exact window:

| Address | Little-endian word | Decoded instruction |
|---|---|---|
| `0x3c280` | `eb031faa` | `mov x11, xzr` |
| `0x3c28c` | `0c010b8b` | `add x12, x8, x11` |
| `0x3c298` | `6c710091` | `add x12, x11, #0x1c` |
| `0x3c2c4` | `eb030caa` | `mov x11, x12` |
| `0x3c2c8` | `21feff54` | `b.ne 0x3c28c` |

The previous detector accepted only a final `ADD_IMMEDIATE counter,counter,stride`. This loop materializes the next counter in a temporary, then copies it back. The new detector accepts only an exact two-step provenance suffix (ADD immediate from the original counter into a temporary; MOV temporary back to the same counter) whose preceding chain exactly equals the first observed loop-header chain. The observed address delta must equal the nonzero immediate stride, and the update instruction must lie between the loop header and the backedge.

The induction remains `LOOP_INDUCTION_UNKNOWN_BOUND`: no loop bound, preheader execution count, call preservation, callback identity, runtime iteration count or effective address is inferred.

## Regression matrix

- Positive: exact `ADD X11,X9,#8; MOV X9,X11` copy-back loop preserves an unknown-bound symbolic index.
- Negative: the temporary ADD reads a different source register; no counter widening is emitted.
- Negative: a BLR occurs between the ADD and MOV; the call barrier prevents provenance from crossing it.
- Boundary: a backedge target at the bounded window end is recorded as out-of-window and is not widened.
- Authentic: the pinned main must expose the copy-back at `0x3c298` -> `0x3c2c4` and the analyzer must no longer report `0x3c1f0` as state-budget exhausted.

## Scope

Host-side static CFG analysis plus synthetic regressions only. No native consumer ABI, object ownership/lifecycle, callback/destructor, lock/unlock, async, rollback/unbind, archive precedence, emulated ARM64 execution of this analyzer, Uzuy or gameplay proof. No runtime hook or game-byte edit. Sakura aura107 and both Event236 variants remain untouched; all three release flags remain false.

## CI

PENDING. The targeted workflow will rehash the exact original main and run the analyzer; the broad foundation workflow will also execute its configured regressions. Do not mark this slice verified until the exact HEAD's jobs complete and raw logs are inspected.
