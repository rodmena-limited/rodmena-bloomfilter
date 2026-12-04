#!/usr/bin/env python3
"""Q1: coverage gate from gcov's JSON output (no lcov/gcovr needed).

usage: coverage_report.py [--core-line 95] [--core-branch 85] [--ext-line 90] GCDA...

Counts from several .gcda files are merged per source line, so the C unit
tests and the Python suite both contribute. Vendored, generated and NEON
sources are excluded by name.
"""
import argparse
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXCLUDE = ("/vendor/", "/gen/", "_neon.c")


def group_of(path):
    p = str(path).replace("\\", "/")
    if any(x in p for x in EXCLUDE):
        return None
    if "src/c/core/" in p:
        return "core"
    if "src/c/ext/" in p:
        return "ext"
    return None


def run_gcov(gcda):
    """gcov JSON documents for one .gcda (gcc >= 9)."""
    gcda = pathlib.Path(gcda).resolve()
    out = subprocess.run(
        ["gcov", "-b", "--json-format", "--stdout", "-o", str(gcda.parent), str(gcda)],
        capture_output=True, text=True, cwd=ROOT, check=True,
    ).stdout
    docs, dec, i = [], json.JSONDecoder(), 0
    while i < len(out):
        while i < len(out) and out[i].isspace():
            i += 1
        if i >= len(out):
            break
        doc, i = dec.raw_decode(out, i)
        docs.append(doc)
    return docs


def aggregate(docs):
    """Merge gcov documents into {file: {"lines": {n: count}, "branches": {(n, i): count}}}."""
    agg = {}
    for doc in docs:
        for f in doc.get("files", []):
            if group_of(f["file"]) is None:
                continue
            name = f["file"][f["file"].index("src/c/"):]
            entry = agg.setdefault(name, {"lines": {}, "branches": {}})
            for ln in f.get("lines", []):
                n = ln["line_number"]
                entry["lines"][n] = entry["lines"].get(n, 0) + ln["count"]
                for i, br in enumerate(ln.get("branches", [])):
                    entry["branches"][(n, i)] = entry["branches"].get((n, i), 0) + br["count"]
    return agg


def pct(hit, total):
    return 100.0 if total == 0 else 100.0 * hit / total


def summarise(agg):
    """Per-group totals: {"core": {"line": %, "branch": %, ...}, "ext": {...}}."""
    out = {}
    for name, entry in agg.items():
        g = out.setdefault(
            group_of(name), {"lines": 0, "lines_hit": 0, "branches": 0, "branches_hit": 0}
        )
        g["lines"] += len(entry["lines"])
        g["lines_hit"] += sum(1 for c in entry["lines"].values() if c > 0)
        g["branches"] += len(entry["branches"])
        g["branches_hit"] += sum(1 for c in entry["branches"].values() if c > 0)
    for g in out.values():
        g["line"] = pct(g["lines_hit"], g["lines"])
        g["branch"] = pct(g["branches_hit"], g["branches"])
    return out


def failures(summary, core_line, core_branch, ext_line):
    """Human-readable threshold violations; an absent group is a violation too."""
    bad = []
    checks = (("core", "line", core_line), ("core", "branch", core_branch), ("ext", "line", ext_line))
    for group, key, need in checks:
        if group not in summary:
            bad.append(f"{group}: no coverage data at all")
        elif summary[group][key] < need:
            bad.append(f"{group} {key} coverage {summary[group][key]:.1f}% < {need}%")
    return bad


def uncovered(agg):
    return {name: sorted(n for n, c in e["lines"].items() if c == 0) for name, e in agg.items()}


def reset(dirs):
    """Delete stale gcov data files (*.gcda only) under the given directories."""
    n = 0
    for d in dirs:
        for f in pathlib.Path(d).rglob("*.gcda"):
            f.unlink()
            n += 1
    return n


def main(argv):
    if len(argv) > 1 and argv[1] == "--reset":
        print(f"coverage: removed {reset(argv[2:])} stale .gcda file(s)")
        return 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--core-line", type=float, default=95.0)
    ap.add_argument("--core-branch", type=float, default=85.0)
    ap.add_argument("--ext-line", type=float, default=90.0)
    ap.add_argument("gcda", nargs="+")
    a = ap.parse_args(argv[1:])
    docs = []
    for g in a.gcda:
        docs += run_gcov(g)
    agg = aggregate(docs)
    missing = uncovered(agg)
    for name in sorted(agg):
        e = agg[name]
        hit = sum(1 for c in e["lines"].values() if c > 0)
        bhit = sum(1 for c in e["branches"].values() if c > 0)
        tail = f"  uncovered: {missing[name][:12]}" if missing[name] else ""
        print(f"{name:34s} lines {hit:4d}/{len(e['lines']):4d} ({pct(hit, len(e['lines'])):5.1f}%)  "
              f"branches {bhit:4d}/{len(e['branches']):4d} ({pct(bhit, len(e['branches'])):5.1f}%){tail}")
    summary = summarise(agg)
    for g in sorted(summary):
        s = summary[g]
        print(f"TOTAL {g:5s} line {s['line']:.1f}%  branch {s['branch']:.1f}%")
    bad = failures(summary, a.core_line, a.core_branch, a.ext_line)
    for b in bad:
        print("COVERAGE GATE FAILED:", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
