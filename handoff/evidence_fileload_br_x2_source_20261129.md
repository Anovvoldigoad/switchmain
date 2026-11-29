# FileLoad X8 + 0x58 -> BR X2 source trace

Date: 2026-11-29
Branch: port/full-api-v170
State: VERIFIED_STATIC_CI_ONLY

## Research-first primary sources

| Source | Exact release / commit | Source identity / result |
|---|---|---|
| [NSC-ModManager](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Latest release 2.1.2.1, published 2026-08-30; tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; latest main 276116ebf5ba398a867793cb02ee6c33c0927645 | XfbinParser.cs blob faf79d588fd8beb3f5761faebedd2252853b2f2b; BinaryReader.cs blob cc49eedef1578b37d381d23f5f09ac2567009149. Tag/main resolve to the same parser/reader blobs. Parser declares a 0x44-byte header and explicit big-endian section-size/count reads. |
| [NSC-Toolbox](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Latest release 2.1.2.1, published 2026-08-30; tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; latest main 6f780cb6814f07e03c16b3e78d97dde4e4368983 | XfbinParser.cs blob 86c63708edf2698b5bc1c2a54c0480cce014b525; BinaryReader.cs blob 94e4dace4b0ab0d8f054781604f8d3399cdec411. Independent parser also declares a 0x44-byte header and BE section sizes; its general reader also has LE helpers, so endianness is field-specific. |
| [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc, parent 1c3460573fa70b595e6bfa70e52f83f1c3f74f12 | MovesetPlus.cpp blob d7c5dbbebd60415f8d304321f083897658a86146; parent blob e96af51210e96926a7bdaa70c44b6645f1a2b2b6. Commands 27/28 pre-existed. New command 29 TakeOverEnemyProjectiles uses Windows GetTickCount64, std::mutex, a 250 ms pending window and PC 1.70 player offset 0xE60. This is PC Windows source, not Switch ABI. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111) | Commit 755055ee7b056c9c1aefc6505a3daa3e45e2e111 | cpk.py blob 2ed2cbb2c6112124013ab52755dba8a443e91306; utf.py blob d1662d140a48cae37a6696213ee441aed4076edb. Parser reads the CPK header at the 0x800 boundary and follows table offsets from decoded CPK metadata. |
| [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe) | Commit 82488818cd72f65c30328a4df6734708366d1ffe | docs/format.md blob 245e5696156c211025057e64885059bd1a79f3d1. It describes BE CPK/@UTF fields, LE CRILAYLA headers and TOC base min(TocOffset, ContentOffset), differing from PyCriCodecs' observed fixed 0x800 TOC base. Neither proves Storm archive precedence. |
| [REA](https://github.com/morluto/rea/tree/21cfc809bc9465b4c39d0f14874bdbbd58159f44) | Commit 21cfc809bc9465b4c39d0f14874bdbbd58159f44 | Guide blob 76da9004df7abee2831a2b1d9bc32e99d0e03f1c. Supports offline ELF64 little-endian AArch64 inspection on Linux x64 hosts, not live Switch registers or object lifecycle. |
| Pinned Switch v1.70 original main | Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e; 27,701,509 bytes | SHA256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9. Workflow re-hashes this exact checked-in binary. |

## Reproduced FileLoad dispatch bytes

- 0x116b3c4: bytes 02 2d 40 f9, LDR X2,[X8,#0x58], 8-byte load.
- 0x116b3d0: bytes 40 00 1f d6, BR X2.
- Pair SHA256: 1a8b0e17d85031e7ab93d3ad37636a5ba2595e4eb8da5704502984015ca3dbba.
- X2 has one explicit bounded reaching definition at 0x116b3c4.
- X8 is loaded from [X0] at 0x116b3bc. X0 remains unknown behind opaque BL 0x116b3b0 -> 0x116b82c; earlier opaque calls are 0x116b39c and 0x116b3a4.
- The X8 trace is not CFG-complete: conditional edges leave the bounded window at 0x116b3b4 -> 0x116b3d4 and 0x116b3b8 -> 0x116b3e0. BR X2's loaded destination remains unknown.

## Regressions and CI

Synthetic positives cover MOV X8,X1 -> LDR X2,[X8,#0x58] -> BR X2; BLR X9 clobber; negative/boundary cases cover wrong displacement/base/branch register, W2 load, unaligned/out-of-range PCs, negative displacement and mutated original main.

The initial run 46178770661/job 141083384612 failed on an incorrect Capstone constant import. Subsequent raw-log-driven fixes corrected the memory operand API, key name and nested trace shape; a guessed load address was rejected when bytes showed it was actually LDR X30,[SP],#0x20.

Final run 46179735007/job 141086355348 on head 6508905a7fcc12d5c519e33a5f5d01aa04d862d9: COMPLETED SUCCESS; raw job log inspected. Marker: PINNED_FILELOAD_BR_X2_SOURCE_PASS load 0x116b3c4 branch 0x116b3d0 x8_status UNIQUE_EXPLICIT_DEFINITION_WITHIN_BOUNDED_WINDOW x8_defs 0x116b3bc x8_cfg_complete False NO_BR_TARGET_NO_ABI_NO_OWNER_NO_LIFECYCLE_NO_ARCHIVE_PRECEDENCE_NO_UZUY. Artifact 15276976632, ZIP SHA256 7e91e79dfec1478020c1a9e18deafca7ba5ec1faf0c5e9da304302b4ccd73f78; report JSON SHA256 3bf244e467705d237656adae5b5773cb0da5a81c1b2d947086d943e7aedc2f75 (15,824 bytes); SOURCE_SHA256SUMS SHA256 5a25da13f1cb62797f55170a262351dd4123f64c068097c89c79fd840d613e06.

## Next falsifiable step

The opaque direct callee at 0x116b82c is now separately traced in evidence_fileload_call_target_20261129.md. Next trace all 26 direct callers, the X8 base and X1 index sources, the nested 0x12155a0 call, and the two out-of-window conditional edges. Do not name X8 an object pointer or X2 a callback until the target and owner/lifetime are proven.

## Limits

The BR X2 destination/value, function identity/extent, object type, callback identity, native consumer ABI, ownership/lifetime, lock/unlock, async completion, rollback/unbind/destructor and archive precedence remain unverified. No runtime hook or game-byte modification. No emulated ARM64 analyzer execution, Uzuy launch or gameplay test. Preserve Sakura aura107 and both Event236 variants; keep all release flags false.
