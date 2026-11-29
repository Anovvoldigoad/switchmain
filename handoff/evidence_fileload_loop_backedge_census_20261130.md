# FileLoad loop backedge census and AArch64 fragment emulation — 2026-11-30

## Research gate: primary-source pins

- **NSC-ModManager 2.1.2.1**: latest release 2.1.2.1 published 2026-08-30; release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current upstream main commit `276116ebf5ba398a867793cb02ee6c33c0927645`. The release/current `XfbinParser.cs` Git blob is `faf79d588fd8beb3f5761faebedd2252853b2f2b`. Its BIN2 section-index path still uses the `PathCount * 0x10` size calculation; it does not contain the newer 0x3C accessor.
- **NSC-Toolbox 2.1.2.1**: latest release 2.1.2.1 published 2026-08-30; release tag commit `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current upstream main commit `6f780cb6814f07e03c16b3e78d97dde4e4368983`. `XfbinParser.cs` blob `86c63708edf2698b5bc1c2a54c0480cce014b525` adds `GetBin2SectionSize2`: `BinaryReader.b_byteArrayToIntRev` (confirmed in `BinaryReader.cs` blob `94e4dace4b0ab0d8f054781604f8d3399cdec411` to use `BinaryPrimitives.ReadInt32BigEndian`) reads four bytes at offset `0x3C`, multiplied by four, for `GetFirstChunkIndex`; the older `GetFileSectionIndex` calculation remains separate. This is a parser/editor distinction, not proof of a Switch runtime consumer.
- **UltimateStormAPI**: upstream commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; `MovesetPlus.cpp` blob `d7c5dbbebd60415f8d304321f083897658a86146` and `MovesetPlus.h` blob `74f6ff6c0243a01d7e49d8565c9933089b8c7a2c`. Commands 27 and 28 call SetProjectileDeflection(player, true/false); command 29 calls TakeOverEnemyProjectiles. The 1.70 PC implementation reads a side at player+0xE60, uses IsBadReadPtr, GetTickCount64, mutex/atomic tracking and a 250 ms pending-takeover window, then uses __fastcall hook entrypoints. These are PC/Windows implementation details; no PC object offset or ABI is reused here.
- **PyCriCodecsEx**: main commit `e4e28137f3c9516272f2d0e34fdf83bb7e820a51`; CPK parser blob `b09c4ec36c47fd5c230b2336a4bfe28a9917470c`, UTF parser blob `ee129338b398f5ee44d584be743ee05c31c24395`. Its TOC path uses a fixed 0x800 relative base; its ITOC path seeks to ContentOffset and advances file records using Align. The UTF parser is a separate source file.
- **CriPakTools**: main commit `0dbd2229f7c3b519c67d65e89055fd4e610d6dca`; `CPK.cs` blob `d77b91dde91863a54ce095eb219cdb7fe29ec688`. This independent parser reads TOC/ITOC headers and computes a TOC add_offset from TocOffset and ContentOffset (the source selects the lower value under its stated conditions); this differs from PyCriCodecsEx's fixed 0x800 TOC base. The game archive must be checked byte-for-byte before choosing either rule.
- **REA**: main commit `2dea2c203870bbdbde8d0eefef8aadae10e91c44`; raw-binary provider documentation blob `85cf12f1b60e1ebe7d68d692c1a224a4b7f7feb7`. This is a reverse-engineering/provider methodology reference, not a CRI CPK format specification.

## Game-specific pinned bytes and local evidence

- Switch v1.70 original `main`: repository Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.
- Decompressed text: 19,881,936 bytes, SHA-256 `bbf6c62af46ce08c15a753c078accb2f638ad775e1f695256e452f9f197d7d21`.
- Authenticated liveness parent: 16,298 bytes, SHA-256 `2ce1d3336061e5725c42ac82f1079f2375cee3c5445c029c62c86ff4691e4e14`; producing push run `46307987353`, job `141487640934`, commit `6afed9e15551badfd60a9a1cfc89a8cfccd54df2`.
- Prior loop-control baseline: push run `46318852547`, job `141522009707`, artifact `15333122551`; report SHA-256 `6f7fb55c7b1c4a78ee876cf63a2850dadb3ce1dd68acde8a1a492dab872cae8f`.

## Exact byte layouts and falsifiable hypothesis

Two seed windows at `0xC14228` and `0xC1422C` describe the same X8 loop:

- `0xC1422C: MOV X8, XZR`
- header `0xC14230`
- `0xC14240: ADD X8, X8, #1`
- `0xC14248: CMP X21, X8`
- `0xC1424C: B.NE 0xC14230`
- `0xC14250: B 0xC1427C`

The X21 value and preheader dominance are not proven. The equality backedge is not a finite-bound proof: with X21=0, the first increment produces X8=1 and the branch is taken.

The X22 window at `0xCD6678` has two direct backedges, not one:

- `0xCD6670: MOV X22, XZR`
- `0xCD6678: ADD X22, X22, #1`
- `0xCD667C: CMP X22, W8, UXTW`
- `0xCD6680: B.HS 0xCD66A0`
- `0xCD668C: CMP X0, X21`
- `0xCD6690: B.EQ 0xCD6678`
- `0xCD6694: BL 0xD53ED8`
- `0xCD6698: LDR W8, [X19, #0x58]`
- `0xCD669C: B 0xCD6678`

Hypothesis: every direct in-window backedge should be associated with a counter-register compare/exit guard, and that guard should remain unchanged between the guard and backedge. This is falsifiable from original bytes. The expected census finds four backedge occurrences across three seed windows (three unique sites): the X8 backedge is locally guarded; the first X22 backedge is locally guarded; the second X22 backedge crosses a call and reloads W8, so the prior guard is not preserved. No finite loop bound is claimed.

## Implementation and test scope

- Extend `native_fileload_loop_control.py` to enumerate every direct branch to each loop header within the authenticated 0x100-byte window, link each backedge to a counter compare/exit guard, normalize Wn/Xn aliases, and report register writes/calls between guard and backedge.
- Add positive, negative, and boundary synthetic cases, including an extra backedge, a call barrier, a W8 reload, a counter clobber and a non-counter compare.
- Execute ten short AArch64 instruction fragments from the unmodified decompressed original text under Unicorn 2.1.4. The call target at `0xD53ED8` is not executed; the post-call continuation is entered separately with a modeled return. This validates instruction/branch semantics only.
- The workflow remains pinned to Capstone 5.0.6 and adds Unicorn 2.1.4. The original-main and parent-report hashes remain mandatory.

## Explicit limits

No function extent, preheader dominance, bound-source stability, finite iteration count, indirect branch target, call target, callback, lock/unlock, async, rollback, unbind, destructor, archive precedence, native consumer ABI, runtime hook, Uzuy battle or gameplay behavior is established. `full_moddingapi=false`, `ready_for_gameplay_test=false`, and `emulator_tested=false` remain unchanged.
