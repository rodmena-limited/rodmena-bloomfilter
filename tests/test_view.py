"""SPEC 17 L4-L6: FilterView reads a snapshot where it lies and answers as the filter that wrote it."""
import array
import ctypes
import gc
import mmap
import pathlib
import pickle
import shutil
import subprocess
import threading
import weakref

import pytest

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    BufferContractError,
    CorruptFilterError,
    CountingBloomFilter,
    FilterStateError,
    FilterView,
    ScalableBloomFilter,
    _ext,
)

HOOKS = _ext.build_info()["testing"]
CORE = pathlib.Path(__file__).resolve().parent.parent / "src" / "c" / "core"
KINDS = {"classic": lambda: BloomFilter(3000, 0.05, seed=11),
         "blocked": lambda: BlockedBloomFilter(3000, 0.05, seed=11),
         "counting": lambda: CountingBloomFilter(3000, 0.05, seed=11),
         "scalable": lambda: ScalableBloomFilter(200, 0.05, seed=11),
         "scalable-blocked": lambda: ScalableBloomFilter(200, 0.05, seed=11, kind="blocked")}
EVERY_KIND = pytest.mark.parametrize("kind", list(KINDS))
PRESENT = [*range(0, 6000, 2), *(f"key-{i}" for i in range(500)), *(bytes([i % 251, i // 251]) for i in range(500))]
PROBES = [*range(0, 12000), *(f"key-{i}" for i in range(1000)), b"", "", -1, 2**70]


def written(kind):
    """A filter of that kind with keys in it, and its snapshot."""
    f = KINDS[kind]()
    f.update(PRESENT)
    return f, f.to_bytes()


def at_offset(snapshot, shift, exporter=bytearray):
    """The snapshot inside a larger buffer, starting `shift` bytes in: (the whole buffer, the part)."""
    whole = exporter(bytes(shift) + snapshot + b"tail")
    return whole, memoryview(whole)[shift:shift + len(snapshot)]


def address(buffer):
    return ctypes.addressof(ctypes.c_char.from_buffer(buffer))


def ints(values):
    return array.array("q", values)


@EVERY_KIND
@pytest.mark.parametrize("shift", range(8))
def test_a_view_answers_as_the_filter_that_wrote_the_snapshot_at_every_alignment(kind, shift):
    f, snapshot = written(kind)
    whole, part = at_offset(snapshot, shift)
    assert address(whole) % 8 == 0 and len(part) == len(snapshot)       # so the view starts at `shift` mod 8
    view = FilterView(part)
    answers = f.contains_many(PROBES)
    assert 0 < answers.count(False) < len(answers) and answers.count(True) >= 3500
    assert view.contains_many(PROBES) == answers
    assert [key in view for key in PROBES[::7]] == answers[::7]
    numbers = ints(range(-50, 9000))
    assert view.contains_fixed(numbers, 8, domain="int") == f.contains_fixed(numbers, 8, domain="int")
    assert view.count_fixed(numbers, 8, domain="int") == f.count_fixed(numbers, 8, domain="int") > 2000
    packed = b"".join(bytes([i % 251, i // 251]) for i in range(2000))
    assert view.contains_fixed(packed, 2) == f.contains_fixed(packed, 2)
    assert view.count_fixed(packed, 2) == f.count_fixed(packed, 2) >= 500
    assert view.contains_many(iter([])) == [] and view.count_fixed(b"", 8) == 0


@EVERY_KIND
def test_any_c_contiguous_buffer_will_do(kind, tmp_path):
    f, snapshot = written(kind)
    answers = f.contains_many(PROBES)
    (tmp_path / "snap").write_bytes(bytes(3) + snapshot)
    with open(tmp_path / "snap", "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
        buffers = [snapshot, bytearray(snapshot), memoryview(snapshot), memoryview(b"xyz" + snapshot)[3:],
                   memoryview(mapped)[3:], array.array("B", snapshot)]
        for buffer in buffers:
            view = FilterView(buffer)
            assert view.contains_many(PROBES) == answers, type(buffer)
            del view
        del buffers, buffer                                  # the mapping can be closed only without exports
        gc.collect()
    assert FilterView(snapshot).contains_many(PROBES) == answers


@EVERY_KIND
def test_the_view_reads_the_callers_bytes_and_keeps_no_copy(kind):
    f, snapshot = written(kind)
    whole, part = at_offset(snapshot, 5)
    view, copy = FilterView(part), type(f).from_bytes(snapshot)
    assert 4 in view and "key-7" in view
    whole[5 + 128:5 + len(snapshot) - 8] = bytes(len(snapshot) - 136)   # every bit of the payload cleared
    assert 4 not in view and "key-7" not in view             # the view shows the change: it has no bits of its own
    assert view.count_fixed(ints(range(6000)), 8, domain="int") == 0
    assert 4 in copy and "key-7" in copy                     # control: a filter made by from_bytes() does not


def test_making_a_view_asks_for_no_payload_memory_however_large_the_snapshot():
    import tracemalloc
    snapshot = bytearray(BloomFilter(4_000_000, 0.01).to_bytes())
    assert len(snapshot) > 4 * 2**20
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        view = FilterView(snapshot)
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        tracemalloc.stop()
    assert peak < 4096, peak
    assert view.size_in_bytes == len(snapshot) - 136
    if HOOKS:                                                # and the core's own allocator was not asked either
        _ext._t_sys_reset_stats()
        FilterView(snapshot)
        assert _ext._t_sys_calls("alloc") == 0
        BloomFilter.from_bytes(snapshot)                     # control: the copying loader asks once
        assert _ext._t_sys_calls("alloc") == 1 and _ext._t_sys_max_alloc() >= len(snapshot) - 136


def is_exported(buffer):
    """True if something holds the bytearray's buffer: it then refuses to change size."""
    try:
        buffer.append(0)
    except BufferError:
        return True
    buffer.pop()
    return False


@EVERY_KIND
def test_the_buffer_stays_exported_until_the_view_is_destroyed(kind):
    _, snapshot = written(kind)
    buffer = bytearray(snapshot)
    assert not is_exported(buffer)
    view = FilterView(buffer)
    assert is_exported(buffer)
    view.close()
    assert is_exported(buffer) and view.closed is True       # close() ends the lookups, not the export
    del view
    gc.collect()
    assert not is_exported(buffer)


def damaged(snapshot):
    """(what was done, the bytes) for every way a snapshot is refused."""
    flipped_header, flipped_payload = bytearray(snapshot), bytearray(snapshot)
    flipped_header[40] ^= 4
    flipped_payload[len(snapshot) // 2] ^= 1
    return [("empty", b""), ("short", snapshot[:100]), ("header only", snapshot[:128]),
            ("not ours", b"X" + snapshot[1:]), ("cut", snapshot[:-1]), ("longer", snapshot + b"\0"),
            ("header bit", bytes(flipped_header)), ("payload bit", bytes(flipped_payload)),
            ("junk", bytes(range(256)) * 4)]


@EVERY_KIND
def test_what_from_bytes_refuses_a_view_refuses_in_the_same_words_and_holds_no_buffer(kind):
    f, snapshot = written(kind)
    for what, data in damaged(snapshot):
        with pytest.raises(CorruptFilterError) as copying:
            type(f).from_bytes(data)
        buffer = bytearray(data)
        with pytest.raises(CorruptFilterError) as viewing:
            FilterView(buffer)
        assert (str(viewing.value), viewing.value.status) == (str(copying.value), copying.value.status), what
        assert type(viewing.value) is CorruptFilterError
        del viewing
        gc.collect()
        assert not is_exported(buffer), what


def test_a_live_file_and_another_format_version_are_refused_as_from_bytes_refuses_them(tmp_path):
    BloomFilter.create(tmp_path / "live.rbf", 100).close()
    live = (tmp_path / "live.rbf").read_bytes()
    with pytest.raises(ValueError, match=r"^RBF_E_FILETYPE: this is a live filter file, not a snapshot$") as caught:
        FilterView(live)
    assert type(caught.value) is ValueError
    xxhash = pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    later = bytearray(BloomFilter(100).to_bytes())
    later[8:10] = (2).to_bytes(2, "little")
    later[120:128] = xxhash.xxh3_64_intdigest(bytes(later[:120]), seed=0).to_bytes(8, "little")
    with pytest.raises(ValueError, match=r"^RBF_E_VERSION: format version 2 is not supported by this release$"):
        FilterView(later)
    assert not is_exported(later)


def test_damage_inside_a_stage_is_reported_as_the_scalable_class_reports_it():
    xxhash = pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    forged = bytearray(written("scalable")[1])
    forged[128:136] = (2**50).to_bytes(8, "little")          # stage 0 claims more keys than it can hold
    forged[-8:] = xxhash.xxh3_64_intdigest(bytes(forged[128:-8]), seed=0).to_bytes(8, "little")
    with pytest.raises(CorruptFilterError, match=r"^RBF_E_FIELD: the stages are not those of a filter$"):
        ScalableBloomFilter.from_bytes(bytes(forged))
    with pytest.raises(CorruptFilterError, match=r"^RBF_E_FIELD: the stages are not those of a filter$"):
        FilterView(forged)
    assert not is_exported(forged)


def test_what_is_not_a_c_contiguous_buffer_is_refused():
    snapshot = BloomFilter(100).to_bytes()
    refusal = r"^RBF_E_BUFFER: data must be a C-contiguous buffer, not memoryview$"
    with pytest.raises(BufferContractError, match=refusal):
        FilterView(memoryview(snapshot + snapshot)[::2])
    for bad in ("text", 5, None, [1, 2]):
        with pytest.raises(TypeError, match=r"^RBF_E_TYPE: data must be a C-contiguous buffer, not ") as caught:
            FilterView(bad)
        assert caught.value.status == "RBF_E_TYPE"
    with pytest.raises(TypeError):
        FilterView()
    with pytest.raises(TypeError):
        FilterView(snapshot, concurrent=True)


@EVERY_KIND
def test_a_closed_view_refuses_lookups_and_keeps_its_parameters(kind):
    f, snapshot = written(kind)
    view = FilterView(snapshot)
    name = kind.split("-")[0]
    assert repr(view) == f"FilterView(kind='{name}', capacity={f.capacity}, fpr={f.fpr!r}, seed=11)"
    assert (view.kind, view.capacity, view.fpr, view.seed) == (name, f.capacity, f.fpr, 11)
    assert (view.num_bits, view.size_in_bytes, view.closed) == (f.num_bits, f.size_in_bytes, False)
    assert view.close() is None and view.close() is None
    for call in (lambda: 1 in view, lambda: view.contains_many([1]), lambda: view.contains_fixed(bytes(8), 8),
                 lambda: view.count_fixed(bytes(8), 8)):
        with pytest.raises(FilterStateError, match=r"^RBF_E_CLOSED: filter is closed$") as caught:
            call()
        assert caught.value.status == "RBF_E_CLOSED"
    assert repr(view) == f"<closed FilterView(kind='{name}', capacity={f.capacity}, fpr={f.fpr!r}, seed=11)>"
    assert (view.kind, view.capacity, view.seed, view.closed) == (name, f.capacity, 11, True)


def test_a_view_has_nothing_that_changes_a_filter_and_does_not_travel():
    view = FilterView(BloomFilter(100).to_bytes())
    public = sorted(name for name in dir(view) if not name.startswith("_"))
    assert public == ["capacity", "close", "closed", "contains_fixed", "contains_many", "contains_var", "count_fixed",
                      "count_var", "fpr", "kind", "num_bits", "seed", "size_in_bytes"]
    import copy
    for travel in (lambda: pickle.dumps(view), lambda: copy.copy(view), lambda: copy.deepcopy(view)):
        with pytest.raises(TypeError, match=r"^RBF_E_TYPE: a FilterView cannot be copied or pickled"):
            travel()
    with pytest.raises(TypeError, match="not an acceptable base type"):
        type("Sub", (FilterView,), {})
    with pytest.raises(AttributeError):
        view.seed = 1
    with pytest.raises(TypeError):
        len(view)


def test_keys_and_arguments_are_checked_as_for_a_filter():
    view = FilterView(BloomFilter(100).to_bytes())
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: unsupported key type: float"):
        1.5 in view  # noqa: B015
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: contains_many\(\) takes an iterable of keys, not one key"):
        view.contains_many("abc")
    with pytest.raises(ValueError, match=r"^RBF_E_ARG: data length 5 is not a multiple of itemsize 2$"):
        view.count_fixed(b"12345", 2)
    with pytest.raises(ValueError, match=r"^RBF_E_ARG: domain 'int' needs itemsize 8$"):
        view.contains_fixed(b"1234", 4, domain="int")
    with pytest.raises(UnicodeEncodeError):
        "\ud800" in view  # noqa: B015


def test_a_view_in_a_reference_cycle_with_its_buffer_is_collected():
    class Holder(bytearray):
        pass

    holder = Holder(BloomFilter(100).to_bytes())
    holder.view = FilterView(holder)                         # buffer -> view -> buffer
    gone = weakref.ref(holder)
    del holder
    gc.collect()
    assert gone() is None


def test_many_threads_read_one_view():
    f, snapshot = written("blocked")
    view, answers = FilterView(snapshot), f.contains_many(PROBES)
    numbers = ints(range(9000))
    counted, wrong = f.count_fixed(numbers, 8, domain="int"), []

    def read():
        for _ in range(20):
            if view.contains_many(PROBES) != answers or view.count_fixed(numbers, 8, domain="int") != counted:
                wrong.append(1)

    threads = [threading.Thread(target=read) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wrong == []


@pytest.mark.skipif(not HOOKS, reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
@EVERY_KIND
def test_a_header_rewritten_after_it_was_read_changes_nothing(kind):
    """L5: every field is read from the caller's buffer once. The hook overwrites the caller's
    header the moment the decoder has taken its copy; whatever is decided afterwards must come
    from the copy."""
    f, snapshot = written(kind)
    answers = f.contains_many(PROBES)
    for load in (FilterView, type(f).from_bytes):
        buffer, loaded, refused = bytearray(snapshot), None, None
        _ext._t_scribble_header(True)
        try:
            loaded = load(buffer)
        except ValueError as error:
            refused = error
        finally:
            _ext._t_scribble_header(False)
        assert buffer[8:120] == b"\xff" * 112                # the hook ran: the caller's header is gone
        assert refused is None, f"{load}: the rewritten header was read: {refused}"
        assert loaded.contains_many(PROBES) == answers
        if load is not FilterView:
            assert loaded.to_bytes() == snapshot


@pytest.mark.skipif(shutil.which("cc") is None or not CORE.is_dir(),
                    reason="NOT RUN: needs a C compiler and the sources (a wheel container has neither)")
def test_an_atomic_load_written_into_the_views_lookups_does_not_compile(tmp_path):
    """Decision 3: a view's words are bytes at any alignment, and an atomic load from there is not
    defined. The lookups are one text compiled twice; in the view's copy the atomic load is a
    name that stops the build."""
    command = ["cc", "-std=gnu11", "-fsyntax-only", "-isystem", "vendor", "-I", ".", "core/core_unity.c"]
    shutil.copytree(CORE.parent, tmp_path / "c")
    sound = subprocess.run(command, cwd=tmp_path / "c", capture_output=True, text=True, check=False)
    assert sound.returncode == 0, sound.stderr[-800:]         # control: the sources as they are compile
    probe = tmp_path / "c" / "core" / "rbf_probe.c"
    text = probe.read_text()
    assert text.count("RBF_PROBE_LOAD(words, pos >> 6)") == 1
    probe.write_text(text.replace("RBF_PROBE_LOAD(words, pos >> 6)", "rbf_word_load(&words[pos >> 6])"))
    broken = subprocess.run(command, cwd=tmp_path / "c", capture_output=True, text=True, check=False)
    assert broken.returncode != 0
    assert "RBF_A_VIEW_DOES_NOT_LOAD_ATOMICALLY" in broken.stderr
