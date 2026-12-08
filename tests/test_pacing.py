"""How a long call shares the interpreter with other threads (SPEC T6a-T6c).

On a build with a GIL the interpreter hands it over reliably only to a thread that has waited
for one switch interval; a call that lets go more often than that keeps resetting the wait. So a
long call pauses 1.5 switch intervals after it last got the GIL, never sooner.
"""
import array
import itertools
import os
import statistics
import sys
import sysconfig
import threading
import time

import pytest

from rodmena_bloomfilter import BloomFilter, ScalableBloomFilter, _ext

FREE_THREADED = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
needs_hooks = pytest.mark.skipif(not _ext.build_info()["testing"],
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
needs_gil = pytest.mark.skipif(FREE_THREADED, reason="NOT RUN: a free-threaded build has no GIL to hand over")
slow = pytest.mark.skipif(not os.environ.get("RBF_SLOW"), reason="NOT RUN: slow, set RBF_SLOW=1")
KEYS = 3_000_000


def watched(work):
    """Run work() while another thread notes the time whenever it runs.
    Returns (the times it noted during the call, when the call began, when it ended)."""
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
        work()
        end = time.perf_counter()
    finally:
        stop.append(True)
        thread.join(60)
    return [s for s in stamps if start <= s <= end], start, end


def longest_wait(stamps, start, end):
    points = [start, *stamps, end]
    return max(b - a for a, b in itertools.pairwise(points))


def pauses_of(work):
    """(pauses made by work(), seconds it took)."""
    before, start = _ext._t_pauses(), time.perf_counter()
    work()
    return _ext._t_pauses() - before, time.perf_counter() - start


@pytest.fixture
def switch_interval():
    old = sys.getswitchinterval()
    yield sys.setswitchinterval
    sys.setswitchinterval(old)


@needs_hooks
def test_a_long_update_pauses_no_sooner_than_one_and_a_half_switch_intervals(switch_interval):
    switch_interval(0.05)
    f = BloomFilter(KEYS)
    pauses, seconds = pauses_of(lambda: f.update(range(KEYS)))
    assert seconds > 0.02  # the call is long against a chunk of keys, or nothing is shown
    assert pauses <= seconds / 0.075, f"{pauses} pauses in {seconds:.3f} s at a switch interval of 50 ms"


@needs_hooks
@pytest.mark.parametrize("cls", [BloomFilter, ScalableBloomFilter])
@pytest.mark.parametrize("call", ["update", "contains_many", "add_fixed", "count_fixed"])
def test_every_long_call_keeps_pausing_at_that_pace(switch_interval, call, cls):
    switch_interval(0.002)  # a pause is due every 3 ms
    f = cls(100_000)
    f.update(range(100_000))  # a Scalable filter then has its stages: the calls below add few keys or none
    block = array.array("q", range(3 * KEYS)).tobytes()  # the batch calls are several times faster
    work = {"update": lambda: f.update(range(KEYS)), "contains_many": lambda: f.contains_many(range(KEYS)),
            "add_fixed": lambda: f.add_fixed(block, 8, domain="int"),
            "count_fixed": lambda: f.count_fixed(block, 8, domain="int")}[call]
    pauses, seconds = pauses_of(work)
    assert seconds > 0.03
    assert 0.3 * seconds / 0.003 - 1 <= pauses <= seconds / 0.003, f"{pauses} pauses in {seconds:.3f} s"


@needs_hooks
def test_the_pace_stays_within_half_a_millisecond_and_a_tenth_of_a_second(switch_interval):
    f = BloomFilter(100_000)
    switch_interval(10.0)  # signals must still be seen: a pause every 100 ms at the latest
    pauses, seconds = pauses_of(lambda: f.update(range(4 * KEYS)))
    assert seconds > 0.25
    assert int(seconds / 0.1) - 1 <= pauses <= seconds / 0.1, f"{pauses} pauses in {seconds:.3f} s"
    assert pauses >= 1
    switch_interval(1e-6)  # and never a pause per chunk of keys: at most one every 0.5 ms
    pauses, seconds = pauses_of(lambda: f.update(range(KEYS)))
    assert 0.3 * seconds / 0.0005 - 1 <= pauses <= seconds / 0.0005, f"{pauses} pauses in {seconds:.3f} s"


@needs_hooks
def test_a_short_call_does_not_pause():
    """A call pauses when it has had the GIL for one and a half switch intervals, 7.5 ms as a rule.
    Until 8 December this asserted that 200 calls of 2,000 keys made no pause at all. Under ASan on a
    CI node three of them were kept off the processor for longer than that and paused, as they should
    (pipeline 8863). So every call is timed, and the ones that were over in time must not have paused."""
    f = BloomFilter(100_000)
    pace, short = 1.5 * sys.getswitchinterval(), 0
    for _ in range(200):
        before, start = _ext._t_pauses(), time.perf_counter()
        f.update(range(2000))
        if time.perf_counter() - start < pace:
            short += 1
            assert _ext._t_pauses() == before
    assert short >= 100, f"only {short} of 200 calls of 2,000 keys were over within {pace * 1000:.1f} ms"


@needs_hooks
@needs_gil
def test_with_a_thread_waiting_every_pause_hands_the_gil_over(switch_interval):
    # A pause that comes before the waiting thread has waited one interval is a pause for nothing: it
    # only starts that thread's wait again. Counted from the moment the call got the GIL back, none does.
    switch_interval(0.05)
    f = BloomFilter(100_000)
    before = _ext._t_pauses()
    stamps, start, end = watched(lambda: f.update(range(4 * KEYS)))
    pauses = _ext._t_pauses() - before
    # The call's turns show as gaps in the other thread's notes: 75 ms or more each. Shorter gaps are
    # the other thread kept off the CPU while it had the GIL, which a busy machine does every few ms.
    turns_of_the_other = 1 + sum(b - a > 0.04 for a, b in itertools.pairwise(stamps)) if stamps else 0
    assert pauses >= 3, f"{pauses} pauses in a {end - start:.3f} s update"
    assert turns_of_the_other >= 0.75 * pauses, f"{pauses} pauses, the other thread ran {turns_of_the_other} times"


@needs_gil
def test_another_thread_runs_in_every_eighth_of_ten_long_updates():
    for call in range(10):
        f = BloomFilter(KEYS)
        stamps, start, end = watched(lambda f=f: f.update(range(KEYS)))
        eighths = {min(7, int(8 * (s - start) / (end - start))) for s in stamps}
        assert eighths == set(range(8)), \
            f"call {call}: the other thread ran in eighths {sorted(eighths)} of a {end - start:.3f} s update"


@slow
@needs_gil
def test_another_thread_waits_little_longer_than_it_does_for_python_code():
    def busy(seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            pass

    ours, pythons = [], []
    for _ in range(40):
        f = BloomFilter(KEYS)
        stamps, start, end = watched(lambda f=f: f.update(range(KEYS)))
        ours.append(longest_wait(stamps, start, end))
        took = end - start
        pythons.append(longest_wait(*watched(lambda took=took: busy(took))))
    ours_median, python_median = statistics.median(ours), statistics.median(pythons)
    assert python_median > 0.5 * sys.getswitchinterval()  # the measurement sees the interpreter's own switching
    assert ours_median <= 2.5 * python_median, \
        f"longest wait: {ours_median * 1000:.1f} ms during update, {python_median * 1000:.1f} ms during Python code"
