"""Time of the calls that touch a whole filter: clear, copy, to_bytes and save.

    python bench/whole_filter.py --out FILE [--reps 15] [--dir out/whole]

These read or write every word of the payload, so their cost follows the way the words are read
and written (plainly, or one atomic word at a time) and not the hashing. bench/gate.py does not
measure them. One row per filter and call: the best of `reps` runs in microseconds, for a payload
of about 1 MiB and one of about 64 MiB. Two files from two installed versions are compared with

    python bench/whole_filter.py --compare OLD NEW
"""
import argparse
import json
import pathlib
import sys
import time

FILTERS = (
    ("classic", "BloomFilter", {}),
    ("classic-concurrent", "BloomFilter", {"concurrent": True}),
    ("blocked", "BlockedBloomFilter", {}),
    ("counting", "CountingBloomFilter", {}),
)
# capacities at an error rate of 0.01 that give the classic filter about 1 MiB and 64 MiB
SIZES = (("1MiB", 875_000), ("64MiB", 56_000_000))
CALLS = ("copy", "to_bytes", "save", "clear")       # clear last: it empties the filter


def best_of(reps, call):
    best = None
    for _ in range(reps):
        start = time.perf_counter_ns()
        call()
        took = time.perf_counter_ns() - start
        best = took if best is None else min(best, took)
    return best / 1000


def measure(reps, folder):
    import rodmena_bloomfilter as rb
    rows = []
    for size, capacity in SIZES:
        for name, cls, extra in FILTERS:
            f = getattr(rb, cls)(capacity, 0.01, **extra)
            f.update(range(0, capacity, 97))        # a payload that is not all zeros
            target = folder / f"{name}-{size}.rbf"
            calls = {"copy": f.copy, "to_bytes": f.to_bytes, "save": lambda f=f, target=target: f.save(target),
                     "clear": f.clear}
            for call in CALLS:
                if call == "clear" and extra.get("concurrent"):
                    continue                        # refused on a concurrent filter
                micros = best_of(reps, calls[call])
                rows.append({"row": f"{name}/{size}/{call}", "microseconds": round(micros, 1),
                             "payload_bytes": len(f.to_bytes())})
                print(f"{name + '/' + size + '/' + call:38s} {micros:12.1f} us", flush=True)
            target.unlink()
    return {"version": rb.__version__, "build": rb._ext.build_info(), "python": sys.version.split()[0],
            "reps": reps, "rows": rows}


def compare(old_path, new_path):
    old, new = (json.loads(pathlib.Path(p).read_text()) for p in (old_path, new_path))
    was = {row["row"]: row["microseconds"] for row in old["rows"]}
    print(f"{'row':38s} {old['version']:>12s} {new['version']:>12s}   ratio")
    for row in new["rows"]:
        before = was[row["row"]]
        print(f"{row['row']:38s} {before:12.1f} {row['microseconds']:12.1f}   {row['microseconds'] / before:5.2f}")
    return 0


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    parser.add_argument("--reps", type=int, default=15)
    parser.add_argument("--dir", default="out/whole")
    parser.add_argument("--compare", nargs=2)
    a = parser.parse_args(argv)
    if a.compare:
        return compare(*a.compare)
    folder = pathlib.Path(a.dir)
    folder.mkdir(parents=True, exist_ok=True)
    report = measure(a.reps, folder)
    assert len(report["rows"]) == len(SIZES) * (len(FILTERS) * len(CALLS) - 1)
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
