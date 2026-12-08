#!/usr/bin/env python3
"""Threads over shared filters and shared views (SPEC 17 L11; gate 4 of the lake kernel).

    python tools/gate4.py [--seconds 10] [--threads 16] [--only NAME ...] [--scalar] [--json FILE]

Every scenario runs its threads against one object for `--seconds` and then judges what is left:

  writers   Classic, Blocked (plain and concurrent) and Counting. Writers add disjoint keys by
            every method there is while readers ask for keys whose add has returned and others
            take snapshots and copies. A round ends when the writers are through; the filter
            must then equal, byte for byte, the one a single thread makes from the same keys.
            A writer that loses an update to another leaves a bit or a count behind, so this is
            the check that sees a missing lock (ThreadSanitizer cannot: every word access here
            is atomic).
  scalable  One ScalableBloomFilter for the whole time. At the end every key is present, the
            filter's own count equals the adds that returned true, and its snapshot loads.
  views     FilterView over a snapshot of each class: every answer equals the one worked out
            before the threads started.
  churn     Everything at once, clear(), set operations and close() included, on filters whose
            content nobody predicts: no call may raise anything but the errors a closed or
            concurrent filter is documented to raise.

A thread still running 30 s after its deadline fails the gate. Exit status 0 only if every
scenario passed; the counts printed are how much each one did (a scenario that did nothing
proves nothing, so zero rounds is a failure too). Under a ThreadSanitizer build the reports are
the sanitizer's own: tools/tsan_python.py counts them. `--scalar` (a build with test hooks) makes
the Blocked filter use its scalar code, which the sanitizer instruments; it does not instrument the
256-bit loads and stores of the AVX2 code.
"""
import argparse
import array
import json
import os
import pickle
import random
import sys
import tempfile
import threading
import time

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CountingBloomFilter,
    FilterStateError,
    FilterView,
    ScalableBloomFilter,
)

GRACE = 30          # seconds a thread may outlive its deadline
PIECE = 16_384      # keys per add_fixed call of a "fixed" writer: 128 KiB, far above the 4096 bytes that detach
SMALL = 512         # keys per call of a "small" writer: 4096 bytes exactly, which do not
SWITCH = 0.0005     # the interpreter's switch interval while a scenario runs: ten times the usual hand-overs
METHODS = ("fixed", "fixed", "fixed", "small", "update", "add")
STUCK = []          # the threads that outlived their deadline, and where they were (Crew.run, take_stuck)
HAS_F_NIBBLE = bytes(1 if (b & 15) == 15 or (b >> 4) == 15 else 0 for b in range(256))


def int_block(start, n):
    """n consecutive ints as 8-byte little-endian items: the input of *_fixed(domain='int')."""
    return array.array("q", range(start, start + n)).tobytes()


AT_WORK, AT_WORK_LOCK = [], threading.Lock()    # the interval each crew at work found, the first one's at 0


class Crew:
    """Threads that start together; what they raise and whether they stopped in time is kept."""

    def __init__(self):
        self.threads, self.errors, self.barrier = [], [], None

    def add(self, job, *args):
        name = getattr(job, "__name__", "job")
        self.threads.append(threading.Thread(target=self._run, args=(job, args), daemon=True, name=name))

    def _run(self, job, args):
        try:
            self.barrier.wait(60)
            job(*args)
        except BaseException as exc:  # reported by the scenario, in its own thread
            self.errors.append(f"{type(exc).__name__}: {exc}")

    def run(self, deadline, grace=None):
        """Start every thread and wait for them. Returns how many were still running `grace`
        (GRACE) seconds after the deadline, and notes for each the calls it was in."""
        grace = GRACE if grace is None else grace
        self.barrier = threading.Barrier(len(self.threads))
        with AT_WORK_LOCK:  # a crew inside another's thread can end after it: the last one puts the interval back
            AT_WORK.append(sys.getswitchinterval())
            sys.setswitchinterval(SWITCH)
        try:
            for t in self.threads:
                t.start()
            for t in self.threads:
                t.join(max(0.0, deadline + grace - time.monotonic()))
        finally:
            with AT_WORK_LOCK:
                usual = AT_WORK.pop()  # of the last crew to end this is the first one's: what was usual
                if not AT_WORK:
                    sys.setswitchinterval(usual)
        alive = [t for t in self.threads if t.is_alive()]
        frames = sys._current_frames()
        for t in alive:
            frame, calls = frames.get(t.ident), []
            while frame is not None and len(calls) < 6:
                calls.append(f"{frame.f_code.co_name}:{frame.f_lineno}")
                frame = frame.f_back
            STUCK.append(f"{t.name}: " + " < ".join(calls))
        return len(alive)


