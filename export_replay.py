#!/usr/bin/env python3
"""Export-first kernel replay helpers for sorry-detect.

Reads a Lean ndjson export, collects axiom dependencies without running the
project's Lean code, and classifies leanchecker / leanchecker-paranoid /
nanoda_bin results as OK, REJECTED, or INCONCLUSIVE.

Python 3.11+ standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

EXPORT_META_RE = re.compile(r'"meta"\s*:')
CHECKER_ACCEPT_RE = re.compile(
    r"accepts the solution|kernel accepts|Checked \d+ declarations with no typechecker errors",
    re.I,
)
CHECKER_REJECT_RE = re.compile(
    r"rejects the solution|typechecker error|declaration type mismatch|"
    r"\(kernel\)|while replaying declaration|Expr not found|unknown constant|"
    r"invalid export|uncaught exception",
    re.I,
)
NANODA_DECLINE_RE = re.compile(r"\bdeclined\b", re.I)
NANODA_CONFIG_RE = re.compile(
    r"configuration file|incompatible config|expects a path|run with `-h`",
    re.I,
)


class ExportError(Exception):
    pass


def _name_str(names, idx):
    if idx not in names:
        raise ExportError("export uses undefined name index %s" % idx)
    return names[idx]


def _bind_name(names, obj):
    idx = obj["in"]
    if idx in names:
        raise ExportError("duplicate name index %s" % idx)
    if "str" in obj:
        pre, piece = obj["str"]["pre"], obj["str"]["str"]
        names[idx] = piece if pre == 0 else _name_str(names, pre) + "." + piece
    elif "num" in obj:
        pre, piece = obj["num"]["pre"], obj["num"]["i"]
        names[idx] = str(piece) if pre == 0 else _name_str(names, pre) + "." + str(piece)
    else:
        raise ExportError("name record missing str/num")


def _expr_children_and_consts(obj):
    children, consts = [], []
    if "bvar" in obj or "sort" in obj or "natVal" in obj or "strVal" in obj:
        return children, consts
    if "const" in obj:
        consts.append(obj["const"]["name"])
        return children, consts
    if "app" in obj:
        children.extend([obj["app"]["fn"], obj["app"]["arg"]])
    elif "lam" in obj:
        children.extend([obj["lam"]["type"], obj["lam"]["body"]])
    elif "forallE" in obj:
        children.extend([obj["forallE"]["type"], obj["forallE"]["body"]])
    elif "letE" in obj:
        children.extend([obj["letE"]["type"], obj["letE"]["value"], obj["letE"]["body"]])
    elif "proj" in obj:
        children.append(obj["proj"]["struct"])
        consts.append(obj["proj"]["typeName"])
    elif "mdata" in obj:
        children.append(obj["mdata"]["expr"])
    else:
        raise ExportError("unrecognised expression record")
    return children, consts


def parse_export(path):
    """Parse a Lean ndjson export.

    Returns dict with keys: meta, decls (name -> record), theorems (names).
    Each decl record has kind, type, value, and used (direct constant names).
    """
    path = Path(path)
    if not path.is_file():
        raise ExportError("export file not found: %s" % path)
    names = {0: ""}
    exprs = {}
    decls = {}
    meta = None
    saw_decl = False
    try:
        with path.open(encoding="utf-8") as fh:
            for ln, raw in enumerate(fh, 1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError as exc:
                    raise ExportError("export line %d is not JSON: %s" % (ln, exc))
                if not isinstance(obj, dict):
                    raise ExportError("export line %d is not a JSON object" % ln)
                if meta is None:
                    if "meta" not in obj or not isinstance(obj["meta"], dict):
                        raise ExportError("export must start with a meta header")
                    meta = obj["meta"]
                    continue
                if "in" in obj:
                    _bind_name(names, obj)
                    continue
                if "il" in obj:
                    continue
                if "ie" in obj:
                    idx = obj["ie"]
                    if idx in exprs:
                        raise ExportError("duplicate expression index %s" % idx)
                    children, consts = _expr_children_and_consts(obj)
                    exprs[idx] = (children, consts)
                    continue
                kind = None
                payload = None
                for key in ("axiom", "def", "thm", "opaque", "quot"):
                    if key in obj:
                        kind, payload = key, obj[key]
                        break
                if kind is not None:
                    if not isinstance(payload, dict) or "name" not in payload:
                        raise ExportError("export line %d has a malformed %s" % (ln, kind))
                    name = _name_str(names, payload["name"])
                    rec = {
                        "kind": kind,
                        "name": name,
                        "type": payload.get("type"),
                        "value": payload.get("value"),
                    }
                    decls[name] = rec
                    saw_decl = True
                    continue
                if "inductive" in obj:
                    payload = obj["inductive"]
                    if not isinstance(payload, dict):
                        raise ExportError("export line %d has a malformed inductive" % ln)
                    for group in ("types", "ctors", "recs"):
                        for item in payload.get(group) or []:
                            if not isinstance(item, dict) or "name" not in item:
                                raise ExportError("export line %d has a malformed inductive %s" % (ln, group))
                            name = _name_str(names, item["name"])
                            decls[name] = {
                                "kind": "inductive",
                                "name": name,
                                "type": item.get("type"),
                                "value": None,
                                "rules": [r.get("rhs") for r in item.get("rules") or [] if isinstance(r, dict)],
                            }
                            saw_decl = True
                    continue
                raise ExportError("export line %d is not a recognised export record" % ln)
    except OSError as exc:
        raise ExportError("cannot read export %s: %s" % (path, exc))
    if meta is None:
        raise ExportError("export is empty or missing a meta header")
    if not saw_decl:
        raise ExportError("export contains no declarations")

    def consts_of(expr_idx, seen):
        if expr_idx is None:
            return set()
        if expr_idx not in exprs:
            raise ExportError("export uses undefined expression index %s" % expr_idx)
        if expr_idx in seen:
            return set()
        seen.add(expr_idx)
        children, const_ids = exprs[expr_idx]
        out = {_name_str(names, n) for n in const_ids}
        for child in children:
            out |= consts_of(child, seen)
        return out

    for rec in decls.values():
        used = set()
        used |= consts_of(rec.get("type"), set())
        used |= consts_of(rec.get("value"), set())
        for rhs in rec.get("rules") or []:
            used |= consts_of(rhs, set())
        rec["used"] = used

    theorems = [name for name, rec in decls.items() if rec["kind"] == "thm"]
    return {"meta": meta, "decls": decls, "theorems": theorems, "path": str(path)}


def axioms_of(parsed, decl_name):
    """Axioms transitively used by decl_name, matching `#print axioms`."""
    decls = parsed["decls"]
    if decl_name not in decls:
        raise ExportError("declaration not found in export: %s" % decl_name)
    axioms = []
    seen = set()
    stack = [decl_name]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        rec = decls.get(name)
        if rec is None:
            continue
        if rec["kind"] == "axiom":
            axioms.append(name)
            continue
        for used in rec.get("used") or ():
            if used not in seen:
                stack.append(used)
    return axioms


def _is_elan_proxy(path):
    """True for elan shims in ~/.elan/bin, which fail when no default toolchain is set."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        resolved = Path(path)
    elan_home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan"))
    try:
        resolved.relative_to((elan_home / "bin").resolve())
        return True
    except (OSError, ValueError):
        return False


