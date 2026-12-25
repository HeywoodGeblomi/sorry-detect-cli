#!/usr/bin/env python3
"""Tests for the leanprover/lean4#17482 Lake git argument pre-check stopgap.

Run: python3 tests/test_lake_git_precheck.py
The CLI tests put a recording stub lake first on PATH, so they prove Lake was
not invoked when the pre-check refuses, with or without Lean installed."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import lake_git_precheck  # noqa: E402

CLI = ROOT / "sorry-detect"
TOOLCHAIN = "leanprover/lean4:v4.35.0"


def write_pkg(root: Path, lakefile: str | None, manifest: object | None = None, lean: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    if lakefile is not None:
        (root / "lakefile.toml").write_text(lakefile, encoding="utf-8")
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (root / "lake-manifest.json").write_text(text, encoding="utf-8")
    if lean:
        (root / "lean-toolchain").write_text(TOOLCHAIN + "\n", encoding="utf-8")
        (root / "Demo.lean").write_text("theorem demo : True := trivial\n", encoding="utf-8")
    return root


def require(body: str) -> str:
    return 'name = "demo"\ndefaultTargets = ["Demo"]\n\n[[require]]\nname = "dep"\n' + body + '\n\n[[lean_lib]]\nname = "Demo"\n'


def manifest(*packages: dict) -> dict:
    return {"version": "1.2.0", "packagesDir": ".lake/packages", "packages": list(packages), "name": "demo"}


GIT_DEP = {"type": "git", "name": "dep", "url": ".", "rev": "abc", "inputRev": "main"}


class PrecheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="lake-git-precheck-")
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def problems(self, name: str, lakefile: str | None, manifest_obj: object | None = None) -> list[dict]:
        return lake_git_precheck.find_problems(write_pkg(self.root / name, lakefile, manifest_obj, lean=False))

    def assertBlocked(self, problems: list[dict], field: str) -> None:
        self.assertTrue(problems, f"expected a refusal naming {field}")
        self.assertIn(field, [p["field"] for p in problems], problems)

    def test_lakefile_rev_help(self) -> None:
        self.assertBlocked(self.problems("a", require('git = "."\nrev = "--help"')), "require[0].rev")

    def test_lakefile_git_upload_pack(self) -> None:
        self.assertBlocked(self.problems("b", require('git = "--upload-pack=/bin/sh"')), "require[0].git")

    def test_lakefile_url_dash(self) -> None:
        self.assertBlocked(self.problems("c", require('source = { type = "git", url = "-x" }')), "require[0].source.url")

    def test_lakefile_input_rev_dash(self) -> None:
        self.assertBlocked(self.problems("d", require('git = "."\ninputRev = "--help"')), "require[0].inputRev")

    def test_manifest_fields(self) -> None:
        lf = 'name = "demo"\n'
        self.assertBlocked(self.problems("m1", lf, manifest({**GIT_DEP, "rev": "--help"})), "packages[0].rev")
        self.assertBlocked(self.problems("m2", lf, manifest({**GIT_DEP, "git": "--upload-pack=/bin/sh"})), "packages[0].git")
        self.assertBlocked(self.problems("m3", lf, manifest({**GIT_DEP, "url": "-x"})), "packages[0].url")
        self.assertBlocked(self.problems("m4", lf, manifest({**GIT_DEP, "inputRev": "-x"})), "packages[0].inputRev")

    def test_vendored_dependency(self) -> None:
        pkg = write_pkg(self.root / "v", 'name = "demo"\n', manifest(), lean=False)
        write_pkg(pkg / ".lake" / "packages" / "sub", require('git = "."\nrev = "--help"'), lean=False)
        problems = lake_git_precheck.find_problems(pkg)
        self.assertBlocked(problems, "require[0].rev")
        self.assertEqual(problems[0]["file"], ".lake/packages/sub/lakefile.toml")

    def test_vendored_manifest(self) -> None:
        pkg = write_pkg(self.root / "v2", 'name = "demo"\n', lean=False)
        write_pkg(pkg / ".lake" / "packages" / "sub", None, manifest({**GIT_DEP, "url": "--upload-pack=x"}), lean=False)
        problems = lake_git_precheck.find_problems(pkg)
        self.assertBlocked(problems, "packages[0].url")
        self.assertEqual(problems[0]["file"], ".lake/packages/sub/lake-manifest.json")

    def test_control_characters(self) -> None:
        self.assertBlocked(self.problems("g", require('git = "."\nrev = "main\\n--help"')), "require[0].rev")
        self.assertBlocked(self.problems("h", require('git = "."\nrev = "main\\u0000"')), "require[0].rev")
        self.assertBlocked(self.problems("i", require('git = "."\nrev = "main\\t"')), "require[0].rev")
        nul = json.dumps(manifest({**GIT_DEP, "url": "https://example.com/\u0000x"}))
        self.assertBlocked(self.problems("j", 'name = "demo"\n', nul), "packages[0].url")

    def test_clean_passes(self) -> None:
        self.assertEqual(
            self.problems("c1", require('git = "https://github.com/leanprover-community/mathlib4"\nrev = "v4.35.0"')), []
        )
        self.assertEqual(self.problems("c2", require('git = "."\nrev = "main"')), [])
        self.assertEqual(self.problems("c3", require('path = "../local"')), [])
        self.assertEqual(
            self.problems(
                "c4",
                'name = "demo"\n',
                manifest(
                    {
                        "type": "git",
                        "name": "mathlib",
                        "url": "https://github.com/leanprover-community/mathlib4",
                        "rev": "56a005855ea17e0b0958f73ec801ae140b0a1679",
                        "inputRev": "v4.35.0",
                    },
                    {"type": "git", "name": "local", "url": ".", "rev": "main", "inputRev": "main"},
                    {"type": "path", "name": "p", "dir": "../local"},
                ),
            ),
            [],
        )
        self.assertEqual(self.problems("c5", 'name = "demo"\n'), [])
        for fixture in sorted((ROOT / "testdata").iterdir()):
            if fixture.is_dir():
                self.assertEqual(lake_git_precheck.find_problems(fixture), [], fixture)

    def test_malformed_fails_closed(self) -> None:
        bad_toml = self.problems("bad1", 'name = "demo"\n[[require]\nrev = "--help"\n')
        self.assertTrue(bad_toml and "malformed TOML" in bad_toml[0]["reason"], bad_toml)
        bad_json = self.problems("bad2", 'name = "demo"\n', '{"packages": [')
        self.assertTrue(bad_json and "malformed JSON" in bad_json[0]["reason"], bad_json)

    def test_symlink_escaping_package_is_refused(self) -> None:
        outside = self.root / "outside"
        write_pkg(outside, require('git = "."\nrev = "main"'), lean=False)
        pkg = write_pkg(self.root / "sym", 'name = "demo"\n', lean=False)
        (pkg / ".lake" / "packages").mkdir(parents=True)
        (pkg / ".lake" / "packages" / "dep").symlink_to(outside)
        problems = lake_git_precheck.find_problems(pkg)
        self.assertTrue(problems and "outside the package" in problems[0]["reason"], problems)

    def test_standalone_exit_codes(self) -> None:
        bad = write_pkg(self.root / "s1", require('git = "."\nrev = "--help"'), lean=False)
        good = write_pkg(self.root / "s2", require('git = "."\nrev = "main"'), lean=False)
        helper = str(ROOT / "lake_git_precheck.py")
        p = subprocess.run([sys.executable, helper, str(bad)], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("pre-check refused", p.stderr)
        p = subprocess.run([sys.executable, helper, str(good)], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class CliTests(unittest.TestCase):
    """sorry-detect refuses a bad package before Lake runs.

    A recording stub lake is first on PATH; the log file exists only if Lake
    was invoked. Works with or without a real Lean toolchain.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="lake-git-precheck-cli-", dir="/var/tmp")
        self.root = Path(self.tmp.name)
        self.log = self.root / "lake-calls.log"
        stub_dir = self.root / "stub-bin"
        stub_dir.mkdir()
        stub = stub_dir / "lake"
        stub.write_text('#!/bin/sh\necho "$@" >> "%s"\nexit 0\n' % self.log, encoding="utf-8")
        stub.chmod(0o755)
        self.env = dict(os.environ)
        self.env["PATH"] = str(stub_dir) + os.pathsep + os.environ.get("PATH", "")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, pkg: Path, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI), "--json", "--project", str(pkg), "--module", "Demo", "demo", *extra],
            capture_output=True,
            text=True,
            timeout=300,
            env=self.env,
            cwd=str(ROOT),
        )

    def lake_calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def assertRefused(self, proc: subprocess.CompletedProcess, needle: str) -> None:
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 2, blob[-800:])
        self.assertIn("pre-check refused", blob)
        self.assertIn(needle, blob)
        self.assertEqual(json.loads(proc.stdout)["exit_code"], 2)
        self.assertEqual(self.lake_calls(), [], "Lake was invoked")

    def test_stub_lake_records_calls(self) -> None:
        # Sanity: the stub is what the CLI finds, so an empty log means no call.
        self.assertEqual(shutil.which("lake", path=self.env["PATH"]), str(self.root / "stub-bin" / "lake"))

    def test_lakefile_malicious_refused_before_lake(self) -> None:
        cases = {
            "rev-help": (require('git = "."\nrev = "--help"'), "require[0].rev"),
            "git-upload": (require('git = "--upload-pack=/bin/sh"'), "require[0].git"),
            "url-dash": (require('source = { type = "git", url = "-x" }'), "require[0].source.url"),
            "inputrev-dash": (require('git = "."\ninputRev = "-x"'), "require[0].inputRev"),
            "rev-nul": (require('git = "."\nrev = "main\\u0000"'), "require[0].rev"),
        }
        for name, (lakefile, field) in cases.items():
            for extra in ((), ("--no-build",)):
                with self.subTest(name, no_build=bool(extra)):
                    pkg = write_pkg(self.root / (name + ("-nb" if extra else "")), lakefile)
                    self.assertRefused(self.run_cli(pkg, *extra), field)
                    self.assertFalse((pkg / ".lake").exists(), "Lake wrote .lake")

    def test_manifest_malicious_refused_before_lake(self) -> None:
        cases = {
            "rev": ({**GIT_DEP, "rev": "--help"}, "packages[0].rev"),
            "git": ({**GIT_DEP, "git": "--upload-pack=/bin/sh"}, "packages[0].git"),
            "url": ({**GIT_DEP, "url": "-x"}, "packages[0].url"),
            "inputRev": ({**GIT_DEP, "inputRev": "-x"}, "packages[0].inputRev"),
        }
        for name, (entry, field) in cases.items():
            with self.subTest(name):
                pkg = write_pkg(self.root / ("man-" + name), 'name = "demo"\n', manifest(entry))
                self.assertRefused(self.run_cli(pkg), field)

    def test_vendored_refused_before_lake(self) -> None:
        pkg = write_pkg(self.root / "vend", 'name = "demo"\n')
        write_pkg(pkg / ".lake" / "packages" / "sub", require('git = "."\nrev = "--help"'), lean=False)
        self.assertRefused(self.run_cli(pkg, "--no-build"), ".lake/packages/sub/lakefile.toml")

    def test_clean_package_reaches_lake(self) -> None:
        pkg = write_pkg(self.root / "clean", require('git = "."\nrev = "main"'))
        proc = self.run_cli(pkg)
        self.assertNotIn("pre-check refused", proc.stdout + proc.stderr)
        self.assertTrue(self.lake_calls(), "clean package should reach Lake")
        self.assertEqual(self.lake_calls()[0], "build")


if __name__ == "__main__":
    unittest.main()
