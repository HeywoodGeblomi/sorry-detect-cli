#!/usr/bin/env python3
"""Release, fail-closed, and composite-action tests. No Lean installation needed."""
import contextlib
import hashlib
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "sorry-detect"
SD = runpy.run_path(str(CLI))
G = SD["execute"].__globals__
CLEAN = "@@SD-BEGIN 0\n'demo' does not depend on any axioms\n"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sorry-detect-release-")
        self.root = Path(self.tmp.name)
        self.calls = []
        self.lean = (0, CLEAN)
        self.replay = (0, "")

    def tearDown(self):
        self.tmp.cleanup()

    def fake_run(self, cmd, cwd, timeout):
        self.calls.append(cmd)
        if cmd[1:3] == ["env", "lean"]:
            return self.lean
        if cmd[1:3] == ["env", "leanchecker"]:
            return self.replay
        if cmd[1:3] == ["env", "leanchecker-paranoid"] or (len(cmd) >= 3 and cmd[2] == "nanoda_bin"):
            return self.replay
        return 0, ""

    def fake_run_split(self, cmd, cwd, timeout, stdout_path=None):
        self.calls.append(cmd)
        if stdout_path:
            Path(stdout_path).write_text("", encoding="utf-8")
        return 1, "", "exporter stub"

    def run_cli(self, *args):
        out = io.StringIO()
        with mock.patch.dict(G, {"run": self.fake_run, "run_split": self.fake_run_split}), \
                mock.patch.object(G["shutil"], "which", return_value="/bin/lake"), \
                contextlib.redirect_stdout(out):
            rc = SD["main"](["--json", "--no-build", "--no-advisory", *args])
        report = json.loads(out.getvalue())
        self.assertEqual(report["exit_code"], rc)
        return rc, report

    def direct(self, *extra):
        return self.run_cli("--project", str(self.root), "--module", "Demo", "demo", *extra)

    def config(self, extra=""):
        p = self.root / "config.toml"
        p.write_text("project = %s\nmodule = \"Demo\"\ndecls = [\"demo\"]\n%s" %
                     (json.dumps(str(self.root)), extra), encoding="utf-8")
        return self.run_cli("--config", str(p))

    def test_version(self):
        p = subprocess.run([sys.executable, str(CLI), "--version"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "sorry-detect 0.1.0")
        rc, report = self.direct()
        self.assertEqual((rc, report["version"]), (0, "0.1.0"))
        rc, report = self.run_cli("--project", str(self.root / "missing"), "--module", "Demo", "demo")
        self.assertEqual((rc, report["version"]), (2, "0.1.0"))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(readme.splitlines()[0], "# sorry-detect-cli v0.1.0")
        self.assertIn("80a287772f996eef961200c33584f560fc0dbf55", readme)
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## v0.1.0 (2026-12-28)", changelog)
        self.assertIn("## Unreleased (v0.2 direction)", changelog)

    def test_default_and_forbidden_axioms(self):
        self.assertEqual(SD["DEFAULT_ALLOW"], ["propext", "Classical.choice", "Quot.sound"])
        self.lean = (0, "@@SD-BEGIN 0\n'demo' depends on axioms: [propext, Classical.choice, Quot.sound]\n")
        self.assertEqual(self.direct()[0], 0)
        for axiom in ("sorryAx", "Lean.ofReduceBool", "Lean.trustCompiler",
                      "Demo.t._native.native_decide.ax_1_1"):
            with self.subTest(axiom=axiom):
                self.lean = (0, "@@SD-BEGIN 0\n'demo' depends on axioms: [%s]\n" % axiom)
                self.assertEqual(self.direct()[0], 1)
                self.calls.clear()
                self.assertEqual(self.direct("--allow", axiom)[0], 2)
                self.assertEqual(self.calls, [])

    def test_failed_lean_process_never_passes(self):
        for rc in (1, -9):
            with self.subTest(rc=rc):
                self.lean = (rc, CLEAN + "process crashed\n")
                code, report = self.direct()
                self.assertEqual(code, 2)
                self.assertIn("Lean exited", report["error"])

    def test_failed_theorem_listing_never_passes(self):
        self.lean = (1, "@@SD-THM demo\nprocess crashed\n")
        code, report = self.run_cli("--project", str(self.root), "--all-theorems", "Demo")
        self.assertEqual(code, 2)
        self.assertIn("could not list theorems", report["error"])

    def test_unknown_declaration_keeps_per_declaration_error(self):
        self.lean = (1, CLEAN + "@@SD-BEGIN 1\n<tmp>:3:0: error: unknown constant 'missing'\n")
        code, report = self.direct("missing")
        self.assertEqual(code, 2)
        self.assertEqual([r["status"] for r in report["results"]], ["CLEAN", "ERROR"])

    def test_duplicate_or_unexpected_markers_fail(self):
        for out in (CLEAN + CLEAN, CLEAN.replace("@@SD-BEGIN 0", "@@SD-BEGIN 1")):
            with self.subTest(out=out):
                self.lean = (0, out)
                code, report = self.direct()
                self.assertEqual(code, 2)
                self.assertIn("declaration markers", report["error"])

    def test_replay_failure_never_passes(self):
        for replay, expected in (((1, "(kernel) declaration type mismatch"), 1),
                                 ((1, "leanchecker not found"), 2),
                                 ((1, "usage: leanchecker --from-export FILE"), 2)):
            with self.subTest(replay=replay):
                self.replay = replay
                self.assertEqual(self.direct()[0], expected)

    def test_valid_config(self):
        code, _ = self.config('allow = []\nall_theorems = []\nbuild_targets = []\n')
        self.assertEqual(code, 0)
        example = SD["load_config"](str(ROOT / "sorry-detect.toml"))
        self.assertEqual(SD["validate_config"](example), example)

    def test_invalid_config_fails_before_lake(self):
        cases = ['all_theorem = ["Other"]', 'allow = "sorryAx"', 'allow = [1]',
                 'all_theorems = "Demo"', 'build_targets = [""]',
                 'from_export = 3', 'paranoid = "yes"', 'nanoda = 1', 'export_first = "true"']
        for extra in cases:
            with self.subTest(extra=extra):
                self.calls.clear()
                self.assertEqual(self.config(extra + "\n")[0], 2)
                self.assertEqual(self.calls, [])
        p = self.root / "bad.toml"
        for text in ('project = 3\n', 'module = ""\n'):
            p.write_text(text, encoding="utf-8")
            self.assertEqual(self.run_cli("--config", str(p))[0], 2)

    def test_checksums_cover_every_tracked_file(self):
        entries = {}
        for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            digest, name = line.split("  ", 1)
            self.assertNotIn(name, entries)
            entries[name] = digest
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest, name)
        tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True)
        if tracked.returncode == 0 and (ROOT / ".git").exists():
            expected = set(tracked.stdout.decode().split("\0")) - {"", "SHA256SUMS"}
            self.assertEqual(set(entries), expected)
        self.assertIn("lake_git_precheck.py", entries)

    def test_workflow_actions_are_pinned(self):
        workflow = (ROOT / ".github/workflows/sorry-detect.yml").read_text(encoding="utf-8")
        uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", workflow, re.M)
        self.assertIn("./", uses)
        for ref in uses:
            if ref != "./":
                self.assertRegex(ref, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
        for script in ("tests/test_release.py", "tests/run_tests.py",
                       "tests/test_lake_git_precheck.py", "tests/test_export_replay.py"):
            self.assertIn("python3 " + script, workflow)

    def test_composite_action_propagates_cli_exit_codes(self):
        action = (ROOT / "action.yml").read_text(encoding="utf-8")
        inputs = action.split("\ninputs:\n", 1)[1].split("\nruns:\n", 1)[0]
        self.assertEqual(re.findall(r"^  ([\w-]+):$", inputs, re.M), ["config", "working-directory"])
        self.assertIn("default: sorry-detect.toml", inputs)
        self.assertIn('default: "."', inputs)
        script = textwrap.dedent(action.split("    - name: Run sorry-detect\n", 1)[1]
                                 .split("      run: |\n", 1)[1])
        action_dir = self.root / "action dir"
        action_dir.mkdir()
        (action_dir / "sorry-detect").write_text(
            "import json, os, sys\n"
            "print(json.dumps(sys.argv[1:]))\n"
            "sys.exit(int(os.environ['SD_TEST_EXIT']))\n", encoding="utf-8")
        placeholder = "$" + "{{ github.action_path }}"
        self.assertIn(placeholder, script)
        script = script.replace(placeholder, str(action_dir))
        config = "config with spaces; echo unexpected.toml"
        for expected in (0, 1, 2):
            with self.subTest(exit=expected):
                env = dict(os.environ, SD_CONFIG=config, SD_TEST_EXIT=str(expected))
                p = subprocess.run(["bash", "--noprofile", "--norc", "-e", "-o", "pipefail",
                                    "-c", script], cwd=self.root, env=env,
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, expected, p.stderr)
                self.assertEqual(json.loads(p.stdout), ["--config", config])


if __name__ == "__main__":
    unittest.main()