def find_toolchain_bin(name, project=None):
    """Locate a Lean checker binary without running Lake in an untrusted project.

    Prefer a real toolchain binary over an elan proxy. CI installs elan with
    `--default-toolchain none`, so `~/.elan/bin/leanchecker` exits 1 with
    "no default toolchain configured" even after Lake has installed the
    project's toolchain.
    """
    toolchain = None
    if project:
        tc = Path(project) / "lean-toolchain"
        if tc.is_file():
            try:
                toolchain = tc.read_text(encoding="utf-8").strip()
            except OSError:
                toolchain = None
    candidates = []
    elan_home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan"))
    toolchains = elan_home / "toolchains"
    if toolchain:
        slug = toolchain.replace("/", "--").replace(":", "---")
        candidates.append(toolchains / slug / "bin" / name)
    default = elan_home / "settings.toml"
    if default.is_file():
        try:
            text = default.read_text(encoding="utf-8")
        except OSError:
            text = ""
        m = re.search(r'default_toolchain\s*=\s*"([^"]+)"', text)
        if m:
            slug = m.group(1).replace("/", "--").replace(":", "---")
            candidates.append(toolchains / slug / "bin" / name)
    if toolchains.is_dir():
        for child in sorted(toolchains.iterdir()):
            candidates.append(child / "bin" / name)
    seen = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        cand = Path(directory) / name
        if cand.is_file() and os.access(cand, os.X_OK) and not _is_elan_proxy(cand):
            return str(cand)
    return None


def classify_leanchecker(rc, text, missing_bin=False):
    text = (text or "").strip()
    first = " | ".join(text.splitlines()[:4])[:400]
    if missing_bin:
        return "INCONCLUSIVE", "checker binary not found: " + first
    if rc is None:
        return "INCONCLUSIVE", first or "checker did not run"
    if rc < 0:
        return "INCONCLUSIVE", "checker killed by signal %d: %s" % (-rc, first)
    if rc == 0:
        return "OK", first
    if re.search(r"usage:\s*leanchecker", text, re.I) or "Exactly one export file expected" in text:
        return "INCONCLUSIVE", "checker usage error (not a pass): " + first
    if "no default toolchain configured" in text or "elan default" in text:
        return "INCONCLUSIVE", "elan could not select a toolchain (not a pass): " + first
    if CHECKER_REJECT_RE.search(text) or rc == 1:
        return "REJECTED", first or ("checker exited %d" % rc)
    return "INCONCLUSIVE", "checker exited %d without a verdict: %s" % (rc, first)


def classify_nanoda(rc, text, missing_bin=False):
    text = (text or "").strip()
    first = " | ".join(text.splitlines()[:4])[:400]
    if missing_bin:
        return "INCONCLUSIVE", "nanoda_bin not found"
    if rc is None:
        return "INCONCLUSIVE", first or "nanoda_bin did not run"
    if rc < 0:
        return "INCONCLUSIVE", "nanoda_bin killed by signal %d: %s" % (-rc, first)
    if rc == 0:
        return "OK", first
    if rc == 2 or NANODA_DECLINE_RE.search(text):
        return "INCONCLUSIVE", "nanoda_bin declined (not a pass): " + first
    if rc == 101:
        return "INCONCLUSIVE", "nanoda_bin panicked (not a pass): " + first
    if NANODA_CONFIG_RE.search(text):
        return "INCONCLUSIVE", "nanoda_bin could not run: " + first
    if rc == 1:
        return "REJECTED", first or "nanoda_bin rejected the export"
    return "INCONCLUSIVE", "nanoda_bin exited %d without a verdict: %s" % (rc, first)


def nanoda_config(export_path):
    return {
        "export_file_path": str(export_path),
        "use_stdin": False,
        "unpermitted_axiom_hard_error": False,
        "unsafe_permit_all_axioms": True,
        "nat_extension": True,
        "string_extension": True,
        "print_success_message": False,
    }


def looks_like_export(path):
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    return bool(EXPORT_META_RE.search(line))
    except OSError:
        return False
    return False
