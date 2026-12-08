"""File-backed filters across processes (S2, S4, S6-S11): other processes, kill, fork, crash.

These tests were written after the code they exercise; what shows that they can fail is the
planted-defect builds in tools/degenerate.py (no lock, lock kept after close, descriptor kept in
a forked child, mapping inherited by a child, flush without msync).
"""
import array
import os
import pathlib
import resource
import shutil
import signal
import subprocess
import sys
import time

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, LockedError

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import filekit  # noqa: E402

BOTH = pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter], ids=["classic", "blocked"])


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def locked(cls, path, **kwargs):
    try:
        cls.open(path, **kwargs).close()
    except LockedError:
        return True
    return False


COUNT = """
f = CLASSES[sys.argv[2]].open(sys.argv[1], readonly=True)
print(f.count_fixed(ints(0, int(sys.argv[3])), 8, domain="int"), f.readonly)
"""


@BOTH
def test_another_process_reads_what_was_written_even_before_any_flush(cls, tmp_path):
    path = tmp_path / "f.rbf"
    f = cls.create(path, 50_000)
    f.add_fixed(ints(0, 20_000), 8, domain="int")
    # No flush, and the writer still has the file: the reader maps the same pages.
    assert filekit.run(COUNT, path, cls.__name__, 20_000) == (0, "20000 True", "")
    f.add_fixed(ints(20_000, 20_000), 8, domain="int")
    assert filekit.run(COUNT, path, cls.__name__, 40_000) == (0, "40000 True", "")
    f.close()
    assert filekit.run(COUNT, path, cls.__name__, 40_000) == (0, "40000 True", "")


HOLD = """
cls = CLASSES[sys.argv[2]]
f = cls.create(sys.argv[1], 10_000, concurrent=sys.argv[3] == "shared")
f.add_fixed(ints(0, 5000), 8, domain="int")
if sys.argv[4].startswith("fork"):             # a child of the writer that outlives it
    started, start = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(1)                            # only the writer's own output is waited for
        os.write(start, b"x")                  # the child runs: its fork handler has closed the file by now
        time.sleep(120)
        os._exit(0)
    if sys.argv[4] == "fork":
        os.read(started, 1)                    # "fork-unseen": do not wait for the child to have run
    print(pid, flush=True)
print("holding", flush=True)
command = sys.stdin.readline().strip()         # blocks until the test says what to do
if command == "close":
    f.close()
    print("closed", flush=True)
    sys.stdin.readline()
"""


@BOTH
@pytest.mark.parametrize("ending", ["close", "exit", "kill"])
def test_the_lock_follows_the_writer_in_another_process(cls, ending, tmp_path):
    path = tmp_path / "f.rbf"
    writer = filekit.spawn(HOLD, path, cls.__name__, "exclusive", "plain")
    try:
        assert writer.stdout.readline().strip() == "holding"
        assert locked(cls, path) and locked(cls, path, concurrent=True)
        assert not locked(cls, path, readonly=True)
        if ending == "close":                      # the process lives on; only the handle is closed
            writer.stdin.write("close\n")
            writer.stdin.flush()
            assert writer.stdout.readline().strip() == "closed"
        elif ending == "exit":
            writer.stdin.write("exit\n")
            writer.stdin.flush()
            assert writer.wait(60) == 0
        else:
            writer.send_signal(signal.SIGKILL)
            assert writer.wait(60) == -signal.SIGKILL
        f = cls.open(path)                         # at once: no waiting, no stale lock
        assert f.count_fixed(ints(0, 5000), 8, domain="int") == 5000
        f.close()
    finally:
        writer.kill()
        writer.wait(60)


@BOTH
def test_a_killed_writer_frees_the_lock_while_its_forked_child_lives(cls, tmp_path):
    path = tmp_path / "f.rbf"
    writer = filekit.spawn(HOLD, path, cls.__name__, "exclusive", "fork")
    child = None
    try:
        child = int(writer.stdout.readline())
        assert writer.stdout.readline().strip() == "holding"
        assert locked(cls, path)
        writer.send_signal(signal.SIGKILL)
        assert writer.wait(60) == -signal.SIGKILL
        os.kill(child, 0)                          # raises if the child is gone: it must still be there
        assert not locked(cls, path)
        assert cls.open(path).count_fixed(ints(0, 5000), 8, domain="int") == 5000
    finally:
        writer.kill()
        writer.wait(60)
        if child:
            os.kill(child, signal.SIGKILL)


