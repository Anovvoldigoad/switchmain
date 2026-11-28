# FileLoad X20 memory-source register chains

Date: 2026-11-28  
Branch: \`port/full-api-v170\`  
Parent HEAD: \`df80fb3a59e4d54d737e8ad3f6589d9cca80e073\`  
State at implementation: PENDING_CI

## Research-first primary sources consulted in this execution

| Primary source | Exact source identity | Finding and boundary |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`; \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`; \`BinaryReader.cs\` blob \`cc49eedef1578b37d381d23f5f09ac2567009149\` | The PC XFBIN parser declares a 0x44-byte header and uses big-endian 32-bit reads for section counts/sizes, including offsets 0x1C and 0x20. This is parser/editor format evidence, not a Switch consumer ABI. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`; \`SkillEditorModel.cs\` blob \`e165471682e4a7aed91094ef07f92df271f31639\` | The parser also uses a 0x44-byte header and big-endian section fields. The inspected skill editor remains PC-side and does not establish Switch resource ownership. |
| [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/blob/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc/xinput9_1_0/MovesetPlus.cpp) | Commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`; \`MovesetPlus.cpp\` blob \`d7c5dbbebd60415f8d304321f083897658a86146\`; parent blob \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\` | The release adds command 29 \`TakeOverEnemyProjectiles\`; the parent already contains commands 27/28 for projectile deflection. Command 29 uses the PC 1.70 player offset 0xE60, \`GetTickCount64\`, \`std::mutex\`, and 250 ms freshness/expiry windows. These Windows mechanics are not transplanted or treated as Switch ABI. |
| [PyCriCodecs CPK](https://github.com/t-wy/PyCriCodecs/blob/755055ee7b056c9c1aefc6505a3daa3e45e2e111/PyCriCodecs/cpk.py) | Commit \`755055ee7b056c9c1aefc6505a3daa3e45e2e111\`; CPK blob \`2ed2cbb2c6112124013ab52755dba8a443e91306\`; UTF blob \`d1662d140a48cae37a6696213ee441aed4076edb\`; chunk blob \`aab0cf82b7ce599811762bda3a089cb0f8aa41b4\` | This independent CRI reference parses CPK packet framing and @UTF tables; its code has implementation-specific extraction-base handling. |
| [cpk-runtime format notes](https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/docs/format.md) | Commit \`82488818cd72f65c30328a4df6734708366d1ffe\`; format blob \`245e5696156c211025057e64885059bd1a79f3d1\` | The independent reader describes packet offsets relative to explicit ContentOffset and distinguishes big-endian CPK/@UTF values from little-endian CRILAYLA entry headers. Its own notes are not a CRI-published specification and do not prove this game's archive precedence. |
| [REA binary diagnostics](https://github.com/morluto/rea/blob/8e057e08d6e1a9590e745af39ad0d63aa46ba431/docs/guides/native/binary-diagnostics.md) | Commit \`8e057e08d6e1a9590e745af39ad0d63aa46ba431\`; documentation blob \`76da9004df7abee2831a2b1d9bc32e99d0e03f1c\` | Offline ELF layout diagnostics can inspect AArch64 objects on Linux x64 hosts. This does not capture a live Switch process, register state, ownership or async lifecycle. |
| Pinned Switch v1.70 original \`main\` | Repository blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`; 27,701,509 bytes | SHA256 is pinned to \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`. The CI test reads the tracked original binary and verifies this hash before decoding. |

## Byte-level hypothesis and implementation

The preceding X20 reaching-definition pass exposed five memory-load definitions:

| Load PC | Exact AArch64 instruction | Address-base register | Displacement |
|---|---|---|---:|
| \`0xb93d4\` | \`LDP X20,X8,[X0,#0x150]\` | X0 | 0x150 |
| \`0xbb298\` | \`LDP X20,X8,[X0,#0x150]\` | X0 | 0x150 |
| \`0xbc06c\` | \`LDP X20,X8,[X0,#0x150]\` | X0 | 0x150 |
| \`0x45b690\` | \`LDR X20,[X22,#0x6da8]\` | X22 | 0x6da8 |
| \`0x1194114\` | \`LDRH W20,[X19,#0xf0]\` | X19 | 0xf0 |

The new generic register tracer asks which definitions reach each load's base/index register immediately before that load. It follows only direct in-window CFG edges, treats every call as an opaque clobber of the queried GPR, and treats CMP as flag-only. A bounded two-edge source-register chain can expose register copies, arithmetic inputs, or the address base of a prior memory-load definition. Each window records its own byte SHA256.

This evidence is deliberately about register definitions and memory-address operands only. It does not decode loaded memory contents, claim an object pointer, map X0/X19/X22 to a PC API argument, infer AAPCS64 preservation, or identify a function boundary from an FDE.

## Falsifiable regression contract

1. Synthetic MOV X0,X1 followed by CMP X0,X8 must retain X0's prior definition; CMP must not write X0.
2. Synthetic LDR X22,[X19,#0xF0] must report X19 and displacement 0xF0 as the source address operand, while the loaded X22 value remains unresolved.
3. MOV W22,W19 must define canonical X22 and expose X19 as its source register.
4. BLR X8 must replace prior X0 provenance with an opaque call barrier; no callee-saved assumption is allowed.
5. Branch-local X0 definitions must remain distinct at a join.
6. A synthetic X22 <- X0 <- X1 chain must stop at bounded-window entry without claiming a numeric value.
7. Unaligned, out-of-range, exclusive-end, zero-window and unsupported-register queries must fail closed.
8. The authentic pinned-main run must find all five exact load PCs and expected base-register/displacement pairs; every source trace must retain external-inbound and runtime-value limitations.

## Scope

Read-only host/static analysis plus synthetic instruction fixtures. This is not emulated ARM64 execution of the analyzer, a native consumer, a runtime register capture, a Switch hook, a Uzuy test, or gameplay proof. No original-main byte is modified. No Sakura aura107 or Event236 marked/unmarked asset is modified. All release flags remain false.

CI state at code commit creation: PENDING_CI.
