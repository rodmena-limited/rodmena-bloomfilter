#!/usr/bin/env python3
"""The performance gate (SPEC F1-F3): paired comparisons with their three outcomes.

usage: gate.py rivals [--out FILE] [--reps N] [--only RIVAL]
       gate.py large [--out FILE] [--reps N] [--mib 256]
       gate.py instructions [--out FILE] [--reps N]
       gate.py check-instructions BASELINE CURRENT

rivals        F1. Every must-win row of bench/scenarios.py: a pass of ours and a pass of the rival
              are measured one after the other (who goes first alternates), 15 times; the ratio
              rival / ours of cycles per key is taken pair by pair. WIN if the 95 % interval of
              the mean ratio lies above 1, LOSS if below, otherwise INCONCLUSIVE.
large         F2. Hits with contains_fixed on a pre-faulted BlockedBloomFilter and BloomFilter of
              at least --mib MiB each, paired the same way; the ratio Blocked / Classic is held
              against 0.75.
instructions  F3. Instructions per key of our own rows, rivals or not, for a baseline file.
check-...     Compares two such files row by row: within 2 %, or the row is listed.

Counters are user-space cycles and instructions of this thread on one pinned CPU, in chunks; a
chunk during which the thread was preempted is dropped (bench/perfcount.py). Run it with the
interpreter that has the wheel under test and the rivals installed, on a quiet machine.
"""
import argparse
import array
import datetime
import gc
import importlib.metadata
import json
import pathlib
import platform
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import perfcount
import rivals
import scenarios

LARGE_CHUNK = 4_000                            # keys per measured call on the large filters: about a millisecond
LARGE_KEYS = 2_000_000                         # keys tested per pass


def built_with(module_file):
    """The compiler the extension says it was built with (the .comment section of its shared object)."""
    objects = sorted(pathlib.Path(module_file).parent.glob("_ext*.so"))
    done = subprocess.run(["readelf", "-p", ".comment", str(objects[0])], capture_output=True, text=True, check=False)
    found = sorted({line.split("]", 1)[1].strip() for line in done.stdout.splitlines() if "]" in line})
    return "; ".join(found) or "unknown"


def where(module_file):
    """The measured module's path from site-packages or from the source tree on. That tells an installed
    wheel from the tree, and the directories of the machine stay out of a result that is published."""
    parts = pathlib.Path(module_file).parts
    for anchor in ("site-packages", "src"):
        if anchor in parts:
            return "/".join(parts[len(parts) - 1 - parts[::-1].index(anchor):])
    return parts[-1]


def environment(cpu):
    model = next((line.split(":", 1)[1].strip() for line in pathlib.Path("/proc/cpuinfo").read_text().splitlines()
                  if line.startswith("model name")), "unknown")
    import rodmena_bloomfilter
    return {"date": datetime.date.today().isoformat(), "python": platform.python_version(),
            "python_compiler": platform.python_compiler(), "cpu_model": model, "pinned_cpu": cpu,
            "load_average": pathlib.Path("/proc/loadavg").read_text().split()[:3],
            "rodmena_bloomfilter": importlib.metadata.version("rodmena-bloomfilter"),
            "module_file": where(rodmena_bloomfilter.__file__), "simd": rodmena_bloomfilter._ext.build_info()["simd"],
            "built_with": built_with(rodmena_bloomfilter.__file__)}


def one_pass(counters, adapter, kind, op, filled):
    """A measured pass of one library: perfcount.Pass over CAPACITY fresh keys in chunks."""
    n, size = scenarios.CAPACITY, scenarios.CHUNK
    if op in ("add", "update"):
        target, keys = adapter.make(n, scenarios.FPR), scenarios.make_keys(kind, 0, n)
        fn = adapter.adder(target, kind) if op == "add" else adapter.updater(target, kind)
    else:
        keys = scenarios.make_keys(kind, 0 if op == "hit" else n, n)
        fn = adapter.tester(filled, kind)
    return perfcount.measure_chunks(counters, fn, [keys[i:i + size] for i in range(0, n, size)])


def usable(a_pass):
    return a_pass.clean_keys >= a_pass.total_keys // 2


def per_key(a_pass):
    return a_pass.cycles / a_pass.clean_keys