@BOTH
def test_a_writer_killed_before_its_forked_child_has_run_frees_the_lock_within_a_second(cls, tmp_path):
    """Between fork() and the child's first instruction the child holds the file as its parent
    does, and nothing can prevent that. A writer killed in that moment leaves the lock to the
    child until the child runs (measured: up to 14 ms). Never longer than a second."""
    freed = []
    for attempt in range(8):                       # the moment is short: several chances to land in it
        path = tmp_path / f"f{attempt}.rbf"
        writer = filekit.spawn(HOLD, path, cls.__name__, "exclusive", "fork-unseen")
        child = None
        try:
            child = int(writer.stdout.readline())
            assert writer.stdout.readline().strip() == "holding"
            writer.send_signal(signal.SIGKILL)
            assert writer.wait(60) == -signal.SIGKILL
            began = time.monotonic()
            while locked(cls, path) and time.monotonic() - began < 5:
                time.sleep(0.001)
            freed.append(time.monotonic() - began)
            assert freed[-1] < 1.0
            os.kill(child, 0)                      # the child outlived all of it
            assert cls.open(path).count_fixed(ints(0, 5000), 8, domain="int") == 5000
        finally:
            writer.kill()
            writer.wait(60)
            if child:
                os.kill(child, signal.SIGKILL)
    assert len(freed) == 8


def test_concurrent_writers_in_other_processes_share_and_keep_an_exclusive_writer_out(tmp_path):
    path = tmp_path / "f.rbf"
    writer = filekit.spawn(HOLD, path, "BloomFilter", "shared", "plain")
    try:
        assert writer.stdout.readline().strip() == "holding"
        assert locked(BloomFilter, path) and not locked(BloomFilter, path, concurrent=True)
    finally:
        writer.kill()
        writer.wait(60)
    assert not locked(BloomFilter, path)


@BOTH
def test_a_forked_child_cannot_use_the_handle_and_cannot_disturb_the_parent(cls, tmp_path):
    path = tmp_path / "f.rbf"
    f, heap = cls.create(path, 10_000), cls(10_000)
    f.add_fixed(ints(0, 3000), 8, domain="int")
    heap.add_fixed(ints(0, 3000), 8, domain="int")
    read_end, write_end = os.pipe()
    pid = os.fork()
    if pid == 0:                                   # the child: report through the pipe, never return into pytest
        code = 1
        try:
            refused = 0
            calls = (lambda: f.add(1), lambda: 1 in f, lambda: f.update([1]), lambda: f.contains_many([1]), f.to_bytes,
                     f.flush, f.clear, lambda: f.add_fixed(ints(0, 1), 8), lambda: f.count_fixed(ints(0, 1), 8))
            for call in calls:
                try:
                    call()
                except ValueError as e:
                    refused += str(e) == ("RBF_E_FORKED: a file-backed filter cannot be used in a forked child; "
                                          "open the file again")
            report = [refused == len(calls), f.closed is True, f.close() is None, f.capacity == 10_000,
                      heap.count_fixed(ints(0, 3000), 8, domain="int") == 3000, heap.add("child") is True,
                      locked(cls, path),           # the parent still holds the file
                      cls.open(path, readonly=True).count_fixed(ints(0, 3000), 8, domain="int") == 3000]
            del f                                  # destroying the dead handle must touch nothing
            os.write(write_end, bytes(report))
            code = 0
        finally:
            os._exit(code)
    os.close(write_end)
    _, status = os.waitpid(pid, 0)
    report = os.read(read_end, 100)
    os.close(read_end)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
    assert list(report) == [1] * 8
    assert f.closed is False and "child" not in heap
    assert f.add_fixed(ints(3000, 3000), 8, domain="int") > 2950       # the parent's handle works on ...
    assert locked(cls, path)                                            # ... and still holds the file
    f.close()
    assert cls.open(path).count_fixed(ints(0, 6000), 8, domain="int") == 6000


WRITE = """
f = CLASSES[sys.argv[2]].open(sys.argv[1], concurrent=True)
start, n = int(sys.argv[3]), int(sys.argv[4])
sys.stdin.readline()                           # all four start together
for a in range(start, start + n, 10_000):
    f.add_fixed(ints(a, 10_000), 8, domain="int")
f.close()
"""


@BOTH
def test_four_processes_writing_one_file_equal_one_filter_given_all_the_keys(cls, tmp_path):
    path, n = tmp_path / "f.rbf", 500_000
    cls.create(path, 4 * n, 2.0**-10, concurrent=True).close()
    writers = [filekit.spawn(WRITE, path, cls.__name__, i * n, n) for i in range(4)]
    for w in writers:
        w.stdin.write("go\n")
        w.stdin.flush()
    assert [w.wait(300) for w in writers] == [0, 0, 0, 0]
    serial = cls(4 * n, 2.0**-10)
    serial.add_fixed(ints(0, 4 * n), 8, domain="int")
    assert filekit.read(path)[128:] == serial.to_bytes()[128:-8]


CRASH = """
f = CLASSES[sys.argv[2]].create(sys.argv[1], 100_000)
f.add_fixed(ints(0, 60_000), 8, domain="int")
for i in range(60_000, 60_500):
    f.add(i)
print("added", flush=True)
os.kill(os.getpid(), signal.SIGKILL)           # no flush, no close, no interpreter shutdown
"""


