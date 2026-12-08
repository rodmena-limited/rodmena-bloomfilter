"""CPU cycles and instructions of one add(key) and one `key in f`, with the loop's own cost taken off.

    python bench/single_call.py [--out FILE] [--label NAME] [--reps 7]
    python bench/single_call.py --compare OLD NEW
    python bench/single_call.py --merge ROUND... --out FILE

Run it with the interpreter whose installed library is to be measured. bench/gate.py counts the
instructions of these calls and the cycles of a whole benchmark row. A lock costs few instructions
and many cycles, and it is paid by the single call: the lock taken for every add in the first
build of 1.1.0 added 6 % to the instructions of an add and 26 % to its cycles (SPEC 17 L20, L22).

A row is the median over `reps` passes of 200,000 keys of 16 bytes, measured 2,000 keys at a
time with the counters of perf_event_open; a chunk that was interrupted is left out.

One round on a laptop reads up to 5 points off the next. --merge makes one result of several
rounds of one build: the median of the rounds for each row, and the least and the most any of
them saw.
"""
import argparse
import json
import os
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import perfcount

N, CHUNK = 200_000, 2_000
ROWS = (
    ("add", "BloomFilter", {}),
    ("add blocked", "BlockedBloomFilter", {}),
    ("add counting", "CountingBloomFilter", {}),
    ("add scalable", "ScalableBloomFilter", {}),
    ("add concurrent", "BloomFilter", {"concurrent": True}),
)


def adds(f):
    add = f.add

    def run(chunk):
        for key in chunk:
            add(key)
    return run


def hits(f):
    has = f.__contains__

    def run(chunk):
        for key in chunk:
            has(key)
    return run


def nothing(chunk):
    ident = len
    for key in chunk:
        ident(key)


def measure(reps):
    import rodmena_bloomfilter as rbf
    usual = os.sched_getaffinity(0)
    perfcount.pin_to_one_cpu()
    try:
        return measure_pinned(rbf, reps)
    finally:
        os.sched_setaffinity(0, usual)


def measure_pinned(rbf, reps):
    keys = [b"%016d" % i for i in range(N)]
    chunks = [keys[i:i + CHUNK] for i in range(0, N, CHUNK)]

    def per_key(counters, fn):
        p = perfcount.measure_chunks(counters, fn, chunks)
        return p.cycles / p.clean_keys, p.instructions / p.clean_keys, p.clean_keys / p.total_keys

    seen = {}
    with perfcount.Counters() as counters:
        for _ in range(reps):
            base = per_key(counters, nothing)
            for name, cls, kwargs in ROWS:
                got = per_key(counters, adds(getattr(rbf, cls)(N, 0.01, **kwargs)))
                seen.setdefault(name, []).append((got[0] - base[0], got[1] - base[1], got[2]))
            full = rbf.BloomFilter(N, 0.01)
            full.update(keys)
            got = per_key(counters, hits(full))
            seen.setdefault("hit", []).append((got[0] - base[0], got[1] - base[1], got[2]))
    rows = {}
    for name, values in seen.items():
        cycles = sorted(v[0] for v in values)
        rows[name] = {"cycles": round(statistics.median(cycles), 1), "cycles_min": round(cycles[0], 1),
                      "cycles_max": round(cycles[-1], 1),
                      "instructions": round(statistics.median(v[1] for v in values), 1),
                      "clean": round(min(v[2] for v in values), 2)}
    return {"version": rbf.__version__, "build": rbf._ext.build_info(), "python": sys.version.split()[0],
            "keys": N, "reps": reps, "rows": rows}


def compare(old, new):
    a, b = (json.loads(pathlib.Path(p).read_text()) for p in (old, new))
    print(f"{'call':16} {a.get('label', a['version']):>12} {b.get('label', b['version']):>12}   cycles   "
          f"[instructions]")
    worst = 0.0
    for name, row in a["rows"].items():
        other = b["rows"][name]
        change = 100 * (other["cycles"] / row["cycles"] - 1)
        worst = max(worst, change)
        print(f"{name:16} {row['cycles']:12.1f} {other['cycles']:12.1f}   {change:+5.1f} %   "
              f"[{row['instructions']:.0f} / {other['instructions']:.0f}]")
    print(f"largest rise in cycles: {worst:+.1f} %")
    return worst


def merge(paths):
    rounds = [json.loads(pathlib.Path(p).read_text()) for p in paths]
    first = rounds[0]
    for key in ("version", "python", "keys", "reps", "label"):
        if any(r.get(key) != first.get(key) for r in rounds):
            raise SystemExit(f"the rounds differ in {key}: {sorted({str(r.get(key)) for r in rounds})}")
    rows = {}
    for name in first["rows"]:
        seen = [r["rows"][name] for r in rounds]
        rows[name] = {"cycles": round(statistics.median(s["cycles"] for s in seen), 1),
                      "cycles_min": min(s["cycles_min"] for s in seen),
                      "cycles_max": max(s["cycles_max"] for s in seen),
                      "instructions": round(statistics.median(s["instructions"] for s in seen), 1),
                      "clean": min(s["clean"] for s in seen),
                      "of_rounds": [s["cycles"] for s in seen]}
    return dict(first, rounds=len(rounds), rows=rows)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out")
    ap.add_argument("--label")
    ap.add_argument("--reps", type=int, default=7)
    ap.add_argument("--compare", nargs=2, metavar=("OLD", "NEW"))
    ap.add_argument("--merge", nargs="+", metavar="ROUND")
    args = ap.parse_args(argv[1:])
    if args.compare:
        compare(*args.compare)
        return 0
    if args.merge:
        result = merge(args.merge)
        print(f"{result['rounds']} rounds of {result.get('label', result['version'])}")
    else:
        result = measure(args.reps)
    if args.label:
        result["label"] = args.label
    for name, row in result["rows"].items():
        print(f"{result.get('label', result['version']):14} {name:15} cycles/key median {row['cycles']:6.1f} "
              f"min {row['cycles_min']:6.1f} max {row['cycles_max']:6.1f}   instr/key {row['instructions']:6.1f}   "
              f"clean {row['clean']:.2f}")
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
