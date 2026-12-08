"""add_var / contains_var / count_var: many keys of different lengths in one buffer (SPEC 17 L15).

`data` holds the keys end to end; `offsets` holds one more unsigned little-endian integer than
there are keys, of 4 or 8 bytes each, and key i is data[offsets[i]:offsets[i + 1]] - the layout of
an Arrow binary or string column. The calls must do what update() and contains_many() do with the
same keys as bytes objects, and a set of offsets that does not describe keys inside `data` must be
refused before anything is added.
"""
import array
import mmap
import random
import struct
import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    BufferContractError,
    CountingBloomFilter,
    FilterStateError,
    FilterView,
    ReadOnlyError,
    ScalableBloomFilter,
    _ext,
)

HOOKS = _ext.build_info()["testing"]
MAKERS = {
    "classic": lambda: BloomFilter(20_000),
    "classic-concurrent": lambda: BloomFilter(20_000, concurrent=True),
    "blocked": lambda: BlockedBloomFilter(20_000),
    "blocked-concurrent": lambda: BlockedBloomFilter(20_000, concurrent=True),
    "counting": lambda: CountingBloomFilter(20_000),
    "scalable": lambda: ScalableBloomFilter(500),
}
EVERY = pytest.mark.parametrize("name", list(MAKERS))
WIDTHS = pytest.mark.parametrize("width", [4, 8])
CODE = {4: "I", 8: "Q"}


def column(values, width=4, lead=b"", tail=b""):
    """(offsets, data) for the values, with `lead` before the first key and `tail` after the last."""
    ends, at = [len(lead)], len(lead)
    for value in values:
        at += len(value)
        ends.append(at)
    return struct.pack(f"<{len(ends)}{CODE[width]}", *ends), lead + b"".join(values) + tail


def keys(seed, n):
    """n different keys: empty, one byte, short, and a few longer than a chunk of hashing."""
    rng = random.Random(seed)
    out = {b"", b"\0", b"a"}
    while len(out) < n:
        out.add(rng.randbytes(rng.choice((1, 2, 7, 8, 9, 31, 32, 33, 100, 5000 if rng.random() < 0.01 else 3))))
    return sorted(out, key=lambda key: rng.random())


@EVERY
@WIDTHS
def test_add_var_leaves_the_bytes_and_returns_the_count_update_does(name, width):
    values = keys(1, 3000)                       # more than 256: several chunks, and for Scalable several stages
    offsets, data = column(values, width)
    one, other = MAKERS[name](), MAKERS[name]()
    assert one.add_var(offsets, data, offset_width=width) == other.update(values) > 2900
    assert one.to_bytes() == other.to_bytes()
    assert one.add_var(offsets, data, offset_width=width) == other.update(values)     # nothing is new now
    assert one.to_bytes() == other.to_bytes()


@EVERY
@WIDTHS
def test_contains_var_and_count_var_answer_as_contains_many(name, width):
    there, absent = keys(2, 1500), keys(3, 1500)
    f = MAKERS[name]()
    f.update(there)
    asked = [key for pair in zip(there, absent, strict=True) for key in pair]
    offsets, data = column(asked, width)
    expected = f.contains_many(asked)
    assert all(expected[0::2]) and not all(expected[1::2])           # both answers occur
    assert f.contains_var(offsets, data, offset_width=width) == bytes(expected)
    assert f.count_var(offsets, data, offset_width=width) == sum(expected)
    view = FilterView(f.to_bytes())
    assert view.contains_var(offsets, data, offset_width=width) == bytes(expected)
    assert view.count_var(offsets, data, offset_width=width) == sum(expected)


@EVERY
def test_a_string_columns_utf8_is_the_key_the_str_is(name):
    words = ["", "a", "naïve", "日本語", "x" * 300, "\U0001F600 smile"]
    offsets, data = column([word.encode() for word in words])
    one, other = MAKERS[name](), MAKERS[name]()
    assert one.add_var(offsets, data) == other.update(words) == len(words)
    assert one.to_bytes() == other.to_bytes()
    assert all(word in one for word in words)
    assert other.contains_var(offsets, data) == b"\1" * len(words)


