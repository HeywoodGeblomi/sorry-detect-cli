# sorry-detect (draft v0.1.0-draft)

Local draft. Not pushed anywhere. Not run on GitHub yet.

## What it checks

For each Lean declaration you name, it runs `#print axioms` and compares the result with an allowlist.
Default allowlist: `propext`, `Classical.choice`, `Quot.sound`.

A declaration is `TRUSTS` if it depends on anything else, for example:
- `sorryAx` (from `sorry`, `admit`, or a macro that hides a `sorry`)
- an axiom you declared yourself (`axiom ...`)
- `Lean.ofReduceBool`, `Lean.trustCompiler`, or a `*._native.native_decide.ax_*` axiom (from `native_decide`)

It also runs a source scan (grep for `sorry`, `admit`, `axiom`, `native_decide`, `implemented_by`, `extern`, `unsafe`, `debug.skipKernelTC`). That scan is **advisory only**. It never changes the verdict.
The scan also covers dependency sources (`.lake/packages/*`, `lake-packages/*`, and path dependencies listed in `lake-manifest.json`); those hits are marked `[dependency]`.

It also replays each checked module, with its imports, through the kernel: `lake env leanchecker --fresh MODULE`. This catches imported `.olean` files that were written with kernel checking off (for example `set_option debug.skipKernelTC true`, Lean 4 issue #17456), which `#print axioms` reports as `CLEAN`. Each module gets `OK`, `REJECTED` (kernel replay failed), or `INCONCLUSIVE` (replay could not run: `leanchecker` missing or failing, missing `.olean`, crash, timeout, or a toolchain whose `leanchecker` only takes `--from-export FILE`, such as Lean v4.38.0-rc2).

## What it does NOT check

- It cannot tell if the theorem statement is the one you meant. A wrong statement with a real proof is `CLEAN`.
- It trusts the Lean kernel, the Lean toolchain, and the allowlisted axioms.
- It runs your project's Lean code (importing a module runs its commands). A hostile project could change what `#print axioms` prints.
- Kernel replay needs a `leanchecker` that accepts module names (Lean v4.35.0 to v4.37.0 here). On v4.38.0-rc2 replay is `INCONCLUSIVE`, so the exit code is 2, never 0.
- The advisory scan is a text search. It is not proof either way (comments, strings, and renamed things fool it).
- `--all-theorems` covers theorems only, not `def`s, and not axioms that no theorem uses.

## Usage

```
sorry-detect [--project DIR] --module MODULE [--allow AXIOM] [--json] DECL [DECL ...]
sorry-detect [--project DIR] [--allow AXIOM] [--json] --all-theorems MODULE
sorry-detect --config sorry-detect.toml
```

- Needs Python 3 (stdlib only; `--config` needs 3.11+) and `lake` on PATH (`~/.elan/bin`).
- It runs `lake build` first (skip with `--no-build`), then `lake env lean` on a temp file.
- `--allow` can be repeated. It adds to the default allowlist. `sorryAx` and the native_decide axioms can never be allowed.
- `--no-advisory` skips the source scan. `--json` gives machine-readable output.
- A `DECL` needs `--module` so the temp file knows what to import. `--all-theorems` lists the non-internal theorems declared in that module.

Output per declaration: name, `CLEAN` or `TRUSTS`, and the extra axioms. Example:

```
LucasMplus.A_eig  TRUSTS  extra axioms: sorryAx  [sorry]
```

## Exit codes

| code | meaning |
|---|---|
| 0 | every declaration is CLEAN and kernel replay is OK for every checked module |
| 1 | at least one declaration TRUSTS extra axioms, or kernel replay REJECTED a checked module |
| 2 | tool or build error (build failed, unknown declaration or module, bad option, timeout), or kernel replay INCONCLUSIVE. Wins over 1. |

## GitHub check (draft)

- `.github/workflows/sorry-detect.yml`: installs elan, builds, runs the CLI from `sorry-detect.toml`, fails on exit 1 or 2, and uploads a JSON report. It also has a self-test job. It uses `actions/checkout@v4` and `upload-artifact@v4` by tag; pin to SHAs before real use.
- `action.yml`: a small composite action doing the same run step.
- Both are YAML-parsed only. They have not run on GitHub.

## Test result

Run: `python3 tests/run_tests.py` (uses scratch copies in `testdata/`, copied from Purp's `blind/` a,h,l,m,p,v; Lean 4.35.0).
Result: passes these 6 test cases, plus the 10 behaviour checks below. No claim beyond that.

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

`sorry-detect` (CLI), `sorry-detect.toml` (example config), `action.yml`, `.github/workflows/sorry-detect.yml`, `tests/run_tests.py`, `testdata/{a,h,l,m,p,v}` (scratch copies), `SHA256SUMS`, `CHANGELOG.md`.