def paired_row(counters, rival, kind, op, reps):
    """One must-win row, or None if the rival does not support it."""
    ours = rivals.OURS
    if kind not in rival.kinds:
        return None
    filled = {}
    for adapter in (ours, rival):
        filled[adapter.name] = adapter.make(scenarios.CAPACITY, scenarios.FPR)
        adapter.adder(filled[adapter.name], kind)(scenarios.make_keys(kind, 0, scenarios.CAPACITY))
    if op == "update" and rival.updater(filled[rival.name], kind) is None:
        return None
    ratios, mine, theirs = [], [], []
    for rep in range(reps):
        order = (ours, rival) if rep % 2 == 0 else (rival, ours)       # neither side always runs on a warmer cache
        passes = {adapter.name: one_pass(counters, adapter, kind, op, filled[adapter.name]) for adapter in order}
        a, b = passes[ours.name], passes[rival.name]
        if usable(a) and usable(b):
            ratios.append(per_key(b) / per_key(a))
            mine.append(a)
            theirs.append(b)
    row = {"rival": rival.name, "kind": kind, "op": op, "reps": reps, "pairs": len(ratios),
           "verdict": perfcount.verdict(ratios),
           "bits_per_key": {adapter.name: None if adapter.bits(filled[adapter.name]) is None
                            else round(adapter.bits(filled[adapter.name]) / scenarios.CAPACITY, 3)
                            for adapter in (ours, rival)}}
    if ratios:
        row["ours_cycles_per_key"] = round(min(map(per_key, mine)), 2)
        row["rival_cycles_per_key"] = round(min(map(per_key, theirs)), 2)
        row["ours_instructions_per_key"] = round(min(p.instructions / p.clean_keys for p in mine), 2)
    if len(ratios) >= 2:
        mean, low, high = perfcount.ratio_interval(ratios)
        row.update(ratio=round(mean, 3), ratio_low=round(low, 3), ratio_high=round(high, 3))
    return row


def run_rivals(a, counters, report):
    for name in scenarios.RIVALS:
        rival = rivals.ADAPTERS[name]
        if a.only and a.only != name:
            continue
        if not rival.available():
            report["not_run"].append(f"{name}: not installed")
            continue
        for kind in scenarios.KEY_KINDS:
            for op in scenarios.OPERATIONS:
                row = paired_row(counters, rival, kind, op, a.reps)
                if row is None:
                    report["not_run"].append(f"{name}/{kind}/{op}: not supported by the library")
                    continue
                report["rows"].append(row)
                print("{verdict:12s} {rival:20s} {kind:5s} {op:6s} ".format(**row)
                      + "ratio {:6.2f} [{:5.2f}, {:5.2f}]  pairs {}/{}".format(
                          row.get("ratio", float("nan")), row.get("ratio_low", float("nan")),
                          row.get("ratio_high", float("nan")), row["pairs"], row["reps"]), flush=True)
    verdicts = [row["verdict"] for row in report["rows"]]
    report["summary"] = {v: verdicts.count(v) for v in ("WIN", "INCONCLUSIVE", "LOSS")}
    print("F1:", report["summary"], "- not run:", len(report["not_run"]))
    return 1 if report["summary"]["LOSS"] else 0


def keys_of(start, count):
    return array.array("q", range(start, start + count)).tobytes()


