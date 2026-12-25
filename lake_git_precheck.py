#!/usr/bin/env python3
"""Stopgap pre-check for leanprover/lean4#17482.

Lake passes `git`/`url`/`rev` values from `lakefile.toml` and
`lake-manifest.json` to `git` as positional arguments. On Lake versions
without the upstream fix, a value that starts with `-` (for example
`rev = "--upload-pack=..."`) is read by `git` as an option.

This module reads those files before Lake runs and refuses the package when a
git argument starts with `-` or contains an ASCII control character (NUL,
newline, ...). It also refuses a file it cannot read or parse, so an
unreadable configuration never passes silently.

It does not reject ordinary values: `git = "."`, `https://...` URLs, branch
or tag names, and commit SHAs all pass. `--unshare-net` still stops network
remotes; this check only covers argument injection.

Temporary mitigation until a patched Lake ships. `lakefile.lean` is Lean
code, not data, so it is not scanned here; a `lake-manifest.json` written
from it is.
"""
from __future__ import annotations

import json
import os
import sys
import tomllib
from pathlib import Path

GIT_KEYS = ("git", "url", "rev", "inputRev")


def _unsafe(value: str) -> str | None:
    if value.startswith("-"):
        return "starts with '-'"
    for char in value:
        if ord(char) < 0x20 or ord(char) == 0x7F:
            return "contains an ASCII control character"
    return None


def _problem(package: Path, path: Path, field: str, value: object, reason: str) -> dict:
    try:
        shown = path.relative_to(package).as_posix()
    except ValueError:
        shown = path.name
    return {"file": shown, "field": field, "value": value, "reason": reason}


def format_problem(problem: dict) -> str:
    where = problem["file"]
    if problem["field"]:
        where += " " + problem["field"]
    if problem["value"] is _NO_VALUE:
        return f"{where}: {problem['reason']}"
    return f"{where} = {problem['value']!r}: {problem['reason']}"


_NO_VALUE = object()


def _read(package: Path, path: Path, problems: list[dict]) -> str | None:
    """File text, or None when the file is absent. Unreadable files are problems."""
    if not path.exists() and not path.is_symlink():
        return None
    if not path.is_file():
        problems.append(_problem(package, path, "", _NO_VALUE, "not a regular file"))
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        problems.append(_problem(package, path, "", _NO_VALUE, f"unreadable: {exc.__class__.__name__}"))
        return None


def _check_value(package: Path, path: Path, field: str, value: object, problems: list[dict]) -> None:
    if isinstance(value, str):
        reason = _unsafe(value)
        if reason:
            problems.append(_problem(package, path, field, value, reason))


def _check_git_fields(package: Path, path: Path, table: dict, prefix: str, problems: list[dict]) -> None:
    for key in GIT_KEYS:
        if key not in table:
            continue
        value = table[key]
        field = f"{prefix}.{key}"
        if isinstance(value, dict):
            # `git = { url = "..." }` in lakefile.toml.
            _check_git_fields(package, path, value, field, problems)
        else:
            _check_value(package, path, field, value, problems)


def _check_lakefile(package: Path, path: Path, problems: list[dict]) -> None:
    text = _read(package, path, problems)
    if text is None:
        return
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        problems.append(_problem(package, path, "", _NO_VALUE, f"malformed TOML: {exc}"))
        return
    require = data.get("require")
    if require is None:
        return
    if isinstance(require, dict):
        # `[require.name]` tables, keyed by dependency name.
        entries = [(f"require.{name}", entry) for name, entry in require.items()]
    elif isinstance(require, list):
        entries = [(f"require[{index}]", entry) for index, entry in enumerate(require)]
    else:
        problems.append(_problem(package, path, "require", _NO_VALUE, "require is not a table or array"))
        return
    for prefix, entry in entries:
        if not isinstance(entry, dict):
            continue
        _check_git_fields(package, path, entry, prefix, problems)
        source = entry.get("source")
        if isinstance(source, dict):
            _check_git_fields(package, path, source, f"{prefix}.source", problems)


def _check_manifest(package: Path, path: Path, problems: list[dict]) -> str | None:
    """Check manifest git arguments. Returns its packagesDir when it is a string."""
    text = _read(package, path, problems)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        problems.append(_problem(package, path, "", _NO_VALUE, f"malformed JSON: {exc}"))
        return None
    if not isinstance(data, dict):
        problems.append(_problem(package, path, "", _NO_VALUE, "manifest is not a JSON object"))
        return None
    packages = data.get("packages", [])
    if not isinstance(packages, list):
        problems.append(_problem(package, path, "packages", _NO_VALUE, "packages is not an array"))
    else:
        for index, entry in enumerate(packages):
            if isinstance(entry, dict):
                _check_git_fields(package, path, entry, f"packages[{index}]", problems)
    packages_dir = data.get("packagesDir")
    return packages_dir if isinstance(packages_dir, str) and packages_dir else None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        return False
    return True


def _scan_packages_dir(package: Path, packages: Path, problems: list[dict]) -> None:
    if not packages.is_dir():
        return
    if not _inside(packages, package):
        problems.append(_problem(package, packages, "", _NO_VALUE, "packages directory resolves outside the package"))
        return
    try:
        children = sorted(packages.iterdir())
    except OSError as exc:
        problems.append(_problem(package, packages, "", _NO_VALUE, f"unreadable: {exc.__class__.__name__}"))
        return
    for child in children:
        if not child.is_dir():
            continue
        if not _inside(child, package):
            problems.append(_problem(package, child, "", _NO_VALUE, "dependency directory resolves outside the package"))
            continue
        for name, check in (("lakefile.toml", _check_lakefile), ("lake-manifest.json", _check_manifest)):
            target = child / name
            if (target.exists() or target.is_symlink()) and not _inside(target, package):
                problems.append(_problem(package, target, "", _NO_VALUE, "file resolves outside the package"))
                continue
            check(package, target, problems)


def find_problems(package: Path) -> list[dict]:
    """Problems that must stop Lake from running on `package`. Empty means ok."""
    package = Path(package)
    problems: list[dict] = []
    _check_lakefile(package, package / "lakefile.toml", problems)
    packages_dir = _check_manifest(package, package / "lake-manifest.json", problems)
    dirs = [package / ".lake" / "packages"]
    if packages_dir:
        candidate = Path(packages_dir)
        dirs.append(candidate if candidate.is_absolute() else package / candidate)
    seen: set[Path] = set()
    for directory in dirs:
        key = Path(os.path.normpath(directory))
        if key in seen:
            continue
        seen.add(key)
        _scan_packages_dir(package, directory, problems)
    return problems


def refusal(package: Path) -> str | None:
    problems = find_problems(package)
    if not problems:
        return None
    lines = [
        "lake git argument pre-check refused this package before Lake ran "
        "(stopgap for leanprover/lean4#17482):"
    ]
    lines += ["  " + format_problem(problem) for problem in problems]
    return "\n".join(lines)


def enforce(package: Path) -> None:
    """Raise SystemExit with the refusal when the package is unsafe for Lake."""
    message = refusal(package)
    if message is not None:
        raise SystemExit(message)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: lake_git_precheck.py PACKAGE")
    target = Path(sys.argv[1])
    text = refusal(target)
    if text is not None:
        print(text, file=sys.stderr)
        raise SystemExit(2)
    print("lake git argument pre-check ok")
