"""SPEC 17 L9: one key given as a buffer of items wider than a byte is hashed as its raw bytes."""
import array

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter

CLASSES = [BloomFilter, BlockedBloomFilter, CountingBloomFilter, ScalableBloomFilter]
TYPED = [array.array("i", [1]), array.array("H", [1, 2, 65535]), array.array("d", [1.5, -0.0]),
         array.array("q", [-1, 2**62]), memoryview(b"abcdefgh").cast("I"), memoryview(bytes(range(24))).cast("Q")]


@pytest.mark.parametrize("cls", CLASSES, ids=[cls.__name__ for cls in CLASSES])
def test_a_typed_buffer_is_the_same_key_as_its_bytes(cls):
    typed_filter, bytes_filter = cls(100, seed=9), cls(100, seed=9)
    for key in TYPED:
        raw = bytes(memoryview(key).cast("B"))
        assert len(raw) > len(key)                           # the items really are wider than a byte
        assert key not in typed_filter and raw not in typed_filter
        assert typed_filter.add(key) is True
        assert bytes_filter.add(raw) is True
        assert key in typed_filter and raw in typed_filter and key in bytes_filter
    assert typed_filter.to_bytes() == bytes_filter.to_bytes()
    assert typed_filter.contains_many(TYPED) == [True] * len(TYPED)
    other = cls(100, seed=9)
    assert other.update(TYPED) == len(TYPED)
    assert other.to_bytes() == bytes_filter.to_bytes()


def test_a_typed_key_is_not_the_int_key_of_its_value():
    f = BloomFilter(1000)
    f.add(array.array("q", [5]))
    assert (5).to_bytes(8, "little") in f and 5 not in f     # the bytes domain, not the int domain


def test_an_empty_typed_buffer_is_the_empty_key():
    f = BloomFilter(100)
    f.add(array.array("d"))
    assert b"" in f and "" in f
