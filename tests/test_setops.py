"""Set operations (A4, A5): | & |= &= of BloomFilter and BlockedBloomFilter.

The union of two filters is the filter that was given the keys of both - bit for bit. The
intersection is the AND of the bits, compared with the bits as the test ANDs them itself.
"""
import operator

import pytest

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CountingBloomFilter,
    FilterStateError,
    ReadOnlyError,
    ScalableBloomFilter,
)

BOTH = pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter], ids=["classic", "blocked"])


def bits(f):
    return f.to_bytes()[128:-8]


def filled(cls, keys, **kwargs):
    f = cls(2000, 2.0**-7, seed=6, **kwargs)
    f.update(keys)
    return f


@BOTH
def test_union_is_the_filter_of_both_key_sets_and_intersection_is_the_and_of_the_bits(cls):
    a, b = filled(cls, range(0, 900)), filled(cls, range(600, 1500))
    both, a_bits, b_bits = filled(cls, range(0, 1500)), bits(a), bits(b)
    union, common = a | b, a & b
    assert type(union) is cls and type(common) is cls and union is not a and common is not a
    assert bits(union) == bits(both) and union.to_bytes() == both.to_bytes()
    assert bits(common) == bytes(x & y for x, y in zip(a_bits, b_bits, strict=False)) and bits(common) != bits(a)
    assert common.contains_many(range(600, 900)) == [True] * 300       # every key that is in both
    assert sum(common.contains_many(range(0, 600))) < 60               # and few of the others
    assert (bits(a), bits(b)) == (a_bits, b_bits)                      # the operands are as they were
    assert (union.capacity, union.seed, union.fpr, union.concurrent) == (2000, 6, a.fpr, False)
    assert bits(b | a) == bits(union) and bits(b & a) == bits(common) and bits(a | a) == a_bits == bits(a & a)


@BOTH
def test_in_place_operations_change_the_target_and_return_it(cls):
    a, b = filled(cls, range(0, 900)), filled(cls, range(600, 1500))
    same, a_bits, b_bits = a, bits(a), bits(b)
    a |= b
    assert a is same and bits(a) == bits(filled(cls, range(0, 1500))) and bits(b) == b_bits
    a &= b
    assert a is same and bits(a) == b_bits                 # (a | b) & b is b
    c = filled(cls, range(0, 900))
    c &= b
    assert bits(c) == bytes(x & y for x, y in zip(a_bits, b_bits, strict=False))
    c |= c
    assert bits(c) == bytes(x & y for x, y in zip(a_bits, b_bits, strict=False))


@BOTH
def test_operands_may_live_anywhere_and_the_result_is_a_plain_filter_in_memory(cls, tmp_path):
    on_disk = cls.create(tmp_path / "f.rbf", 2000, 2.0**-7, seed=6)
    on_disk.update(range(0, 900))
    reader = cls.open(tmp_path / "f.rbf", readonly=True)
    shared = filled(cls, range(600, 1500), concurrent=True)
    want = bits(filled(cls, range(0, 1500)))
    for left, right in ((on_disk, shared), (reader, shared), (shared, reader), (shared, on_disk)):
        out = left | right
        assert bits(out) == want and (out.concurrent, out.readonly) == (False, False)
        assert out.add("new") is True and "new" not in left and "new" not in right
    on_disk |= shared                                      # a file's one writer may take the union in
    assert bits(on_disk) == want and bits(reader) == want  # and a reader of the file sees it
    on_disk.close()
    assert (tmp_path / "f.rbf").read_bytes()[128:] == want


@BOTH
def test_filters_that_cannot_be_combined_are_refused_and_nothing_changes(cls, tmp_path):
    a = filled(cls, range(100))
    before = bits(a)
    other_class = BlockedBloomFilter if cls is BloomFilter else BloomFilter
    near = cls(2001, 2.0**-7, seed=6)                      # another capacity that rounds to the same size: same bits
    assert (near.num_bits, near.num_hashes) == (a.num_bits, a.num_hashes) and bits(a | near) == before
    for different in (cls(3000, 2.0**-7, seed=6), cls(2000, 2.0**-8, seed=6), cls(2000, 2.0**-7, seed=7)):
        for attempt in (lambda d=different: a | d, lambda d=different: a & d, lambda d=different: d | a):
            with pytest.raises(ValueError, match=r"^RBF_E_MISMATCH: the filters differ in size, number of "
                                                 r"hashes or seed") as caught:
                attempt()
            assert type(caught.value) is ValueError
        for in_place in (operator.ior, operator.iand):
            with pytest.raises(ValueError, match=r"^RBF_E_MISMATCH: the filters differ"):
                in_place(a, different)
    for stranger in (other_class(2000, 2.0**-7, seed=6), CountingBloomFilter(2000, 2.0**-7, seed=6),
                     ScalableBloomFilter(2000, 2.0**-7, seed=6), {1, 2}, 5, None, b"bytes"):
        for attempt in (lambda s=stranger: a | s, lambda s=stranger: s | a, lambda s=stranger: a & s,
                        lambda s=stranger: s & a):
            with pytest.raises(TypeError, match=r"unsupported operand type"):
                attempt()
        with pytest.raises(TypeError, match=r"unsupported operand type"):
            operator.ior(a, stranger)
    for no_set_operations in (CountingBloomFilter(10), ScalableBloomFilter(10)):
        with pytest.raises(TypeError, match=r"unsupported operand type"):
            no_set_operations | no_set_operations
    concurrent = filled(cls, range(100), concurrent=True)
    for name, change in (("|=", lambda: concurrent.__ior__(a)), ("&=", lambda: concurrent.__iand__(a))):
        with pytest.raises(ValueError) as caught:
            change()
        assert str(caught.value) == f"RBF_E_MODE: {name} is not available on a concurrent filter"
        assert type(caught.value) is FilterStateError and caught.value.status == "RBF_E_MODE"
    cls.create(tmp_path / "f.rbf", 2000, 2.0**-7, seed=6).close()
    reader = cls.open(tmp_path / "f.rbf", readonly=True)
    for change in (lambda: reader.__ior__(a), lambda: reader.__iand__(a)):
        with pytest.raises(ReadOnlyError, match=r"^RBF_E_READONLY: filter is read-only$"):
            change()
    assert bits(reader) == bytes(len(before)) and bits(a) == before and bits(concurrent) == before
    closed = filled(cls, range(100))
    closed.close()
    for attempt in (lambda: a | closed, lambda: closed | a, lambda: a & closed, lambda: a.__ior__(closed),
                    lambda: closed.__iand__(a)):
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            attempt()
    assert bits(a) == before
