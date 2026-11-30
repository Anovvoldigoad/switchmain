# FileLoad registration helper — exact X0→X8 emulation correction

Date: 2026-11-30  
Branch: `port/full-api-v170`  
Parent HEAD before correction: `8e301de6854c5133b9d91146e965a58ed9e34cfc`  
Original Switch v1.70 main Git blob: `8af900db0d7003255b4ddb3cbd1289cd5a15458e`  
Original main size: 27,701,509 bytes  
Pinned SHA-256: `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`

## Research-first primary sources refreshed

| Source | Exact revision / blob | Relevant finding |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | tag `502c38d3ee832509f9ee3951b7d3339826538fec`; main `276116ebf5ba398a867793cb02ee6c33c0927645`; `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` | BIN2 size remains `GetPathCount(fileBytes) * 0x10`. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; main `6f780cb6814f07e03c16b3e78d97dde4e4368983`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525` | Adds a separate `GetBin2SectionSize2`: BE32 at offset `0x3C` multiplied by four, used by `GetFirstChunkIndex`. This accessor is not interchangeable with ModManager's BIN2 accessor. |
| [UltimateStormAPI MovesetPlus](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp) | current `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, blob `d7c5dbbebd60415f8d304321f083897658a86146`; parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`, blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6` | Commands 27/28 (Start/Stop Deflect) already exist in the parent; command 29 (Switch Projectiles Target / takeover) is new in 2.1.2.1. The implementation uses Windows APIs, PC 1.70 offsets and mutex-protected projectile tracking; no Switch ABI is inferred. |
| [PyCriCodecsEx CPK](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py) | commit `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`, blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c` | ITOC payload iteration uses decoded `ContentOffset` and `Align`; this is a format reader, not game archive precedence. |
| [CriPakTools CPK](https://github.com/esperknight/CriPakTools/blob/0dbd2229f7c3b519c67d65e89055fd4e610d6dca/CriPakTools/CPK.cs) | commit `0dbd2229f7c3b519c67d65e89055fd4e610d6dca`, blob `d77b91dde91863a54ce095eb219cdb7fe29ec688` | Independently reads `ContentOffset`, `Align`, TOC and ITOC metadata; not evidence of Storm's archive winner. |
| [CriFsV2Lib CPK](https://github.com/Sewer56/CriFsV2Lib/tree/169b001c748dfffc28c9fc14fcec269dd45e6eec) | commit `169b001c748dfffc28c9fc14fcec269dd45e6eec`; `CpkReader.cs` blob `eee7ad8568c9baead7d29e1be8152d1aa0f7373f` | Independent reader tracks stream ownership and per-file offsets; not the game's precedence contract. |
| [REA raw-binary provider](https://github.com/morluto/rea/blob/244147a2a015961273b62853cc840e5cfa5b74b7/docs/providers/raw-binary.md) | current main `244147a2a015961273b62853cc840e5cfa5b74b7`; blob `85cf12f1b60e1ebe7d68d692c1a224a4b7f7feb7` | Ghidra raw-image mapping requires caller-supplied architecture and entry address; the compiler specification does not identify the target's original ABI. |
| Pinned Switch v1.70 original main | Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e` | Exact 27,701,509-byte file; CI authenticates the pinned SHA-256 above. |

## Byte-level failure diagnosis

The previous helper lifecycle artifact was downloaded and inspected: run `46086093686`, job `140795884030`, artifact `15238478983`, ZIP SHA-256 `7e6362c66972f6d35588a73c6ae25cc9aed3d6285b674d9ef479a4789bd87fd3`. Its exact-main JSON report SHA-256 is `51fb342cffdb2b39ea7d3c72aa21c21afcb20b6ea1c979a15f91eba4de74c949`.

That report decodes the first helper instruction at text offset `0x290` as:

- word little-endian: `e80300aa`
- instruction: `MOV X8, X0`
- read register: X0
- written register: X8

The helper then writes `STP X8, X1, [X9]` at `0x304` and `STR X2, [X9,#0x10]` at `0x308`, so the 24-byte record fields are `X0@entry`, `X1@entry`, and `X2@entry` after the explicit X0→X8 copy.

The failed emulation commit `8e301de6854c5133b9d91146e965a58ed9e34cfc` seeded X8 directly but left X0 at its default zero. The real first instruction overwrote the synthetic X8 seed with X0, causing the exact-record assertion to fail. This is a test harness register-seeding defect, not a main-byte mismatch. Raw failing job log: run `46367749254`, job `141677279011`, COMPLETED FAILURE; failing step was the exact-main helper emulation after the main SHA check succeeded.

## Corrected implementation

- Seed X0 with the synthetic code-pointer value and seed X8 with a different decoy. The original helper instruction must copy X0 to X8 for the first record field to match.
- Pin the exact helper entry word `e80300aa` in addition to the whole-main SHA-256.
- Add one-slot success/full boundaries, maximum 64-slot last-entry/full boundaries, the existing capacity-minus-one/full, zero-capacity, null-context and post-reservation race cases.
- Reject invalid capacity/counter/race-counter types and ranges, truncated text, non-bytes input and a mutated main hash.
- Keep all pointer-cell values and the competing reservation synthetic. The emulation does not recover runtime pointer values or claim the actual registration call was invoked.

## Existing CI on the parent

- Foundation run `46367749161`, job `141677278787`, commit `8e301de6854c5133b9d91146e965a58ed9e34cfc`: COMPLETED SUCCESS, 97 steps, raw log inspected. Artifact `15353511603`, 669,793 bytes, ZIP SHA-256 `d9005744de0263f134c7ef5ebfe131f72b45e6e0928e1d5a471500fc8196fff6`. It revalidated the pinned main SHA and existing foundation suite, but the failed targeted helper workflow was a separate job.
- The corrected helper workflow is pending on the new implementation commit; no PASS claim is made here.

## Limits

Static bytes plus isolated Unicorn AArch64 execution only. Synthetic pointer cells and a synthetic competing reservation. No native consumer ABI, runtime table values, callback/vtable identity, object type, ownership/lifetime, lock/unlock semantics, async completion, rollback/unbind/destructor, archive precedence, runtime hook, main modification, Uzuy or gameplay proof. Keep `full_moddingapi=false`, `ready_for_gameplay_test=false`, and `emulator_tested=false`.
