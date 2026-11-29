# FileLoad target-page third-hop continuation — 2026-11-29

State at repair commit: PENDING_CI. The first exact-main attempt is recorded below; the source-window validation is corrected. This is a read-only static slice, not a native-consumer or runtime claim.

## Research-first source pins

- NSC-ModManager release 2.1.2.1: tag commit 502c38d3ee832509f9ee3951b7d3339826538fec; current upstream main commit 276116ebf5ba398a867793cb02ee6c33c0927645. XfbinParser.cs Git blob at the release tag: faf79d588fd8beb3f5761faebedd2252853b2f2b. GetBin2SectionSize() returns GetPathCount(fileBytes) * 0x10 (line 146). Release: https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1
- NSC-Toolbox release 2.1.2.1: tag commit 789fe96f99cdaa77f952b90b563c6e3f49b6d697; current upstream main commit 6f780cb6814f07e03c16b3e78d97dde4e4368983. XfbinParser.cs Git blob: 86c63708edf2698b5bc1c2a54c0480cce014b525. It retains PathCount * 0x10 and additionally exposes GetBin2SectionSize2(), reading four bytes at 0x3C via b_byteArrayToIntRev and multiplying by four (lines 150–156). These are distinct accessors; do not substitute one for the other without format-specific proof. Release: https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1
- UltimateStormAPI 2.1.2.1: commit a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc; MovesetPlus.cpp Git blob d7c5dbbebd60415f8d304321f083897658a86146. TakeOverEnemyProjectiles uses Windows IsBadReadPtr, GetTickCount64, std::mutex, PC player offsets (0xE60 for 1.70), and cached PC object pointers. It is not a Switch ABI. Commands 27/28 (Start/Stop Deflect) are distinct from the new command 29 takeover path; no PC hook is transplanted.
- PyCriCodecsEx current commit e4e28137f3c9516272f2d0e34fdf83bb7e820a51; PyCriCodecsEx/cpk.py Git blob b09c4ec36c47fd5c230b2336a4bfe28a9917470c. It parses a 0x800-byte CPK header region, bases TOC file offsets at 0x800, and handles ITOC ContentOffset and Align separately. Source: https://github.com/YumYummity/PyCriCodecsEx
- CriFsV2Lib inspected commit 169b001c748dfffc28c9fc14fcec269dd45e6eec; CpkReader.cs Git blob eee7ad8568c9baead7d29e1be8152d1aa0f7373f; CpkHelper.cs Git blob 8689eb8e5dff59f4cd8764483fc610c4fe5e41cf. Independent CRI CPK reader; TOC/content offset handling is explicit. Source: https://github.com/Sewer56/CriFsV2Lib
- CriPakTools inspected commit 0dbd2229f7c3b519c67d65e89055fd4e610d6dca; CriPakTools/CPK.cs Git blob d77b91dde91863a54ce095eb219cdb7fe29ec688. It separately reads TocOffset, ItocOffset, ContentOffset, and Align; its TOC reader derives an add-offset based on TOC and content offsets. Source: https://github.com/esperknight/CriPakTools
- REA inspected commit 4dafa3a58e0b7d023798bc669142be0b3f259b43; README Git blob d6f1a30cb05a07fbfd1d923f44f7ca569e000b1b. REA is a general reverse-engineering agent, not a CPK format specification. Source: https://github.com/morluto/rea

The branch's PC source pins already match the current upstream 2.1.2.1 commits above. The inspected XFBIN parser files are unchanged between release tags and current main (same Git blob IDs); the earlier assumption that the branch used an older PC API is not supported.

## Exact Switch v1.70 input and parent evidence

