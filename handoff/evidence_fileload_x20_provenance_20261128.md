# FileLoad caller-specific X20 reaching-definition analysis

Date: 2026-11-28  
Branch: `port/full-api-v170`  
Parent before implementation: `47cf2a1b969aea78a126a7fd930dde9172bd2df6`  
State: PENDING_CI

## Research-first primary-source refresh

| Source | Exact ref / source identity | What was checked |
|---|---|---|
| [NSC-ModManager latest release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | 2.1.2.1, tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; `XfbinParser.cs` blob `faf79d588fd8beb3f5761faebedd2252853b2f2b` | Latest release API confirms 2.1.2.1. The checked parser uses a 0x44-byte header and big-endian integer reads through its BinaryReader helpers. This is PC asset-format source, not Switch FileLoad ABI. |
| [NSC-Toolbox latest release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | 2.1.2.1, tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525`; `SkillEditorModel.cs` blob `e165471682e4a7aed91094ef07f92df271f31639` | Latest release API confirms 2.1.2.1. The parser also declares a 0x44-byte header and big-endian integer helpers. SkillEditorModel is the PC editor model; it does not establish runtime consumer ownership. |
| [UltimateStormAPI PC source](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146`; parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6` | Command 29 is new in 2.1.2.1; 27/28 pre-exist. Command 29 uses PC Windows mutex/time/player-pointer mechanics and is not transplanted into Switch. |
| [PyCriCodecs CPK](https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/cpk.py) | Commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; CPK blob `2ed2cbb2c6112124013ab52755dba8a443e91306` | Parses CPK's initial 0x800-byte metadata area and follows explicit TOC/ITOC/HTOC/GTOC offsets. Its 0x800 extraction base is implementation-specific, not universal game archive precedence. |
| [PyCriCodecs UTF](https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/utf.py) | Commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; UTF blob `d1662d140a48cae37a6696213ee441aed4076edb` | Confirms @UTF/EUTF parsing and big-endian field reads in this reference implementation. |
| [REA binary diagnostics](https://github.com/morluto/rea/blob/8e057e08d6e1a9590e745af39ad0d63aa46ba431/docs/guides/native/binary-diagnostics.md) | Commit `8e057e08d6e1a9590e745af39ad0d63aa46ba431`; docs blob `76da9004df7abee2831a2b1d9bc32e99d0e03f1c` | Current docs support ELF64 little-endian AArch64 objects on Linux x64 hosts, but report static binary structure only. They do not provide a live Switch NSO process or engine lifecycle trace. |
| Pinned Switch v1.70 original main | Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes | Required SHA256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`. The CI test reads the tracked original file and revalidates this hash before analysis. |

## Existing local evidence reused

- CFI decoder: `tools/portlib/native_fileload_unwind.py`, blob `cc6718bdce1ee173eb1cfd51e16b904c56c03a49`.
- Caller census: `tools/portlib/native_fileload_helper_callers.py`, blob `3195876aa280cf7c4f21d1e04cee4221e5df1796`.
- Existing unwind proof: run `46153330025`, job `141004487845`, COMPLETED SUCCESS; raw job log inspected. It maps 114/114 direct B/BL callers to unique unwind-coverage FDEs and derives SP-relative saved-register locations for all 114.
- Pinned main's tracked Git blob is unchanged at the current branch HEAD. The connector cannot return this binary as UTF-8; the existing Actions test is the byte-level verifier.

## New analysis

- `tools/portlib/fileload_x20_provenance.py` reuses the SHA-pinned unwind report and performs a bounded, in-window AArch64 CFG reaching-definition analysis for X20 immediately before each of the 114 direct helper branches.
- The bounded window begins at the FDE coverage start or at most 0x1000 bytes before the branch, whichever is later. Its X20 entry state is explicitly unknown. FDE start is never called a function entry.
- Direct conditional/unconditional in-window branches are followed. Out-of-window edges are recorded, not followed. Unknown decode/control-flow/register effects fail closed.
- Every direct or indirect call is an opaque X20 clobber barrier. No AAPCS64/callee-saved assumption is used, and no cross-OS ABI is inferred.
- CFI's saved-caller-X20 stack slot is reported separately from the current X20 reaching-definition set. A saved stack slot is not treated as a captured live register value.
- The output records the exact window byte SHA256, definition sites/words/operands, path merges, call barriers and unresolved edges for every caller, including `0x116b8a4` and `0x116b928`.

## Falsifiable tests and interpretation

1. A straight-line `mov x20, xzr` before the query must produce one unique bounded-window definition at that exact instruction.
2. Two CFG paths converging on one common X20 write must retain that one definition.
3. A branch bypassing the write must merge the unknown window-entry state and the explicit definition; it must not claim a unique definition.
4. Distinct branch-specific X20 writes must remain two reaching definitions.
5. A preceding `BLR X8` must replace prior X20 provenance with an opaque-call barrier. The analyzer deliberately does not assume that X20 survives the call.
6. An indirect terminal branch or out-of-window unconditional edge must not be silently treated as fallthrough.
7. Unaligned/out-of-range query addresses and invalid window bounds must be rejected.
8. The authentic run must rehash the exact 27,701,509-byte original main and enumerate all 114 direct helper callers.

This is bounded static reaching-definition evidence, not a complete function-level proof: external inbound branches are not scanned, indirect inbound edges are unresolved, FDEs are coverage ranges only, and X20's runtime value is not captured. It does not resolve the BR X2 target, callback identity, object type, ownership/lifecycle, lock/unlock, async, rollback/unbind/destructor, archive precedence or native consumer ABI. No runtime hook or game-byte change is made.
