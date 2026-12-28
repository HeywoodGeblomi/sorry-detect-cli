# Changelog

## v0.1.0 (2026-12-28)
- First release of the CLI and composite GitHub Action, compared with sorry-detect v0.1.2 (`80a287772f996eef961200c33584f560fc0dbf55`).
- Includes fresh kernel replay with `leanchecker --fresh` and the Lake git argument pre-check.
- Fail with exit 2 when Lean exits unsuccessfully without reporting a declaration error, when Lean output has unexpected declaration markers, or when a TOML config has unknown keys or invalid types.
- Pin workflow actions to commit SHAs, exercise the composite action in CI, and verify complete file checksums.

## v0.1.0-draft (2026-12-07)
- First local draft. Not pushed, not released.
- CLI `sorry-detect`: `#print axioms` + allowlist, `--all-theorems`, `--json`, `--config`, advisory source scan.
- Draft GitHub workflow and composite action (unrun on GitHub).
- Tests on six scratch copies of Purp's sorry_detect_v0 blind packages (a,h,l,m,p,v), plus error-path checks.