- Original main path: original/atmosphere/contents/0100FA10190A0000/exefs/main
- Original main: 27,701,509 bytes; SHA-256 2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9; Git blob 8af900db0d7003255b4ddb3cbd1289cd5a15458e.
- Parent pointer-table report: 202,327,838 bytes; SHA-256 b41e8ee54baaa817f2612d1ac91d5ecb63d3063636f97e36a6142e49ae5d6367.
- Parent target-page second-hop report: 383,609 bytes; SHA-256 0d157c67195b4fe421ef2e2584c2c288b00f052ac9e707c47dbcfa275569e898; artifact ZIP SHA-256 b4fd349fec7f9deeb7ad1608df613ce9449b2532158f3363c75710157e72c528; manifest SHA-256 43697b144b28e2232049af4a55b50815dd5147fa8eb29835518d53ecaa13d703.
- Parent second-hop run 46279276791, job 141397518983, push head d9c95975f57c972c26bd592d3ee36dd9d1a8446b, completed success; raw job log inspected. The preceding failed run 46279212102, job 141397327055, failed because GH_TOKEN was passed with a literal leading backslash and GitHub returned HTTP 401. Commit d9c95975 corrected the workflow token expression; the corrected raw log authenticated both parent run and job.
- Parent table run 46268571901, job 141364056882, push head 9440851f9e1132486cbb51a19b2e4e3a73cd6245, completed success; raw job log inspected. Artifact ID 15312898229, ZIP SHA-256 85bd2967687cafe231ec5b16ea08cb0f2ef0473f04dd07219dc8a5f268b3da6b.

## New falsifiable slice

The authenticated second-hop report contains 64 source edges grouped into 34 target/register/path signatures. All 34 bounded windows completed at 0x100 bytes / 256 states. Their 75 out-of-window edges are byte-witnessed and deduplicated by exact target + full register provenance + ordered branch path. Expected grouping: 18 signatures across 11 target PCs. The parent report also records 62 call barriers, six memory-loaded aliases, and zero direct table write/read/indexed candidates; those counts are bounded parent facts, not a whole-program conclusion.

The new analyzer re-authenticates the exact original main, second-hop report, and pointer-table report; verifies every parent group's target, register-state signature, source-edge digest, 0x100-byte window digest and seed-state digest; preserves first-hop lineage and parent-group references; decodes every outgoing edge source and checks its kind/target successor against original text bytes; hashes every branch-path instruction; and traces only the 18 unique child windows at 0x100 bytes / 256 states using the existing 214-cell pointer inventory. Calls remain clobber barriers.

Hypothesis: 75 outgoing edges collapse to 18 provenance-distinct child seeds; any next-hop table-access candidate must survive exact source-byte decoding, parent lineage and bounded child trace. Falsifiers include changed parent digest, missing edge, altered branch word, mismatched target, incorrect provenance merge, or nonterminal state-budget result.

## Limits and safety

Host/static exact-main analysis only. It does not prove function identity/extent, native consumer ABI for the nine PC parsers, object type, ownership/lifetime, callback identity/invocation, lock/unlock, async completion, rollback/unbind/destructor, archive precedence, emulated ARM64, Uzuy or gameplay. No runtime hook is installed and original main is not modified. Keep full_moddingapi=false, ready_for_gameplay_test=false, and emulator_tested=false.


## First exact-main attempt and correction

Run 46281762819, job 141405322320, authenticated both parent push runs, downloaded both immutable artifacts, verified the 383,609-byte second-hop report, 202,327,838-byte pointer-table report, source manifest, and original-main SHA-256. The analysis then failed in the new parent-group validator because it incorrectly required the parent branch path to lie in the destination group's 0x100-byte child window. Raw job log inspected.

Correction: parent branch sites are validated against each source edge's own second-hop source window, while the group's destination window remains independently SHA-checked. The validator now cross-checks each source edge's target, branch path, register provenance and first-hop lineage against the grouped seed. A synthetic regression explicitly proves that a branch path outside the destination window but inside its source window is accepted, and rejects the same path when its source window is shifted.


## Second exact-main attempt and correction

Run 46281972153, job 141405974213, authenticated and byte-verified both parent artifacts and the pinned original main. The next failure was a schema mismatch: the previous implementation attempted to reuse the first-hop lineage validator for a third-hop edge. The parent report's first-hop lineage rows terminate at the second-hop source window, not at the third-hop seed. Raw job log inspected.

Correction: the third-hop analyzer now uses its own target/register-provenance/ordered-path grouping and stores explicit parent-group references plus parent-edge records. It no longer coerces second-hop lineage into the first-hop schema. Each parent group remains independently verified, and each third-hop edge is decoded against original instruction bytes before grouping.


## Third exact-main attempt and correction

Run 46282475523, job 141407552829, authenticated and byte-verified both parent artifacts and the pinned original main. All synthetic grouping, negative/boundary, byte-witness and parent-window tests completed before the trace test raised NameError because the static pointer-value page constant had been dropped while separating the third-hop grouping schema. Raw job log inspected.

Correction: restore the explicit pinned pointer-value page import used by the existing bounded tracer. No trace policy or budget is changed.
