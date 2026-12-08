"""Threads and lifetime through the public API (SPEC T1-T4, T6-T8).

Where the parallelism is real: on a build with the GIL, only calls that release it run at the
same time as others - contains_fixed, count_fixed and add_fixed over more than 4096 bytes of
keys (add_fixed on a filter without concurrent=True from CPython 3.13 on: tests/test_detach.py).
On a free-threaded build every call does.
"""
import array
import os
import random
import signal
import subprocess
import sys
import sysconfig
import threading
import time

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CorruptFilterError, _ext

FREE_THREADED = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
needs_hooks = pytest.mark.skipif(not _ext.build_info()["testing"],
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
PAYLOAD = slice(128, -8)
MODES = pytest.mark.parametrize("concurrent", [True, False], ids=["concurrent", "plain"])
PER_THREAD = {"add": 60_000, "update": 400_000, "add_fixed": 1_000_000}


def int_block(start, n):
    """n consecutive ints as 8-byte little-endian items: the input of add_fixed(domain='int')."""
    return array.array("q", range(start, start + n)).tobytes()


def in_threads(*jobs):
    """Run the jobs at the same moment, one thread each; returns their results in order."""
    barrier = threading.Barrier(len(jobs))
    results, errors = [None] * len(jobs), []

    def run(i, job):
        try:
            barrier.wait(60)
            results[i] = job()
        except BaseException as exc:  # handed to the test's own thread below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i, job)) for i, job in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(300)
    assert not any(t.is_alive() for t in threads), "a worker thread did not finish"
    if errors:
        raise errors[0]
    return results


def writer_job(method, f, start, n):
    """A job that adds the ints start .. start+n-1 with the given method. Data is built up front,
    so that the threads spend their time in the filter and not in building keys."""
    if method == "add":
        return lambda: sum(f.add(i) for i in range(start, start + n))
    if method == "update":
        return lambda: f.update(range(start, start + n))
    block = int_block(start, n)
    return lambda: f.add_fixed(block, 8, domain="int")


@pytest.mark.skipif(not FREE_THREADED, reason="NOT RUN: this interpreter has a GIL")
def test_free_threaded_runs_have_no_gil_or_the_tests_below_prove_less():
    assert sys._is_gil_enabled() is False


@pytest.mark.skipif(not FREE_THREADED, reason="NOT RUN: this interpreter has a GIL")
def test_importing_the_library_does_not_enable_the_gil():
    env = {k: v for k, v in os.environ.items() if k != "PYTHON_GIL"}
    code = ("import sys; before = sys._is_gil_enabled(); import rodmena_bloomfilter; "
            "print(before, sys._is_gil_enabled())")
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["False", "False"]


@MODES
@pytest.mark.parametrize("method", list(PER_THREAD))
def test_four_threads_adding_disjoint_keys_equal_one_thread(method, concurrent):
    n = PER_THREAD[method]
    serial = BloomFilter(4 * n)
    assert serial.add_fixed(int_block(0, 4 * n), 8, domain="int") > 3.9 * n
    expected = serial.to_bytes()
    for _ in range(3):
        f = BloomFilter(4 * n, concurrent=concurrent)
        counts = in_threads(*[writer_job(method, f, t * n, n) for t in range(4)])
        assert f.to_bytes() == expected
        assert 3.9 * n < sum(counts) <= 4 * n


@MODES
@pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter], ids=["classic", "blocked"])
def test_readers_never_miss_a_key_whose_add_has_returned(cls, concurrent):
    # A reader's count_fixed runs without the GIL (5000 items is above the release threshold), so
    # it can overlap the writer on every build - for Blocked, also its two 256-bit stores per key.
    step, steps = 5000, 800      # long enough for every reader to get many turns while the writer runs
    f = cls(step * steps, concurrent=concurrent)
    blocks = [int_block(i * step, step) for i in range(steps)]
    added = [0]  # how many blocks have been added completely

    def writer():
        for i, block in enumerate(blocks):
            f.add_fixed(block, 8, domain="int")
            added[0] = i + 1
        return 0, 0

    def reader(seed):
        def read():
            rng, missed, reads = random.Random(seed), 0, 0
            while True:
                done = added[0]
                if done:
                    missed += step - f.count_fixed(blocks[rng.randrange(done)], 8, domain="int")
                    reads += 1
                if done == steps:
                    return missed, reads
        return read

    results = in_threads(writer, reader(1), reader(2), reader(3))
    assert [missed for missed, _ in results] == [0, 0, 0, 0]
    assert min(reads for _, reads in results[1:]) >= 5
    assert f.count_fixed(b"".join(blocks), 8, domain="int") == step * steps


