# FileLoad X20 memory-source register chains

Date: 2026-11-28  
Branch: \`port/full-api-v170\`  
Code parent: \`66af70940fc87f65a9b1047a61a3f989910adec1\`  
Code commit: \`c1b8f7c717f086c5816efec34a6a6bba370da6d4\`  
State: VERIFIED_STATIC_CI_ONLY

## Research-first primary sources consulted

| Primary source | Exact source identity | Finding and boundary |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`; parser blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`; BinaryReader blob \`cc49eedef1578b37d381d23f5f09ac2567009149\` | PC XFBIN parser declares a 0x44-byte header and uses big-endian 32-bit reads for section counts/sizes, including 0x1C and 0x20. Parser/editor evidence only; not a Switch consumer ABI. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; parser blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`; skill editor blob \`e165471682e4a7aed91094ef07f92df271f31639\` | Parser independently confirms the same 0x44-byte header and big-endian section fields; editor remains PC-side. |
| [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp) | Commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`; MovesetPlus blob \`d7c5dbbebd60415f8d304321f083897658a86146\`; parent blob \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\` | Command 29 \`TakeOverEnemyProjectiles\` is new relative to the parent; commands 27/28 existed. Command 29 uses PC 1.70 offset 0xE60, \`GetTickCount64\`, \`std::mutex\`, and 250 ms windows. Windows mechanics were not transplanted or treated as Switch ABI. |
| [PyCriCodecs CPK](https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/cpk.py) | Commit \`755055ee7b056c9c1aefc6505a3daa3e45e2e111\`; CPK blob \`2ed2cbb2c6112124013ab52755dba8a443e91306\`; UTF blob \`d1662d140a48cae37a6696213ee441aed4076edb\`; chunk blob \`aab0cf82b7ce599811762bda3a089cb0f8aa41b4\` | Independent implementation of CPK packet framing and @UTF parsing; its extraction-base handling is implementation-specific. |
| [cpk-runtime format notes](https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/docs/format.md) | Commit \`82488818cd72f65c30328a4df6734708366d1ffe\`; format blob \`245e5696156c211025057e64885059bd1a79f3d1\` | Describes absolute ContentOffset, TOC/ITOC framing, big-endian CPK/@UTF values and little-endian CRILAYLA entry headers. Its own notes are not a CRI-published specification and do not establish game archive precedence. |
| [REA binary diagnostics](https://github.com/morluto/rea/blob/8e057e08d6e1a9590e745af39ad0d63aa46ba431/docs/guides/native/binary-diagnostics.md) | Commit \`8e057e08d6e1a9590e745af39ad0d63aa46ba431\`; guide blob \`76da9004df7abee2831a2b1d9bc32e99d0e03f1c\` | Offline ELF diagnostics can inspect AArch64 targets on Linux x64 hosts; this is not live Switch register/lifecycle evidence. |
| Pinned Switch v1.70 original \`main\` | Repository blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`; 27,701,509 bytes | SHA256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`; the Actions test verifies the exact hash before decoding. |

## Byte-level source hypotheses and findings

The prior X20 pass exposed five memory-load definitions:

| Load PC | Instruction | Base | Displacement | Bounded predecessor result |
|---|---|---|---:|---|
| \`0xb93d4\` | \`LDP X20,X8,[X0,#0x150]\` | X0 | 0x150 | X0 remains unknown at FDE coverage entry 0xb93b8 |
| \`0xbb298\` | \`LDP X20,X8,[X0,#0x150]\` | X0 | 0x150 | X0 remains unknown at FDE coverage entry 0xbb28c |
| \`0xbc06c\` | \`LDP X20,X8,[X0,#0x150]\` | X0 | 0x150 | X0 remains unknown at FDE coverage entry 0xbc060 |
| \`0x45b690\` | \`LDR X20,[X22,#0x6da8]\` | X22 | 0x6da8 | X22 is defined at 0x45b688 by \`LDR X22,[X22,#0x488]\`; its prior definition at 0x45b684 is \`ADRP X22,#0x2143000\` |
| \`0x1194114\` | \`LDRH W20,[X19,#0xf0]\` | X19 | 0xf0 | X19 merges \`MOV X19,X0\` at 0x11940fc and opaque \`BL 0x116b140\` at 0x119410c; X0 is unknown at 0x11940e4 |

For the X22 chain, the observed ADRP page plus LDR displacement yields the static address expression \`0x2143000 + 0x488 = 0x2143488\`. This is only an address expression. The slot's relocation status, contents, object type and relationship to the FileLoad table are not yet proven.

The X19 chain is a path merge: the MOV path reads X0, while the BL path is an opaque clobber. The three LDP sites begin with X0 unknown at their bounded FDE coverage entries. FDE ranges are unwind coverage only, not proven function starts or identity.

## Implementation

\`tools/portlib/fileload_x20_provenance.py\` now has a generic bounded GPR may-reaching-definition tracer. It records source-register reads, memory base/index/displacement, instruction bytes and a SHA256 for each analysis window. It canonicalizes Wn/Xn aliases, treats CMP as flag-only, treats every call as an opaque clobber, follows only in-window direct CFG edges and follows source-register dependencies to depth two. Self-based loads are followed at the earlier PC; the visited key includes both query PC and register, so an earlier same-register definition is not discarded as a cycle.

Synthetic regressions cover:
1. MOV X0,X1 then CMP X0,X8 preserves the prior X0 definition.
2. LDR X22,[X19,#0xF0] reports X19 and 0xF0 as address operands, not the loaded value.
3. MOV W22,W19 defines canonical X22 and reads X19.
4. BLR X8 replaces tracked state with an opaque call barrier.
5. Branch-local definitions remain distinct at a join.
6. A two-edge MOV chain stops at bounded-window entry.
7. A self-based LDR X22,[X22,#0x488] follows X22 at the earlier PC.
8. Unaligned, exclusive-end, out-of-text, unsupported-register and zero-window queries reject.

## CI evidence

- Initial push run \`46160061494\` skipped x20-proof despite source/test changes and redundantly ran unwind-proof. Workflow fix commit \`66af70940fc87f65a9b1047a61a3f989910adec1\` removed the brittle x20 path/message gate and restricts unwind-proof to unwind source/test or original-main changes.
- Final targeted run [\`46160285661\`](https://github.com/Anovvoldigoad/switchmain/actions/runs/46160285661), job \`141025855482\`: COMPLETED SUCCESS. Raw job log inspected. Marker: \`PINNED_FILELOAD_X20_MEMORY_SOURCES_PASS loads 5 register_traces 5 chain_depth 2 NO_RUNTIME_VALUES_NO_ABI_NO_OWNER_NO_UZUY\`.
- Artifact [\`15269024276\`](https://github.com/Anovvoldigoad/switchmain/actions/runs/46160285661/artifacts/15269024276), ZIP SHA256 \`9a3ac397c6011fad354b193753bfc456646b71a7129514f8a3826a7f9cd131bc\`; report JSON SHA256 \`7634130ff84fde524e593d31637d5843e3383941370e6df2c8b2b7872db421ad\`, 472,113 bytes.
- The targeted run's build and unwind jobs were skipped by design; this produced no new subsdk9 artifact and did not rerun the prior unwind proof.
- Release-flag guard on implementation commit \`6c8860ca540ce1097cf74e8e8fe5e0deda83e2d9\`: run \`46160061408\`, job \`141025185888\`, success, raw log inspected; marker \`RELEASE_FLAGS_FALSE_STATIC_CI_GUARD_PASS 26 NO_UZUY_PROOF\`. The final documentation commit will trigger the guard again.

## Explicit limits

This is pinned-main host/static analysis and synthetic regression only. It does not resolve loaded memory values, runtime registers, function identity/extent, object identity, table producer/writers, BR X2 target, native consumer ABI, ownership/lifecycle, callback, lock/unlock, async, rollback/unbind/destructor, archive precedence, emulated ARM64 analyzer execution, Uzuy or gameplay. No runtime hook or original-main byte was modified. Sakura aura107 and both Event236 variants remain untouched. All release flags remain false.

## Next

Trace direct and indirect writers to BSS table \`[0x4371800,0x4371A00)\`. Use \`0x2143488\` only as a candidate address until the original relocation/data bytes establish its meaning. Then resolve the exact memory source feeding \`[X8,#0x58] -> BR X2\` at \`0x116b3d0\`. Preserve call barriers, unknown bounds and FDE-as-coverage-only semantics.
