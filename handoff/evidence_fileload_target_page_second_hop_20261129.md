# FileLoad target-page pointer-state second-hop continuation

Date: 2026-11-29
Branch: \`port/full-api-v170\`
Pre-change HEAD: \`819de773c225fdd78c80106eb645d0247530a4ed\`
State at code commit: IMPLEMENTED_PENDING_CI

## Research-first primary-source refresh

- [NSC-ModManager 2.1.2.1 release](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`; \`XfbinParser.cs\` Git blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`, 6,937 bytes. Its \`GetBin2SectionSize\` remains \`GetPathCount(fileBytes) * 0x10\`.
- [NSC-Toolbox 2.1.2.1 release](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`; \`XfbinParser.cs\` Git blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`, 7,480 bytes. It retains the PathCount accessor and separately adds \`GetBin2SectionSize2\` reading BE32 at \`0x3C\` and multiplying by four for first-chunk indexing. This is a distinct accessor, not evidence that the ModManager calculation should be replaced.
- [UltimateStormAPI 2.1.2.1 source](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`, parent \`1c3460573fa70b595e6bfa70e52f83f1c3f74f12\`; \`MovesetPlus.cpp\` blobs \`d7c5dbbebd60415f8d304321f083897658a86146\` / \`e96af51210e96926a7bdaa70c44b6645f1a2b2b6\`. Commands 27/28 already call Start/Stop Deflect in the parent; command 29 adds TakeOverEnemyProjectiles. The new PC path uses Windows headers, PC offsets, mutexes, atomics and timed tracking. No PC ABI, hook or offset is imported into Switch.
- [PyCriCodecsEx CPK parser](https://github.com/YumYummity/PyCriCodecsEx/blob/e4e28137f3c9516272f2d0e34fdf83bb7e820a51/PyCriCodecsEx/cpk.py), commit \`e4e28137f3c9516272f2d0e34fdf83bb7e820a51\`, Git blob \`b09c4ec36c47fd5c230b2336a4bfe28a9917470c\`, 37,383 bytes. It reads the 0x800-byte CPK header region, follows TOC/ITOC offsets, and uses ContentOffset/Align for ITOC payload placement. This is format evidence only, not proof of the game's archive winner or async ownership.
- [REA reverse-engineering toolkit](https://github.com/morluto/rea/tree/4dafa3a58e0b7d023798bc669142be0b3f259b43), commit \`4dafa3a58e0b7d023798bc669142be0b3f259b43\`, README blob \`d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b\`, 16,185 bytes. Its scope is cross-binary/application/runtime reverse-engineering tooling; this README is not a CRI format specification or live Switch register/lifetime trace.
- Pinned game input: \`original/atmosphere/contents/0100FA10190A0000/exefs/main\`, Git blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`, 27,701,509 bytes, SHA-256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`.

## Authenticated local evidence

- Current pre-change branch HEAD: \`819de773c225fdd78c80106eb645d0247530a4ed\`.
- Latest pointer-page next-hop continuation: run [46274757541](https://github.com/Anovvoldigoad/switchmain/actions/runs/46274757541), job \`141383385226\`, commit \`819de773c225fdd78c80106eb645d0247530a4ed\`, COMPLETED SUCCESS. Raw log marker: \`PINNED_FILELOAD_POINTER_EDGE_RESUME_TEST_PASS edges 399 signatures 43 complete 43 budget 0 writes 0 reads 0 STATIC_ONLY\`. Artifact \`15314863633\`, 11,136 bytes. The prior failed attempt on \`433a7c61\` (run \`46274533983\`, job \`141382694097\`) was caused by the synthetic-only grouping test enforcing the pinned 399-edge census; exact-main analysis itself had authenticated the main and parent report. HEAD \`819de773\` separates permissive synthetic grouping from pinned exact-main census and passes.
- Parent pointer-table report: run [46268571901](https://github.com/Anovvoldigoad/switchmain/actions/runs/46268571901), job \`141364056882\`, commit \`9440851f9e1132486cbb51a19b2e4e3a73cd6245\`, COMPLETED SUCCESS; artifact \`15312898229\`. JSON size \`202327838\`, SHA-256 \`b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367\`. It includes the second-hop pointer-state evidence. The new workflow re-authenticates this run/job and the artifact manifest before parsing.
- The current second-hop follow-up consumes every recorded \`target_page_pointer_state_second_hop.next_hop_edges\` row. It groups only identical child target + full register/provenance signature + ordered branch path; it preserves each edge and first-hop lineage. Each child remains a fixed 0x100-byte window with a 256-state cap, liveness-aware state merging, deterministic pending-frontier capture and exact instruction-window SHA checks. Calls remain opaque barriers.

## Falsifiable acceptance

- Original main must match exact size/SHA; parent table report must match exact size/SHA and its parent push run/job must be successful.
- Every parent second-hop edge must be preserved exactly once in a grouped source-edge list; group identity is target + exact register/provenance + ordered branch path.
- Positive/negative/boundary tests reject malformed register state, duplicate/out-of-window branch witnesses, invalid child addresses, bad first-hop lineage and byte-digest tampering.
- Every unique group must be either bounded-complete or explicitly budget-exhausted; no group may silently disappear.
- Output reports direct table reads/writes, indexed accesses, aliases, calls, outgoing edges and frontier rows separately. A zero count is local to these bounded slices only.

## Safety boundary

This is read-only host/static analysis of exact pinned main. It does not prove a complete table-writer census, function identity/extent, runtime pointer values, object type, callback, ownership/lifetime, lock/unlock, async completion, rollback/unbind/destructor, CPK archive precedence, native consumer ABI, emulated ARM64 execution, Uzuy or gameplay. No hook is added and no game byte is modified. Sakura aura107 and both Event236 variants remain untouched. All release flags remain false.
