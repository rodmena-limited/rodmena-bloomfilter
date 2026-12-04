#!/usr/bin/env python3
"""Measure the rival libraries on the frozen scenario table (SPEC 7).

usage: run.py [--out FILE] [--reps N] [--only NAME]

Per row: user-space cycles and instructions per key, counted with
perf_event_open on one pinned CPU with the garbage collector off. Each pass is
measured in chunks of scenarios.CHUNK keys; a chunk during which the thread was
preempted is discarded, and a pass counts only if at least half of it survived.
Run it with the interpreter that has the rivals installed.
"""
import argparse
import datetime
import gc
import importlib.metadata
import json
import pathlib
import platform
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import perfcount
import rivals
import scenarios


def measure_row(counters, adapter, kind, op, reps):
    """Row dict for one (library, key kind, operation), or None if unsupported."""
    n, size, fresh = scenarios.CAPACITY, scenarios.CHUNK, scenarios.make_keys
    if kind not in adapter.kinds:
        return None
    filled = adapter.make(n, scenarios.FPR)
    adapter.adder(filled, kind)(fresh(kind, 0, n))
    if op == "update" and adapter.updater(filled, kind) is None:
        return None
    passes = []
    for _ in range(reps):
        if op in ("add", "update"):
            target, keys = adapter.make(n, scenarios.FPR), fresh(kind, 0, n)
            fn = adapter.adder(target, kind) if op == "add" else adapter.updater(target, kind)
        else:
            keys = fresh(kind, 0 if op == "hit" else n, n)
            fn = adapter.tester(filled, kind)
        chunks = [keys[i:i + size] for i in range(0, n, size)]
        passes.append(perfcount.measure_chunks(counters, fn, chunks))
    row = {"library": adapter.name, "kind": kind, "op": op, "reps": reps,
           "bits_per_key": None if adapter.bits(filled) is None else round(adapter.bits(filled) / n, 3),
           "clean_key_share": round(sum(p.clean_keys for p in passes) / (reps * n), 3)}
    if op in ("hit", "miss"):
        hits = {sum(p.results) for p in passes}
        if op == "hit" and hits != {n}:
            raise SystemExit(f"{adapter.name}/{kind}: a filled filter reported {hits} hits for {n} added keys")
        if op == "miss":
            row["measured_fpr"] = max(hits) / n
    usable = [p for p in passes if p.clean_keys >= n // 2]      # at least half the pass was undisturbed
    row["usable_reps"] = len(usable)
    if usable:
        cycles = [p.cycles / p.clean_keys for p in usable]
        row.update(cycles_per_key_best=round(min(cycles), 2),
                   cycles_per_key_median=round(statistics.median(cycles), 2),
                   instructions_per_key_best=round(min(p.instructions / p.clean_keys for p in usable), 2))
    return row


def environment(cpu):
    model = next((line.split(":", 1)[1].strip() for line in pathlib.Path("/proc/cpuinfo").read_text().splitlines()
                  if line.startswith("model name")), "unknown")
    return {"date": datetime.date.today().isoformat(), "python": platform.python_version(),
            "implementation": sys.implementation.name, "cpu_model": model, "pinned_cpu": cpu,
            "load_average": pathlib.Path("/proc/loadavg").read_text().split()[:3],
            "capacity": scenarios.CAPACITY, "fpr": scenarios.FPR, "chunk": scenarios.CHUNK,
            "versions": {a.name: importlib.metadata.version(a.name)
                         for a in (rivals.OURS, *rivals.ADAPTERS.values()) if a.available()}}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--reps", type=int, default=scenarios.REPETITIONS)
    ap.add_argument("--only")
    a = ap.parse_args(argv[1:])
    cpu = perfcount.pin_to_one_cpu()
    report = {"environment": environment(cpu), "rows": [], "not_run": []}
    gc.disable()
    with perfcount.Counters() as counters:
        for adapter in (rivals.OURS, *(rivals.ADAPTERS[name] for name in scenarios.RIVALS)):
            name = adapter.name
            if a.only and a.only != name:
                continue
            if not adapter.available():
                report["not_run"].append(f"{name}: not installed")
                continue
            for kind in scenarios.KEY_KINDS:
                for op in scenarios.OPERATIONS:
                    row = measure_row(counters, adapter, kind, op, a.reps)
                    if row is None:
                        report["not_run"].append(f"{name}/{kind}/{op}: not supported by the library")
                        continue
                    report["rows"].append(row)
                    print("{library:20s} {kind:5s} {op:6s} ".format(**row)
                          + "{:9.1f} cyc/key {:9.1f} ins/key  usable {}/{}".format(
                              row.get("cycles_per_key_best", float("nan")),
                              row.get("instructions_per_key_best", float("nan")), row["usable_reps"], row["reps"]),
                          flush=True)
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(report, indent=1) + "\n")
    for line in report["not_run"]:
        print("NOT RUN:", line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