def run_large(a, counters, report):
    import rodmena_bloomfilter as rb
    capacity = int(a.mib * 2**20 * 8 / 9.6) + 1            # 9.6 bits per key at 1 %: both filters come out above --mib
    filters = {"classic": rb.BloomFilter(capacity, 0.01), "blocked": rb.BlockedBloomFilter(capacity, 0.01)}
    for name, f in filters.items():
        if f.size_in_bytes < a.mib * 2**20:
            raise SystemExit(f"{name}: {f.size_in_bytes} bytes is less than {a.mib} MiB")
        for start in range(0, 40_000_000, 1_000_000):      # 40 M keys: every page of either filter is touched
            f.add_fixed(keys_of(start, 1_000_000), 8, domain="int")
    chunks = [keys_of(start, LARGE_CHUNK) for start in range(0, LARGE_KEYS, LARGE_CHUNK)]
    ratios, cycles = [], {"classic": [], "blocked": []}
    for rep in range(a.reps):
        order = ("classic", "blocked") if rep % 2 == 0 else ("blocked", "classic")
        passes = {}
        for name in order:
            f = filters[name]
            p = perfcount.measure_chunks(counters, lambda chunk, f=f: f.count_fixed(chunk, 8, domain="int"),
                                         [memoryview(c) for c in chunks])
            if sum(p.results) != LARGE_KEYS:
                raise SystemExit(f"{name}: {sum(p.results)} hits for {LARGE_KEYS} keys that were added")
            # measure_chunks counts the length of a chunk: here that is bytes, eight to a key
            passes[name] = perfcount.Pass(p.cycles, p.instructions, p.clean_keys // 8, p.total_keys // 8, p.results)
        if usable(passes["classic"]) and usable(passes["blocked"]):
            ratios.append(per_key(passes["blocked"]) / per_key(passes["classic"]))
            for name in order:
                cycles[name].append(per_key(passes[name]))
    row = {"reps": a.reps, "pairs": len(ratios), "limit": 0.75,
           "mib": {name: round(f.size_in_bytes / 2**20, 1) for name, f in filters.items()}}
    outcome = "INCONCLUSIVE"
    if len(ratios) >= perfcount.MIN_PAIRS:
        mean, low, high = perfcount.ratio_interval(ratios)
        outcome = "WIN" if high <= 0.75 else "LOSS" if low > 0.75 else "INCONCLUSIVE"
        row.update(ratio=round(mean, 3), ratio_low=round(low, 3), ratio_high=round(high, 3),
                   classic_cycles_per_key=round(min(cycles["classic"]), 2),
                   blocked_cycles_per_key=round(min(cycles["blocked"]), 2))
    row["verdict"] = outcome
    report["rows"].append(row)
    print(f"F2: {outcome}: Blocked / Classic = {row.get('ratio')} [{row.get('ratio_low')}, {row.get('ratio_high')}] "
          f"against 0.75; {row['pairs']}/{a.reps} pairs; {row['mib']} MiB")
    return 1 if outcome == "LOSS" else 0


def own_rows():
    """(name, make a filter, per-pass callable(filter, chunk index) -> None, keys per chunk): our rows for F3."""
    import rodmena_bloomfilter as rb
    n, size = scenarios.CAPACITY, scenarios.CHUNK
    rows = []
    for kind in scenarios.KEY_KINDS:
        keys = scenarios.make_keys(kind, 0, n)
        chunks = [keys[i:i + size] for i in range(0, n, size)]
        classic = lambda: rb.BloomFilter(n, 0.01)                          # noqa: E731
        rows.append((f"classic/{kind}/add", classic, lambda f, c: rivals.loop_call(f.add, c), chunks))
        rows.append((f"classic/{kind}/update", classic, lambda f, c: f.update(c), chunks))
    fixed = [keys_of(i, size) for i in range(0, n, size)]
    for name, make in (("classic", lambda: rb.BloomFilter(n, 0.01)),
                       ("blocked", lambda: rb.BlockedBloomFilter(n, 0.01)),
                       ("counting", lambda: rb.CountingBloomFilter(n, 0.01)),
                       ("scalable", lambda: rb.ScalableBloomFilter(n // 16, 0.01)),
                       ("concurrent", lambda: rb.BloomFilter(n, 0.01, concurrent=True))):
        rows.append((f"{name}/fixed/add", make, lambda f, c: f.add_fixed(c, 8, domain="int"), fixed))
        rows.append((f"{name}/fixed/add+hit", make,
                     lambda f, c: (f.add_fixed(c, 8, domain="int"), f.count_fixed(c, 8, domain="int")), fixed))
    return rows


def run_instructions(a, counters, report):
    for name, make, fn, chunks in own_rows():
        best = None
        for _ in range(a.reps):
            f = make()
            p = perfcount.measure_chunks(counters, lambda chunk, f=f, fn=fn: fn(f, chunk), chunks)
            if usable(p):
                keys = p.clean_keys if isinstance(chunks[0], list) else p.clean_keys // 8   # a buffer: 8 bytes a key
                best = p.instructions / keys if best is None else min(best, p.instructions / keys)
        report["rows"].append({"row": name, "instructions_per_key": None if best is None else round(best, 2)})
        print(f"{name:28s} {best if best is None else round(best, 2)} instructions per key", flush=True)
    return 0


def check_instructions(baseline_path, current_path):
    baseline, current = (json.loads(pathlib.Path(p).read_text()) for p in (baseline_path, current_path))
    pinned = ("python", "built_with")
    if any(baseline["environment"][k] != current["environment"][k] for k in pinned):
        print("F3: NOT COMPARABLE - the baseline is for", {k: baseline["environment"][k] for k in pinned})
        return 2
    was = {row["row"]: row["instructions_per_key"] for row in baseline["rows"]}
    moved = []
    for row in current["rows"]:
        old, new = was.get(row["row"]), row["instructions_per_key"]
        if old is None or new is None or abs(new / old - 1) > 0.02:
            moved.append((row["row"], old, new))
    for name, old, new in moved:
        print(f"F3: {name}: {old} -> {new}")
    print(f"F3: {len(current['rows']) - len(moved)} of {len(current['rows'])} rows within 2 % of the baseline")
    return 1 if moved else 0


def main(argv):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("rivals", "large", "instructions"):
        p = sub.add_parser(name)
        p.add_argument("--out")
        p.add_argument("--reps", type=int, default=scenarios.REPETITIONS)
        if name == "rivals":
            p.add_argument("--only")
        if name == "large":
            p.add_argument("--mib", type=int, default=256)
    p = sub.add_parser("check-instructions")
    p.add_argument("baseline")
    p.add_argument("current")
    a = ap.parse_args(argv[1:])
    if a.mode == "check-instructions":
        return check_instructions(a.baseline, a.current)
    cpu = perfcount.pin_to_one_cpu()
    report = {"mode": a.mode, "environment": environment(cpu), "rows": [], "not_run": []}
    gc.disable()
    with perfcount.Counters() as counters:
        code = {"rivals": run_rivals, "large": run_large, "instructions": run_instructions}[a.mode](a, counters, report)
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(report, indent=1) + "\n")
    for line in report["not_run"]:
        print("NOT RUN:", line)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
