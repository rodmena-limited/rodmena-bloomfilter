"""File-backed filters in one process (S1-S7, S11-S13): create, open, read-only, locks, flush, close."""
import array
import errno
import os
import pathlib
import stat
import sys

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CorruptFilterError, LockedError, ReadOnlyError, _ext

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import filekit  # noqa: E402
from reference import decoder  # noqa: E402

HOOKS = _ext.build_info()["testing"]
needs_hooks = pytest.mark.skipif(not HOOKS,
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
BOTH = pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter], ids=["classic", "blocked"])
KIND = {BloomFilter: 1, BlockedBloomFilter: 2}
OTHER = {BloomFilter: BlockedBloomFilter, BlockedBloomFilter: BloomFilter}


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def header_of(data):
    return dict(zip(decoder.FIELDS, decoder.HEADER.unpack_from(data.ljust(128, b"\0"), 0), strict=False))


def sealed(data, offset, fmt, value):
    """The file with one header field changed and the header checksum made right again."""
    import struct
    xxhash = pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    raw = bytearray(data)
    struct.pack_into(fmt, raw, offset, value)
    struct.pack_into("<Q", raw, 120, xxhash.xxh3_64_intdigest(bytes(raw[:120]), seed=0))
    return bytes(raw)


@BOTH
def test_create_makes_a_complete_live_file(cls, tmp_path):
    path = tmp_path / "f.rbf"
    fds = filekit.open_fds()
    f = cls.create(path, 5000, 0.001, seed=77)
    heap = cls(5000, 0.001, seed=77)
    data = filekit.read(path)
    assert len(data) == 128 + heap.size_in_bytes
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert os.listdir(tmp_path) == ["f.rbf"]
    head = header_of(data)
    assert (head["magic"], head["version"], head["scheme"], head["file_type"]) == (decoder.MAGIC, 1, 1, 2)
    assert (head["kind"], head["seed"], head["capacity"]) == (KIND[cls], 77, 5000)
    assert head["payload_bytes"] == heap.size_in_bytes
    assert data[128:] == bytes(heap.size_in_bytes)
    assert type(f) is cls
    assert (f.capacity, f.fpr, f.seed, f.num_bits, f.num_hashes, f.size_in_bytes) == (
        heap.capacity, heap.fpr, heap.seed, heap.num_bits, heap.num_hashes, heap.size_in_bytes)
    assert (f.concurrent, f.closed, f.readonly, heap.readonly) == (False, False, False, False)
    assert repr(f) == repr(heap)
    assert filekit.open_fds() == fds + 1              # one descriptor per handle
    assert f.close() is None
    assert filekit.open_fds() == fds


def test_create_takes_the_arguments_of_the_constructor_and_refuses_bad_ones(tmp_path):
    assert BloomFilter.create(str(tmp_path / "a"), 10).capacity == 10
    assert BloomFilter.create(os.fsencode(tmp_path / "b"), capacity=10, fpr=0.25, seed=3, concurrent=True).seed == 3
    assert BlockedBloomFilter.create(tmp_path / "c", 10, 0.0625).fpr == 0.0625
    assert sorted(os.listdir(tmp_path)) == ["a", "b", "c"]
    bad = [((tmp_path / "x", 0), {}, ValueError, r"^RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40$"),
           ((tmp_path / "x", 10.0), {}, TypeError, r"^RBF_E_TYPE: capacity must be an int, not float$"),
           ((tmp_path / "x", 10, 0.9), {}, ValueError, r"^RBF_E_FPR: fpr must be between 2\*\*-30 and 0\.5$"),
           ((tmp_path / "x", 10), {"seed": -1}, ValueError, r"^RBF_E_ARG: seed must be between 0 and 2\*\*64 - 1$"),
           ((tmp_path / "x", 10), {"concurrent": 1}, TypeError, r"^RBF_E_TYPE: concurrent must be a bool, not int$"),
           ((7, 10), {}, TypeError, "str, bytes or os.PathLike"),
           ((tmp_path / "x",), {}, TypeError, "create")]
    for args, kwargs, error, message in bad:
        with pytest.raises(error, match=message):
            BloomFilter.create(*args, **kwargs)
    with pytest.raises(ValueError, match=r"^RBF_E_FPR: fpr must be between 2\*\*-30 and 2\*\*-4$"):
        BlockedBloomFilter.create(tmp_path / "x", 10, 0.5)
    assert sorted(os.listdir(tmp_path)) == ["a", "b", "c"]      # a refused request creates nothing


