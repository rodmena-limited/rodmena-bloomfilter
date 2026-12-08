"""SPEC 17 L7 and L8: every exception the library raises names one status of the C core.

The list of statuses, and the kind of exception each one gets, is read from the C header
(RBF_STATUS_LIST in src/c/core/rbf_filter.h): the test has no list of its own to keep in step.
A status with no way to raise it here fails the test, so a new status cannot go untested.
"""
import errno
import os
import pathlib
import pickle
import re
import struct
import sys

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    BufferContractError,
    CorruptFilterError,
    CountingBloomFilter,
    FilterStateError,
    LockedError,
    ReadOnlyError,
    ScalableBloomFilter,
    _ext,
)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

HEADER = pathlib.Path(__file__).resolve().parent.parent / "src" / "c" / "core" / "rbf_filter.h"
HOOKS = _ext.build_info()["testing"]
CLASS_OF = {"VALUE": ValueError, "TYPE": TypeError, "OVERFLOW": OverflowError, "MEMORY": MemoryError,
            "OS": OSError, "UNICODE": UnicodeEncodeError, "CORRUPT": CorruptFilterError, "LOCKED": LockedError,
            "BUFFER": BufferContractError, "STATE": FilterStateError, "READONLY": ReadOnlyError}
# CPython builds the text of these two itself: they carry the status as an attribute only.
OWN_TEXT = (OSError, UnicodeEncodeError)


def status_list():
    """[(name, class word)] as the header declares them, RBF_OK left out."""
    found = re.findall(r"^\s*X\((RBF_\w+), (\w+)\)", HEADER.read_text(), re.MULTILINE)
    return [(name, word) for name, word in found if name != "RBF_OK"]


def sealed(data, offset, fmt, value):
    """`data` with one header field replaced and the header checksum made right again."""
    from reference import decoder
    raw = bytearray(data)
    struct.pack_into(fmt, raw, offset, value)
    return decoder.seal(bytes(raw))


def flipped(data, byte):
    raw = bytearray(data)
    raw[byte] ^= 1
    return bytes(raw)


def in_a_forked_child(box):
    """What the child of a fork gets from a file-backed filter: raised here, in the parent."""
    f = BloomFilter.create(box / "forked.rbf", 100)
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:                                             # the child reports and leaves at once
        try:
            f.add(b"k")
            report = ("none", "", "")
        except Exception as error:
            report = (type(error).__name__, str(error), getattr(error, "status", "<no status>"))
        os.write(write, pickle.dumps(report))
        os._exit(0)
    os.close(write)
    with os.fdopen(read, "rb") as pipe:
        name, text, status = pickle.loads(pipe.read())
    os.waitpid(pid, 0)
    f.close()
    assert name == "FilterStateError", (name, text)
    error = FilterStateError(text)
    error.status = status
    raise error


def on_nfs(box):
    _ext._t_fs_type(0x6969)
    try:
        BloomFilter.create(box / "nfs.rbf", 100)
    finally:
        _ext._t_fs_type(0)


def without_memory(box):
    _ext._t_fault_arm("alloc", 1)
    try:
        BloomFilter(100)
    finally:
        _ext._t_fault_disarm()


def full(box):
    f = ScalableBloomFilter(8)
    f.update(range(8))
    _ext._t_scalable_exhaust(f)
    f.add("one more")


def locked(box):
    first = BloomFilter.create(box / "locked.rbf", 100)
    try:
        BloomFilter.open(box / "locked.rbf")
    finally:
        first.close()


def own_file(box):
    f = BloomFilter.create(box / "own.rbf", 100)
    try:
        f.save(box / "own.rbf")
    finally:
        f.close()


def read_only(box):
    BloomFilter.create(box / "ro.rbf", 100).close()
    f = BloomFilter.open(box / "ro.rbf", readonly=True)
    try:
        f.add(b"k")
    finally:
        f.close()


def live_bytes(box):
    BloomFilter.create(box / "live.rbf", 100).close()
    return (box / "live.rbf").read_bytes()


def closed():
    f = BloomFilter(10)
    f.close()
    return f


