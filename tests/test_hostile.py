"""Hostile input (H1-H6): whatever bytes or file from_bytes, load and open are handed.

The answer each input must get is worked out here from the format table alone (`struct`, and
PyPI `xxhash` where a checksum has to be made right again) - never by asking the library.
"""
import errno
import os
import pathlib
import struct
import sys
import tempfile

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CorruptFilterError, CountingBloomFilter, _ext

hypothesis = pytest.importorskip("hypothesis", reason="NOT RUN: hypothesis is not installed")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import filekit  # noqa: E402
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from reference import decoder  # noqa: E402

HOOKS = _ext.build_info()["testing"]
needs_hooks = pytest.mark.skipif(not HOOKS,
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
CLASSES = (BloomFilter, BlockedBloomFilter, CountingBloomFilter)
BOTH = pytest.mark.parametrize("cls", CLASSES, ids=["classic", "blocked", "counting"])   # every class, since M7
FIELDS_WRONG = "RBF_E_FIELD: header fields are inconsistent"
CHECKSUM_WRONG = "RBF_E_CHECKSUM: header checksum mismatch"
# What each reader says when: the magic is wrong / there is no whole header / the length is wrong.
SNAPSHOT_WORDS = ("RBF_E_MAGIC: not a rodmena_bloomfilter snapshot (bad magic)",
                  "RBF_E_SHORT: snapshot is shorter than a header",
                  "RBF_E_LENGTH: snapshot is truncated or has extra bytes")
FILE_WORDS = ("RBF_E_MAGIC: not a rodmena_bloomfilter file (bad magic)", "RBF_E_SHORT: file is shorter than a header",
              "RBF_E_LENGTH: file length does not match its header")
# offset and struct format of every header field (SPEC 4)
AT = {"version": (8, "<H"), "kind": (10, "B"), "scheme": (11, "B"), "file_type": (12, "B"), "k": (13, "B"),
      "grid": (14, "<H"), "seed": (16, "<Q"), "capacity": (24, "<Q"), "units": (32, "<Q"),
      "payload_bytes": (40, "<Q")}


def filled(cls):
    f = cls(60, 2.0**-5, seed=5)
    f.update(range(40))
    return f


SNAPSHOT = {cls: filled(cls).to_bytes() for cls in CLASSES}


@pytest.fixture(scope="module")
def box(tmp_path_factory):
    """One directory for the whole module: hypothesis examples reuse the file names in it."""
    return tmp_path_factory.mktemp("hostile")


@pytest.fixture(scope="module")
def live(box):
    """The bytes of a live file of each class, holding the keys of filled()."""
    out = {}
    for cls in CLASSES:
        f = cls.create(box / f"live-{cls.__name__}", 60, 2.0**-5, seed=5)
        f.update(range(40))
        f.close()
        out[cls] = filekit.read(box / f"live-{cls.__name__}")
        assert out[cls][128:] == SNAPSHOT[cls][128:-8] and len(out[cls]) > 128
    return out


def fds():
    return len(os.listdir("/proc/self/fd"))


def edits(size):
    """One to three edits of an image: flipped bit, bytes set, inserted, cut out, or the tail dropped."""
    at = st.one_of(st.integers(0, 135), st.integers(0, size + 8))
    chunk = st.binary(min_size=1, max_size=12)
    return st.lists(st.one_of(
        st.tuples(st.just("flip"), at, st.integers(0, 7)), st.tuples(st.just("set"), at, chunk),
        st.tuples(st.just("insert"), at, chunk), st.tuples(st.just("cut"), at, st.integers(1, 200)),
        st.tuples(st.just("keep"), at, st.just(0))), min_size=1, max_size=3)


def edited(image, ops):
    raw = bytearray(image)
    for op, at, arg in ops:
        at = min(at, len(raw))
        if op == "flip" and at < len(raw):
            raw[at] ^= 1 << arg
        elif op == "set":
            raw[at:at + len(arg)] = arg
        elif op == "insert":
            raw[at:at] = arg
        elif op == "cut":
            del raw[at:at + arg]
        elif op == "keep":
            del raw[at:]
    return bytes(raw)


def refusal(image, base, words, payload_is_summed):
    """Why an image made by editing `base` (without repairing a checksum) must be refused; None if
    it must be accepted. An edit that leaves a 64-bit checksum right by luck is not expected."""
    magic, short, length = words
    if len(image) < 128:
        return short
    if image[:8] != decoder.MAGIC:
        return magic
    if image[:128] != base[:128]:
        return "RBF_E_CHECKSUM: header checksum mismatch"
    if len(image) != len(base):
        return length
    return "RBF_E_PAYLOAD: payload checksum mismatch" if payload_is_summed and image != base else None


def outcome(call):
    """("ok", filter) or (exception type, message); any exception but the two allowed ones escapes."""
    try:
        return "ok", call()
    except (CorruptFilterError, ValueError) as error:
        return type(error), str(error)


@BOTH
@settings(max_examples=400, deadline=None)
@given(ops=st.data())
def test_an_edited_snapshot_is_refused_for_its_reason_by_from_bytes_and_by_load(cls, box, ops):
    base = SNAPSHOT[cls]
    image = edited(base, ops.draw(edits(len(base))))
    (box / "edited").write_bytes(image)
    want, before = refusal(image, base, SNAPSHOT_WORDS, True), fds()
    for read in (lambda: cls.from_bytes(image), lambda: cls.load(box / "edited")):
        kind, got = outcome(read)
        if want is None:
            assert kind == "ok" and got.to_bytes() == base
        else:
            assert (kind, got) == (CorruptFilterError, want)
    assert fds() == before


@BOTH
@settings(max_examples=300, deadline=None)
@given(ops=st.data(), readonly=st.booleans())
def test_an_edited_live_file_is_refused_for_its_reason_and_left_as_it_was(cls, box, live, ops, readonly):
    base = live[cls]
    image = edited(base, ops.draw(edits(len(base))))
    path = box / "edited-live"
    path.write_bytes(image)
    want, before = refusal(image, base, FILE_WORDS, False), fds()
    kind, got = outcome(lambda: cls.open(path, readonly=readonly))
    try:
        if want is None:                                 # header and length intact: payload bits are not checked
            assert kind == "ok" and got.to_bytes()[128:-8] == image[128:]
        else:
            assert (kind, got) == (CorruptFilterError, want)
    finally:
        if kind == "ok":
            got.close()                                  # also when an assert fails: the next example needs the lock
    assert fds() == before and filekit.unlocked(path) and filekit.read(path) == image


@BOTH
@settings(max_examples=300, deadline=None)
@given(junk=st.one_of(st.binary(max_size=127), st.binary(min_size=128, max_size=300),
                      st.binary(min_size=120, max_size=300).map(lambda b: decoder.MAGIC + b)))
def test_bytes_that_were_never_a_filter_are_corrupt_to_every_reader(cls, box, junk):
    (box / "junk").write_bytes(junk)
    before = fds()
    for read, (magic, short, _) in ((lambda: cls.from_bytes(junk), SNAPSHOT_WORDS),
                                    (lambda: cls.load(box / "junk"), SNAPSHOT_WORDS),
                                    (lambda: cls.open(box / "junk"), FILE_WORDS),
                                    (lambda: cls.open(box / "junk", readonly=True), FILE_WORDS)):
        want = short if len(junk) < 128 else magic if junk[:8] != decoder.MAGIC else CHECKSUM_WRONG
        assert outcome(read) == (CorruptFilterError, want)
    assert fds() == before and filekit.unlocked(box / "junk") and filekit.read(box / "junk") == junk


u64 = st.integers(0, 2**64 - 1)
FIELD_VALUES = {
    "version": st.integers(0, 65535), "kind": st.one_of(st.sampled_from([0, 1, 2, 3, 4, 255]), st.integers(0, 255)),
    "scheme": st.integers(0, 255), "file_type": st.sampled_from([0, 1, 2, 3, 255]), "k": st.integers(0, 255),
    "grid": st.one_of(st.sampled_from([0, 31, 32, 127, 128, 159, 161, 960, 961, 1360, 65535]), st.integers(0, 65535)),
    "seed": u64,
    "capacity": st.one_of(st.sampled_from([0, 1, 2**40, 2**40 + 1, 2**63, 2**64 - 1]), st.integers(1, 200), u64),
    "units": st.one_of(u64, st.integers(0, 4096)), "payload_bytes": st.one_of(u64, st.integers(0, 4096)),
}
field_changes = st.dictionaries(st.sampled_from(sorted(FIELD_VALUES)), st.none(), min_size=1, max_size=3).flatmap(
    lambda names: st.fixed_dictionaries({name: FIELD_VALUES[name] for name in names}))
reserved_change = st.one_of(st.none(), st.tuples(st.integers(48, 119), st.integers(1, 255)))


def resealed(image, changes, reserved, has_trailer):
    """The image with header fields replaced and every checksum made right again."""
    xxhash = pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    raw = bytearray(image)
    for name, value in changes.items():
        struct.pack_into(AT[name][1], raw, AT[name][0], value)
    if reserved is not None:
        raw[reserved[0]] = reserved[1]
    struct.pack_into("<Q", raw, 120, xxhash.xxh3_64_intdigest(bytes(raw[:120]), seed=0))
    if has_trailer:
        struct.pack_into("<Q", raw, len(raw) - 8, xxhash.xxh3_64_intdigest(bytes(raw[128:-8]), seed=0))
    return bytes(raw)


def sealed_verdict(base, image, wrong_type):
    """The outcomes a sealed image with an edited header may get: "ok" or (exception type, message).
    One outcome where the format table decides. Where the sizes of another capacity, rate or kind
    would have to be known, the image is refused for its fields unless those sizes happen to be
    the ones in the image - then the header is a valid one, and an accepted image has to stand
    the checks of H3."""
    was, now = decoder.decode(base), decoder.decode(image)
    if now["version"] != 1:
        return {(ValueError, f"RBF_E_VERSION: format version {now['version']} is not supported by this release")}
    changed = {name for name in decoder.FIELDS if was[name] != now[name]} - {"header_sum"}
    same_type = now["file_type"] == was["file_type"]
    if changed <= {"seed"}:
        return {"ok"}
    if changed <= {"seed", "file_type"} and now["file_type"] in (1, 2):
        return {(ValueError, wrong_type)}
    valid_header = "ok" if same_type else (ValueError, wrong_type) if now["file_type"] in (1, 2) else None
    return {(CorruptFilterError, FIELDS_WRONG), valid_header} - {None}


def accepted_is_the_one_encoding(cls, f, image, fresh_header):
    """H3: the accepted bytes are what this library writes for a filter with those parameters."""
    head = decoder.decode(image)
    assert (f.capacity, f.seed) == (head["capacity"], head["seed"])
    twin = cls(f.capacity, f.fpr, seed=f.seed)           # sized by the constructor, not by the header
    assert (twin.num_bits, twin.num_hashes, twin.size_in_bytes) == (f.num_bits, f.num_hashes, f.size_in_bytes)
    assert fresh_header(twin) == image[:128]


@BOTH
@settings(max_examples=500, deadline=None)
@given(changes=field_changes, reserved=reserved_change)
def test_a_sealed_snapshot_with_edited_fields_is_refused_or_is_the_one_encoding(cls, box, changes, reserved):
    base = SNAPSHOT[cls]
    image = resealed(base, changes, reserved, True)
    (box / "sealed").write_bytes(image)
    payload = len(image) - 136
    for read, wrong_type, scratch in (
            (lambda: cls.from_bytes(image), "RBF_E_FILETYPE: this is a live filter file, not a snapshot", 0),
            (lambda: cls.load(box / "sealed"),
             "RBF_E_FILETYPE: this file is a live filter file, not a snapshot; open it with open()", 2)):
        want = sealed_verdict(base, image, wrong_type)
        if HOOKS:
            _ext._t_sys_reset_stats()
        kind, got = outcome(read)
        asked = (_ext._t_sys_max_alloc(), _ext._t_sys_calls("alloc"), _ext._t_sys_calls("scratch")) if HOOKS else None
        assert ("ok" if kind == "ok" else (kind, got)) in want
        if kind == "ok":
            assert got.to_bytes() == image
            assert asked is None or (asked[:2] == (payload, 1) and asked[2] <= scratch)    # H5: its own length
            accepted_is_the_one_encoding(cls, got, image, lambda twin: twin.to_bytes()[:128])
        else:
            assert asked is None or (asked[:2] == (0, 0) and asked[2] <= scratch)          # H5: nothing


@BOTH
@settings(max_examples=300, deadline=None)
@given(changes=field_changes, reserved=reserved_change, readonly=st.booleans())
def test_a_sealed_live_file_with_edited_fields_is_refused_or_is_what_create_writes(cls, box, live, changes,
                                                                                    reserved, readonly):
    base = live[cls]
    image = resealed(base, changes, reserved, False)
    path = box / "sealed-live"
    path.write_bytes(image)
    want = sealed_verdict(base, image,
                          "RBF_E_FILETYPE: this file is a snapshot, not a live filter file; read it with load()")
    before = fds()
    if HOOKS:
        _ext._t_sys_reset_stats()
    kind, got = outcome(lambda: cls.open(path, readonly=readonly))
    # a file is mapped, never copied: the allocator of filters is not asked for anything
    assert not HOOKS or (_ext._t_sys_max_alloc(), _ext._t_sys_calls("alloc")) == (0, 0)

    def created(twin):
        fresh = box / "fresh-live"
        fresh.unlink(missing_ok=True)
        cls.create(fresh, twin.capacity, twin.fpr, seed=twin.seed).close()
        return filekit.read(fresh)[:128]

    try:
        assert ("ok" if kind == "ok" else (kind, got)) in want
        if kind == "ok":
            assert got.to_bytes()[128:-8] == image[128:]
            accepted_is_the_one_encoding(cls, got, image, created)
    finally:
        if kind == "ok":
            got.close()                                  # also when an assert fails: the next example needs the lock
    assert fds() == before and filekit.unlocked(path) and filekit.read(path) == image


@BOTH
def test_another_capacity_of_the_same_size_is_accepted_and_reported(cls, tmp_path):
    """Two capacities can round to one size. A snapshot re-labelled with the other one is intact, is
    what to_bytes() writes for that capacity, and says so - the non-trivial case of 'accepted'."""
    base, bits = SNAPSHOT[cls], cls(60, 2.0**-5).num_bits
    other = next(c for c in range(61, 200) if cls(c, 2.0**-5).num_bits == bits)
    image = resealed(base, {"capacity": other}, None, True)
    (tmp_path / "snap").write_bytes(image)
    for f in (cls.from_bytes(image), cls.load(tmp_path / "snap")):
        assert f.capacity == other != 60 and f.to_bytes() == image
        assert all(key in f for key in range(40))
    twin = cls(other, 2.0**-5, seed=5)
    twin.update(range(40))
    assert twin.to_bytes() == image
    refused = resealed(base, {"capacity": 5000}, None, True)        # control: a capacity of another size
    with pytest.raises(CorruptFilterError, match=rf"^{FIELDS_WRONG}$"):
        cls.from_bytes(refused)


def sparse_copy(source, target, stored=128):
    """A copy that keeps `stored` bytes and leaves the rest of the length as a hole."""
    data = filekit.read(source)
    with open(target, "wb") as out:
        out.write(data[:stored])
        out.truncate(len(data))
    return len(data)


def keeps_blocks(folder, size=1 << 20):
    """Whether the file system of `folder` accounts for reserved space: after posix_fallocate over
    `size` bytes, st_blocks covers them. One that compresses or copies on write reports success
    and reserves nothing (found on a CI node, December 2026). The file system is asked, never
    the library."""
    probe = folder / "probe"
    with open(probe, "wb") as out:
        try:
            os.posix_fallocate(out.fileno(), 0, size)
        except OSError:
            return False
    return os.stat(probe).st_blocks * 512 >= size


def test_the_probe_of_the_file_system_can_answer_either_way(tmp_path, monkeypatch):
    assert keeps_blocks(tmp_path) in (True, False)
    monkeypatch.setattr(os, "posix_fallocate", lambda fd, offset, size: None)      # success, and nothing reserved
    assert keeps_blocks(tmp_path) is False
    monkeypatch.undo()
    shared = pathlib.Path("/dev/shm")
    if not shared.is_dir() or not os.access(shared, os.W_OK):
        pytest.skip("NOT RUN: no /dev/shm to show the other answer on")
    with tempfile.TemporaryDirectory(dir=shared) as memory:                        # tmpfs keeps what is reserved
        assert keeps_blocks(pathlib.Path(memory)) is True


@BOTH
def test_a_writable_open_gives_a_sparse_file_its_blocks(cls, tmp_path):
    whole, path = tmp_path / "whole", tmp_path / "sparse"
    cls.create(whole, 2_000_000, 0.01, seed=3).close()
    size = sparse_copy(whole, path)
    holes = os.stat(path).st_blocks
    if holes * 512 >= size // 2:
        pytest.skip("NOT RUN: this file system stores no holes")
    if not keeps_blocks(tmp_path):
        pytest.skip("NOT RUN: this file system reports no blocks for reserved space")
    assert os.stat(whole).st_blocks * 512 >= size        # what create leaves: every block there
    reader = cls.open(path, readonly=True)
    assert 5 not in reader and os.stat(path).st_blocks == holes     # a reader reserves nothing
    reader.close()
    writer = cls.open(path)
    assert os.stat(path).st_blocks * 512 >= size         # a full disk can no longer surprise an add
    assert filekit.read(path) == filekit.read(whole)     # and not a byte was rewritten
    assert writer.add(5) is True
    writer.close()
    heap = cls(2_000_000, 0.01, seed=3)
    heap.add(5)
    assert filekit.read(path)[128:] == heap.to_bytes()[128:-8]
    if cls is not CountingBloomFilter:                   # a concurrent writer reserves as well
        sparse_copy(whole, path)
        assert os.stat(path).st_blocks == holes
        cls.open(path, concurrent=True).close()
        assert os.stat(path).st_blocks * 512 >= size


@needs_hooks
def test_a_reservation_that_fails_is_an_oserror_at_open_and_leaves_nothing(tmp_path):
    whole, path = tmp_path / "whole", tmp_path / "sparse"
    BloomFilter.create(whole, 200_000, 0.01).close()
    size = sparse_copy(whole, path)
    if os.stat(path).st_blocks * 512 >= size // 2:
        pytest.skip("NOT RUN: this file system stores no holes")
    image, before = filekit.read(path), filekit.open_fds()
    _ext._t_fault_arm("fallocate", 1, errno.ENOSPC)
    try:
        with pytest.raises(OSError) as caught:
            BloomFilter.open(path)
    finally:
        _ext._t_fault_disarm()
    assert (type(caught.value), caught.value.errno, caught.value.filename) == (OSError, errno.ENOSPC, str(path))
    assert filekit.open_fds() == before and filekit.unlocked(path) and filekit.read(path) == image
    holes = os.stat(path).st_blocks
    _ext._t_fault_arm("fallocate", 1, errno.EOPNOTSUPP)  # a file system that cannot reserve: open goes ahead
    try:
        f = BloomFilter.open(path)
    finally:
        _ext._t_fault_disarm()
    assert f.add(1) is True and os.stat(path).st_blocks * 512 < size and os.stat(path).st_blocks >= holes
    f.close()
