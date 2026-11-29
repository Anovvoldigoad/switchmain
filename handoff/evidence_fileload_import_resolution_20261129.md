# FileLoad PLT import resolution — 2026-11-29

## Research pins consulted before implementation

- NSC Mod Manager latest release: [2.1.2.1](https://github.com/TheLeonX/NSC-ModManager/releases/tag/2.1.2.1), release tag commit `502c38d3ee832509f9ee3951b7d3339826538fec`; current source commit `276116ebf5ba398a867793cb02ee6c33c0927645`. The XFBIN parser is Git blob `faf79d588fd8beb3f5761faebedd2252853b2f2b`; it fixes the header at 0x44 bytes and derives the file section from NUCC/PATH/NAME/BIN1/BIN2 lengths.
- NSC Toolbox latest release: [2.1.2.1](https://github.com/TheLeonX/NSC-Toolbox/releases/tag/2.1.2.1), tag `789fe96f99cdaa77f952b90b563c6e3f49b6d697`; current source commit `6f780cb6814f07e03c16b3e78d97dde4e4368983`. Its XFBIN parser blob `86c63708edf2698b5bc1c2a54c0480cce014b525` is not byte-identical to Mod Manager's parser: Toolbox adds `GetBin2SectionSize2` from header offset 0x3C multiplied by four and uses that in its section-size calculation. The inspected SkillEditorModel blob is `e165471682e4a7aed91094ef07f92df271f31639`; the editor source does not establish a Switch engine consumer ABI.
- PC API source: [UltimateStormAPI 2.1.2.1](https://github.com/TheLeonX/UltimateStormAPI/tree/a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc), commit `a2d0f2206f5e5ca81c87eaaecc8bc6f3cbe42bdc`, parent `1c3460573fa70b595e6bfa70e52f83f1c3f74f12`. `MovesetPlus.cpp` current blob `d7c5dbbebd60415f8d304321f083897658a86146`, parent blob `e96af51210e96926a7bdaa70c44b6645f1a2b2b6`. The current source adds `TakeOverEnemyProjectiles`, a 250 ms pending-takeover window and mutex-protected tracking maps; `SetProjectileDeflection` is already present in the parent. This is PC x64 source behavior, not Switch ABI or portable hook evidence.
- CRI format reference: [PyCriCodecs](https://github.com/t-wy/PyCriCodecs/tree/755055ee7b056c9c1aefc6505a3daa3e45e2e111), commit `755055ee7b056c9c1aefc6505a3daa3e45e2e111`; `cpk.py` blob `2ed2cbb2c6112124013ab52755dba8a443e91306`, `utf.py` blob `d1662d140a48cae37a6696213ee441aed4076edb`. The reference reads a CPK chunk followed by a 0x800-byte CPK @UTF header, then resolves TOC/ITOC/HTOC/GTOC/HTOC/ETOC tables by offsets and sizes; TOC data is @UTF. The UTF reader distinguishes UTF/EUTF and decodes column storage flags/row data. This describes archive bytes, not Switch archive registration precedence or asynchronous ownership.
- Independent reverse-engineering workflow: [REA](https://github.com/Black-Star-Pen/REA/tree/0386efd1e1dfa41af41f804a6be56c6f5b7615d4), commit `0386efd1e1dfa41af41f804a6be56c6f5b7615d4`; README blob `474ecfbec32c2ef86e5d0cf17837892d5b07335a`, CLI/evidence guide blob `35f686aa26ba850b56e8a74df648f47d99a164e3`. Used as reproducible evidence methodology only.
- Game-specific source: original Switch v1.70 `main` at `original/atmosphere/contents/0100FA10190A0000/exefs/main`, Git blob `8af900db0d7003255b4ddb3cbd1289cd5a15458e`, 27,701,509 bytes, required SHA-256 `2579b0cb85b79d5515a2518caeb5d5721168dbc1ec3f92c46eb372d13488ecd9`.

## Exact call-barrier target hypothesis

The existing exact-main call-barrier report identifies 10 observations at caller `0xC1415C`, decoded as `BL 0x12F37D0`. The 16-byte target window is expected to contain these AArch64 words (little-endian word values):

```
0xD0007270  ADRP X16, ...
0xF947CE11  LDR  X17, [X16, #0xF98]
0x913E6210  ADD  X16, X16, #0xF98
0xD61F0220  BR   X17
```

The ADRP/LDR and ADRP/ADD calculations must independently agree on GOT slot `0x2141F98`. The implementation adds that exact PLT to the existing SHA-pinned import resolver, verifies the original BL incoming edge, and requires exactly one supported dynamic relocation with a non-empty dynamic-symbol name. Missing or duplicate relocations, changed instruction words, changed call targets, or unsupported relocation/symbol metadata must fail closed.

## Evidence interpretation

A resolved relocation and symbol name proves only a pinned PLT/GOT address and dynamic relocation metadata. It does **not** prove runtime GOT binding, the imported implementation body, call reachability, argument semantics, object type, callback, ownership/lifetime, lock semantics, async completion, rollback, unbind/destructor, CPK archive precedence, or a safe Switch hook ABI. No hook is installed; no original game bytes are modified; release flags remain false.

## Implementation and CI

- Code: `tools/portlib/native_fileload_imports.py`
- Regression: `tests/test_native_fileload_imports.py`
- Dedicated workflow: `.github/workflows/verify-fileload-imports.yml`
- The broad foundation workflow excludes this single analyzer/test pair so a targeted import-resolution change does not rerun its unrelated 97-step regression lane; the dedicated workflow executes the exact same original-main regression and emits a source-hashed evidence artifact.
## Exact-main CI result

- The first push run `46220433985` / job `141213646354` failed because the synthetic assertion looked for relocation key `offset`; the existing parser returns `slot`. The raw log was inspected and the regression was corrected in `9a7621fae0688c98ee19a82c6cf86238b7588da5`.
- Final exact-main run [46220506011](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220506011), job `141213867024`, completed SUCCESS; raw job log inspected. Marker: `PINNED_FILELOAD_PLT_GOT_IMPORTS_PASS`; the new import resolved to `memset`.
- Artifact [FILELOAD_PLT_IMPORT_RESOLUTION_STATIC_EVIDENCE](https://github.com/Anovvoldigoad/switchmain/actions/runs/46220506011/artifacts/15293881479), ID `15293881479`, ZIP SHA-256 `d8d9f3609f26ee7e35ef58b7cc5234747e1914f87192f12272d7385861846716`; report JSON SHA-256 `80cf529b59fecc6ae7dc9e9153ec03ee51b0051f33275b11ecc2e8d530893efe` (532,712 bytes).
- Exact resolved row: callsite `0xC1415C BL 0x12F37D0`; GOT `0x2141F98`; `DT_JMPREL` record `0x198F7A0`; `R_AARCH64_JUMP_SLOT`; symbol index 28, `memset`; PLT window SHA-256 `4e5e196328373da42a701157cf8156c3dd0773fc0ea0d1331591231711b5a2d7`.
- Source SHA-256: analyzer `bda76dd5e59268c16248c8fc20487487308045f10d80c79d126b31a3e779d49d`; test `00c6a45cc3364dadf9f9cbb597d71ca725830c6215eb8209f372c6c027394656`; workflow `776452ff73391a451df97d56a9b037d2d770436bc0797946ece134de32708ebf`; evidence `c2d48dcbf73cc7ec4df32b8591e2d4a0f8f20adecdd12a2373d1825cce56f8705`.
- Interpretation remains static relocation metadata only. The dynamic symbol's implementation, runtime GOT binding, call reachability, arguments, object identity and consumer ABI are not proven.
