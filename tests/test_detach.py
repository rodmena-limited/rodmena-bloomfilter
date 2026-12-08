"""Which calls give up the thread state (SPEC 17 L10).

A call that has more than 4096 bytes of pinned input to work through releases the thread state
for that work, so other Python threads run meanwhile; a call with less keeps it, because taking
it back costs more than the work. The dev build counts the releases.

Adds to a non-concurrent filter release it from CPython 3.13 on, where the filter's own mutex
keeps its writers apart. Before 3.13 the GIL does that, and those adds keep it.
"""
import array
import sys

import pytest

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CountingBloomFilter,
    FilterView,
    ScalableBloomFilter,
    _ext,
)

pytestmark = pytest.mark.skipif(not _ext.build_info()["testing"],
                                reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
PLAIN_ADDS_DETACH = sys.version_info >= (3, 13)
AT = array.array("q", range(512)).tobytes()        # 4096 bytes: the most that keeps the thread state
ABOVE = array.array("q", range(513)).tobytes()     # 4104 bytes
MAKERS = {
    "classic": lambda: BloomFilter(10_000),
    "classic-concurrent": lambda: BloomFilter(10_000, concurrent=True),
    "blocked": lambda: BlockedBloomFilter(10_000),
    "blocked-concurrent": lambda: BlockedBloomFilter(10_000, concurrent=True),
    "counting": lambda: CountingBloomFilter(10_000),
    "scalable": lambda: ScalableBloomFilter(100),
}
EVERY = pytest.mark.parametrize("name", list(MAKERS))


def detaches(work):
    before = _ext._t_detaches()
    work()
    return _ext._t_detaches() - before


@EVERY
def test_lookups_over_more_than_4096_bytes_of_keys_release_the_thread_state(name):
    f = MAKERS[name]()
    f.add_fixed(ABOVE, 8, domain="int")
    assert detaches(lambda: f.contains_fixed(AT, 8, domain="int")) == 0
    assert detaches(lambda: f.count_fixed(AT, 8, domain="int")) == 0
    assert detaches(lambda: f.contains_fixed(ABOVE, 8, domain="int")) == 1
    assert detaches(lambda: f.count_fixed(ABOVE, 8, domain="int")) == 1
    assert detaches(lambda: f.count_fixed(bytes(8208), 4104)) == 1      # two items: it is bytes that count,
    assert detaches(lambda: f.count_fixed(bytes(4096), 1)) == 0         # and 4096 items of one byte are few
    assert f.count_fixed(ABOVE, 8, domain="int") == 513                 # and the answers are the same either way
    assert f.count_fixed(AT, 8, domain="int") == 512


@EVERY
def test_adds_of_more_than_4096_bytes_release_it_where_a_lock_of_the_filters_own_keeps_writers_apart(name):
    f = MAKERS[name]()
    expected = 1 if PLAIN_ADDS_DETACH or name.endswith("concurrent") else 0
    assert detaches(lambda: f.add_fixed(AT, 8, domain="int")) == 0
    assert detaches(lambda: f.add_fixed(ABOVE, 8, domain="int")) == expected
    assert f.count_fixed(ABOVE, 8, domain="int") == 513


LONG = {
    "bytes": b"k" * 4097,
    "bytearray": bytearray(b"k" * 4097),
    "memoryview": memoryview(b"k" * 4097),
    "ascii str": "k" * 4097,
    "other str": "é" * 2049,          # 4098 bytes of UTF-8
    "array": array.array("q", range(513)),
}


@pytest.mark.parametrize("kind", list(LONG))
@EVERY
def test_one_key_longer_than_4096_bytes_is_hashed_with_the_thread_state_released(name, kind):
    f, key = MAKERS[name](), LONG[kind]
    assert detaches(lambda: f.add(key)) == 1
    assert detaches(lambda: key in f) == 1
    assert key in f
    assert detaches(lambda: f.update([key, key])) == 2
    assert detaches(lambda: f.contains_many([key])) == 1


@EVERY
def test_keys_of_4096_bytes_or_less_keep_it(name):
    f = MAKERS[name]()
    keys = [b"k" * 4096, "k" * 4096, "é" * 2048, 7, 2**70, bytearray(b"k" * 4096)]
    assert detaches(lambda: [f.add(k) for k in keys]) == 0
    assert detaches(lambda: [k in f for k in keys]) == 0
    assert detaches(lambda: f.update(keys)) == 0
    assert detaches(lambda: f.contains_many(keys)) == 0
    assert all(k in f for k in keys)


@EVERY
def test_from_bytes_checks_and_copies_a_long_snapshot_with_the_thread_state_released(name):
    f = MAKERS[name]()
    f.add_fixed(array.array("q", range(5000)).tobytes(), 8, domain="int")
    image, cls = f.to_bytes(), type(f)
    assert len(image) > 4096
    # once to check it and once to copy it; a Scalable snapshot's stages are checked on their own
    assert detaches(lambda: cls.from_bytes(image)) == (3 if name == "scalable" else 2)
    assert cls.from_bytes(image).to_bytes() == image
    assert detaches(lambda: FilterView(image)) == 1                     # a view has nothing to copy


def test_a_snapshot_of_4096_bytes_or_less_is_read_with_the_thread_state_kept():
    for f in (BloomFilter(100), BlockedBloomFilter(100), CountingBloomFilter(100), ScalableBloomFilter(10)):
        image = f.to_bytes()
        assert len(image) <= 4096
        assert detaches(lambda f=f, image=image: type(f).from_bytes(image)) == 0
        assert detaches(lambda image=image: FilterView(image)) == 0


def test_a_view_releases_it_for_long_lookups_only():
    f = BloomFilter(10_000)
    f.add_fixed(ABOVE, 8, domain="int")
    view = FilterView(f.to_bytes())
    assert detaches(lambda: view.count_fixed(AT, 8, domain="int")) == 0
    assert detaches(lambda: view.count_fixed(ABOVE, 8, domain="int")) == 1
    assert detaches(lambda: view.contains_fixed(ABOVE, 8, domain="int")) == 1
    assert detaches(lambda: b"k" * 4097 in view) == 1
