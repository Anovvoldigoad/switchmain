# FileLoad table pointer-state third-hop trace — 2026-11-29

**State:** IMPLEMENTED_PENDING_CI at code head `b05c5f65121a3e33ab54fada6aa34cf460ec8afb`. Implementation commit `7a317a67dfafa9fd175fcebbd1678af8429ec18b`, parent `e6d29f2ac5dca554315b921baaadde26b6473ff9`; test-fixture repair commit `b05c5f65121a3e33ab54fada6aa34cf460ec8afb`. Exact-main run [46207328855](https://github.com/Anovvoldigoad/switchmain/actions/runs/46207328855), job `141172912168`, is in progress; no pass claim is made. The test fixture fix is `b05c5f65121a3e33ab54fada6aa34cf460ec8afb`; stable SECOND/THIRD label fix is `2aff8893a7004e76c78c2909ce4081a278a26c18`.

## Research sources and immutable pins

The research-first source comparison for this slice was performed before the second-hop implementation and is recorded in [the second-hop evidence note](evidence_fileload_pointer_state_second_hop_20261129.md). Relevant immutable sources:
- NSC-ModManager 2.1.2.1 tag `502c38d3ee832509f9ee3951b7d3339826538fec`; parser blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`.
- NSC-Toolbox 2.1.2.1 tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525`.
- UltimateStormAPI 2.1.2.1 commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`; command 29 is PC/Windows-specific and not a Switch ABI.
- PyCriCodecs `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; cpk-runtime `82488818cd72f65c30328a4df6734708366d1ffe`; REA `8ff3570430ad682061b7932b9953d45b904cb487`.
- Pinned original Switch v1.70 main Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

## Verified input evidence

Second-hop code head `db7e14875ed0c25d695ba719c9b8cdcb1608ce07` completed run [46206193997](https://github.com/Anovvoldigoad/switchmain/actions/runs/46206193997), job `141169331077`, success; raw job log inspected. Artifact `15287364905`, ZIP SHA-256 `a592c2f740511222694f75ce9fa4c8d924e28a266fc536b1df8bdaee091515f6`; report SHA-256 `2f3f8a56bd1b4704db46c3cbb2a740561be3a5bbe70ef4154682a7293e61bb22`.

Second hop found no direct table read/write/indexed access in its five windows, but emitted 64 out-of-window edges. Nine retain X27=`0x4371480`:
- Five edges to `0x117d2b0` descend from the `0x117cc54` parent, which exhausted its 256-state budget. They are valid observed paths but not exhaustive.
- Four edges to `0x117d194` descend from complete `0x117d078` parent windows.
- Exact state/path deduplication yields six seeds.

## Third-hop implementation

The follow-up tracer is reused with an explicit hop number and generic parent-hop lineage. It follows only the nine table-page-pointer edges, preserves the full register state and all parent source-edge rows, and traces one 0x100-byte window per seed (256 states/window; 128 seeds maximum). It reports call barriers, next edges, direct/indexed reads/writes, incomplete parent count and per-window budget state. The incomplete parent is carried forward and prevents an exhaustive-path claim. No call target is followed and the global writer census remains false.

Synthetic tests cover a third-hop positive ADD+STR witness, generic parent-hop lineage and invalid hop-number rejection; the existing second-hop wrong-page, call-barrier, malformed-state, invalid-target and seed-budget tests remain.

## Falsifiable hypothesis

The six third-hop windows may expose table-range accesses in `[0x4371800,0x4371A00)` that were not visible in the previous two bounded windows. If no direct/indexed access appears, or if calls/out-of-window edges/state budget prevent closure, the report must preserve those blockers. A result from the five incomplete-parent seeds cannot establish exhaustive control flow.

## Safety

No native hook, runtime write, function identity, callback identity, ownership/lifetime, lock/unlock, async teardown, rollback/unbind/destructor or archive precedence is inferred. Host/static CI is not emulated ARM64, Uzuy or gameplay proof. Release flags remain false.


## Current CI checkpoint

The first run [46206976318](https://github.com/Anovvoldigoad/switchmain/actions/runs/46206976318), job `141171799029`, failed with `NameError: name 'code' is not defined`: the synthetic third-hop block had been inserted in `run()` instead of its own fixture. The raw job log was inspected; commit `b05c5f65121a3e33ab54fada6aa34cf460ec8afb` moved the block into `synthetic_pointer_state_third_hop()`. Follow-up run 46207020893/job 141171945540 is in progress and has not yet produced a raw log/artifact.


The first run [46206976318](https://github.com/Anovvoldigoad/switchmain/actions/runs/46206976318), job `141171799029`, failed on fixture scope (`code` undefined in `run()`); raw log inspected and fixed by `b05c5f65121a3e33ab54fada6aa34cf460ec8afb`. The second run [46207020893](https://github.com/Anovvoldigoad/switchmain/actions/runs/46207020893), job `141171945540`, failed because status label formatting emitted `2_HOP`; raw log inspected and fixed in `2aff8893a7004e76c78c2909ce4081a278a26c18`. The follow-up run 46207328855/job 141172912168 is in progress.