def take_stuck():
    """The threads noted by Crew.run since the last call, each as 'job: innermost call:line < its caller ...'."""
    noted = STUCK[:]
    STUCK.clear()
    return noted


def told(out):
    """A scenario's result on its way out. One that failed is printed whole."""
    if not out["ok"]:
        print("gate4:", json.dumps(out), file=sys.stderr, flush=True)
    return out


def add_range(f, method, start, n):
    """Add the ints start .. start+n-1 with one method; returns how many adds reported a new key."""
    if method == "update":
        return f.update(range(start, start + n))
    if method == "add":
        return sum(f.add(i) for i in range(start, start + n))
    return f.add_fixed(int_block(start, n), 8, domain="int")


def piece_of(method):
    return PIECE if method == "fixed" else SMALL if method == "small" else 1000


def split(threads):
    """(writers, readers, snapshot takers) out of `threads`: 10, 3 and 3 of 16."""
    writers = max(2, threads * 5 // 8)
    readers = max(1, (threads - writers) // 2)
    return writers, readers, max(1, threads - writers - readers)


def writers_scenario(cls, concurrent, seconds, threads, per_writer=2 * PIECE):
    """Rounds of writers adding disjoint keys; see the module text. Returns the counts."""
    n_writers, n_readers, n_snappers = split(threads)
    removes = cls is CountingBloomFilter
    total = n_writers * per_writer
    kwargs = {"concurrent": True} if concurrent else {}

    def make():
        return cls(4 * total if removes else total, 0.01, seed=7, **kwargs)

    serial = make()
    serial.add_fixed(int_block(0, total), 8, domain="int")
    expected = serial.to_bytes()
    if removes:  # every transient key on top: no counter may be full, or the order of adds and removes shows
        crowded = serial.copy()
        crowded.add_fixed(int_block(total, total), 8, domain="int")
        assert max(crowded.to_bytes()[128:-8].translate(HAS_F_NIBBLE)) == 0, "a counter is full: enlarge the filter"
    out = {"rounds": 0, "differ": 0, "absent": 0, "reads": 0, "snapshots": 0, "bad_snapshots": 0, "hung": 0,
           "errors": []}
    tally, deadline = threading.Lock(), time.monotonic() + seconds
    while time.monotonic() < deadline and not out["errors"] and not out["hung"]:
        f, done, stop, written = make(), [], threading.Event(), [0] * n_writers
        crew = Crew()

        def writer(w, f=f, done=done, written=written):
            method, start = METHODS[w % len(METHODS)], w * per_writer
            step = piece_of(method)
            for at in range(start, start + per_writer, step):
                n = min(step, start + per_writer - at)
                if removes:  # a transient key beside every kept one, added and taken out again
                    add_range(f, method, total + at, n)
                    written[w] += n
                add_range(f, method, at, n)
                done.append((at, n))
                written[w] += n
                if removes:
                    for key in range(total + at, total + at + n):
                        f.remove(key)
                        written[w] += 1

        def reader(f=f, done=done, stop=stop):
            rng, reads, absent = random.Random(threading.get_ident()), 0, 0
            while not stop.is_set():
                if not done:
                    continue
                at, n = done[rng.randrange(len(done))]
                absent += f.count_fixed(int_block(at, n), 8, domain="int") != n
                absent += (at + rng.randrange(n)) not in f
                reads += 2
            with tally:
                out["reads"] += reads
                out["absent"] += absent

        def snapper(f=f, done=done, stop=stop):
            taken = bad = 0
            while not stop.is_set():
                have = len(done)
                image = f.to_bytes()
                copies = (cls.from_bytes(image), f.copy(), pickle.loads(pickle.dumps(f)), FilterView(image))
                if have:  # what had been added before the snapshot began is in every copy of it
                    at, n = done[have - 1]
                    block = int_block(at, n)
                    bad += sum(c.count_fixed(block, 8, domain="int") != n for c in copies)
                taken += len(copies)
            with tally:
                out["snapshots"] += taken
                out["bad_snapshots"] += bad

        def writers_then_stop(crew_of_writers, stop=stop, done=done, written=written):
            hung = crew_of_writers.run(deadline + seconds)  # a round that began is finished
            if hung:  # slow or stopped: the pieces finished and the keys written now, and two seconds on
                first = len(done), sum(written)
                time.sleep(2.0)
                out["pieces"], out["written"] = [first[0], len(done)], [first[1], sum(written)]
            stop.set()
            out["hung"] += hung
            out["errors"] += crew_of_writers.errors

        inner = Crew()
        for w in range(n_writers):
            inner.add(writer, w)
        for _ in range(n_readers):
            crew.add(reader)
        for _ in range(n_snappers):
            crew.add(snapper)
        crew.add(writers_then_stop, inner)
        out["hung"] += crew.run(deadline + seconds)
        if out["hung"]:  # writers_then_stop gave up at the same moment: what it found is in `out` before that is read
            crew.threads[-1].join(5)
        out["errors"] += crew.errors
        if out["hung"] or out["errors"]:
            break
        out["differ"] += f.to_bytes() != expected
        out["rounds"] += 1
    out["stuck"] = take_stuck()
    out["ok"] = (out["rounds"] > 0 and out["reads"] > 0 and out["snapshots"] > 0 and not out["errors"]
                 and out["differ"] == out["absent"] == out["bad_snapshots"] == out["hung"] == 0)
    return told(out)


def scalable_scenario(seconds, threads, kind="classic", cap=1_500_000):
    """One growing filter under writers, readers and snapshot takers for the whole time."""
    n_writers, n_readers, n_snappers = split(threads)
    f = ScalableBloomFilter(10_000, 0.01, seed=7, kind=kind)
    done, stop, tally = [], threading.Event(), threading.Lock()
    out = {"keys": 0, "new": 0, "absent": 0, "reads": 0, "snapshots": 0, "bad_snapshots": 0, "hung": 0, "errors": []}
    deadline = time.monotonic() + seconds

    def writer(w):
        method, new, at = METHODS[w % len(METHODS)], 0, w * cap
        step = piece_of(method)
        while time.monotonic() < deadline and at + step <= (w + 1) * cap:
            new += add_range(f, method, at, step)
            done.append((at, step))
            at += step
        with tally:
            out["new"] += new

    def reader():
        rng, reads, absent = random.Random(threading.get_ident()), 0, 0
        while not stop.is_set():
            if not done:
                continue
            at, n = done[rng.randrange(len(done))]
            absent += f.count_fixed(int_block(at, n), 8, domain="int") != n
            reads += 1
        with tally:
            out["reads"] += reads
            out["absent"] += absent

    def snapper():
        taken = bad = 0
        while not stop.is_set():
            have = len(done)
            image = f.to_bytes()
            copies = (ScalableBloomFilter.from_bytes(image), FilterView(image), f.copy())
            if have:
                at, n = done[have - 1]
                bad += sum(c.count_fixed(int_block(at, n), 8, domain="int") != n for c in copies)
            taken += len(copies)
            time.sleep(0.01)  # a snapshot is the whole filter: taken a hundred times a second at most
        with tally:
            out["snapshots"] += taken
            out["bad_snapshots"] += bad

    def writers_then_stop(inner):
        out["hung"] += inner.run(deadline)
        stop.set()
        out["errors"] += inner.errors

    crew, inner = Crew(), Crew()
    for w in range(n_writers):
        inner.add(writer, w)
    for _ in range(n_readers):
        crew.add(reader)
    for _ in range(n_snappers):
        crew.add(snapper)
    crew.add(writers_then_stop, inner)
    out["hung"] += crew.run(deadline)
    out["errors"] += crew.errors
    if not out["hung"]:
        out["keys"] = sum(n for _, n in done)
        out["absent"] += sum(f.count_fixed(int_block(at, n), 8, domain="int") != n for at, n in done)
        out["miscounted"] = int(f.estimate_count() != out["new"])  # an add lost between two writers shows here
        image = f.to_bytes()
        again = ScalableBloomFilter.from_bytes(image)
        out["bad_snapshots"] += again.to_bytes() != image
        out["stages"] = f.num_stages
    out["stuck"] = take_stuck()
    out["ok"] = (out["keys"] > 0 and out["reads"] > 0 and out["snapshots"] > 0 and not out["errors"]
                 and out["absent"] == out["bad_snapshots"] == out["hung"] == out.get("miscounted", 1) == 0)
    return told(out)


def views_scenario(seconds, threads, keys=50_000):
    """Every thread asks the same four views; the answers were worked out before they started."""
    filters = [BloomFilter(keys, 0.01), BlockedBloomFilter(keys, 0.01), CountingBloomFilter(keys, 0.01),
               ScalableBloomFilter(keys // 16, 0.01)]
    probe = int_block(keys // 2, keys)  # half of it was added
    for f in filters:
        f.add_fixed(int_block(0, keys), 8, domain="int")
    views = [FilterView(f.to_bytes()) for f in filters]
    flags = [v.contains_fixed(probe, 8, domain="int") for v in views]
    counts = [v.count_fixed(probe, 8, domain="int") for v in views]
    few = list(range(keys - 50, keys + 50))
    some = [v.contains_many(few) for v in views]
    out = {"calls": 0, "wrong": 0, "hung": 0, "errors": []}
    tally, deadline = threading.Lock(), time.monotonic() + seconds

    def asker(i):
        calls = wrong = 0
        while time.monotonic() < deadline:
            j = (i + calls) % len(views)
            v = views[j]
            wrong += v.contains_fixed(probe, 8, domain="int") != flags[j]
            wrong += v.count_fixed(probe, 8, domain="int") != counts[j]
            wrong += v.contains_many(few) != some[j]
            wrong += (few[0] in v) != some[j][0]
            calls += 4
        with tally:
            out["calls"] += calls
            out["wrong"] += wrong

    crew = Crew()
    for i in range(threads):
        crew.add(asker, i)
    out["hung"] = crew.run(deadline)
    out["errors"] = crew.errors
    out["stuck"] = take_stuck()
    out["ok"] = out["calls"] > 0 and out["wrong"] == out["hung"] == 0 and not out["errors"]
    return told(out)


def churn_scenario(cls, concurrent, seconds, threads, keys=20_000):
    """Every operation there is, from every thread, on two filters; one more thread closes the
    first when four fifths of the time are over, and every worker goes on for twenty calls after
    that, each followed by an add that must be refused. Only FilterStateError may be raised."""
    kwargs = {"concurrent": True} if concurrent else {}
    scalable, counting = cls is ScalableBloomFilter, cls is CountingBloomFilter

    def make():
        return cls(keys // 8, 0.01) if scalable else cls(keys, 0.01, **kwargs)

    a, b = make(), make()
    b.add_fixed(int_block(0, keys // 2), 8, domain="int")
    out = {"calls": 0, "refused": 0, "hung": 0, "errors": []}
    tally, deadline = threading.Lock(), time.monotonic() + seconds
    close_at, closed = time.monotonic() + 0.8 * seconds, threading.Event()
    scratch = tempfile.mkdtemp(prefix="gate4-", dir=os.environ.get("RBF_GATE4_TMP"))

    def one(op, rng, path):
        at = rng.randrange(keys)
        if op == "add":
            a.add(at)
        elif op == "fixed":
            a.add_fixed(int_block(at, 600), 8, domain="int")
        elif op == "update":
            a.update(range(at, at + 300))
        elif op == "ask":
            _ = at in a, a.count_fixed(int_block(at, 600), 8, domain="int"), a.contains_many([at, at + 1])
        elif op == "snapshot":
            FilterView(a.to_bytes()), cls.from_bytes(a.to_bytes()), a.copy(), pickle.loads(pickle.dumps(a))
        elif op == "save":
            a.save(path)
            cls.load(path)
        elif op == "stats":
            _ = a.fill_ratio, a.estimate_count(), a.estimated_fpr(), repr(a)
        elif op == "clear":
            a.clear()
        elif op == "remove" and counting:
            a.remove(at)
        elif op == "setops" and not scalable and not counting:
            _ = a | b, a & b
            a.__ior__(b)
            a.__iand__(b)

    ops = ("add", "fixed", "update", "ask", "ask", "snapshot", "save", "stats", "clear", "remove", "setops")

    def worker(i):
        rng, calls, refused, after, still_open = random.Random(i), 0, 0, 0, 0
        path = os.path.join(scratch, f"{i}.rbf")
        while time.monotonic() < deadline or after < 20:
            was_closed = closed.is_set()
            try:
                one(ops[rng.randrange(len(ops))], rng, path)
            except FilterStateError:
                refused += 1
            calls += 1
            if was_closed:  # close() had returned before this call began
                after += 1
                try:
                    a.add(calls)
                    still_open += 1
                except FilterStateError as exc:
                    still_open += exc.status != "RBF_E_CLOSED"
        with tally:
            out["calls"] += calls
            out["refused"] += refused
            out["after_close"] += after
            out["still_open"] += still_open

    def closer():
        time.sleep(max(0.0, close_at - time.monotonic()))
        a.close()
        closed.set()

    out["after_close"] = out["still_open"] = 0
    crew = Crew()
    for i in range(threads - 1):
        crew.add(worker, i)
    crew.add(closer)
    out["hung"] = crew.run(deadline)
    out["errors"] = crew.errors
    for name in os.listdir(scratch):
        os.unlink(os.path.join(scratch, name))
    os.rmdir(scratch)
    out["stuck"] = take_stuck()
    out["ok"] = (out["calls"] > 0 and out["after_close"] >= 20 * (threads - 1) and out["still_open"] == 0
                 and a.closed and out["hung"] == 0 and not out["errors"])
    return told(out)


SCENARIOS = {
    "writers-classic": lambda s, t: writers_scenario(BloomFilter, False, s, t),
    "writers-classic-concurrent": lambda s, t: writers_scenario(BloomFilter, True, s, t),
    "writers-blocked": lambda s, t: writers_scenario(BlockedBloomFilter, False, s, t),
    "writers-blocked-concurrent": lambda s, t: writers_scenario(BlockedBloomFilter, True, s, t),
    "writers-counting": lambda s, t: writers_scenario(CountingBloomFilter, False, s, t),
    "scalable": scalable_scenario,
    "scalable-blocked": lambda s, t: scalable_scenario(s, t, kind="blocked"),
    "views": views_scenario,
    "churn-classic": lambda s, t: churn_scenario(BloomFilter, False, s, t),
    "churn-classic-concurrent": lambda s, t: churn_scenario(BloomFilter, True, s, t),
    "churn-blocked": lambda s, t: churn_scenario(BlockedBloomFilter, False, s, t),
    "churn-counting": lambda s, t: churn_scenario(CountingBloomFilter, False, s, t),
    "churn-scalable": lambda s, t: churn_scenario(ScalableBloomFilter, False, s, t),
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--only", nargs="*", choices=sorted(SCENARIOS), default=None)
    parser.add_argument("--scalar", action="store_true", help="Blocked filters take the scalar path (needs test hooks)")
    parser.add_argument("--json", default=None, help="write the counts of every scenario to this file")
    args = parser.parse_args(argv)
    from rodmena_bloomfilter import _ext
    if args.scalar:
        if not _ext.build_info()["testing"]:
            parser.error("--scalar needs a build with test hooks")
        _ext._t_force_impl("scalar")
    print(f"gate4: {args.threads} threads, {args.seconds:g} s a scenario, Python {sys.version.split()[0]}, "
          f"simd {_ext.build_info()['simd']}", flush=True)
    results, failed = {}, []
    for name in args.only or SCENARIOS:
        results[name] = result = SCENARIOS[name](args.seconds, args.threads)
        print(f"{'ok  ' if result['ok'] else 'FAIL'} {name}: " +
              ", ".join(f"{k}={v}" for k, v in result.items() if k != "ok"), flush=True)
        if not result["ok"]:
            failed.append(name)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump({"python": sys.version, "seconds": args.seconds, "threads": args.threads,
                       "simd": _ext.build_info()["simd"], "results": results},
                      fh, indent=1)
    print(f"gate4: {len(results) - len(failed)}/{len(results)} scenarios passed"
          + (f"; FAILED: {', '.join(failed)}" if failed else ""), flush=True)
    sys.stdout.flush()
    os._exit(1 if failed else 0)  # a thread that never came back must not keep the process


if __name__ == "__main__":
    main()
