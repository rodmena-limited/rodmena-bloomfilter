"""save(path) and load(path) (S14, S15): snapshot files, replaced atomically, verified in full."""
import array
import errno
import os
import pathlib
import stat
import struct
import sys
import threading
import time

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CorruptFilterError, _ext

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import filekit  # noqa: E402

HOOKS = _ext.build_info()["testing"]
needs_hooks = pytest.mark.skipif(not HOOKS,
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
BOTH = pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter], ids=["classic", "blocked"])
OTHER = {BloomFilter: BlockedBloomFilter, BlockedBloomFilter: BloomFilter}


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


@BOTH
def test_save_writes_the_snapshot_and_load_returns_an_equal_heap_filter(cls, tmp_path):
    path = tmp_path / "s.rbf"
    f = cls(30_000, 0.001, seed=9)
    f.update([b"", "é", -1, 2**80, *range(20_000)])
    fds = filekit.open_fds()
    assert f.save(path) is None
    assert filekit.read(path) == f.to_bytes()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert os.listdir(tmp_path) == ["s.rbf"]            # no temporary file is left
    g = cls.load(path)
    assert type(g) is cls and g.to_bytes() == f.to_bytes()
    assert (g.capacity, g.fpr, g.seed, g.concurrent, g.readonly, g.closed) == (30_000, f.fpr, 9, False, False, False)
    assert g.add("new in the copy") is True and "new in the copy" not in f     # its own memory
    assert filekit.read(path) == f.to_bytes()           # and not the file's
    assert cls.load(str(path), concurrent=True).concurrent is True
    assert cls.load(os.fsencode(path)).count_fixed(ints(0, 20_000), 8, domain="int") == 20_000
    assert filekit.open_fds() == fds
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: concurrent must be a bool, not int$"):
        cls.load(path, concurrent=1)
    with pytest.raises(TypeError):
        cls.load(path, True)
    with pytest.raises(TypeError, match=r"str, bytes or os\.PathLike"):
        f.save(7)


def test_save_replaces_whatever_is_at_the_path_and_refuses_what_it_cannot_write(tmp_path):
    path = tmp_path / "s.rbf"
    f = BloomFilter(1000)
    path.write_bytes(b"an older file")
    f.add(1)
    f.save(path)
    assert filekit.read(path) == f.to_bytes()
    f.add(2)
    f.save(path)                                        # and its own earlier snapshot
    assert filekit.read(path) == f.to_bytes() and os.listdir(tmp_path) == ["s.rbf"]
    with pytest.raises(FileNotFoundError) as caught:
        f.save(tmp_path / "no-such-dir" / "s")
    assert caught.value.filename == str(tmp_path / "no-such-dir" / "s")
    f.close()
    with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
        f.save(tmp_path / "closed")
    assert os.listdir(tmp_path) == ["s.rbf"]


@BOTH
def test_a_file_backed_filter_saves_anywhere_but_onto_its_own_file(cls, tmp_path):
    live, alias, link = tmp_path / "live.rbf", tmp_path / "hard-link", tmp_path / "symlink"
    f = cls.create(live, 5000)
    f.update(range(3000))
    f.flush()
    os.link(live, alias)
    os.symlink(live, link)
    before = filekit.read(live)
    for target in (live, alias, link):                  # the same file, by any of its names
        with pytest.raises(ValueError, match=r"^RBF_E_OWNFILE: save\(\) would replace the file this filter lives in$"):
            f.save(target)
    assert filekit.read(live) == before and sorted(os.listdir(tmp_path)) == ["hard-link", "live.rbf", "symlink"]
    assert f.add("still usable") is True
    f.save(tmp_path / "copy")
    assert filekit.read(tmp_path / "copy") == f.to_bytes()
    assert "still usable" in cls.load(tmp_path / "copy")
    reader = cls.open(live, readonly=True)
    reader.save(tmp_path / "from-reader")               # a read-only handle can be saved too
    assert filekit.read(tmp_path / "from-reader") == reader.to_bytes()