@MODES
def test_close_disables_every_method_and_keeps_the_parameters(concurrent):
    f = BloomFilter(1000, 0.001, seed=9, concurrent=concurrent)
    f.add(b"key")
    assert f.closed is False
    assert f.close() is None
    assert f.closed is True
    calls = [lambda: f.add(b"x"), lambda: b"key" in f, lambda: f.update([b"x"]), lambda: f.contains_many([b"x"]),
             f.clear, f.to_bytes, lambda: f.add_fixed(b"12345678", 8), lambda: f.contains_fixed(b"12345678", 8),
             lambda: f.count_fixed(b"12345678", 8), lambda: f.add(object()), lambda: f.add_fixed(b"123", 2)]
    for call in calls:
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            call()
    assert (f.capacity, f.seed, f.num_bits, f.num_hashes, f.size_in_bytes) == (1000, 9, 14400, 10, 1800)
    assert f.fpr == 2.0 ** (-319 / 32)
    assert f.concurrent is concurrent
    assert f.close() is None
    assert f.closed is True


@needs_hooks
@MODES
def test_closing_inside_update_stops_it_at_the_chunk_boundary(concurrent):
    f, reference = BloomFilter(5000, concurrent=concurrent), BloomFilter(5000)

    def keys():
        yield from range(600)
        f.close()
        yield from range(600, 700)

    with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
        f.update(keys())
    # Keys are applied 256 at a time: two chunks were in before the filter was closed.
    assert reference.update(range(512)) == 512
    assert _ext._t_payload(f) == reference.to_bytes()[PAYLOAD]
    assert _ext._t_payload(f).count(0) < len(_ext._t_payload(f))


@needs_hooks
def test_close_returns_only_after_writes_in_flight_have_finished():
    n, interrupted, stable = 200_000, 0, 0
    block = int_block(0, n)
    for _ in range(20):
        f = BloomFilter(n, concurrent=True)
        outcome = []

        def write(f=f, outcome=outcome):
            try:
                outcome.append(f.add_fixed(block, 8, domain="int"))
            except ValueError as exc:
                outcome.append(str(exc))

        thread = threading.Thread(target=write)
        thread.start()
        deadline = time.monotonic() + 10
        while not outcome and f.count_fixed(block[:8], 8, domain="int") == 0 and time.monotonic() < deadline:
            pass
        f.close()
        after_close = _ext._t_payload(f)
        thread.join(60)
        stable += _ext._t_payload(f) == after_close
        interrupted += outcome == ["RBF_E_CLOSED: filter is closed"]
    assert stable == 20            # nothing was written after close() had returned
    assert interrupted >= 10       # and the writer really was in flight when it was called


def test_a_snapshot_taken_while_keys_are_added_loads_and_holds_what_was_added():
    n = 3_000_000
    f = BloomFilter(n, concurrent=True)
    block = int_block(0, n)
    sample = array.array("q", range(0, n, 60)).tobytes()      # 50,000 keys spread over the whole run
    finished = []

    def write():
        f.add_fixed(block, 8, domain="int")
        finished.append(True)

    thread = threading.Thread(target=write)
    thread.start()
    broken, during, counts = 0, 0, []
    while True:
        last = bool(finished)
        snapshot = f.to_bytes()
        try:
            loaded = BloomFilter.from_bytes(snapshot)
        except CorruptFilterError:
            broken += 1
        else:
            counts.append(loaded.count_fixed(sample, 8, domain="int"))
            during += not finished
        if last:
            break
    thread.join(60)
    assert broken == 0                       # the checksum is taken over the copy, not over moving bits
    assert during >= 3                       # snapshots really were taken while the writer ran
    assert counts == sorted(counts)          # bits are only ever set
    assert counts[0] < 50_000
    assert counts[-1] == 50_000
    assert BloomFilter.from_bytes(f.to_bytes()).count_fixed(block, 8, domain="int") == n


def test_calling_init_again_changes_nothing():
    f = BloomFilter(100, seed=1)
    f.add(b"key")
    before = f.to_bytes()
    assert f.__init__(5000, 0.5, seed=2) is None      # accepted and ignored: the object is made in __new__
    assert (f.capacity, f.seed, f.closed) == (100, 1, False)
    assert f.to_bytes() == before


def test_clear_is_refused_on_a_concurrent_filter():
    f = BloomFilter(100, concurrent=True)
    f.add(b"key")
    before = f.to_bytes()
    with pytest.raises(ValueError, match=r"^RBF_E_MODE: clear\(\) is not available on a concurrent filter$"):
        f.clear()
    assert f.to_bytes() == before
    assert b"key" in f


