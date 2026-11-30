# FileLoad AAPCS64 guard-import contract supplement — 2026-11-30

## Research-first source pins

| Primary source | Exact pin consulted | Finding / limit |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current main `276116ebf5ba398a867793cb02ee6c33c0927645`; parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` | Latest release is 2.1.2.1 (2026-08-30); release note adds Switch Projectiles Target. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Release tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main `6f780cb6814f07e03c16b3e78d97dde4e4368983`; parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525` | Parser/editor source was re-read. Its names/index data do not establish a Switch engine consumer. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI) | Current commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, MovesetPlus blob `d7c5dbbebd60415f8d304321f083897658a86146`; parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`, blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6` | PC numeric commands 27/28 (Start/Stop Deflect) pre-exist; 29 (TakeOverEnemyProjectiles) is new in 2.1.2.1. Windows x64 implementation uses `GetTickCount64`, `std::mutex`, and PC 1.70 offset `0xE60`; none is transplanted. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs) | Current commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; `PyCriCodecs/cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306` | Independent CRI CPK/ITOC reference: TOC/ITOC offsets, ContentOffset and Align (source lines 51-63, 99-110, 153-163). Does not prove game archive precedence. |
| [CriFsV2Lib](https://github.com/Sewer56/CriFsV2Lib) | Current master commit `169b001c748dfffc28c9fc14fcec269dd45e6eec`; CpkReader blob `eee7ad8568c9baead7d29e1be8152d1aa0f7373f` | Independent CPK reader explicitly tracks stream ownership; it does not prove this game's archive lifetime or precedence. |
| [REA](https://github.com/morluto/rea) | Current main commit `748537728fd7799f2d615bea9f6992b7653ba944`; README blob `6314e6c551581d69a43fdbad55382614d9c62d77` | Generic reverse-engineering tooling only; no claim of game-specific proof. |
| [AAPCS64](https://github.com/ARM-software/abi-aa/blob/9f9e067e6c6a5d3c5c8326756500cdbd940b8ff7/aapcs64/aapcs64.rst) | Current commit `9f9e067e6c6a5d3c5c8326756500cdbd940b8ff7`; blob `ab395cd999a2708b32cdcf69a743eae0db2a5b7e`; lines 425 and 873 | Defines callee-saved as preserved across a function call and lists full-width X19-X29 plus SP as callee-saved. This is a base AArch64 procedure-call contract, not a Switch engine ABI. |
| Pinned Switch v1.70 original `main` | Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`; 27,701,509 bytes; SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9` | Exact bytes used by CI; never modified. |

## Exact FileLoad import witnesses

| Call site | BL target (PLT) | GOT slot | Dynamic symbol |
|---|---:|---:|---|
| `0x116b7e0` | `0x12f3690` | `0x2141ef8` | `__cxa_guard_acquire` |
| `0x116b818` | `0x12f36a0` | `0x2141f00` | `__cxa_guard_release` |

Both are `R_AARCH64_JUMP_SLOT` records. The exact four-word PLT thunks are pinned in source and tests. A dynamic relocation name is evidence of the import symbol encoded in the original image; it is **not** proof of runtime binding or the body that will execute.

The outer X19 path is `0x116b39c -> 0x116b7b0`. Its bounded machine-code analysis proves local X19 restoration on all returns. The two nested guard calls end in PLT thunks; the prior analyzer conservatively stopped because it did not follow external implementations. Under AAPCS64, a conforming callee must preserve X19. The new supplement records this only as conditional for those two imports.

## Falsifiable hypothesis and result boundary

**Hypothesis:** if the runtime bindings for the two exact dynamic imports are AAPCS64-conforming implementations of `__cxa_guard_acquire` and `__cxa_guard_release`, each preserves the full X19 value across its call.

The hypothesis is falsified by any changed callsite/PLT bytes, GOT slot, relocation type, dynamic symbol, non-AAPCS64 runtime binding, or nonconforming implementation. CI tests static witnesses and negative mutations; it cannot observe runtime binding.

The helper call `0x116b810 -> 0x290` remains the one unresolved nested X19 barrier. It has three possible memory aliases while X19 is saved. The prior RELA-capacity evidence is conditional on the target loader applying the reference `B + A` equation and no later cell mutation; it is not proof of the game's exact loader. Overall X19 therefore remains 2/3 machine-code subproofs, X1-from-entry-X0 false, and the helper unresolved.

## Machine-readable contract and regression scope

`profiles/aapcs64_callee_saved_contract.json` pins the official source commit/blob, source lines, excerpt digest, X19-X29 set, and SP preservation. `tools/portlib/fileload_aapcs64_contract.py` joins that contract to the exact original-main PLT/GOT report and bounded dispatch report. `tests/test_fileload_aapcs64_contract.py` covers positive synthetic classification and negative cases for wrong symbol, relocation type, GOT/PLT, PLT bytes, missing imports, mismatched nested target, dropped helper alias, false X19/X1 promotion, and altered source excerpt. CI also runs the exact 27,701,509-byte main.

This is a static ABI-contract supplement only. It does not prove runtime import binding, implementation body, guard memory effects, target loader, BR X2 value, object identity, callback invocation, consumer ABI, ownership/lifetime, lock/unlock semantics, async completion, rollback/unbind/destructor, archive precedence, Uzuy or gameplay. No hook is added and no game bytes are changed.
