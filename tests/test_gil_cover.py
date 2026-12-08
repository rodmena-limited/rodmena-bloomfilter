"""Where the GIL is the writers' lock, and where the filter's own mutex is (SPEC 17 L22).

A non-concurrent filter lets one writer in at a time. From CPython 3.13 on a bulk add works with
the thread state released, so the filter has a mutex of its own. On a build with a GIL that mutex
matters only while such a thread is at work: every other writer holds the GIL for the whole of
its write section, and the GIL keeps those apart as it did in 1.0.0. A thread that is about to
release the thread state for work on a filter says so on the filter first. A single add looks
for that and takes the mutex only then. Locking and unlocking it for every add cost 34 CPU
cycles of 162 on the wheel for CPython 3.13.

A writer of one key that does need the mutex gives up the GIL before it waits for it. The mutex
is handed on in the order of arrival, and a thread that waited for it with the GIL to get back
kept every other writer out until it had the GIL: with snapshots being taken, the round of
tests/test_gate4.py for a Counting filter outlasted its 34 seconds on the house CI three times.

Single keys written through the mutex are slow all the same, so the first of them calls the
bulk add back: it goes on under the GIL, sharing it with the other writers as every add did in
1.0.0, and tries to leave the GIL again after a few pauses.

The dev build counts for each thread its write sections that began under the thread state and
needed the mutex, and how many of those gave the thread state up for it. For the process it
counts the bulk adds called back and the threads that took a filter's mutex without the thread
state and had not said so. That last count has to stay where it is.
"""
import array
import pickle
import subprocess
import sys
import sysconfig
import threading
import time

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter, _ext

