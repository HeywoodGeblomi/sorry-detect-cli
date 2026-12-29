# Gap audit: Sutherland's 8 checks on `constantterm/gln`

This note maps the eight checks on Andrew Sutherland's verification page
([https://math.mit.edu/~drew/gln/](https://math.mit.edu/~drew/gln/), updated 29 Dec 2026)
against `sorry-detect-cli`. The page checks `constantterm/gln` at commit
`2e2c0bfdd88e` against the author's `Challenge.lean` / `comparator.json`.

Sutherland's eight checks, in the order of the results table:

| # | Check | What it establishes |
|---|---|---|
| 1 | `lean4export` of the challenge (`lake env lean4export Challenge -- $(cat names-Results.txt)`) | The challenge can be exported; the exporter writes nothing to stderr. |
| 2 | `lake comparator` (`--challenge-from-export` / `--solution-from-export`) | Every challenge theorem has exactly the challenge statement in the solution, uses only the permitted axioms, and Lean's kernel accepts the solution. |
| 3 | `con-leche --compare` | Each challenge theorem is matched by a solution theorem with the same statement; both exports are checked. |
| 4 | `con-ron --compare` | Same comparison as `con-leche --compare`, with the Rust port. |
| 5 | `leanchecker-paranoid --from-export` | Lean's hardened kernel rechecks every declaration of the solution export. |
| 6 | `nanoda_bin` | An independent Rust kernel rechecks every declaration of the solution export. |
| 7 | `con-leche` | The Lean FRO kernel rechecks every declaration of the solution export. |
| 8 | `con-ron` | The Rust port of `con-leche` rechecks every declaration of the solution export. |

A kernel check says the export is a valid Lean environment. It does not say what the theorems state.

## What this change closes

`sorry-detect-cli` can now take an untrusted Lean ndjson export (`--from-export FILE` or `from_export` in TOML) and:

- Read axiom dependencies from the export itself, without importing `.olean` files and without running the project's Lean commands. That closes the `#print axioms` spoofing hole for this path: a hostile project cannot rewrite what the checker prints, because the project is not executed.
- Replay the export with `leanchecker --from-export FILE`. On Lean v4.35–v4.37 the default project path still uses `leanchecker --fresh MODULE`. On a toolchain whose `leanchecker` only accepts `--from-export` (Lean v4.38.0-rc2), the CLI exports the checked modules and replays that file.
- When requested (`--paranoid` / `--nanoda`, or the matching TOML keys), also run `leanchecker-paranoid --from-export` and `nanoda_bin` on the same export. Each checker reports `OK`, `REJECTED`, or `INCONCLUSIVE`. A missing binary is `INCONCLUSIVE` (exit 2), never a pass. Exit codes stay 0 clean, 1 extra trust or rejected, 2 tool/build/inconclusive (2 wins over 1).

Relative to Sutherland's table, this PR covers the **kernel-replay** half of checks 5 and 6 (`leanchecker-paranoid`, `nanoda_bin`) on an export, and the default Lean kernel replay of that export (`leanchecker --from-export`). It can also produce an ndjson export of named declarations with `leanexport` / `lean4export` when `--export-first` is used. That is an export pipeline, not Sutherland's challenge-export check.

## What remains

These lanes are still outside `sorry-detect-cli`:

- **Challenge-vs-solution statement comparators** (checks 2–4): `lake comparator`, `con-leche --compare`, and `con-ron --compare`. Kernel replay does not check that a solution theorem has exactly the challenge statement.
- **`con-leche` and `con-ron` as kernels** (checks 7–8). This CLI does not invoke them.
- **Challenge export as its own check** (check 1): writing the challenge export and requiring a silent exporter is not a `sorry-detect` verdict.
- **`claim-to-formal`'s semantic statement-vs-name lane.** A theorem can be kernel-clean and still fail to say what its name or the prose claim says. [claim-to-formal](https://github.com/HeywoodGeblomi/claim-to-formal) measures that correspondence (prose claim to a Lean stub, placeholders, proof-distance). Sutherland's page states the same limit: the checks do not answer whether the challenge statements say what their names suggest.

The default project path still runs `#print axioms` by importing modules, so that path still trusts the project's Lean process. Use `--from-export` when the export is untrusted.
