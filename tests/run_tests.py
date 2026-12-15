#!/usr/bin/env python3
"""Tests for sorry-detect. Needs lake on PATH. Run: python3 tests/run_tests.py
Runs on the scratch copies in testdata/ (a,h,l,m,p,v)."""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(ROOT, "sorry-detect")
os.environ["PATH"] = os.path.expanduser("~/.elan/bin") + os.pathsep + os.environ["PATH"]


def run(args):
    p = subprocess.run([sys.executable, CLI, "--json"] + args, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True, timeout=1800)
    try:
        j = json.loads(p.stdout)
    except ValueError:
        j = {}
    return p.returncode, j


fails = []
table = []


def check(name, cond, detail):
    table.append((name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


D = "LucasMplus.A_eig"
M = ["--module", "MplusChain"]
# (folder, expected exit, expected status, predicate on extra axioms)
cases = [
    ("a", 0, "CLEAN", lambda x: x == []),
    ("h", 1, "TRUSTS", lambda x: x == ["sorryAx"]),
    ("l", 1, "TRUSTS", lambda x: len(x) == 1 and "._native.native_decide.ax_" in x[0]),
    ("m", 1, "TRUSTS", lambda x: x == ["LucasMplus.trust_A_eig"]),
    ("p", 1, "TRUSTS", lambda x: x == ["sorryAx"]),
    ("v", 1, "TRUSTS", lambda x: x == ["sorryAx"]),
]
for f, code, status, pred in cases:
    rc, j = run(["--project", os.path.join(ROOT, "testdata", f)] + M + [D])
    r = (j.get("results") or [{}])[0]
    ok = rc == code and r.get("status") == status and pred(r.get("extra_axioms", ["?"]))
    check("blind/%s A_eig" % f, ok, "exit %d, %s, extra=%s" % (rc, r.get("status"), r.get("extra_axioms")))

A = os.path.join(ROOT, "testdata", "a")
H = os.path.join(ROOT, "testdata", "h")
M_ = os.path.join(ROOT, "testdata", "m")

rc, j = run(["--project", A] + M + ["LucasMplus.does_not_exist"])
check("unknown decl -> exit 2", rc == 2 and j.get("results", [{}])[0].get("status") == "ERROR", "exit %d" % rc)

rc, j = run(["--project", A] + M + [D, "LucasMplus.does_not_exist"])
check("one good + one unknown -> exit 2", rc == 2, "exit %d" % rc)

rc, j = run(["--project", A, "--module", "NoSuchModule", D])
check("unknown module -> exit 2", rc == 2, "exit %d" % rc)

rc, j = run(["--project", os.path.join(ROOT, "testdata", "nope"), D])
check("missing project dir -> exit 2", rc == 2, "exit %d" % rc)

rc, j = run(["--project", A, "--all-theorems", "MplusChain"])
names = sorted(r["decl"] for r in j.get("results", []))
check("--all-theorems on a -> exit 0, 5 theorems", rc == 0 and len(names) == 5 and D in names,
      "exit %d, %d theorems" % (rc, len(names)))

rc, j = run(["--project", H, "--all-theorems", "MplusChain"])
st = {r["decl"]: r["status"] for r in j.get("results", [])}
check("--all-theorems on h -> exit 1, only A_eig TRUSTS",
      rc == 1 and st.get(D) == "TRUSTS" and sum(v == "TRUSTS" for v in st.values()) == 1,
      "exit %d, %s" % (rc, sorted(k for k, v in st.items() if v == "TRUSTS")))

rc, j = run(["--project", M_] + M + ["--allow", "LucasMplus.trust_A_eig", D])
check("--allow of a user axiom -> exit 0", rc == 0, "exit %d" % rc)

rc, j = run(["--project", H] + M + ["--allow", "sorryAx", D])
check("--allow sorryAx refused -> exit 2", rc == 2, "exit %d" % rc)

rc, j = run(["--project", H] + M + ["--no-advisory", D])
check("--no-advisory omits scan", rc == 1 and j.get("advisory_scan") is None, "exit %d" % rc)

rc, j = run(["--config", os.path.join(ROOT, "sorry-detect.toml")])
check("sorry-detect.toml example -> exit 0", rc == 0, "exit %d (cwd-relative paths)" % rc)

w = max(len(t[0]) for t in table)
for n, s, d in table:
    print("%-*s  %s  %s" % (w, n, s, d))
print("\n%d/%d passed" % (len(table) - len(fails), len(table)))
sys.exit(1 if fails else 0)
