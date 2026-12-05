#!/usr/bin/env python3
"""Q2: seeded random operator mutation over the compiled core.

Every candidate site in src/c/core/*.c (NEON excluded: it is not compiled
here) is enumerated deterministically; a sample is drawn with the seed in
tools/mutation_seed.txt, which was committed before the tests it judges.
Each mutant is compiled into the C test harness through an include-path
overlay and classified:

  killed        the harness exits non-zero (a failed check or a sanitizer report)
  timeout       the harness hangs (counts as killed)
  survived      the harness still passes
  compile-fail  the mutant does not compile (not counted)
  identical     the object code is byte-identical to the original, e.g. the
                site is in a preprocessor branch not compiled here (not counted)

The kill suite is the C harness built with clang ASan + UBSan, so a mutant
that corrupts memory is killed even when no check looks at the result.

Survivors listed in tools/mutation_equivalents.json with a written
justification are treated as equivalent, capped at 10 % of viable mutants.
Each entry records its source line and stops counting when that line changes.

usage: mutate.py [--count 300] [--jobs 3] [--list]
"""
import argparse
import concurrent.futures
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
KILL_RATE = 0.80
EQUIVALENT_CAP = 0.10

SWAPS = {
    "==": "!=", "!=": "==", "<=": "<", ">=": ">", " < ": " <= ", " > ": " >= ",
    "&&": "||", "||": "&&", " + ": " - ", " - ": " + ", " & ": " | ", " | ": " & ",
    " ^ ": " & ", "<<": ">>", ">>": "<<", "++": "--", "--": "++",
    "+=": "-=", "-=": "+=", "|=": "&=", "&=": "|=",
}
# Longest alternatives first; tokens with no entry in SWAPS are consumed and skipped.
TOKEN = re.compile(
    r"<<=|>>=|\^=|->|\+\+|--|==|!=|<=|>=|&&|\|\||<<|>>|\+=|-=|\|=|&=| [<>] | [+\-&|^] "
    r"|(?<![\w.])\d+(?=[uUlL]*(?![\w.]))"
)
MASK = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//.*$|/\*.*?\*/')


def blank(m):
    return " " * len(m.group(0))


def sites(text):
    """All mutation sites in one C source: [(line_no, col, original, replacement)]."""
    out, in_block = [], False
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw
        if in_block:
            end = line.find("*/")
            if end < 0:
                continue
            line, in_block = " " * (end + 2) + line[end + 2:], False
        line = MASK.sub(blank, line)
        start = line.find("/*")
        if start >= 0:
            line, in_block = line[:start] + " " * (len(line) - start), True
        if line.lstrip().startswith("#"):
            continue
        for m in TOKEN.finditer(line):
            tok = m.group(0)
            if tok.isdigit():
                out.append((no, m.start(), tok, str(int(tok) + 1)))
            elif tok in SWAPS:
                out.append((no, m.start(), tok, SWAPS[tok]))
    return out


def apply(text, site):
    no, col, orig, repl = site
    lines = text.split("\n")
    line = lines[no - 1]
    assert line[col:col + len(orig)] == orig, (site, line)
    lines[no - 1] = line[:col] + repl + line[col + len(orig):]
    return "\n".join(lines)