def test_create_never_replaces_a_file(tmp_path):
    path = tmp_path / "taken"
    path.write_bytes(b"precious")
    fds = filekit.open_fds()
    with pytest.raises(FileExistsError) as caught:
        BloomFilter.create(path, 1000)
    assert caught.value.filename == str(path)
    assert path.read_bytes() == b"precious"
    assert os.listdir(tmp_path) == ["taken"]
    with pytest.raises(FileNotFoundError):
        BloomFilter.create(tmp_path / "no-such-dir" / "f", 1000)
    os.symlink(tmp_path / "nowhere", tmp_path / "dangling")    # a link that points at nothing is a taken name too
    with pytest.raises(FileExistsError):
        BloomFilter.create(tmp_path / "dangling", 1000)
    assert sorted(os.listdir(tmp_path)) == ["dangling", "taken"] and os.path.islink(tmp_path / "dangling")
    assert filekit.open_fds() == fds


@BOTH
def test_the_file_holds_the_bits_of_a_heap_filter(cls, tmp_path):
    path = tmp_path / "f.rbf"
    f, heap = cls.create(path, 20_000, 0.001, seed=4), cls(20_000, 0.001, seed=4)
    keys = [b"", "", 0, -1, 2**70, "é€", *[f"key-{i}" for i in range(500)]]
    counts = [(sum(target.add(key) for key in keys[:100]), target.update(keys[100:]),
               target.add_fixed(ints(0, 10_000), 8, domain="int")) for target in (f, heap)]
    # b"" and "" are one key, and the integer 0 is added before the block that holds it again.
    assert counts[0] == counts[1] == (99, len(keys) - 100, 9999)
    assert f.flush() is None
    assert filekit.read(path)[128:] == heap.to_bytes()[128:-8]
    assert filekit.read(path)[128:].count(0) < heap.size_in_bytes
    assert f.to_bytes() == heap.to_bytes()            # a snapshot of a file-backed filter is an ordinary one
    assert all(key in f for key in keys) and f.count_fixed(ints(0, 10_000), 8, domain="int") == 10_000
    f.close()
    again = cls.open(path)
    assert again.to_bytes() == heap.to_bytes()
    assert (again.capacity, again.fpr, again.seed, again.num_bits) == (20_000, heap.fpr, 4, heap.num_bits)
    assert again.contains_many(keys) == [True] * len(keys)
    assert again.add("one more") is True
    again.close()
    assert filekit.read(path)[128:] != heap.to_bytes()[128:-8]  # close wrote the new key through
    assert "one more" in cls.open(path, readonly=True)


def test_open_arguments(tmp_path):
    path = tmp_path / "f.rbf"
    BloomFilter.create(path, 100).close()
    f = BloomFilter.open(str(path))
    assert (f.readonly, f.concurrent, f.closed) == (False, False, False)
    f.close()
    f = BloomFilter.open(os.fsencode(path), concurrent=True)
    assert (f.readonly, f.concurrent) == (False, True)
    f.close()
    assert BloomFilter.open(path, readonly=True).readonly is True
    for kwargs, message in (({"readonly": 1}, r"^RBF_E_TYPE: readonly must be a bool, not int$"),
                            ({"concurrent": "yes"}, r"^RBF_E_TYPE: concurrent must be a bool, not str$")):
        with pytest.raises(TypeError, match=message):
            BloomFilter.open(path, **kwargs)
    with pytest.raises(TypeError):
        BloomFilter.open(path, True)                  # the flags are keyword-only
    with pytest.raises(FileNotFoundError) as caught:
        BloomFilter.open(tmp_path / "missing")
    assert caught.value.filename == str(tmp_path / "missing")
    with pytest.raises(IsADirectoryError):
        BloomFilter.open(tmp_path)


