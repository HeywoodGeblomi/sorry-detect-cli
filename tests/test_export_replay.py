#!/usr/bin/env python3
"""Export-first replay, extra kernels, and strict TOML checks. No Lean needed."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import export_replay  # noqa: E402

CLI = ROOT / "sorry-detect"

CLEAN_EXPORT = """\
{"meta":{"exporter":{"name":"test","version":"0"},"lean":{"githash":"x","version":"4.35.0"},"format":{"version":"3.1.0"}}}
{"str":{"pre":0,"str":"demo"},"in":1}
{"sort":0,"ie":0}
{"thm":{"name":1,"levelParams":[],"type":0,"value":0,"all":[1]}}
"""

TRUST_EXPORT = """\
{"meta":{"exporter":{"name":"test","version":"0"},"lean":{"githash":"x","version":"4.35.0"},"format":{"version":"3.1.0"}}}
{"str":{"pre":0,"str":"sorryAx"},"in":1}
{"str":{"pre":0,"str":"demo"},"in":2}
{"sort":0,"ie":0}
{"const":{"name":1,"us":[]},"ie":1}
{"axiom":{"name":1,"levelParams":[],"type":0,"isUnsafe":false}}
{"thm":{"name":2,"levelParams":[],"type":0,"value":1,"all":[2]}}
"""


def write_stub(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class ParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="export-replay-parse-")
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_clean_and_trust_axioms(self) -> None:
        clean = self.root / "clean.ndjson"
        trust = self.root / "trust.ndjson"
        clean.write_text(CLEAN_EXPORT, encoding="utf-8")
        trust.write_text(TRUST_EXPORT, encoding="utf-8")
        parsed = export_replay.parse_export(clean)
        self.assertEqual(parsed["theorems"], ["demo"])
        self.assertEqual(export_replay.axioms_of(parsed, "demo"), [])
        parsed = export_replay.parse_export(trust)
        self.assertEqual(export_replay.axioms_of(parsed, "demo"), ["sorryAx"])

    def test_rejects_non_export(self) -> None:
        bad = self.root / "bad.ndjson"
        bad.write_text("{}\n", encoding="utf-8")
        with self.assertRaises(export_replay.ExportError):
            export_replay.parse_export(bad)

    def test_classifiers(self) -> None:
        self.assertEqual(export_replay.classify_leanchecker(0, "Lean default kernel accepts the solution")[0], "OK")
        self.assertEqual(export_replay.classify_leanchecker(1, "Lean default kernel rejects the solution: x")[0], "REJECTED")
        self.assertEqual(export_replay.classify_leanchecker(
            1, "error: no default toolchain configured. run `elan default stable`")[0], "INCONCLUSIVE")
        self.assertEqual(export_replay.classify_leanchecker(None, "missing", missing_bin=True)[0], "INCONCLUSIVE")
        self.assertEqual(export_replay.classify_nanoda(0, "")[0], "OK")
        self.assertEqual(export_replay.classify_nanoda(1, "typechecker error")[0], "REJECTED")
        self.assertEqual(export_replay.classify_nanoda(2, "declined: arena")[0], "INCONCLUSIVE")
        self.assertEqual(export_replay.classify_nanoda(101, "panicked")[0], "INCONCLUSIVE")
        self.assertEqual(export_replay.classify_nanoda(None, "", missing_bin=True)[0], "INCONCLUSIVE")


def _lean_export_ready() -> bool:
    env = dict(os.environ)
    env["PATH"] = os.path.expanduser("~/.elan/bin") + os.pathsep + env.get("PATH", "")
    lake = subprocess.run(["bash", "-lc", "command -v lake && command -v leanchecker"],
                          capture_output=True, text=True, env=env)
    return lake.returncode == 0


@unittest.skipUnless(_lean_export_ready(), "Lean/lake/leanchecker not available")
class LiveExportTests(unittest.TestCase):
    """Replay real testdata exports when the Lean toolchain is installed."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.env = dict(os.environ)
        cls.env["PATH"] = os.path.expanduser("~/.elan/bin") + os.pathsep + cls.env.get("PATH", "")
        cls.tmp = tempfile.TemporaryDirectory(prefix="export-replay-live-")
        cls.root = Path(cls.tmp.name)
        for case in ("a", "h"):
            project = ROOT / "testdata" / case
            build = subprocess.run(["lake", "build"], cwd=project, env=cls.env,
                                   capture_output=True, text=True, timeout=600)
            if build.returncode != 0:
                raise unittest.SkipTest("lake build failed for testdata/%s: %s" % (case, build.stderr[-400:]))
            dest = cls.root / ("%s.ndjson" % case)
            export = subprocess.run(
                ["lake", "env", "leanexport", "MplusChain", "--", "LucasMplus.A_eig"],
                cwd=project, env=cls.env, capture_output=True, text=True, timeout=600,
            )
            if export.returncode != 0 or not export.stdout.strip():
                raise unittest.SkipTest("leanexport failed for testdata/%s" % case)
            dest.write_text(export.stdout, encoding="utf-8")
        cls.clean = cls.root / "a.ndjson"
        cls.trust = cls.root / "h.ndjson"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI), "--json", "--no-advisory", *args],
            capture_output=True, text=True, timeout=600, env=self.env, cwd=str(ROOT),
        )

    def test_live_clean_export_exit_0(self) -> None:
        proc = self.run_cli("--project", str(ROOT / "testdata" / "a"),
                            "--from-export", str(self.clean), "LucasMplus.A_eig")
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["results"][0]["status"], "CLEAN")
        self.assertEqual(report["kernel_replay"][0]["status"], "OK")

    def test_live_sorry_export_exit_1(self) -> None:
        proc = self.run_cli("--project", str(ROOT / "testdata" / "h"),
                            "--from-export", str(self.trust), "LucasMplus.A_eig")
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(report["results"][0]["extra_axioms"], ["sorryAx"])
        self.assertEqual(report["kernel_replay"][0]["status"], "OK")

    def test_live_paranoid_and_nanoda(self) -> None:
        proc = self.run_cli("--project", str(ROOT / "testdata" / "a"),
                            "--from-export", str(self.clean), "--paranoid", "--nanoda",
                            "LucasMplus.A_eig")
        report = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in report["kernel_replay"]}
        self.assertEqual(statuses["leanchecker"], "OK")
        self.assertEqual(statuses["leanchecker-paranoid"], "OK")
        self.assertEqual(statuses["nanoda_bin"], "OK")


class CliExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="export-replay-cli-")
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.export = self.root / "demo.ndjson"
        self.export.write_text(CLEAN_EXPORT, encoding="utf-8")
        self.lake_log = self.root / "lake-calls.log"
        write_stub(self.bin / "lake", '#!/bin/sh\necho "$@" >> "%s"\nexit 0\n' % self.lake_log)
        self.env = dict(os.environ)
        self.env["PATH"] = str(self.bin) + os.pathsep + "/usr/bin:/bin"
        self.env["ELAN_HOME"] = str(self.root / "no-elan")
        self.env["SD_CHECKER"] = "ok"
        self.env["SD_PARANOID"] = "ok"
        self.env["SD_NANODA"] = "ok"
        self._install_checkers()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _install_checkers(self) -> None:
        write_stub(self.bin / "leanchecker", """#!/usr/bin/env python3
import os, sys
mode = os.environ.get("SD_CHECKER", "ok")
if mode == "missing-file":
    sys.stderr.write("no such file\\n"); sys.exit(1)
if "--from-export" not in sys.argv:
    sys.stderr.write("usage: leanchecker --from-export FILE\\n"); sys.exit(1)
if mode == "reject":
    print("Lean default kernel rejects the solution: boom"); sys.exit(1)
if mode == "crash":
    sys.stderr.write("checker exploded\\n"); sys.exit(99)
print("Lean default kernel accepts the solution"); sys.exit(0)
""")
        write_stub(self.bin / "leanchecker-paranoid", """#!/usr/bin/env python3
import os, sys
mode = os.environ.get("SD_PARANOID", "ok")
if mode == "reject":
    print("Lean default kernel rejects the solution: paranoid"); sys.exit(1)
print("Lean default kernel accepts the solution"); sys.exit(0)
""")
        write_stub(self.bin / "nanoda_bin", """#!/usr/bin/env python3
import os, sys
mode = os.environ.get("SD_NANODA", "ok")
if mode == "reject":
    sys.stderr.write("typechecker error\\n"); sys.exit(1)
if mode == "decline":
    sys.stderr.write("declined: arena\\n"); sys.exit(2)
print("Checked 1 declarations with no typechecker errors"); sys.exit(0)
""")

    def run_cli(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI), "--json", "--no-advisory", *args],
            capture_output=True, text=True, timeout=60, env=env or self.env, cwd=str(self.root),
        )

    def report(self, proc: subprocess.CompletedProcess) -> dict:
        self.assertTrue(proc.stdout.strip(), proc.stderr)
        return json.loads(proc.stdout)

    def lake_calls(self) -> list[str]:
        return self.lake_log.read_text(encoding="utf-8").splitlines() if self.lake_log.exists() else []

    def test_from_export_clean_exit_0_without_lake(self) -> None:
        proc = self.run_cli("--from-export", str(self.export), "demo")
        report = self.report(proc)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(report["results"][0]["status"], "CLEAN")
        self.assertEqual(report["kernel_replay"][0]["status"], "OK")
        self.assertEqual(report["kernel_replay"][0]["mode"], "from-export")
        self.assertEqual(self.lake_calls(), [])

    def test_from_export_reads_axioms_from_the_file(self) -> None:
        trust = self.root / "trust.ndjson"
        trust.write_text(TRUST_EXPORT, encoding="utf-8")
        proc = self.run_cli("--from-export", str(trust), "demo")
        report = self.report(proc)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(report["results"][0]["status"], "TRUSTS")
        self.assertEqual(report["results"][0]["extra_axioms"], ["sorryAx"])
        self.assertEqual(self.lake_calls(), [])

    def test_from_export_all_theorems_when_no_decl_given(self) -> None:
        proc = self.run_cli("--from-export", str(self.export))
        report = self.report(proc)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual([r["decl"] for r in report["results"]], ["demo"])

    def test_rejected_export_exit_1(self) -> None:
        env = dict(self.env, SD_CHECKER="reject")
        proc = self.run_cli("--from-export", str(self.export), "demo", env=env)
        report = self.report(proc)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(report["kernel_replay"][0]["status"], "REJECTED")

    def test_elan_proxy_without_default_toolchain_is_not_a_reject(self) -> None:
        elan_bin = self.root / "elan-home" / "bin"
        elan_bin.mkdir(parents=True)
        write_stub(elan_bin / "leanchecker", """#!/bin/sh
echo "error: no default toolchain configured. run \\`elan default stable\\` to install & configure the latest Lean 4 stable release."
exit 1
""")
        env = dict(self.env)
        env["PATH"] = str(elan_bin) + os.pathsep + "/usr/bin:/bin"
        env["ELAN_HOME"] = str(self.root / "elan-home")
        proc = self.run_cli("--from-export", str(self.export), "demo", env=env)
        report = self.report(proc)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(report["kernel_replay"][0]["status"], "INCONCLUSIVE")

    def test_missing_leanchecker_is_inconclusive_exit_2(self) -> None:
        (self.bin / "leanchecker").unlink()
        proc = self.run_cli("--from-export", str(self.export), "demo")
        report = self.report(proc)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(report["kernel_replay"][0]["status"], "INCONCLUSIVE")

    def test_missing_export_exit_2(self) -> None:
        proc = self.run_cli("--from-export", str(self.root / "nope.ndjson"), "demo")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("export", self.report(proc)["error"])

    def test_invalid_export_exit_2(self) -> None:
        bad = self.root / "bad.ndjson"
        bad.write_text("{}\n", encoding="utf-8")
        proc = self.run_cli("--from-export", str(bad))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_paranoid_and_nanoda_clean_exit_0(self) -> None:
        proc = self.run_cli("--from-export", str(self.export), "--paranoid", "--nanoda", "demo")
        report = self.report(proc)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in report["kernel_replay"]}
        self.assertEqual(statuses, {"leanchecker": "OK", "leanchecker-paranoid": "OK", "nanoda_bin": "OK"})

    def test_paranoid_rejected_exit_1(self) -> None:
        env = dict(self.env, SD_PARANOID="reject")
        proc = self.run_cli("--from-export", str(self.export), "--paranoid", "demo", env=env)
        report = self.report(proc)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in report["kernel_replay"]}
        self.assertEqual(statuses["leanchecker-paranoid"], "REJECTED")

    def test_nanoda_rejected_exit_1(self) -> None:
        env = dict(self.env, SD_NANODA="reject")
        proc = self.run_cli("--from-export", str(self.export), "--nanoda", "demo", env=env)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in self.report(proc)["kernel_replay"]}
        self.assertEqual(statuses["nanoda_bin"], "REJECTED")

    def test_missing_paranoid_inconclusive_exit_2(self) -> None:
        (self.bin / "leanchecker-paranoid").unlink()
        proc = self.run_cli("--from-export", str(self.export), "--paranoid", "demo")
        report = self.report(proc)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in report["kernel_replay"]}
        self.assertEqual(statuses["leanchecker-paranoid"], "INCONCLUSIVE")

    def test_missing_nanoda_inconclusive_exit_2(self) -> None:
        (self.bin / "nanoda_bin").unlink()
        proc = self.run_cli("--from-export", str(self.export), "--nanoda", "demo")
        report = self.report(proc)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in report["kernel_replay"]}
        self.assertEqual(statuses["nanoda_bin"], "INCONCLUSIVE")

    def test_nanoda_decline_is_inconclusive_and_wins_over_reject(self) -> None:
        env = dict(self.env, SD_CHECKER="reject", SD_NANODA="decline")
        proc = self.run_cli("--from-export", str(self.export), "--nanoda", "demo", env=env)
        report = self.report(proc)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        statuses = {r["checker"]: r["status"] for r in report["kernel_replay"]}
        self.assertEqual(statuses["leanchecker"], "REJECTED")
        self.assertEqual(statuses["nanoda_bin"], "INCONCLUSIVE")

    def test_human_output_names_verdicts(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(CLI), "--no-advisory", "--from-export", str(self.export), "demo"],
            capture_output=True, text=True, timeout=60, env=self.env, cwd=str(self.root),
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("demo  CLEAN", proc.stdout)
        self.assertIn("leanchecker  OK", proc.stdout)

    def test_config_from_export_and_bools(self) -> None:
        cfg = self.root / "ok.toml"
        cfg.write_text(
            'from_export = %s\nparanoid = true\nnanoda = true\ndecls = ["demo"]\n' % json.dumps(str(self.export)),
            encoding="utf-8",
        )
        proc = self.run_cli("--config", str(cfg))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_unknown_config_key_and_wrong_bool_type_exit_2(self) -> None:
        for text in ('from_export = "x.ndjson"\nextra = true\n',
                     'from_export = "x.ndjson"\nparanoid = "yes"\n',
                     "from_export = 3\n",
                     "nanoda = 1\n"):
            cfg = self.root / "bad.toml"
            cfg.write_text(text, encoding="utf-8")
            proc = self.run_cli("--config", str(cfg))
            self.assertEqual(proc.returncode, 2, text + proc.stdout + proc.stderr)
            self.assertEqual(self.lake_calls(), [])

    def test_inconclusive_wins_over_trust(self) -> None:
        trust = self.root / "trust.ndjson"
        trust.write_text(TRUST_EXPORT, encoding="utf-8")
        (self.bin / "leanchecker").unlink()
        proc = self.run_cli("--from-export", str(trust), "demo")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        report = self.report(proc)
        self.assertEqual(report["results"][0]["status"], "TRUSTS")
        self.assertEqual(report["kernel_replay"][0]["status"], "INCONCLUSIVE")


if __name__ == "__main__":
    unittest.main()
