# FileLoad deep resume / next-hop evidence — 2026-11-29

## Scope and decision

This slice resumes only the seven 256-state-exhausted child windows in the authenticated 42-window report, then traces the 39 already-recorded outgoing edge signatures. It does not repeat the 35 completed windows, the prior 6,053-edge reconstruction, the 19-window 4,096-state pass, or the global scan. The seven signatures are retained individually; identical target/register-state executions are memoized because branch-path metadata is not an input to the bounded transfer function. All 39 edge/path records are retained individually while identical target/register-state windows are executed once.

No call target is followed. This is static exact-main analysis, not a native consumer or hook proof.

## Immutable primary-source pins

- NSC-ModManager release 2.1.2.1, tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`, current main commit \`276116ebf5ba398a867793cb02ee6c33c0927645\`, \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`. Release: https://github.com/TheLeonX/NSC-ModManager/releases
- NSC-Toolbox release 2.1.2.1, tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`, current main commit \`6f780cb6814f07e03c16b3e78d97dde4e4368983\`, \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`. Release: https://github.com/TheLeonX/NSC-Toolbox/releases
- UltimateStormAPI 2.1.2.1 commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`, parent \`1c3460573fa70b595e6bfa70e52f83f1c3f74f12\`; \`xinput9_1_0/MovesetPlus.cpp\` blobs \`d7c5dbbebd60415f8d304321f083897658a86146\` and \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\`. Source: https://github.com/TheLeonX/UltimateStormAPI
- CRI CPK reference: Sewer56/CriFsV2Lib commit \`169b001c748dfffc28c9fc14fcec269dd45e6eec\`; \`CpkHelper.cs\` blob \`8689eb8e5dff59f4cd8764483fc610c4fe5e41cf\`. Source: https://github.com/Sewer56/CriFsV2Lib
- REA latest inspected commit \`4dafa3a58e0b7d023798bc669142be0b3f259b43\`; README blob \`d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b\`. Source: https://github.com/morluto/rea
- Pinned Switch v1.70 original \`main\`: repository blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`, 27,701,509 bytes, SHA-256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`.

## Source differences relevant to port scope

The two upstream XFBIN parsers agree on the ordinary BIN2 size calculation \`PathCount * 0x10\`. Toolbox additionally exposes \`GetBin2SectionSize2\`: BE32 at offset \`0x3C\` multiplied by four, then uses it in \`GetFirstChunkIndex\`. The ModManager parser blob does not contain that accessor. This remains a PC parser/editor distinction; it does not identify a Switch runtime consumer.

UltimateStormAPI's parent already has MovesetPlus commands 27/28 for \`SetProjectileDeflection(player, true/false)\`. The 2.1.2.1 source adds command 29 \`TakeOverEnemyProjectiles\`; the implementation uses PC Windows process memory checks, version-dependent PC player offsets, \`GetTickCount64\`, mutex-protected projectile maps and 250 ms takeover windows. It is not transplanted: these are not Switch offsets or a Switch ABI. This resolves the version comparison without claiming Switch support for command 29.

CriFsV2Lib's CPK reader separates TOC discovery (\`TocFinder.FindToc\`) from \`tocOffset\` and \`contentOffset\`, then reads the TOC at \`basePos + tocOffset\` and applies \`contentOffset\` while decoding entries. It is an independent format implementation, not evidence of the game's archive precedence, async lifecycle or winner policy. REA is a general reverse-engineering agent, not a CRI CPK specification.

## Parent evidence bytes and falsifiable hypotheses

- Follow-up report: run 46254944467 / job 141321361300, artifact 15307476876; 4,297,494 bytes, SHA-256 \`5dbf019d72b713df2afc5ee6f88c8d4e04293f7c3ff739550476dad10352dedb\`.
- Pointer-table parent: run 46212118154 / job 141187929661, artifact 15290381538; report 202,329,303 bytes, SHA-256 \`ae1a379dd051ea163ce91f206f686365b50b07b38997bf2ca39f1a451dc89836\`.
- Parent report records six exhausted signatures at \`0xc14228\` (same register state, six distinct branch paths) and one at \`0xcd6678\`; all have 256 reachable states and fixed 0x100-byte windows. Falsifiable hypothesis: raising only these windows to 4,096 states changes their bounded traversal result while preserving all seven signature digests and source-edge lineage.
- Parent report records 39 distinct edge/path records from \`0xc1412c\`: targets \`0xc1422c\`×6, \`0xc14254\`×3, \`0xc1425c\`×3, \`0xc14268\`×6 and \`0xc1427c\`×21. Falsifiable hypothesis: tracing each unique target/register-state window (five executions) while retaining all 39 branch-path records yields reproducible bounded outputs; it must not invent a call target or object type.
- Existing parent exact-main run verifies original main bytes and both parent report hashes. The new workflow re-verifies all three and pins the parent analyzer/test blobs before executing the child.

## Boundaries

Even a completed 4,096-state window or 256-state edge window does not prove function extent, callback identity, object type, native consumer ABI, runtime pointer values, ownership/lifetime, lock/unlock, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay. No hook or original-main mutation is authorized by this evidence.
