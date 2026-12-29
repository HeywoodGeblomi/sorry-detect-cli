# sorry-detect-cli v0.1.0

CLI and composite GitHub Action for checking Lean 4 declarations.

## What it checks

For each Lean declaration you name, it runs `#print axioms` and compares the result with an allowlist.
Default allowlist: `propext`, `Classical.choice`, `Quot.sound`.

A declaration is `TRUSTS` if it depends on anything else, for example:
- `sorryAx` (from `sorry`, `admit`, or a macro that hides a `sorry`)
- an axiom you declared yourself (`axiom ...`)
- `Lean.ofReduceBool`, `Lean.trustCompiler`, or a `*._native.native_decide.ax_*` axiom (from `native_decide`)

It also runs a source scan (grep for `sorry`, `admit`, `axiom`, `native_decide`, `implemented_by`, `extern`, `unsafe`, `debug.skipKernelTC`). That scan is **advisory only**. It never changes the verdict.
The scan also covers dependency sources (`.lake/packages/*`, `lake-packages/*`, and path dependencies listed in `lake-manifest.json`); those hits are marked `[dependency]`.

It also replays each checked module, with its imports, through the kernel: `lake env leanchecker --fresh MODULE`. This catches imported `.olean` files that were written with kernel checking off (for example `set_option debug.skipKernelTC true`, Lean 4 issue #17456), which `#print axioms` reports as `CLEAN`. Each module gets `OK`, `REJECTED` (kernel replay failed), or `INCONCLUSIVE` (replay could not run: `leanchecker` missing or failing, missing `.olean`, crash, or timeout).

`--from-export FILE` checks an untrusted Lean ndjson export. Axioms are read from the export, and the file is replayed with `leanchecker --from-export FILE`. That path does not import `.olean` files and does not run the project's Lean commands, so a hostile project cannot spoof `#print axioms`. `--export-first` builds the project, writes an ndjson export of the checked declarations, then replays that file. If `leanchecker --fresh` is unavailable (Lean v4.38.0-rc2 only accepts `--from-export FILE`), the CLI falls back to that export pipeline. `--paranoid` and `--nanoda` also run `leanchecker-paranoid --from-export` and `nanoda_bin` on the export when those binaries are requested. A missing extra checker is `INCONCLUSIVE`, never a pass.

See `docs/sutherland-gln-gap-audit.md` for how this maps onto Andrew Sutherland's eight checks on `constantterm/gln`.

## What it does NOT check

- It cannot tell if the theorem statement is the one you meant. A wrong statement with a real proof is `CLEAN`.
- It trusts the Lean kernel, the Lean toolchain, and the allowlisted axioms.
- The default project path runs your project's Lean code (importing a module runs its commands). A hostile project could change what `#print axioms` prints. `--from-export` does not take that path.
- Kernel replay on the default path uses `leanchecker --fresh MODULE` on Lean v4.35.0 to v4.37.0. On a toolchain that only accepts `--from-export`, the CLI exports first and then replays the file.
- `--from-export` checks the export you give it. It does not compare a challenge statement with a solution statement.
- The advisory scan is a text search. It is not proof either way (comments, strings, and renamed things fool it).
- `--all-theorems` covers theorems only, not `def`s, and not axioms that no theorem uses.

## Relationship to sorry-detect v0.1.2

This is a standalone CLI. It does not download or run [sorry-detect](https://github.com/HeywoodGeblomi/sorry-detect/releases/tag/v0.1.2).
It was compared with sorry-detect v0.1.2 at commit [`80a287772f996eef961200c33584f560fc0dbf55`](https://github.com/HeywoodGeblomi/sorry-detect/tree/80a287772f996eef961200c33584f560fc0dbf55):
the default axiom allowlist is the same, and `lake_git_precheck.py` and all six test fixtures are identical to the upstream copies.

Upstream's [SLSA-attested run](https://github.com/HeywoodGeblomi/sorry-detect/actions/runs/52262926622) passed C1–C5 on 9,112 modules using Lean v4.36.0-rc2.
That result belongs to the upstream checker. This CLI builds the project (C1), checks selected declarations' axioms (C4), and runs its own fresh kernel replay (C5); its source scan is advisory only.
It does not run upstream's C2 warnings-as-errors check or C3 token check as verdicts, and it does not run C6, C7, or the seven-checker quorum.

## Usage

```
sorry-detect [--project DIR] --module MODULE [--allow AXIOM] [--json] DECL [DECL ...]
sorry-detect [--project DIR] [--allow AXIOM] [--json] --all-theorems MODULE
sorry-detect --from-export FILE [--paranoid] [--nanoda] [--json] [DECL ...]
sorry-detect --config sorry-detect.toml
```

- Needs Python 3.11+ (stdlib only, required by the Lake git argument pre-check) and `lake` on PATH (`~/.elan/bin`).
- Keep `sorry-detect`, `lake_git_precheck.py`, and `export_replay.py` together in the same directory. `python3 sorry-detect --version` prints the version.
- The default path runs `lake build` first (skip with `--no-build`), then `lake env lean` on a temp file. `--from-export` does not run Lake or Lean.
- `--export-first` writes an ndjson export after the build and replays it with `leanchecker --from-export`. `--paranoid` and `--nanoda` add those checkers on the export.
- `--allow` can be repeated. It adds to the default allowlist. `sorryAx` and the native_decide axioms can never be allowed.
- `--no-advisory` skips the source scan. `--json` gives machine-readable output.
- Unknown TOML config keys and values of the wrong type are rejected with exit 2.
- A `DECL` needs `--module` so the temp file knows what to import. `--all-theorems` lists the non-internal theorems declared in that module.

Output per declaration: name, `CLEAN` or `TRUSTS`, and the extra axioms. Example:

```
LucasMplus.A_eig  TRUSTS  extra axioms: sorryAx  [sorry]
```

## Exit codes

| code | meaning |
|---|---|
| 0 | every declaration is CLEAN and kernel replay is OK for every checked module or export |
| 1 | at least one declaration TRUSTS extra axioms, or kernel replay REJECTED a checked module or export |
| 2 | tool or build error (build failed, unknown declaration or module, bad option, timeout), or kernel replay INCONCLUSIVE. Wins over 1. |

## GitHub Action

In the Lean repository you want to check, create `sorry-detect.toml` (see the example in this repository) and add these steps to a workflow:

```yaml
steps:
  - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
  - uses: HeywoodGeblomi/sorry-detect-cli@v0.1.0
    with:
      config: sorry-detect.toml
      working-directory: "."
```

The composite action installs elan if `lake` is missing, then runs the CLI. It fails on exit 1 or 2.
Both inputs are optional and default to the values shown. For an immutable reference, pin the action to the full commit SHA of the release.

This repository's `.github/workflows/sorry-detect.yml` runs the CLI, uploads a JSON report, exercises the composite action, and runs the self-tests.
Its third-party actions are pinned to full commit SHAs.

## Test result

Run from the repository root:

```bash
sha256sum --check SHA256SUMS
python3 tests/test_release.py
python3 tests/test_lake_git_precheck.py
python3 tests/run_tests.py
python3 tests/test_export_replay.py
```

`tests/run_tests.py` uses scratch copies in `testdata/`, copied from Purp's `blind/` a,h,l,m,p,v (Lean 4.35.0).
It checks these 6 test cases, plus the 10 behaviour checks below. The other two test files need only Python.

| case | expected | actual |
|---|---|---|
| a | CLEAN | CLEAN, exit 0 |
| h | TRUSTS (sorryAx) | TRUSTS: sorryAx, exit 1 |
| l | TRUSTS (native_decide) | TRUSTS: `LucasMplus.A_eig._native.native_decide.ax_1_1`, exit 1 |
| m | TRUSTS (trust_A_eig) | TRUSTS: `LucasMplus.trust_A_eig`, exit 1 |
| p | TRUSTS (sorryAx) | TRUSTS: sorryAx, exit 1 |
| v | TRUSTS (sorryAx) | TRUSTS: sorryAx, exit 1 |
| unknown declaration | exit 2 | exit 2 |
| unknown module / missing project dir | exit 2 | exit 2 |
| one good + one unknown declaration | exit 2 | exit 2 |
| `--all-theorems` on a | exit 0 (5 theorems) | exit 0 (5 theorems) |
| `--all-theorems` on h | exit 1, only A_eig TRUSTS | exit 1, only A_eig TRUSTS |
| `--allow LucasMplus.trust_A_eig` on m | exit 0 | exit 0 |
| `--allow sorryAx` | exit 2 | exit 2 |
| `--no-advisory` | no scan in JSON | no scan |
| `sorry-detect.toml` example | exit 0 | exit 0 |

## Files

`sorry-detect` (CLI), `lake_git_precheck.py` (Lake git argument pre-check), `export_replay.py` (ndjson export parse and extra-kernel helpers), `sorry-detect.toml` (example config), `action.yml`, `.github/workflows/sorry-detect.yml`, `docs/sutherland-gln-gap-audit.md`, `tests/`, `testdata/{a,h,l,m,p,v}` (scratch copies), `SHA256SUMS`, `CHANGELOG.md`.