@BOTH
@pytest.mark.parametrize("readonly", [False, True], ids=["writer", "reader"])
def test_open_rejects_what_is_not_an_intact_live_file_of_the_class(cls, readonly, tmp_path):
    good, bad = tmp_path / "good", tmp_path / "bad"
    f = cls.create(good, 700, 2.0**-10)
    f.update(range(700))
    snapshot = f.to_bytes()
    f.close()
    data = filekit.read(good)
    fds = filekit.open_fds()

    def refused(content, error, message):
        bad.write_bytes(content)
        with pytest.raises(error, match=message) as caught:
            cls.open(bad, readonly=readonly)
        assert type(caught.value) is error
        assert filekit.open_fds() == fds and filekit.unlocked(bad)

    refused(snapshot, ValueError, r"^RBF_E_FILETYPE: this file is a snapshot, not a live filter "
                                  r"file; read it with load\(\)$")
    for content in (b"", data[:127]):
        refused(content, CorruptFilterError, r"^RBF_E_SHORT: file is shorter than a header$")
    for content in (data[:128], data[:-1], data + b"\0", data + bytes(8)):
        refused(content, CorruptFilterError, r"^RBF_E_LENGTH: file length does not match its header$")
    refused(b"X" + data[1:], CorruptFilterError, r"^RBF_E_MAGIC: not a rodmena_bloomfilter file \(bad magic\)$")
    for bit in range(64, 128 * 8, 53):
        flipped = bytearray(data)
        flipped[bit // 8] ^= 1 << (bit % 8)
        refused(bytes(flipped), CorruptFilterError, r"^RBF_E_CHECKSUM: header checksum mismatch$")
    units = header_of(data)["units"]
    for offset, fmt, value in ((32, "<Q", units + 1), (40, "<Q", len(data) - 128 + 8), (14, "<H", 31), (10, "<B", 9)):
        refused(sealed(data, offset, fmt, value), CorruptFilterError, r"^RBF_E_FIELD: header fields are inconsistent$")
    refused(sealed(data, 8, "<H", 2), ValueError, r"^RBF_E_VERSION: format version 2 is not supported by this release$")
    other = OTHER[cls].create(tmp_path / "other", 700, 2.0**-10)
    other.close()
    name = OTHER[cls].__name__
    refused(filekit.read(tmp_path / "other"), ValueError,
            rf"^RBF_E_KIND: this file holds a {name}; open it with {name}\.open\(\)$")
    bad.write_bytes(data)                             # control: the untouched bytes do open
    assert cls.open(bad, readonly=readonly).count_fixed(ints(0, 700), 8, domain="int") == 700


@BOTH
def test_a_read_only_handle_reads_and_refuses_every_change(cls, tmp_path):
    path = tmp_path / "f.rbf"
    w = cls.create(path, 1000)
    w.update(range(500))
    w.close()
    before = filekit.read(path)
    r = cls.open(path, readonly=True)
    assert 7 in r and r.contains_many([1, 2, 10**9]) == [True, True, False]
    assert r.count_fixed(ints(0, 500), 8, domain="int") == 500
    assert r.to_bytes()[128:-8] == before[128:]
    changes = (lambda: r.add(10**9), lambda: r.update([10**9]), lambda: r.add_fixed(ints(10**9, 1), 8, domain="int"),
               r.clear)
    for change in changes:
        with pytest.raises(ReadOnlyError, match=r"^RBF_E_READONLY: filter is read-only$") as caught:
            change()
        assert type(caught.value) is ReadOnlyError and isinstance(caught.value, ValueError)
    assert 10**9 not in r
    assert r.flush() is None                          # nothing to write back
    r.close()
    assert filekit.read(path) == before
    assert issubclass(ReadOnlyError, ValueError) and not issubclass(ReadOnlyError, CorruptFilterError)
    assert ReadOnlyError.__module__ == LockedError.__module__ == "rodmena_bloomfilter"


def locked(cls, path, **kwargs):
    """True if opening raises LockedError; a handle that did open is closed again."""
    try:
        cls.open(path, **kwargs).close()
    except LockedError as e:
        assert isinstance(e, OSError) and e.errno == errno.EWOULDBLOCK and e.filename == str(path)
        assert str(e) == f"[Errno {errno.EWOULDBLOCK}] another writer has the filter open: '{path}'"
        return True
    return False


@BOTH
def test_writers_exclude_each_other_and_readers_never_wait(cls, tmp_path):
    path = tmp_path / "f.rbf"
    a = cls.create(path, 1000)
    assert not filekit.unlocked(path)
    assert locked(cls, path) and locked(cls, path, concurrent=True)
    r = cls.open(path, readonly=True)                 # a reader takes no lock ...
    a.close()
    assert not locked(cls, path)                      # ... and so keeps no writer out
    r.close()

    b = cls.open(path, concurrent=True)
    c = cls.open(path, concurrent=True)               # concurrent writers share the file
    assert locked(cls, path) and not locked(cls, path, readonly=True)
    b.close()
    assert locked(cls, path)                          # c still holds it
    del c                                             # destroying the handle gives the lock up as well
    assert filekit.unlocked(path) and not locked(cls, path)

    d = cls.create(tmp_path / "shared", 1000, concurrent=True)
    assert locked(cls, tmp_path / "shared") and not locked(cls, tmp_path / "shared", concurrent=True)
    d.close()
    assert issubclass(LockedError, OSError) and not issubclass(LockedError, BlockingIOError)


@BOTH
def test_close_and_destruction_release_the_descriptor_and_closed_handles_refuse_everything(cls, tmp_path):
    path = tmp_path / "f.rbf"
    fds = filekit.open_fds()
    f = cls.create(path, 1000, concurrent=True)
    f.add(b"key")
    f.close()
    assert f.closed is True and filekit.open_fds() == fds and filekit.unlocked(path)
    assert f.close() is None                          # twice is fine
    for call in (lambda: f.add(b"x"), lambda: b"key" in f, lambda: f.update([1]), f.to_bytes, f.flush,
                 lambda: f.count_fixed(ints(0, 1), 8)):
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            call()
    assert (f.capacity, f.readonly) == (1000, False)
    g = cls.open(path)
    assert b"key" in g and filekit.open_fds() == fds + 1
    del g
    assert filekit.open_fds() == fds and filekit.unlocked(path)
    h = cls.open(path, readonly=True)
    del h
    assert filekit.open_fds() == fds


def test_flush_on_a_heap_filter_does_nothing():
    f = BloomFilter(100)
    f.add(1)
    assert f.flush() is None and 1 in f
    f.close()
    with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
        f.flush()


@needs_hooks
def test_flush_is_one_msync_and_reports_its_failure(tmp_path):
    f = BloomFilter.create(tmp_path / "f.rbf", 1000)
    heap, reader = BloomFilter(1000), BloomFilter.open(tmp_path / "f.rbf", readonly=True)
    _ext._t_sys_reset_stats()
    heap.flush()
    reader.flush()
    assert _ext._t_sys_calls("msync") == 0
    f.flush()
    assert _ext._t_sys_calls("msync") == 1
    _ext._t_fault_arm("msync", 1, errno.EIO)
    with pytest.raises(OSError) as caught:
        f.flush()
    assert caught.value.errno == errno.EIO and f.closed is False
    f.add(5)
    _ext._t_fault_arm("msync", 1, errno.EIO)
    with pytest.raises(OSError):
        f.close()                                     # the failure is reported ...
    assert f.closed is True and filekit.unlocked(tmp_path / "f.rbf")   # ... and the handle is closed all the same
    assert 5 in BloomFilter.open(tmp_path / "f.rbf", readonly=True)


@needs_hooks
@pytest.mark.parametrize(("point", "nth", "code", "error"), [
    ("fallocate", 1, errno.ENOSPC, OSError), ("write", 1, errno.EIO, OSError), ("fsync", 1, errno.EIO, OSError),
    ("fsync", 2, errno.EIO, OSError), ("flock", 1, errno.EIO, OSError), ("link", 1, errno.EACCES, PermissionError),
    ("mmap", 1, errno.ENOMEM, MemoryError), ("mmap", 2, errno.ENOMEM, MemoryError), ("open", 2, errno.EIO, OSError)])
def test_a_failing_system_call_in_create_raises_and_leaves_nothing(point, nth, code, error, tmp_path):
    fds = filekit.open_fds()
    _ext._t_fault_arm(point, nth, code)
    try:
        with pytest.raises(error) as caught:
            BloomFilter.create(tmp_path / "f.rbf", 1000)
    finally:
        _ext._t_fault_disarm()
    assert type(caught.value) is error
    assert error is MemoryError or (caught.value.errno == code and caught.value.filename == str(tmp_path / "f.rbf"))
    assert os.listdir(tmp_path) == [] and filekit.open_fds() == fds
    f = BloomFilter.create(tmp_path / "f.rbf", 1000)  # and the next one works
    assert f.add(1) is True


@needs_hooks
@pytest.mark.parametrize(("point", "nth", "code", "error"), [
    ("open", 1, errno.EACCES, PermissionError), ("fstat", 1, errno.EIO, OSError), ("pread", 1, errno.EIO, OSError),
    ("flock", 1, errno.EIO, OSError), ("stat", 1, errno.EIO, OSError), ("mmap", 1, errno.ENOMEM, MemoryError),
    ("madvise", 1, errno.EINVAL, OSError)])
def test_a_failing_system_call_in_open_raises_and_leaves_nothing(point, nth, code, error, tmp_path):
    path = tmp_path / "f.rbf"
    f = BloomFilter.create(path, 1000)
    f.update(range(100))
    f.close()
    before, fds = filekit.read(path), filekit.open_fds()
    _ext._t_fault_arm(point, nth, code)
    try:
        with pytest.raises(error) as caught:
            BloomFilter.open(path)
    finally:
        _ext._t_fault_disarm()
    assert type(caught.value) is error
    assert filekit.open_fds() == fds and filekit.unlocked(path) and filekit.read(path) == before
    assert BloomFilter.open(path).count_fixed(ints(0, 100), 8, domain="int") == 100


@needs_hooks
def test_writers_are_refused_on_nfs(tmp_path):
    path = tmp_path / "f.rbf"
    BloomFilter.create(path, 1000).close()
    _ext._t_fs_type(0x6969)
    try:
        for attempt in (lambda: BloomFilter.open(path), lambda: BloomFilter.open(path, concurrent=True),
                        lambda: BloomFilter.create(tmp_path / "new", 1000)):
            with pytest.raises(OSError, match="NFS") as caught:
                attempt()
            assert caught.value.errno == errno.ENOTSUP and type(caught.value) is OSError
        assert os.listdir(tmp_path) == ["f.rbf"]
        assert BloomFilter.open(path, readonly=True).readonly is True      # reading takes no lock
    finally:
        _ext._t_fs_type(0)
    assert BloomFilter.open(path).readonly is False


@BOTH
@pytest.mark.parametrize("concurrent", [True, False], ids=["concurrent", "plain"])
def test_four_threads_adding_to_a_file_backed_filter_equal_one_thread(cls, concurrent, tmp_path):
    import threading
    n = 400_000
    serial = cls(4 * n, 2.0**-10)
    serial.add_fixed(ints(0, 4 * n), 8, domain="int")
    for attempt in range(2):
        path = tmp_path / f"f{attempt}.rbf"
        f = cls.create(path, 4 * n, 2.0**-10, concurrent=concurrent)
        barrier = threading.Barrier(4)
        blocks = [ints(t * n, n) for t in range(4)]
        def job(block, start=barrier, target=f):
            return lambda: (start.wait(60), target.add_fixed(block, 8, domain="int"))

        threads = [threading.Thread(target=job(block)) for block in blocks]
        for t in threads:
            t.start()
        for t in threads:
            t.join(300)
        assert not any(t.is_alive() for t in threads)
        assert f.to_bytes() == serial.to_bytes()
        f.close()
        assert filekit.read(path)[128:] == serial.to_bytes()[128:-8]


def test_closing_a_file_backed_filter_under_writers_stops_them_cleanly(tmp_path):
    """No planted defect fails this one: it is here for the sanitizer and free-threaded runs."""
    import threading
    path = tmp_path / "f.rbf"
    f = BloomFilter.create(path, 4_000_000, concurrent=True)
    block, stopped = ints(0, 1_000_000), []

    def writer():
        try:
            while True:
                f.add_fixed(block, 8, domain="int")
        except ValueError as e:
            stopped.append(str(e))

    threads = [threading.Thread(target=writer) for _ in range(3)]
    for t in threads:
        t.start()
    while BloomFilter.open(path, readonly=True).count_fixed(block[:8000], 8, domain="int") < 1000:
        pass                                              # the writers are at work, as another handle sees it
    f.close()                                             # waits for the chunks in flight, then syncs and unlocks
    assert filekit.unlocked(path)
    for t in threads:
        t.join(60)
    assert stopped == ["RBF_E_CLOSED: filter is closed"] * 3
    g = BloomFilter.open(path)                            # the file is whole and can be taken at once
    assert g.count_fixed(block[:8000], 8, domain="int") == 1000


@pytest.mark.parametrize("length", [65535, 65536, 70000])
def test_a_path_longer_than_any_file_system_takes_is_an_oserror_that_names_it(length):
    """Up to 65,535 bytes the kernel says so; beyond that the library does, before asking for memory
    (the C harness tells the two apart: tests/c/test_sysfile.c)."""
    path = "a" * length
    for call in (lambda: BloomFilter.create(path, 1000), lambda: BlockedBloomFilter.create(path, 1000),
                 lambda: BloomFilter(1000).save(path), lambda: BloomFilter.open(path), lambda: BloomFilter.load(path)):
        with pytest.raises(OSError) as caught:
            call()
        assert type(caught.value) is OSError
        assert caught.value.errno == errno.ENAMETOOLONG and caught.value.filename == path
