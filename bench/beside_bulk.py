"""Single adds from several threads while one thread adds a million keys at a time to the same filter.

    python bench/beside_bulk.py [--singles 1] [--seconds 3] [--cls BloomFilter] [--alone]

Run it with the interpreter whose installed library is to be measured, once for each version:
the numbers of two versions compare only when they are taken one after the other on the same
machine. SPEC 17 L22 asks that the single adds manage at least 70 % of what they manage with 1.0.0.

On CPython 3.13 and later a bulk add leaves the GIL. A thread that writes single keys beside it
needs the filter's mutex and has to give up the GIL for it, which costs it most of its speed. The
first such write therefore calls the bulk add back under the GIL (src/c/ext/ext_object.c).
"""
import argparse
import array
import sys
import threading
import time

import rodmena_bloomfilter as rbf


def measure(cls, singles, seconds, with_bulk):
    f = cls(4_000_000, 0.01)
    block = array.array("q", range(1_000_000)).tobytes()
    stop, counts, passes = threading.Event(), [0] * singles, [0]

    def bulk():
        while not stop.is_set():
            f.add_fixed(block, 8, domain="int")
            passes[0] += 1

    def single(i):
        key, n = 10_000_000 * (i + 1), 0
        while not stop.is_set():
            f.add(key + n)
            n += 1
        counts[i] = n

    threads = [threading.Thread(target=single, args=(i,), daemon=True) for i in range(singles)]
    if with_bulk:
        threads.append(threading.Thread(target=bulk, daemon=True))
    for t in threads:
        t.start()
    time.sleep(seconds)
    stop.set()
    for t in threads:
        t.join(60)
    return {"single_adds_per_s": round(sum(counts) / seconds), "bulk_passes_per_s": round(passes[0] / seconds, 1),
            "threads_left": sum(t.is_alive() for t in threads)}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cls", default="BloomFilter")
    ap.add_argument("--singles", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=3.0)
    ap.add_argument("--alone", action="store_true", help="no bulk add: what the single adds manage by themselves")
    args = ap.parse_args(argv[1:])
    usual = sys.getswitchinterval()
    sys.setswitchinterval(0.0005)
    try:
        got = measure(getattr(rbf, args.cls), args.singles, args.seconds, not args.alone)
    finally:
        sys.setswitchinterval(usual)
    print(f"{rbf.__version__} {args.cls:20} singles={args.singles} bulk={not args.alone}: "
          f"{got['single_adds_per_s']:10} single adds/s, {got['bulk_passes_per_s']:5} bulk passes/s, "
          f"threads left={got['threads_left']}")
    return 1 if got["threads_left"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