pytestmark = pytest.mark.skipif(not _ext.build_info()["testing"],
                                reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
HAS_MUTEX = sys.version_info >= (3, 13)
HAS_GIL = not sysconfig.get_config_var("Py_GIL_DISABLED")
GIL_COVERS = HAS_MUTEX and HAS_GIL
needs_both = pytest.mark.skipif(not GIL_COVERS, reason="NOT RUN: needs a build with a GIL and a mutex (3.13 or later)")
CLASSES = {"classic": BloomFilter, "blocked": BlockedBloomFilter, "counting": CountingBloomFilter}
PLAIN = pytest.mark.parametrize("name", list(CLASSES))
EVERY = pytest.mark.parametrize("name", [*CLASSES, "scalable"])
AT = array.array("q", range(512)).tobytes()        # 4096 bytes: the most that keeps the thread state
BULK = 1_000_000


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def locks(work):
    before = _ext._t_attached_locks()
    work()
    return _ext._t_attached_locks() - before


def stepped_out(work):
    """(sections that needed the mutex, those that gave up the thread state for it) during work()."""
    before = _ext._t_attached_locks(), _ext._t_stepped_out()
    work()
    return _ext._t_attached_locks() - before[0], _ext._t_stepped_out() - before[1]


@EVERY
def test_a_write_that_keeps_the_thread_state_takes_the_mutex_only_where_no_gil_covers_it(name):
    f = ScalableBloomFilter(100) if name == "scalable" else CLASSES[name](10_000)

    def work():
        for key in range(1000):
            f.add(key)
        f.update(range(1000, 3000))                # 8 chunks of 256 keys
        f.add_fixed(AT, 8, domain="int")           # 2 chunks
        if name == "counting":
            for key in range(100):
                f.remove(key)
        elif name != "scalable":
            f.__ior__(f.copy())
        if name != "scalable":                     # its clear() is no write section of this kind
            f.clear()

    taken = locks(work)
    sections = 1000 + 8 + 2 + {"counting": 100, "scalable": -1}.get(name, 1) + 1
    if not HAS_MUTEX or HAS_GIL:
        assert taken == 0                          # the GIL is the lock, as before 3.13
    else:
        assert taken == sections                   # without a GIL every one of them needs it


@needs_both
@PLAIN
def test_while_a_bulk_add_works_without_the_gil_a_single_add_takes_the_mutex_and_afterwards_does_not(name):
    cls = CLASSES[name]
    f, block, stop, passes, found = cls(2 * BULK), ints(0, BULK), threading.Event(), [], []
    unannounced = _ext._t_unannounced()

    def bulk():
        while not stop.is_set():
            f.add_fixed(block, 8, domain="int")    # 8 MB: 3907 write sections without the GIL
            passes.append(1)

    def single():
        before, out, key, deadline = _ext._t_attached_locks(), _ext._t_stepped_out(), BULK, time.monotonic() + 20
        while _ext._t_attached_locks() == before and time.monotonic() < deadline:
            f.add(key)
            key += 1
        found.append((_ext._t_attached_locks() - before, key, _ext._t_stepped_out() - out))

    threads = [threading.Thread(target=job, daemon=True) for job in (bulk, single)]
    for t in threads:
        t.start()
    threads[1].join(60)
    stop.set()
    threads[0].join(60)
    assert [t.is_alive() for t in threads] == [False, False]       # nobody is left waiting for a lock
    taken, upto, out = found[0]
    assert taken >= 1, found
    assert out == taken, found                     # and it waited for the mutex without the GIL
    # nobody works without the GIL now, and the GIL covers the adds again
    assert locks(lambda: [f.add(key) for key in range(upto, upto + 1000)]) == 0
    # the keys of both threads are in, as one thread puts them in
    serial = cls(2 * BULK)
    for _ in passes:
        serial.add_fixed(block, 8, domain="int")
    serial.update(range(BULK, upto + 1000))
    assert f.to_bytes() == serial.to_bytes()
    assert _ext._t_unannounced() == unannounced


def while_a_bulk_add_works(f, work, keys=4 * BULK):
    """work() in this thread, begun once another thread's add_fixed has given up the thread state."""
    block, began, result = ints(0, keys), _ext._t_detaches(), []
    bulk = threading.Thread(target=lambda: f.add_fixed(block, 8, domain="int"), daemon=True)
    bulk.start()
    deadline = time.monotonic() + 20
    while _ext._t_detaches() == began and time.monotonic() < deadline:
        time.sleep(0.0002)
    try:
        result.append(work())
    finally:
        bulk.join(120)
    assert not bulk.is_alive()
    return result[0]


WRITES = {"add": lambda f: f.add(-1), "update": lambda f: f.update(range(-300, 0)),      # two chunks
          "remove": lambda f: f.remove(-1001)}


@needs_both
@pytest.mark.parametrize("name,write", [(name, write) for name in [*CLASSES, "scalable"] for write in ("add", "update")]
                         + [("counting", "remove")])
def test_a_writer_of_one_key_that_needs_the_mutex_waits_for_it_without_the_gil(name, write):
    f = ScalableBloomFilter(4 * BULK) if name == "scalable" else CLASSES[name](8 * BULK)
    f.update(range(-2000, -1000))                  # keys for remove() to take out again
    unannounced = _ext._t_unannounced()
    needed, out = while_a_bulk_add_works(f, lambda: stepped_out(lambda: WRITES[write](f)))
    assert needed >= 1, "the bulk add was over before the write came"
    assert out == needed
    assert _ext._t_unannounced() == unannounced    # and had said so itself


@needs_both
@pytest.mark.parametrize("name", ["classic", "counting"])
def test_a_call_that_reads_more_than_the_filter_waits_for_the_mutex_with_the_gil(name):
    """clear() and |= keep the thread state while they wait: the other filter of |= is held still by the GIL."""
    cls = CLASSES[name]
    f, other = cls(8 * BULK), cls(8 * BULK)
    call = f.clear if name == "counting" else lambda: f.__ior__(other)
    needed, out = while_a_bulk_add_works(f, lambda: stepped_out(call))
    assert needed == 1, "the bulk add was over before the call came"
    assert out == 0


@needs_both
@EVERY
def test_a_bulk_add_goes_on_under_the_gil_once_another_thread_writes_to_the_filter(name):
    """Writing single keys through the mutex is slow: 39,000 adds a second beside a bulk add, against 1.3
    million when both share the GIL as they did in 1.0.0. The first such write calls the bulk add back."""
    f = ScalableBloomFilter(8 * BULK) if name == "scalable" else CLASSES[name](16 * BULK)
    back, usual = _ext._t_called_back(), sys.getswitchinterval()

    def work():
        first, deadline = stepped_out(lambda: f.add(-1)), time.monotonic() + 20
        while _ext._t_called_back() == back and time.monotonic() < deadline:
            time.sleep(0.0005)
        return first, _ext._t_called_back() - back, locks(lambda: [f.add(key) for key in range(-1001, -1)])

    sys.setswitchinterval(0.05)                    # the bulk add pauses every 75 ms and stays for four pauses
    try:
        first, came, then = while_a_bulk_add_works(f, work, keys=8 * BULK)
    finally:
        sys.setswitchinterval(usual)
    assert first == (1, 1), "the bulk add was over before the single add came"
    assert came == 1
    assert then == 0                               # a thousand adds in this thread's turn, and no mutex


BESIDE = {"classic": 8 * BULK, "blocked": 16 * BULK, "counting": 4 * BULK}   # about a second of work each


@needs_both
@PLAIN
def test_a_bulk_add_that_was_called_back_keeps_the_gil_beside_a_second_bulk_add(name):
    """A second bulk add begins after the first was called back, and works without the GIL. The first
    takes the mutex for its chunks now and keeps the GIL. With the GIL given up for a chunk it would
    be announced and would have knocked: the second came back under the GIL for it, found the first
    announced, knocked in turn, and so on to the end. In a trial the first gave the GIL up 125 to
    11,971 times that way and the two were called back 2 to 10 times."""
    f, block, seen = CLASSES[name](32 * BULK), ints(0, BESIDE[name]), []
    began, back, usual = _ext._t_detaches(), _ext._t_called_back(), sys.getswitchinterval()

    def first():
        seen.append(stepped_out(lambda: f.add_fixed(block, 8, domain="int")))

    one = threading.Thread(target=first, daemon=True)
    two = threading.Thread(target=lambda: f.add_fixed(block, 8, domain="int"), daemon=True)
    sys.setswitchinterval(0.05)                    # the first stays under the GIL for four pauses of 75 ms
    try:
        one.start()
        deadline = time.monotonic() + 20
        while _ext._t_detaches() == began and time.monotonic() < deadline:
            time.sleep(0.0002)
        called = stepped_out(lambda: f.add(-1))
        while _ext._t_called_back() == back and time.monotonic() < deadline:
            time.sleep(0.0005)
        two.start()
        one.join(120)
        two.join(120)
    finally:
        sys.setswitchinterval(usual)
    assert not one.is_alive() and not two.is_alive()
    assert called == (1, 1), "the first bulk add was over before the single add came"
    met, gave_up = seen[0]
    assert met >= 1, "the first bulk add had ended or left the GIL again before the second was at work"
    assert gave_up == 0
    assert _ext._t_called_back() - back == 1       # and the second was never called back


@needs_both
@PLAIN
def test_a_bulk_add_that_was_called_back_leaves_the_gil_again_when_it_is_left_alone(name):
    """It cannot see whether the other writers have gone, so after a few pauses it tries."""
    f = CLASSES[name](32 * BULK)

    def work():
        f.add(-1)                                  # calls it back
        left, deadline = _ext._t_detaches(), time.monotonic() + 20
        while _ext._t_detaches() == left and time.monotonic() < deadline:
            time.sleep(0.001)
        return _ext._t_detaches() - left, stepped_out(lambda: f.add(-2))

    again, second = while_a_bulk_add_works(f, work, keys=16 * BULK)
    assert again == 1, "the bulk add ended before it had left the GIL again"
    assert second == (1, 1)                        # away again: a writer needs the mutex once more


@needs_both
@PLAIN
def test_a_bulk_add_that_waits_for_the_gil_at_a_pause_keeps_no_writer_waiting_for_the_mutex(name):
    """A bulk add looks at signals from time to time and needs the GIL for that. While it waits
    for it, it is not writing, and the thread that has the GIL writes without the mutex."""
    f, usual = CLASSES[name](8 * BULK), sys.getswitchinterval()
    paused, unannounced = _ext._t_pauses(), _ext._t_unannounced()

    def work():
        sys.setswitchinterval(60)                  # from here this thread keeps the GIL until it lets go of it
        try:
            deadline = time.monotonic() + 20
            while _ext._t_pauses() == paused and time.monotonic() < deadline:
                pass                               # the bulk add comes to its pause and waits for the GIL
            came = _ext._t_pauses() - paused
            return came, locks(lambda: [f.add(key) for key in range(-1000, 0)])
        finally:
            sys.setswitchinterval(usual)

    came, taken = while_a_bulk_add_works(f, work, keys=16 * BULK)
    assert came == 1, "the bulk add did not come to a pause"
    assert taken == 0
    assert all(key in f for key in range(-1000, 0))
    assert _ext._t_unannounced() == unannounced    # after the pause it wrote on as an announced thread


@EVERY
def test_every_thread_that_takes_the_mutex_without_the_thread_state_has_said_so(name, tmp_path):
    cls = ScalableBloomFilter if name == "scalable" else CLASSES[name]
    f, before = cls(1000 if name == "scalable" else 200_000), _ext._t_unannounced()
    detaches = _ext._t_detaches()
    f.add_fixed(ints(0, 100_000), 8, domain="int")
    values = [b"%d" % i for i in range(20_000)]
    offsets = array.array("I", [0])
    for value in values:
        offsets.append(offsets[-1] + len(value))
    f.add_var(offsets, b"".join(values))
    f.save(tmp_path / "f.rbf")                     # copies block by block, each under the mutex, without the GIL
    assert pickle.loads(pickle.dumps(f)).to_bytes() == f.copy().to_bytes() == cls.load(tmp_path / "f.rbf").to_bytes()
    f.close()
    if HAS_MUTEX:
        assert _ext._t_detaches() - detaches >= 2  # the two bulk adds did release it
    assert _ext._t_unannounced() == before


FORKED = r"""
import array, os, signal, sys, threading, time
import rodmena_bloomfilter as rbf
from rodmena_bloomfilter import _ext

cls, forks = getattr(rbf, sys.argv[1]), int(sys.argv[2])
f = cls(2_000_000, 0.01)
block = array.array("q", range(1_000_000)).tobytes()
stop = []

def bulk():
    while not stop:
        f.add_fixed(block, 8, domain="int")

writer = threading.Thread(target=bulk, daemon=True)     # a script that fails ends, and its test with it
writer.start()
time.sleep(0.05)
waited = _ext._t_attached_locks()
f.add(-1)
parent_waits = _ext._t_attached_locks() - waited      # 1: the bulk add is at work
bad = []
for i in range(forks):
    pid = os.fork()
    if pid == 0:
        code = 4
        try:
            signal.alarm(30)
            before = _ext._t_attached_locks()
            for key in range(200):
                f.add(10_000_000 + key)
            covered = _ext._t_attached_locks() == before
            f.add_fixed(block[:80_000], 8, domain="int")   # without the GIL: this one takes the mutex
            code = 0 if covered and 10_000_199 in f else 3
        finally:
            os._exit(code)
    status = os.waitpid(pid, 0)[1]
    if status != 0:
        bad.append(status)
        break
    time.sleep(0.003)
stop.append(True)
writer.join()
print(f"children={i + 1} failed={bad} parent_waits={parent_waits}")
"""


@needs_both
@PLAIN
def test_a_child_forked_while_a_bulk_add_works_is_covered_by_its_gil(name):
    """The thread that had said it works without the GIL does not exist in the child."""
    done = subprocess.run([sys.executable, "-W", "ignore::DeprecationWarning", "-c", FORKED,
                           CLASSES[name].__name__, "20"], capture_output=True, text=True, timeout=600, check=False)
    assert done.stdout.strip() == "children=20 failed=[] parent_waits=1", done.stdout + done.stderr[-2000:]
    assert done.returncode == 0