def test_concurrent_is_a_keyword_only_bool_and_shows_in_repr():
    assert BloomFilter(10).concurrent is False
    assert BloomFilter(10, concurrent=False).concurrent is False
    assert BloomFilter(10, concurrent=True).concurrent is True
    shown = repr(BloomFilter(10, 0.5, seed=3, concurrent=True))
    assert shown == "BloomFilter(capacity=10, fpr=0.5, seed=3, concurrent=True)"
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: concurrent must be a bool, not int$"):
        BloomFilter(10, concurrent=1)
    with pytest.raises(TypeError):
        BloomFilter(10, 0.5, 0, True)
    closed = BloomFilter(10, 0.5, seed=3)
    closed.close()
    assert repr(closed) == "<closed BloomFilter(capacity=10, fpr=0.5, seed=3)>"


def test_from_bytes_takes_the_mode_of_the_new_filter():
    source = BloomFilter(500, concurrent=True)
    source.update(range(300))
    data = source.to_bytes()
    assert BloomFilter.from_bytes(data).concurrent is False
    loaded = BloomFilter.from_bytes(data, concurrent=True)
    assert loaded.concurrent is True
    assert loaded.to_bytes() == data
    assert loaded.add(12345) is True
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: concurrent must be a bool, not str$"):
        BloomFilter.from_bytes(data, concurrent="yes")


def test_other_threads_run_during_a_long_update_over_a_c_iterable():
    f = BloomFilter(3_000_000)
    stamps, stop = array.array("d"), []

    def ticker():
        while not stop:
            stamps.append(time.perf_counter())

    thread = threading.Thread(target=ticker)
    thread.start()
    try:
        while len(stamps) < 1000:
            time.sleep(0.001)
        start = time.perf_counter()
        added = f.update(range(3_000_000))
        end = time.perf_counter()
    finally:
        stop.append(True)
        thread.join(60)
    # The other thread made progress all through the call: it ran in at least three of its four
    # quarters, and never waited as long as a third of it. (The second is what this test asked at
    # first. Amendment 16 dropped it when it failed once, and blamed a busy machine; the cause was
    # the call's pauses coming faster than the switch interval - ticket #15, SPEC T6a. With that
    # put right the bound holds, and it is back.)
    inside = [s for s in stamps if start <= s <= end]
    longest_wait = max(b - a for a, b in zip([start, *inside], [*inside, end], strict=True))
    quarters = {min(3, int(4 * (s - start) / (end - start))) for s in inside}
    assert added > 2_900_000
    assert len(quarters) >= 3, f"the other thread ran in quarters {sorted(quarters)} of a {end - start:.3f}s call"
    assert longest_wait < (end - start) / 3, f"the other thread waited {longest_wait:.3f}s of {end - start:.3f}s"


class Interrupted(Exception):
    pass


def interrupt_after(seconds):
    def handler(signum, frame):
        raise Interrupted

    previous = signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    return previous


def stop_interrupting(previous):
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


def test_a_signal_interrupts_a_long_update_and_the_keys_before_it_stay():
    total = 20_000_000
    f = BloomFilter(total)
    keys = iter(range(total))
    previous = interrupt_after(0.05)
    try:
        with pytest.raises(Interrupted):
            f.update(keys)
    finally:
        stop_interrupting(previous)
    next_key = next(keys, None)
    assert next_key is not None, "update() ran to the end: the signal was only seen after it returned"
    assert 0 < next_key < total
    # Everything taken from the iterator was added; the keys after it were not.
    assert f.count_fixed(int_block(max(0, next_key - 100_000), min(next_key, 100_000)), 8, domain="int") == min(
        next_key, 100_000)
    assert f.count_fixed(int_block(total - 100_000, 100_000), 8, domain="int") < 100


@MODES
def test_a_signal_interrupts_a_long_add_fixed(concurrent):
    total = 6_000_000
    f = BloomFilter(total, concurrent=concurrent)
    block = int_block(0, total)
    previous = interrupt_after(0.02)
    try:
        with pytest.raises(Interrupted):
            f.add_fixed(block, 8, domain="int")
    finally:
        stop_interrupting(previous)
    present = f.count_fixed(block, 8, domain="int")
    assert f.count_fixed(block[:8], 8, domain="int") == 1
    assert present < total - 1_000_000, "add_fixed() ran to the end: the signal was only seen after it returned"