def test_the_first_offset_need_not_be_zero_and_the_last_need_not_be_the_end():
    values = [b"alpha", b"", b"beta"]
    offsets, data = column(values, lead=b"NOT A KEY", tail=b"NEITHER")
    f = BloomFilter(10_000)
    assert f.add_var(offsets, data) == 3
    assert f.to_bytes() == twin(values).to_bytes()
    assert b"NOT A KEY" not in f and b"NEITHER" not in f and b"NOT A KEYalpha" not in f
    # a slice of a column: offsets 1.. of the same buffers are the last two keys
    g = BloomFilter(10_000)
    assert g.add_var(offsets[4:], data) == 2
    assert g.to_bytes() == twin(values[1:]).to_bytes()


def twin(values):
    f = BloomFilter(10_000)
    f.update(values)
    return f


def test_one_offset_means_no_keys():
    f = BloomFilter(10_000)
    for offsets in (struct.pack("<I", 0), struct.pack("<I", 3)):
        assert f.add_var(offsets, b"abc") == 0
        assert f.contains_var(offsets, b"abc") == b""
        assert f.count_var(offsets, b"abc") == 0
    assert f.add_var(struct.pack("<Q", 0), b"", offset_width=8) == 0
    assert f.to_bytes() == BloomFilter(10_000).to_bytes()


def test_any_c_contiguous_buffer_will_do_for_both_arguments(tmp_path):
    values = keys(4, 300)
    offsets, data = column(values)
    expected = twin(values).to_bytes()
    with mmap.mmap(-1, len(data)) as mapped:
        mapped[:] = data
        typed = array.array("I", struct.unpack(f"<{len(values) + 1}I", offsets))
        if sys.byteorder == "little":
            for off, dat in ((bytearray(offsets), bytearray(data)), (memoryview(offsets), memoryview(data)),
                             (typed, mapped), (memoryview(typed), memoryview(b"__" + data)[2:])):
                f = BloomFilter(10_000)
                assert f.add_var(off, dat) == len(values)
                assert f.to_bytes() == expected
                assert f.count_var(off, dat) == len(values)
    f = BloomFilter(10_000)
    not_contiguous = r"must be a C-contiguous buffer, not memoryview$"
    with pytest.raises(BufferContractError, match=r"^RBF_E_BUFFER: offsets " + not_contiguous):
        f.add_var(memoryview(offsets + offsets)[::2], data)
    with pytest.raises(BufferContractError, match=r"^RBF_E_BUFFER: data " + not_contiguous):
        f.count_var(offsets, memoryview(data + data)[::2])
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: offsets must be a C-contiguous buffer, not list$"):
        f.contains_var([0, 1], data)
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: data must be a C-contiguous buffer, not str$"):
        f.add_var(offsets, "text")
    assert f.to_bytes() == BloomFilter(10_000).to_bytes()


def packed(width, *offsets):
    return struct.pack(f"<{len(offsets)}{CODE[width]}", *offsets)


REFUSED = [
    # (what is wrong, offsets as integers or raw bytes, the message for width 4)
    ("empty", b"", "offsets is empty: n keys need n + 1 offsets"),
    ("not whole", b"\0\0\0\0\0", "offsets length 5 is not a multiple of offset_width {width}"),
    ("decreasing", (0, 3, 2, 6), "offsets[2] is smaller than offsets[1]"),
    ("past the end", (0, 3, 7), "offsets[2] is past the end of data (6 bytes)"),
    ("first past the end", (7,), "offsets[0] is past the end of data (6 bytes)"),
    ("far past the end", (0, 2 ** 32 - 1), "offsets[1] is past the end of data (6 bytes)"),
]


