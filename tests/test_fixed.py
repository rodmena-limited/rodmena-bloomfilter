"""add_fixed / contains_fixed / count_fixed: many keys of one size from one buffer (SPEC T5)."""
import array

import pytest

from rodmena_bloomfilter import BloomFilter

MODES = pytest.mark.parametrize("concurrent", [True, False], ids=["concurrent", "plain"])
INTS = [0, 1, -1, 255, -256, 2**31, -2**31, 2**63 - 1, -2**63, 1234567890123456789]


def items(n, size, start=0):
    """n keys of exactly `size` bytes, distinct while n <= 256**min(size, 4)."""
    return [(start + i).to_bytes(4, "big")[-size:].rjust(size, b"\xa5") for i in range(n)]


@MODES
@pytest.mark.parametrize("size", [1, 5, 8, 16, 100])
@pytest.mark.parametrize("n", [1, 255, 256, 257, 5000])
def test_add_fixed_leaves_the_bits_and_count_of_update(n, size, concurrent):
    keys = items(min(n, 256) if size == 1 else n, size)
    one_by_one, fixed = BloomFilter(6000, 0.001, seed=4), BloomFilter(6000, 0.001, seed=4, concurrent=concurrent)
    expected = one_by_one.update(keys)
    assert fixed.add_fixed(b"".join(keys), size) == expected
    assert fixed.to_bytes() == one_by_one.to_bytes()
    assert expected >= len(keys) - 1
    assert fixed.add_fixed(b"".join(keys), size) == 0


@MODES
def test_add_fixed_in_the_int_domain_equals_adding_ints(concurrent):
    data = array.array("q", INTS).tobytes()
    as_ints, as_fixed, as_bytes = BloomFilter(100), BloomFilter(100, concurrent=concurrent), BloomFilter(100)
    assert as_ints.update(INTS) == len(INTS)
    assert as_fixed.add_fixed(data, 8, domain="int") == len(INTS)
    assert as_fixed.to_bytes() == as_ints.to_bytes()
    assert all(value in as_fixed for value in INTS)
    # The same eight bytes read as bytes keys are different keys.
    assert as_bytes.add_fixed(data, 8, domain="bytes") == len(INTS)
    assert as_bytes.to_bytes() != as_ints.to_bytes()
    assert all(data[i:i + 8] in as_bytes for i in range(0, len(data), 8))


@pytest.mark.parametrize("n", [1, 256, 257, 9000])
def test_contains_fixed_and_count_fixed_equal_contains_many(n):
    f = BloomFilter(20_000, 2**-20)
    present, absent = items(n, 6), items(n, 6, start=1_000_000)
    f.update(present)
    mixed = [key for pair in zip(present, absent, strict=False) for key in pair]
    flags = f.contains_fixed(b"".join(mixed), 6)
    assert type(flags) is bytes
    assert flags == bytes(f.contains_many(mixed))
    assert flags == b"\x01\x00" * n            # at 2**-20, none of these absent keys is reported
    assert f.count_fixed(b"".join(mixed), 6) == n
    assert f.count_fixed(b"".join(present), 6) == n
    assert f.count_fixed(b"".join(absent), 6) == 0


def test_the_int_domain_is_honoured_by_the_readers():
    f = BloomFilter(100, 2**-20)
    f.update(INTS)
    data = array.array("q", [*INTS, 77, -77]).tobytes()
    assert f.contains_fixed(data, 8, domain="int") == b"\x01" * len(INTS) + b"\x00\x00"
    assert f.count_fixed(data, 8, domain="int") == len(INTS)
    assert f.contains_fixed(data, 8) == bytes(len(INTS) + 2)
    assert f.count_fixed(data, 8, domain="bytes") == 0


def test_no_items_is_not_an_error():
    f = BloomFilter(10)
    assert f.add_fixed(b"", 4) == 0
    assert f.contains_fixed(b"", 4) == b""
    assert f.count_fixed(b"", 4) == 0
    assert f.to_bytes() == BloomFilter(10).to_bytes()


def test_any_contiguous_buffer_is_read_as_raw_bytes():
    raw = b"".join(items(40, 8))
    expected = BloomFilter(100)
    expected.add_fixed(raw, 8)
    for data in (bytearray(raw), memoryview(raw), array.array("q", raw), memoryview(array.array("I", raw))):
        f = BloomFilter(100)
        assert f.add_fixed(data, 8) == 40
        assert f.to_bytes() == expected.to_bytes()
        assert f.count_fixed(data, 8) == 40
        assert f.contains_fixed(data, 8) == b"\x01" * 40


BAD_CALLS = [
    ((b"12345678", 0), {}, ValueError, r"^RBF_E_ARG: itemsize must be at least 1$"),
    ((b"12345678", -8), {}, ValueError, r"^RBF_E_ARG: itemsize must be at least 1$"),
    ((b"12345678", 3), {}, ValueError, r"^RBF_E_ARG: data length 8 is not a multiple of itemsize 3$"),
    ((b"1234567", 8), {}, ValueError, r"^RBF_E_ARG: data length 7 is not a multiple of itemsize 8$"),
    ((b"12345678", 8), {"domain": "str"}, ValueError, r"^RBF_E_ARG: domain must be 'bytes' or 'int'$"),
    ((b"12345678", 8), {"domain": "INT"}, ValueError, r"^RBF_E_ARG: domain must be 'bytes' or 'int'$"),
    ((b"12345678", 4), {"domain": "int"}, ValueError, r"^RBF_E_ARG: domain 'int' needs itemsize 8$"),
    ((b"1234567812345678", 16), {"domain": "int"}, ValueError, r"^RBF_E_ARG: domain 'int' needs itemsize 8$"),
    (("12345678", 8), {}, TypeError, r"^RBF_E_TYPE: data must be a C-contiguous buffer, not str$"),
    (([1, 2, 3], 1), {}, TypeError, r"^RBF_E_TYPE: data must be a C-contiguous buffer, not list$"),
    ((memoryview(b"1234567812345678")[::2], 8), {}, TypeError,
     r"^RBF_E_BUFFER: data must be a C-contiguous buffer, not memoryview$"),
    ((b"12345678", 8.0), {}, TypeError, None),
    ((b"12345678", "8"), {}, TypeError, None),
    ((b"12345678", 8, "int"), {}, TypeError, None),
    ((b"12345678", 8), {"domain": 1}, TypeError, None),
    ((b"12345678",), {}, TypeError, None),
    ((), {}, TypeError, None),
]


@pytest.mark.parametrize("method", ["add_fixed", "contains_fixed", "count_fixed"])
@pytest.mark.parametrize(("args", "kwargs", "error", "message"), BAD_CALLS,
                         ids=[f"{i}-{bad[2].__name__}" for i, bad in enumerate(BAD_CALLS)])
def test_bad_arguments_raise_and_change_nothing(method, args, kwargs, error, message):
    f = BloomFilter(100)
    f.add(b"12345678")
    before = f.to_bytes()
    with pytest.raises(error, match=message):
        getattr(f, method)(*args, **kwargs)
    assert f.to_bytes() == before


def test_a_buffer_that_refuses_to_export_is_a_type_error():
    exporter = bytearray(b"12345678")
    view = memoryview(exporter)
    view.release()
    with pytest.raises((TypeError, ValueError)):       # a released view: the error is Python's own
        BloomFilter(10).add_fixed(view, 8)
    assert BloomFilter(10).add_fixed(exporter, 8) == 1