@BOTH
def test_load_rejects_what_from_bytes_rejects_and_live_files(cls, tmp_path):
    good, bad = tmp_path / "good", tmp_path / "bad"
    f = cls(700, 2.0**-10)
    f.update(range(700))
    f.save(good)
    data = filekit.read(good)
    fds = filekit.open_fds()
    if HOOKS:
        _ext._t_sys_reset_stats()

    def refused(content, error, message):
        bad.write_bytes(content)
        with pytest.raises(error, match=message) as caught:
            cls.load(bad)
        assert type(caught.value) is error and filekit.open_fds() == fds
        with pytest.raises(error):                      # the two ways in agree on what is acceptable
            cls.from_bytes(content)

    for content in (b"", data[:127]):
        refused(content, CorruptFilterError, r"^RBF_E_SHORT: snapshot is shorter than a header$")
    for content in (data[:128], data[:-1], data + b"\0", data[:-8]):
        refused(content, CorruptFilterError, r"^RBF_E_LENGTH: snapshot is truncated or has extra bytes$")
    refused(b"X" + data[1:], CorruptFilterError, r"^RBF_E_MAGIC: not a rodmena_bloomfilter snapshot \(bad magic\)$")
    for bit in range(64, len(data) * 8, 997):
        flipped = bytearray(data)
        flipped[bit // 8] ^= 1 << (bit % 8)
        refused(bytes(flipped), CorruptFilterError,
                r"^RBF_E_CHECKSUM: header checksum mismatch$" if bit < 1024
                else r"^RBF_E_PAYLOAD: payload checksum mismatch$")
    name = OTHER[cls].__name__
    refused(OTHER[cls](700, 2.0**-10).to_bytes(), ValueError,
            rf"^RBF_E_KIND: this snapshot holds a {name}; load it with {name}\.(load|from_bytes)\(\)$")
    if HOOKS:
        assert _ext._t_sys_calls("alloc") == 1          # the other class's filter above, and nothing else:
        assert _ext._t_sys_max_alloc() <= 2048          # no rejected file made load() ask for payload memory
    cls.create(tmp_path / "live", 700, 2.0**-10).close()
    with pytest.raises(ValueError,
                       match=r"^RBF_E_FILETYPE: this file is a live filter file, not a snapshot; "
                             r"open it with open\(\)$"):
        cls.load(tmp_path / "live")
    with pytest.raises(FileNotFoundError):
        cls.load(tmp_path / "missing")
    with pytest.raises(IsADirectoryError):
        cls.load(tmp_path)
    bad.write_bytes(data)                               # control: the untouched bytes load
    assert cls.load(bad).to_bytes() == data


def test_a_sealed_later_format_version_is_reported_as_such(tmp_path):
    xxhash = pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    raw = bytearray(BloomFilter(100).to_bytes())
    struct.pack_into("<H", raw, 8, 3)
    struct.pack_into("<Q", raw, 120, xxhash.xxh3_64_intdigest(bytes(raw[:120]), seed=0))
    (tmp_path / "v3").write_bytes(raw)
    with pytest.raises(ValueError,
                       match=r"^RBF_E_VERSION: format version 3 is not supported by this release$") as caught:
        BloomFilter.load(tmp_path / "v3")
    assert type(caught.value) is ValueError


@needs_hooks
@pytest.mark.parametrize(("point", "nth", "code", "error", "replaced"), [
    ("scratch", 1, errno.ENOMEM, MemoryError, False), ("open", 1, errno.EACCES, PermissionError, False),
    ("write", 1, errno.ENOSPC, OSError, False), ("write", 2, errno.ENOSPC, OSError, False),
    ("write", 3, errno.EIO, OSError, False), ("fsync", 1, errno.EIO, OSError, False),
    ("rename", 1, errno.EXDEV, OSError, False), ("fsync", 2, errno.EIO, OSError, True)])
def test_a_failing_system_call_in_save_leaves_the_old_snapshot_or_the_new_one_whole(point, nth, code, error, replaced,
                                                                                    tmp_path):
    path = tmp_path / "s.rbf"
    f = BloomFilter(1000)
    f.add("old")
    f.save(path)
    old = f.to_bytes()
    f.add("new")
    fds = filekit.open_fds()
    _ext._t_fault_arm(point, nth, code)
    try:
        with pytest.raises(error) as caught:
            f.save(path)
    finally:
        _ext._t_fault_disarm()
    assert type(caught.value) is error
    assert error is MemoryError or (caught.value.errno == code and caught.value.filename == str(path))
    assert filekit.read(path) == (f.to_bytes() if replaced else old)   # never a part of either
    assert os.listdir(tmp_path) == ["s.rbf"] and filekit.open_fds() == fds
    f.save(path)
    assert "new" in BloomFilter.load(path)


@needs_hooks
@pytest.mark.parametrize(("point", "nth", "code", "error"), [
    ("open", 1, errno.EACCES, PermissionError), ("fstat", 1, errno.EIO, OSError), ("pread", 1, errno.EIO, OSError),
    ("pread", 2, errno.EIO, OSError), ("pread", 4, errno.EIO, OSError), ("scratch", 1, errno.ENOMEM, MemoryError),
    ("alloc", 1, errno.ENOMEM, MemoryError)])
def test_a_failing_system_call_in_load_raises_and_leaves_nothing_open(point, nth, code, error, tmp_path):
    path = tmp_path / "s.rbf"
    f = BloomFilter(1000)
    f.update(range(100))
    f.save(path)
    fds = filekit.open_fds()
    _ext._t_fault_arm(point, nth, code)
    try:
        with pytest.raises(error) as caught:
            BloomFilter.load(path)
    finally:
        _ext._t_fault_disarm()
    assert type(caught.value) is error and filekit.open_fds() == fds
    assert BloomFilter.load(path).to_bytes() == f.to_bytes()


@BOTH
def test_a_snapshot_saved_while_keys_are_added_loads_and_holds_what_was_added_before(cls, tmp_path):
    step, steps, per_save = 5000, 400, 25
    f = cls(step * steps, 2.0**-10, concurrent=True)
    blocks = [ints(i * step, step) for i in range(steps)]
    added, saved = [0], []

    def writer():
        # Held to `per_save` blocks for each save begun: however fast the writer and however slow
        # the disk, it cannot be done before the saver has saved a dozen times beside it.
        for i, block in enumerate(blocks):
            while i >= (len(saved) + 1) * per_save:
                time.sleep(0.0002)
            f.add_fixed(block, 8, domain="int")
            added[0] = i + 1

    thread = threading.Thread(target=writer)
    thread.start()
    while thread.is_alive() and len(saved) < 40:
        done = added[0]
        path = tmp_path / f"s{len(saved)}"
        f.save(path)                                    # the writer goes on meanwhile
        saved.append((done, path))
    thread.join(300)
    assert not thread.is_alive()
    during = [pair for pair in saved if 0 < pair[0] < steps]
    assert len(during) >= 3                             # some saves really overlapped the writer
    for done, path in during[::max(1, len(during) // 12)] + saved[-1:]:
        try:
            g = cls.load(path)                          # verifies its checksum
        except CorruptFilterError as e:
            g = e
        assert type(g) is cls, f"a snapshot saved during writes does not verify: {g}"
        assert g.count_fixed(b"".join(blocks[:done]), 8, domain="int") == done * step
    f.save(tmp_path / "final")
    assert filekit.read(tmp_path / "final") == f.to_bytes()
