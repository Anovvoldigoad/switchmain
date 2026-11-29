# FileLoad direct-caller CFI census — evidence note

Date: 2026-11-28
Branch: \`port/full-api-v170\`
Implementation parent: \`0d266249c288a5ba69eb03cbba16e2593b536609\`
State: IMPLEMENTED_AWAITING_CI

## Goal and safety boundary

Extend the already SHA-pinned 114 direct B/BL caller census for the FileLoad helper at \`0x116b390\` with the exact DWARF CFI state at every callsite. This supplies reproducible static stack/unwind metadata for the call graph, especially the two table-path callsites and the unresolved \`BR X2\` helper. It does **not** treat an FDE as a function boundary, infer runtime register values, or establish AAPCS64/native consumer ABI.

## Primary sources consulted

| Source | Exact ref | Source identity / relevance |
|---|---|---|
| [NSC-ModManager 2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1) | Release tag commit \`502c38d3ee832509f9ee3951b7d3339826538fec\`, published 2026-08-30 | \`XfbinParser.cs\` blob \`faf79d588fd8beb3f5761faebedd2252853b2f2b\`; release is current and parser matches the project pin. |
| [NSC-Toolbox 2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1) | Release tag commit \`789fe96f99cdaa77f952b90b563c6e3f49b6d697\`, published 2026-08-30 | \`XfbinParser.cs\` blob \`86c63708edf2698b5bc1c2a54c0480cce014b525\`; \`SkillEditorModel.cs\` blob \`e165471682e4a7aed91094ef07f92df271f31639\`. |
| [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc) | Commit \`a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc\`, parent \`1c3460573fa70b595e6bfa70e52f83f1c3f74f12\) | \`MovesetPlus.cpp\` blob \`d7c5dbbebd60415f8d304321f083897658a86146\`; command 29 uses Windows mutex/time and PC projectile pointers, not Switch ABI. |
| [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111) | Commit \`755055ee7b056c9c1aefc6505a3daa3e45e2e111\` | \`cpk.py\` blob \`2ed2cbb2c6112124013ab52755dba8a443e91306\`; \`utf.py\` blob \`d1662d140a48cae37a6696213ee441aed4076edb\`. |
| [cpk-runtime format notes](https://github.com/BogdanLask/cpk-runtime/blob/82488818cd72f65c30328a4df6734708366d1ffe/docs/format.md) | Commit \`82488818cd72f65c30328a4df6734708366d1ffe\`; format doc blob \`245e5696156c211025057e64885059bd1a79f3d1\` | Independent CPK/@UTF reference; its own documentation warns it is an implementation description, not a CRI-published specification. Do not infer archive precedence. |
| [REA binary diagnostics](https://github.com/morluto/rea/blob/c22c1ab1795677b7a52a840d30257cb1cad28ee7/docs/guides/native/binary-diagnostics.md) | Commit \`c22c1ab1795677b7a52a840d30257cb1cad28ee7\`; doc blob \`76da9004df7abee2831a2b1d9bc32e99d0e03f1c\`; supported-targets blob \`b4fad121e917a1a6eb148e72c4ac1daef7d95265\` | Offline binary diagnostics only; current docs require Linux x64 for the supported native target. Not an AArch64 live decoder or Switch runtime trace. |
| Pinned Switch v1.70 original main | Git blob \`8af900db0d7003255b4ddb3cbd1289cd5a15458e\`, 27,701,509 bytes | Required SHA256 \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`. CI re-hashes the tracked original bytes before analysis. |

## Local evidence and source identity

- Parent HEAD: \`0d266249c288a5ba69eb03cbba16e2593b536609\`.
- Existing caller census: \`tools/portlib/native_fileload_helper_callers.py\` blob \`3195876aa280cf7c4f21d1e04cee4221e5df1796\`; 114 Capstone-confirmed direct B/BL callsites to \`0x116b390\`, including table-path calls \`0x116b8a4\` and \`0x116b928\`.
- Existing unwind parser: \`tools/portlib/native_fileload_unwind.py\` blob \`c6028a9e28fe644cea5a798bb40b3c7b4b78cbb8\`.
- Existing unwind tests: \`tests/test_native_fileload_unwind.py\` blob \`c27d2a276bb0eb0592d88fe220546d845ecfbf0e\`.
- Original main SHA256 remains pinned to \`2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9\`.

## Implementation

- New \`map_callers_to_cfi_states\` maps every direct helper caller through the already validated FDE set.
- Each unique mapping receives the decoded CFA rule, X19 rule, return-register rule, args-size and FDE identity/hash at the exact callsite.
- Unmapped, overlapping/ambiguous, unsupported CFI and absent-metadata cases remain separate; no guessed fallback is introduced.
- The two known table-path callsites are cross-checked against the existing anchor CFI rows so both analysis paths must produce byte-identical CFI state objects.
- Synthetic tests cover absent metadata, ambiguous overlapping FDEs, exact end-boundary exclusion, malformed caller addresses and unsupported branch kinds.
- The authentic run must account for all 114 callers exactly once and preserve the original-main SHA guard.

## Expected limits

This remains host/static DWARF metadata analysis. CFI rules describe how an unwinder reconstructs registers at an instruction; they are not runtime register captures, a C++ function identity, proof of call ABI, or proof that X19 carries a particular semantic value. The \`BR X2\` target remains unresolved. No ownership, lock/unlock, async, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay claim is made. No runtime hook or game bytes are modified.

## CI

Targeted push workflow: \`.github/workflows/build-subsdk9-p32.yml\`, job \`unwind-proof\`. The commit message contains \`FileLoad\`, so the unrelated P32 build job is expected to be skipped; the unwind proof job must run. Update this section only from the exact raw job log and uploaded JSON artifact.