@EVERY
@WIDTHS
@pytest.mark.parametrize(("offsets", "message"), [row[1:] for row in REFUSED], ids=[row[0] for row in REFUSED])
def test_offsets_that_do_not_describe_keys_inside_the_data_are_refused_and_nothing_is_added(name, width, offsets,
                                                                                         message):
    raw = offsets if isinstance(offsets, bytes) else packed(width, *offsets)
    f = MAKERS[name]()
    f.add(b"kept")
    before = f.to_bytes()
    for call in (f.add_var, f.contains_var, f.count_var, FilterView(before).contains_var, FilterView(before).count_var):
        with pytest.raises(ValueError) as caught:                                # the exact class is asserted below
            call(raw, b"abcdef", offset_width=width)
        assert type(caught.value) is ValueError and caught.value.status == "RBF_E_OFFSETS"
        assert str(caught.value) == "RBF_E_OFFSETS: " + message.format(width=width)
    assert f.to_bytes() == before


@EVERY
def test_a_bad_offset_after_three_thousand_good_ones_still_adds_nothing(name):
    values = keys(5, 3000)
    offsets, data = column(values)
    spoiled = offsets[:-4] + struct.pack("<I", len(data) + 1)
    f = MAKERS[name]()
    with pytest.raises(ValueError, match=r"^RBF_E_OFFSETS: offsets\[3000\] is past the end of data"):
        f.add_var(spoiled, data)
    assert f.to_bytes() == MAKERS[name]().to_bytes()
    turned = offsets[:8000] + struct.pack("<I", 0) + offsets[8004:]
    with pytest.raises(ValueError, match=r"^RBF_E_OFFSETS: offsets\[2000\] is smaller than offsets\[1999\]$"):
        f.add_var(turned, data)
    assert f.to_bytes() == MAKERS[name]().to_bytes()


def test_a_width_of_eight_reads_eight_bytes_and_other_widths_are_refused():
    f = BloomFilter(10_000)
    # as 64-bit offsets (0, 2**32 + 3) the second is far past the data; read as 32-bit it would be (0, 0, 3, 1)
    with pytest.raises(ValueError, match=r"^RBF_E_OFFSETS: offsets\[1\] is past the end of data \(3 bytes\)$"):
        f.add_var(struct.pack("<2Q", 0, 2 ** 32 + 3), b"abc", offset_width=8)
    assert f.add_var(struct.pack("<2Q", 0, 3), b"abc", offset_width=8) == 1 and b"abc" in f
    # the same eight bytes as 32-bit offsets are four of them: (0, 0, 3, 0), which decrease
    with pytest.raises(ValueError, match=r"^RBF_E_OFFSETS: offsets\[3\] is smaller than offsets\[2\]$"):
        f.add_var(struct.pack("<2Q", 0, 3), b"abc")
    for width in (0, 1, 2, 3, 5, 16, -4):
        with pytest.raises(ValueError, match=r"^RBF_E_ARG: offset_width must be 4 or 8$") as caught:
            f.count_var(struct.pack("<2Q", 0, 3), b"abc", offset_width=width)
        assert caught.value.status == "RBF_E_ARG"
    with pytest.raises(TypeError):
        f.add_var(b"\0\0\0\0", b"", 4)                       # offset_width is keyword-only


def test_a_closed_filter_and_a_read_only_one_refuse_as_for_the_other_calls(tmp_path):
    offsets, data = column([b"k"])
    path = tmp_path / "f.rbf"
    BloomFilter.create(path, 100).close()
    readonly = BloomFilter.open(path, readonly=True)
    with pytest.raises(ReadOnlyError) as caught:
        readonly.add_var(offsets, data)
    assert caught.value.status == "RBF_E_READONLY"
    assert readonly.count_var(offsets, data) == 0 and readonly.contains_var(offsets, data) == b"\0"
    readonly.close()
    assert not hasattr(FilterView(BloomFilter(10).to_bytes()), "add_var")
    for name, make in MAKERS.items():
        f = make()
        view = FilterView(f.to_bytes())
        f.close()
        view.close()
        for call in (f.add_var, f.contains_var, f.count_var, view.contains_var, view.count_var):
            with pytest.raises(FilterStateError, match=r"^RBF_E_CLOSED: ") as caught:
                call(offsets, data)
            assert caught.value.status == "RBF_E_CLOSED", name
            with pytest.raises(FilterStateError):
                call(b"", data)                               # closed is reported before the offsets are looked at