@BOTH
def test_keys_survive_a_killed_writer_that_never_flushed(cls, tmp_path):
    path = tmp_path / "f.rbf"
    code, out, _ = filekit.run(CRASH, path, cls.__name__)
    assert (code, out) == (-signal.SIGKILL, "added")
    expected = cls(100_000)
    expected.add_fixed(ints(0, 60_500), 8, domain="int")
    assert filekit.read(path)[128:] == expected.to_bytes()[128:-8]
    f = cls.open(path)                             # and the lock died with the process
    assert f.count_fixed(ints(0, 60_500), 8, domain="int") == 60_500


# The limit is on for create alone. What the interpreter writes on its way out (the coverage
# build writes its counters then) is no part of the test and must not be cut short by it.
LIMITED = """
import resource
soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (4096, hard))
try:
    BloomFilter.create(sys.argv[1], 1_000_000)
except OSError as e:
    print(type(e).__name__, e.errno, e.filename == sys.argv[1], sorted(os.listdir(os.path.dirname(sys.argv[1]))))
finally:
    resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
print("limit", resource.getrlimit(resource.RLIMIT_FSIZE)[0] == soft)
"""


# What the file system itself does with a request for 1 MiB under a file size limit: the library
# is not asked. One that compresses or copies on write may grant it whatever the limit is (a CI
# node did, December 2026: posix_fallocate succeeded under a limit of 4096 bytes, where
# ftruncate and pwrite were refused).
UNDER_A_LIMIT = """
import os, resource, signal, sys
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[2]), hard))
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
try:
    os.posix_fallocate(fd, 0, 1 << 20)
    print("granted", os.fstat(fd).st_size)
except OSError as e:
    print("refused", e.errno)
"""


def fallocate_under_a_limit(folder, limit):
    done = subprocess.run([sys.executable, "-c", UNDER_A_LIMIT, str(folder / "probe"), str(limit)],
                          capture_output=True, text=True, timeout=60, check=True)
    (folder / "probe").unlink()
    return done.stdout.strip()


def test_the_probe_of_the_file_size_limit_can_answer_either_way(tmp_path):
    import errno
    assert fallocate_under_a_limit(tmp_path, 1 << 21) == f"granted {1 << 20}"      # room under the limit
    assert fallocate_under_a_limit(tmp_path, 4096) in (f"refused {errno.EFBIG}", f"granted {1 << 20}")


def test_create_fails_cleanly_when_the_kernel_refuses_the_space(tmp_path):
    """The real thing, not an injected error: the kernel refuses a file larger than the limit."""
    import errno
    path = tmp_path / "f.rbf"
    assert resource.getrlimit(resource.RLIMIT_FSIZE)[0] != 4096
    if fallocate_under_a_limit(tmp_path, 4096) != f"refused {errno.EFBIG}":
        pytest.skip("NOT RUN: this file system grants fallocate beyond the file size limit")
    assert filekit.run(LIMITED, path) == (0, f"OSError {errno.EFBIG} True []\nlimit True", "")


FLUSH = """
f = BloomFilter.create(sys.argv[1], 100_000)
f.add(1)
print("size", 128 + f.size_in_bytes, flush=True)
f.flush()
"""


def test_flush_is_an_msync_ms_sync_over_the_whole_file_as_seen_by_strace(tmp_path):
    strace = shutil.which("strace")
    if strace is None:
        pytest.skip("NOT RUN: strace is not installed")
    log = tmp_path / "trace"
    command = [strace, "-f", "-e", "trace=msync", "-o", str(log), sys.executable, "-c",
               filekit.PRELUDE + FLUSH, str(tmp_path / "f.rbf")]
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    if "ptrace" in done.stderr or "PTRACE" in done.stderr:
        pytest.skip(f"NOT RUN: strace may not trace here ({done.stderr.strip()[:80]})")
    assert done.returncode == 0, done.stderr
    size = int(done.stdout.split()[1])
    calls = [line for line in log.read_text().splitlines() if "msync(" in line]
    assert len(calls) == 2                             # flush(), and the one close() does when the handle goes
    assert all(f", {size}, MS_SYNC) = 0" in line for line in calls), calls


FIFO = """
os.mkfifo(sys.argv[1])
for call in (lambda: BloomFilter.open(sys.argv[1]), lambda: BloomFilter.open(sys.argv[1], readonly=True),
             lambda: BlockedBloomFilter.open(sys.argv[1], readonly=True), lambda: BloomFilter.load(sys.argv[1])):
    try:
        call()
    except OSError as e:
        print(type(e).__name__, e.errno, e.filename == sys.argv[1])
"""


def test_a_fifo_at_the_path_is_refused_and_nobody_waits_for_its_writer(tmp_path):
    """Opening a FIFO for reading blocks until someone opens it for writing. Run in a process of
    its own so that a library that does wait fails this test (after 20 s) and no other."""
    import errno
    code, out, err = filekit.run(FIFO, tmp_path / "pipe", timeout=20)
    assert (code, out.splitlines(), err) == (0, [f"OSError {errno.EINVAL} True"] * 4, "")
