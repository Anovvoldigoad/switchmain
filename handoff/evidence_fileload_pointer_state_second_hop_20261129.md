# FileLoad table pointer-state second-hop trace — 2026-11-29

**State:** VERIFIED_STATIC_CI_ONLY on code head `db7e14875ed0c25d695ba719c9b8cdcb1608ce07`. Implementation commit `e40d3ed49f3dbf668bb93bfe3496f3523ae41f79`; parent `f4f8b1df65df0343ce091da277581ec51251f8fd`; test-import repair commit `db7e14875ed0c25d695ba719c9b8cdcb1608ce07`. This is bounded read-only AArch64 analysis and does not establish native consumer ABI, runtime ownership, archive precedence or permission to install a hook.

## Research-first primary sources consulted before implementation

- **NSC ModManager latest release:** [2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), published 2026-08-30. Release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current main commit `276116ebf5ba398a867793cb02ee6c33c0927645`. Parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`; BinaryReader blob `cc49eedef1578b37d381d23f5f09ac2567009149`. The parser declares a 0x44-byte XFBIN header and reads big-endian section lengths/counts.
- **NSC Toolbox latest release:** [2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current main `6f780cb6814f07e03c16b3e78d97dde4e4368983`. Parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`; BinaryReader blob `94e4dace4b0ab0d8f054781604f8d3399cdec411`. The parser adds a 0x3C-derived Bin2 count and `GetFirstChunkIndex`; the ModManager parser does not. Both release-tag parser blobs match their respective current-main blobs. This parser difference is PC format evidence, not Switch runtime evidence.
- **UltimateStormAPI 2.1.2.1:** commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`; `xinput9_1_0/MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`, parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6`. Numeric commands 27/28 (Start/Stop Deflect) already exist in the parent; command 29 (`TakeOverEnemyProjectiles`, Switch Projectiles Target) is new. The implementation reads a PC 1.70 player-side offset 0xE60 and uses Windows `GetTickCount64`, `std::mutex`, and a 250 ms pending-projectile window. No PC ABI or ownership behavior is transplanted to Switch.
- **PyCriCodecs:** pinned commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; `PyCriCodecs/cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306`; `PyCriCodecs/utf.py` blob `d1662d140a48cae37a6696213ee441aed4076edb`.
- **Independent CRI CPK reference:** [cpk-runtime](https://github.com/BogdanLask/cpk-runtime/tree/82488818cd72f65c30328a4df6734708366d1ffe), commit `82488818cd72f65c30328a4df6734708366d1ffe`; `docs/format.md` blob `245e5696156c211025057e64885059bd1a79f3d1`. It documents 16-byte CPK packet framing, big-endian @UTF metadata, ContentOffset/Align and TOC/ITOC range validation. These are archive-format references only.
- **REA offline binary diagnostics:** [REA](https://github.com/Black-Star-Pen/REA/tree/8ff3570430ad682061b7932b9953d45b904cb487), commit `8ff3570430ad682061b7932b9953d45b904cb487`; `docs/guides/native/binary-diagnostics.md` blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c`. Its documented Linux-x64 host / AArch64 target diagnostics inspect explicit file snapshots, not live Switch registers or object lifetimes.
- **Pinned Switch v1.70 original main:** repository blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes; required SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. The analyzer rejects any other main.

## Local exact-main evidence used to select this slice

- Parent branch HEAD before implementation: `f4f8b1df65df0343ce091da277581ec51251f8fd`.
- Existing first-hop code blobs: analyzer `84882ada8271963422b4e121e25a43733de5f96e`, test `ebc50be9b5f1f7069e9996df2fad5bf6487990c1`, workflow `1e7fb4fb3a71e063c48e7a26b175d4078bac7123`.
- The current first-hop workflow passed on exact parent HEAD: run [46204810030](https://github.com/Anovvoldigoad/switchmain/actions/runs/46204810030), job `141164926488`, raw log inspected. Artifact `15286954446`, ZIP SHA-256 `008357fb2ec18a46e19eff9bc6e459798cd821acf275b9fbcc4305c9a49b587b`; 200,826,090-byte report SHA-256 `65394f2194795ab795e59f398ebe549680ddfbf21226f159b5c180db3a0faeb7`.
- The report recorded 96 original target-page out-of-window edges, 58 unique first-hop targets, 111 stateful first-hop slices (103 bounded windows complete), and 321 edges leaving those stateful windows. Of those, 24 edges retain a known register address on page `0x4371000`; every one carries X27 = `0x4371480`, 0x380 bytes before table base `0x4371800`. Twenty target `0x117d078`; four target `0x117cc54`. They reduce to five distinct target/state/branch-path seeds and originate from two complete first-hop slices (`0x117cf58` and `0x117cf80`). No first-hop direct table write candidate was observed.
- A prior attempt on parent `cf08ff1aa2dba0c9c4d3215e9223921a75feae74` failed only because the regression referenced an unimported `DEFAULT_MAX_STATES`; raw job log for run `46204781015`, job `141164829120`, was inspected. The child commit `f4f8b1df65df0343ce091da277581ec51251f8fd` corrected the assertion to the actual pinned 256-state budget; run `46204810030` then completed successfully.

## Implementation and falsifiable hypothesis

The new analyzer follows only out-of-window edges whose captured register state contains at least one address inside the selected table pointer page (`0x4371000`). It preserves the complete register state and branch-path witness, deduplicates identical target/state/path seeds while retaining all source-edge lineage, and follows one additional 0x100-byte window per seed with a 256-state cap and a 128-seed cap.

The falsifiable hypothesis is that the five selected second-hop windows may expose direct/indexed accesses to `[0x4371800,0x4371A00)` from the previously unresolved X27-based paths. If they do not, or if a call barrier, undecodable instruction, out-of-window edge or budget exhaustion blocks the path, the report must retain that blocker. The second hop does not follow call targets, does not infer function extents, and does not mark the global writer census complete.

Synthetic regressions cover a positive X27-equivalent pointer + ADD + STR path, duplicate source-edge lineage, wrong-page filtering, call-clobber behavior, invalid target alignment, malformed register state and seed-budget boundary. Exact-main CI must reproduce the 24 selected edges and five unique seeds.

## Safety limits

- No hook, patch, runtime write, object identity or ABI inference.
- Callback identity, owner/lifetime, lock/unlock, async teardown, rollback, unbind/destructor and archive precedence remain unverified.
- The three pointer-page state-budget references, 1,032 unknown-bound-loop references / 1,432 widenings, five copy-back widenings, unrelocated BSS/heap cells and the remaining 321 first-hop edge chains are not resolved by this selected second-hop slice.
- Keep `full_moddingapi=false`, `ready_for_gameplay_test=false`, and `emulator_tested=false`. Host/static CI is not emulated ARM64, Uzuy or gameplay proof.


## Implementation/CI checkpoint

- Analyzer blob: `348f9e48a4a65ddad325b0fafc7a52d87de4e5e1`.
- Test blob after import repair: `5556c8e6900c3762c308d5784e5d18e109eb7726`.
- Workflow blob: `1b8f9f1e6f2fad5572d211d63c76b2b209dd30dc`.
- First attempt run 46206158065/job 141169213694 failed because the regression module omitted the new helper import; the raw log was inspected and the import was added in db7e14875ed0c25d695ba719c9b8cdcb1608ce07.
- Follow-up push run [46206193997](https://github.com/Anovvoldigoad/switchmain/actions/runs/46206193997), job `141169331077`, completed **success**; raw job log inspected. Marker `PINNED_FILELOAD_TABLE_POINTER_STATE_SECOND_HOP_PASS`. Artifact `15287364905`, ZIP SHA-256 `a592c2f740511222694f75ce9fa4c8d924e28a266fc536b1df8bdaee091515f6`, report SHA-256 `2f3f8a56bd1b4704db46c3cbb2a740561be3a5bbe70ef4154682a7293e61bb22` (201,044,654 bytes). The five windows found zero direct table reads/writes/indexed accesses/aliases; four windows completed and one hit the 256-state cap. They emitted 23 call barriers and 64 next edges. Nine edges retain X27=`0x4371480`: five to `0x117d2b0` from the incomplete `0x117cc54` parent, four to `0x117d194` from complete `0x117d078` parents; six unique third-hop seeds. These are bounded static observations, not a global no-writer proof.


Third-hop code is now being added to follow only those nine second-hop edge states (six deduplicated seeds). Five descend from the incomplete 0x117cc54 parent; four descend from complete 0x117d078 parents. The next exact-main workflow must verify the third-hop output before any status promotion.