SNAPSHOT = BloomFilter(100, seed=3).to_bytes()

# status -> (a call that raises it, True if the call needs the test hooks of a dev build)
RAISES = {
    "RBF_E_CAPACITY": (lambda box: BloomFilter(0), False),
    "RBF_E_FPR": (lambda box: BloomFilter(10, 0.9), False),
    "RBF_E_MAGIC": (lambda box: BloomFilter.from_bytes(b"X" + SNAPSHOT[1:]), False),
    "RBF_E_VERSION": (lambda box: BloomFilter.from_bytes(sealed(SNAPSHOT, 8, "<H", 2)), False),
    "RBF_E_CHECKSUM": (lambda box: BloomFilter.from_bytes(flipped(SNAPSHOT, 20)), False),
    "RBF_E_FIELD": (lambda box: BloomFilter.from_bytes(sealed(SNAPSHOT, 11, "B", 2)), False),
    "RBF_E_SHORT": (lambda box: BloomFilter.from_bytes(b""), False),
    "RBF_E_FILETYPE": (lambda box: BloomFilter.from_bytes(live_bytes(box)), False),
    "RBF_E_LENGTH": (lambda box: BloomFilter.from_bytes(SNAPSHOT + b"\0"), False),
    "RBF_E_PAYLOAD": (lambda box: BloomFilter.from_bytes(flipped(SNAPSHOT, 200)), False),
    "RBF_E_OS": (lambda box: BloomFilter.open(box / "absent.rbf"), False),
    "RBF_E_LOCKED": (locked, False),
    "RBF_E_NFS": (on_nfs, True),
    "RBF_E_KIND": (lambda box: BlockedBloomFilter.from_bytes(SNAPSHOT), False),
    "RBF_E_OWNFILE": (own_file, False),
    "RBF_E_FULL": (full, True),
    "RBF_E_NOMEM": (without_memory, True),
    "RBF_E_OFFSETS": (lambda box: BloomFilter(10).add_var(b"\2\0\0\0\1\0\0\0", b"abc"), False),
    "RBF_E_TYPE": (lambda box: BloomFilter(10).add(1.5), False),
    "RBF_E_ARG": (lambda box: BloomFilter(10, seed=-1), False),
    "RBF_E_BUFFER": (lambda box: BloomFilter(10).add(memoryview(b"abcdef")[::2]), False),
    "RBF_E_CLOSED": (lambda box: closed().add(b"k"), False),
    "RBF_E_FORKED": (in_a_forked_child, False),
    "RBF_E_READONLY": (read_only, False),
    "RBF_E_MODE": (lambda box: BloomFilter(10, concurrent=True).clear(), False),
    "RBF_E_MISMATCH": (lambda box: BloomFilter(10) | BloomFilter(20), False),
    "RBF_E_ENCODING": (lambda box: BloomFilter(10).add("a\ud800"), False),
}


def test_the_header_lists_the_statuses_and_every_one_can_be_raised_here():
    listed = status_list()
    assert len(listed) >= 26 and len({name for name, _ in listed}) == len(listed)
    assert {word for _, word in listed} <= set(CLASS_OF)
    assert {name for name, _ in listed} == set(RAISES)


@pytest.mark.parametrize(("status", "word"), status_list(), ids=[name for name, _ in status_list()])
def test_a_status_has_its_exception_class_its_attribute_and_its_prefix(status, word, tmp_path):
    call, needs_hooks = RAISES[status]
    if needs_hooks and not HOOKS:
        pytest.skip("NOT RUN: raising this status needs the test hooks of a dev build")
    with pytest.raises(Exception) as caught:                 # the class is asserted below, exactly
        call(tmp_path)
    error = caught.value
    assert isinstance(error, CLASS_OF[word]), (type(error), str(error))
    assert error.status == status
    if isinstance(error, OWN_TEXT):
        assert status not in str(error)
    else:
        assert str(error).startswith(status + ": ") and len(str(error)) > len(status) + 2
    # one status, one class: the most derived class this library or CPython has for it
    if word not in ("OS", "LOCKED"):
        assert type(error) is CLASS_OF[word]


