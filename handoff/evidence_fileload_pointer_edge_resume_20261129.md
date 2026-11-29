# FileLoad pointer-page next-hop edge resume — pending CI

Date: 2026-11-29
Branch: `port/full-api-v170`
Pre-change HEAD: `9440851f9e1132486cbb51a19b2e4e3a73cd6245`
State: IMPLEMENTED_PENDING_CI

## Research-first source pins

- [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; repository source pin `276116ebf5ba398a867793cb02ee6c33c0927645`. Its parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` is unchanged between release tag and project pin.
- [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), release tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; repository source pin `6f780cb6814f07e03c16b3e78d97dde4e4368983`. Its parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525` and editor model/viewmodel blobs are unchanged from the prior release.
- [UltimateStormAPI](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), exact PC API commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`; MovesetPlus blob `d7c5dbbebd60415f8d304321f083897658a86146`. Commands 27/28 were already present; command 29 is the PC Windows-only projectile takeover path, not a Switch ABI.
- [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`, CPK parser blob `2ed2cbb2c6112124013ab52755dba8a443e91306` and UTF parser blob `d1662d140a48cae37a6696213ee441aed4076edb`. This is a CRI format reference, not Switch archive precedence evidence.
- [REA](https://github.com/morluto/rea/tree/76e319b80fe207f05b6558053a8f66264680820d), inspected commit `76e319b80fe207f05b6558053a8f66264680820d`; its diagnostics tooling is offline ELF/AArch64 inspection, not runtime register capture.
- Pinned Switch v1.70 original main: repository blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, required SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

## Exact parent evidence and implementation

The authenticated parent is the exact-main pointer-table report from push run `46268571901`, job `141364056882`, branch head `9440851f9e1132486cbb51a19b2e4e3a73cd6245`. Artifact `15312898229` contains `native_fileload_table_cfg.json` (202,327,838 bytes, SHA-256 `b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367`) and its source manifest. The report records 37 completed one-window pointer-page follow-ups, 33 opaque call barriers, and 399 outgoing edges. Those edges form 43 exact target/register-provenance/ordered-branch-path signatures across seven target PCs.

The new analyzer preserves all 399 source edges and their parent-loop lineage, groups only identical target + exact register provenance + ordered branch-path signatures, and traces each of the 43 child windows with the existing 0x100-byte window and 256-state cap. Liveness-aware merging and byte-validated budget-frontier capture are enabled. Direct/indirect calls remain clobber barriers; no call targets are followed. No state cap is increased.

Synthetic tests cover exact deduplication, distinct path/state separation, malformed lineage/registers, unsupported edge kinds, duplicate/out-of-window branch witnesses, parent-budget tampering, and the exact child-window boundary. The exact-main workflow re-authenticates the producing push run/job, artifact bytes, source manifest and original-main SHA-256.

## Safety boundary

This is read-only host/static analysis of the exact pinned original main. It does not prove a complete writer census, function identity/extent, runtime pointer values, object type, callback, ownership/lifetime, lock/unlock, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay. No hook and no original-main modification. Sakura aura107 and both Event236 variants remain unchanged. All release flags remain false.