class Config:
    """Where the sources and the kill suite live (overridable for self-tests)."""

    def __init__(self, root=ROOT, cc="clang"):
        self.root = pathlib.Path(root)
        self.cc = cc
        self.include = self.root / "src" / "c"
        self.test_main = self.root / "tests" / "c" / "test_main.c"
        self.work = self.root / "out" / "mut"
        self.flags = ["-std=gnu11", "-march=x86-64", "-O1", "-w", "-D_GNU_SOURCE",
                      "-DRBF_TESTING=1", f"-I{self.root / 'tests' / 'c'}",
                      "-isystem", str(self.include / "vendor"),
                      "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
        self.reference_objects = {}
        # The tests request impossible allocations on purpose and expect NULL back.
        self.env = dict(os.environ, ASAN_OPTIONS="allocator_may_return_null=1")

    def sources(self):
        core = self.include / "core"
        return sorted(p for p in core.glob("*.c")
                      if not p.name.endswith("_neon.c") and p.name != "core_unity.c")

    def all_sites(self):
        found = []
        for p in self.sources():
            rel = p.relative_to(self.include).as_posix()
            found += [(rel, *s) for s in sites(p.read_text())]
        return found


def mutant_id(m):
    rel, no, col, orig, repl = m
    return f"{rel}:{no}:{col}:{orig.strip()}->{repl.strip()}"


def compile_object(cfg, overlay, obj):
    return subprocess.run(
        [cfg.cc, *cfg.flags, f"-I{overlay}", f"-I{cfg.include}", "-c", str(cfg.test_main),
         "-o", str(obj)], capture_output=True, check=False).returncode == 0


def run_one(cfg, m, slot, timeout):
    """Build and run one mutant. Returns its classification."""
    rel, *site = m
    overlay = cfg.work / f"ov{slot}"
    for old in overlay.rglob("*.c"):
        old.unlink()
    target = overlay / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    binary, obj = cfg.work / f"m{slot}.bin", cfg.work / f"m{slot}.o"
    original = (cfg.include / rel).read_text()
    # Reference object: the unmutated file compiled through the same overlay
    # path, because sanitizer metadata embeds source paths in the object.
    key = (slot, rel)
    if key not in cfg.reference_objects:
        target.write_text(original)
        if not compile_object(cfg, overlay, obj):
            raise SystemExit(f"mutation: unmutated {rel} does not compile through the overlay")
        cfg.reference_objects[key] = obj.read_bytes()
    target.write_text(apply(original, tuple(site)))
    if not compile_object(cfg, overlay, obj):
        return "compile-fail"
    if obj.read_bytes() == cfg.reference_objects[key]:
        return "identical"
    subprocess.run([cfg.cc, *cfg.flags, str(obj), "-o", str(binary), "-lm", "-lpthread"],
                   check=True, capture_output=True)
    try:
        rc = subprocess.run([str(binary)], capture_output=True, timeout=timeout, cwd=cfg.work,
                            env=cfg.env, check=False).returncode
    except subprocess.TimeoutExpired:
        return "timeout"
    return "survived" if rc == 0 else "killed"


def baseline_seconds(cfg):
    """The unmutated harness must pass; its run time sets the timeout."""
    cfg.work.mkdir(parents=True, exist_ok=True)
    binary = cfg.work / "base.bin"
    subprocess.run([cfg.cc, *cfg.flags, f"-I{cfg.include}", str(cfg.test_main), "-o", str(binary),
                    "-lm", "-lpthread"], check=True, capture_output=True)
    t0 = time.monotonic()
    rc = subprocess.run([str(binary)], capture_output=True, cwd=cfg.work, env=cfg.env, check=False).returncode
    if rc != 0:
        raise SystemExit("mutation: the unmutated harness fails; fix the tests first")
    return time.monotonic() - t0


def run(cfg, mutants, jobs=3):
    timeout = max(10.0, 10 * baseline_seconds(cfg))
    # One overlay per worker slot: mutants sharing a slot run one after another.
    results = {}
    batches = [mutants[i::jobs] for i in range(jobs)]

    def run_batch(slot):
        return [(m, run_one(cfg, m, slot, timeout)) for m in batches[slot]]

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for batch in pool.map(run_batch, range(jobs)):
            for m, verdict in batch:
                results[mutant_id(m)] = verdict
    return results


def score(results, equivalents):
    """Summary dict; `rate` excludes compile failures and justified equivalents."""
    counts = {k: 0 for k in ("killed", "timeout", "survived", "compile-fail", "identical")}
    for v in results.values():
        counts[v] += 1
    survivors = sorted(k for k, v in results.items() if v == "survived")
    justified = [k for k in survivors if k in equivalents]
    viable = counts["killed"] + counts["timeout"] + counts["survived"]
    denom = viable - len(justified)
    return {
        **counts,
        "equivalent": len(justified),
        "unjustified_survivors": [k for k in survivors if k not in equivalents],
        "rate": (counts["killed"] + counts["timeout"]) / denom if denom else 0.0,
        "equivalent_share": len(justified) / viable if viable else 0.0,
    }


def load_equivalents(path):
    """({mutant id: reason}, [stale ids]). An entry counts only while the source line recorded
    with it is still the line at that place: an edit higher up in the file moves lines, and a
    justification must not pass to whatever mutant then lands on its old line and column."""
    live, stale = {}, []
    for key, entry in (json.loads(path.read_text()) if path.exists() else {}).items():
        rel, no = key.split(":")[:2]
        lines = (ROOT / "src" / "c" / rel).read_text().split("\n")
        if int(no) <= len(lines) and lines[int(no) - 1].strip() == entry["line"]:
            live[key] = entry["why"]
        else:
            stale.append(key)
    return live, stale


def verdict(summary):
    bad = []
    if summary["rate"] < KILL_RATE:
        bad.append(f"kill rate {summary['rate']:.3f} < {KILL_RATE}")
    if summary["equivalent_share"] > EQUIVALENT_CAP:
        bad.append(f"equivalent mutants {summary['equivalent_share']:.1%} > {EQUIVALENT_CAP:.0%} cap")
    return bad


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=300)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--list", action="store_true", help="print the sampled mutants and exit")
    a = ap.parse_args(argv[1:])
    cfg = Config()
    seed = int((ROOT / "tools" / "mutation_seed.txt").read_text().split()[0])
    everything = cfg.all_sites()
    sample = random.Random(seed).sample(everything, min(a.count, len(everything)))
    print(f"mutation: seed {seed}, {len(everything)} sites, sampling {len(sample)}")
    if a.list:
        for m in sample:
            print(mutant_id(m))
        return 0
    equivalents, stale = load_equivalents(ROOT / "tools" / "mutation_equivalents.json")
    for key in stale:
        print("STALE JUSTIFICATION (ignored, its source line has changed):", key)
    results = run(cfg, sample, a.jobs)
    summary = score(results, equivalents)
    (cfg.work / "report.json").write_text(json.dumps({"seed": seed, "results": results, "summary": summary}, indent=1))
    for k in summary["unjustified_survivors"]:
        print("SURVIVED:", k)
    print("mutation: killed {killed}, timeout {timeout}, survived {survived}, "
          "compile-fail {compile-fail}, identical {identical}, equivalent {equivalent}, "
          "kill rate {rate:.3f}".format(**summary))
    bad = verdict(summary)
    for b in bad:
        print("MUTATION GATE FAILED:", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