def test_what_cpython_raises_for_a_call_it_could_not_parse_carries_no_status():
    for call in (BloomFilter, lambda: BloomFilter(10).add(), lambda: BloomFilter(10, nope=1),
                 lambda: BloomFilter(10).add_fixed(b"12345678", "8")):
        with pytest.raises(TypeError) as caught:
            call()
        assert not hasattr(caught.value, "status")

    def keys():
        yield b"a"
        raise KeyError("from the caller's iterator")

    with pytest.raises(KeyError, match="from the caller's iterator") as caught:
        BloomFilter(10).update(keys())
    assert not hasattr(caught.value, "status")


def test_an_os_error_keeps_the_class_errno_and_file_name_cpython_gives_it(tmp_path):
    path = tmp_path / "absent.rbf"
    with pytest.raises(FileNotFoundError) as caught:
        BloomFilter.open(path)
    error = caught.value
    assert (error.errno, error.filename, error.status) == (errno.ENOENT, str(path), "RBF_E_OS")
    assert str(error) == f"[Errno {errno.ENOENT}] No such file or directory: '{path}'"
    first = BloomFilter.create(tmp_path / "f.rbf", 10)
    with pytest.raises(LockedError) as caught:
        BloomFilter.open(tmp_path / "f.rbf")
    first.close()
    error = caught.value
    assert (error.errno, error.filename, error.status) == (errno.EWOULDBLOCK, str(tmp_path / "f.rbf"), "RBF_E_LOCKED")
    assert isinstance(error, OSError) and "another writer has the filter open" in str(error)


def test_a_surrogate_keeps_what_unicode_encode_error_reports_and_gains_the_status():
    with pytest.raises(UnicodeEncodeError) as caught:
        BloomFilter(10).add("ab\udfff")
    error = caught.value
    assert (error.encoding, error.start, error.end, error.reason) == ("utf-8", 2, 3, "surrogates not allowed")
    assert error.status == "RBF_E_ENCODING"


def test_the_two_new_classes_are_caught_by_every_except_clause_1_0_0_callers_wrote(tmp_path):
    assert BufferContractError.__mro__[:3] == (BufferContractError, BufferError, TypeError)
    assert FilterStateError.__mro__[:3] == (FilterStateError, ValueError, RuntimeError)
    assert ReadOnlyError.__mro__[:3] == (ReadOnlyError, FilterStateError, ValueError)
    assert issubclass(LockedError, OSError) and issubclass(CorruptFilterError, ValueError)
    for cls in (BufferContractError, FilterStateError, ReadOnlyError, LockedError, CorruptFilterError):
        assert cls.__module__ == "rodmena_bloomfilter" and cls.__name__ in rodmena_bloomfilter.__all__
        assert getattr(rodmena_bloomfilter, cls.__name__) is cls and cls.__doc__
    for make in (lambda: BloomFilter(10), lambda: BlockedBloomFilter(10), lambda: CountingBloomFilter(10),
                 lambda: ScalableBloomFilter(10)):
        f = make()
        f.close()
        for base in (ValueError, RuntimeError, FilterStateError):
            with pytest.raises(base, match=r"^RBF_E_CLOSED: filter is closed$") as caught:
                f.add(b"k")
            assert type(caught.value) is FilterStateError and caught.value.status == "RBF_E_CLOSED"
    for base in (TypeError, BufferError):
        with pytest.raises(base, match=r"^RBF_E_BUFFER: data must be a C-contiguous buffer, not memoryview$"):
            BloomFilter(10).add_fixed(memoryview(b"1234567812345678")[::2], 8)
        with pytest.raises(base, match=r"^RBF_E_BUFFER: data must be a C-contiguous buffer, not memoryview$"):
            BloomFilter.from_bytes(memoryview(SNAPSHOT)[::2])


def test_an_exception_survives_pickling_with_its_class_and_text():
    f = closed()
    with pytest.raises(FilterStateError) as caught:
        f.add(b"k")
    again = pickle.loads(pickle.dumps(caught.value))
    assert type(again) is FilterStateError and str(again) == "RBF_E_CLOSED: filter is closed"
    assert again.status == "RBF_E_CLOSED"