def free(buffer):
    """Whether nobody holds the bytearray exported: one that is held cannot be resized."""
    try:
        buffer.append(0)
    except BufferError:
        return False
    buffer.pop()
    return True


def test_both_buffers_are_free_again_after_a_call_and_after_a_refusal():
    packed_offsets, keys_bytes = column([b"alpha", b"beta"])
    held = bytearray(b"held")
    with memoryview(held):
        assert not free(held)                         # the check can say no
    for name in MAKERS:
        f, view = MAKERS[name](), FilterView(MAKERS[name]().to_bytes())
        offsets, data = bytearray(packed_offsets), bytearray(keys_bytes)
        for call in (f.add_var, f.contains_var, f.count_var, view.contains_var, view.count_var):
            call(offsets, data)
            assert free(offsets) and free(data), name
            with pytest.raises(ValueError, match=r"^RBF_E_OFFSETS: offsets length 11 is not a multiple"):
                call(offsets[:-1], data)
            refused = offsets + b"\xff\xff\xff\x7f"   # a fourth offset, past the keys
            with pytest.raises(ValueError, match=r"^RBF_E_OFFSETS: offsets\[3\] is past the end of data"):
                call(refused, data)
            assert free(refused) and free(data), name
            with pytest.raises(ValueError, match=r"^RBF_E_ARG: offset_width must be 4 or 8$"):
                call(offsets, data, offset_width=2)
            assert free(offsets) and free(data), name


@settings(max_examples=150, deadline=None)
@given(values=st.lists(st.binary(max_size=40), max_size=600), width=st.sampled_from([4, 8]),
       lead=st.binary(max_size=5), tail=st.binary(max_size=5), kind=st.sampled_from(sorted(MAKERS)))
def test_any_list_of_keys_goes_in_and_is_found_as_through_update(values, width, lead, tail, kind):
    offsets, data = column(values, width, lead, tail)
    one, other = MAKERS[kind](), MAKERS[kind]()
    assert one.add_var(offsets, data, offset_width=width) == other.update(values)
    assert one.to_bytes() == other.to_bytes()
    assert one.contains_var(offsets, data, offset_width=width) == b"\1" * len(values)
    assert FilterView(one.to_bytes()).count_var(offsets, data, offset_width=width) == len(values)


@pytest.mark.skipif(not HOOKS, reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
@EVERY
def test_more_than_4096_bytes_of_offsets_and_keys_are_worked_through_with_the_thread_state_released(name):
    def detaches(work):
        before = _ext._t_detaches()
        work()
        return _ext._t_detaches() - before

    f = MAKERS[name]()
    plain_adds_detach = sys.version_info >= (3, 13) or "concurrent" in name
    small = column([b"k" * 8] * 300)                          # 1204 bytes of offsets and 2400 of keys: 3604
    assert len(small[0]) + len(small[1]) <= 4096
    assert detaches(lambda: f.count_var(*small)) == 0
    assert detaches(lambda: f.contains_var(*small)) == 0
    assert detaches(lambda: f.add_var(*small)) == 0
    both = column([b"k" * 8] * 342)                           # 1372 + 2736 = 4108: over only when both are counted
    assert len(both[0]) <= 4096 and len(both[1]) <= 4096 < len(both[0]) + len(both[1])
    assert detaches(lambda: f.count_var(*both)) == 1
    assert detaches(lambda: f.add_var(*both)) == (1 if plain_adds_detach else 0)
    long_offsets = column([b"k"] * 1100)                      # 4404 bytes of offsets: their check is released too
    assert detaches(lambda: f.contains_var(*long_offsets)) == 2
    assert detaches(lambda: FilterView(f.to_bytes()).count_var(*both)) == 1 + (len(f.to_bytes()) > 4096)
