"""The Classic filter through the public API (C2, C12, C13), against the reference model."""
import pathlib
import sys

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import BloomFilter, _ext

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

needs_hooks = pytest.mark.skipif(not _ext.build_info()["testing"],
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
PAYLOAD = slice(128, -8)          # a snapshot is header (128) + payload + checksum (8)
GRID_213 = float.fromhex("0x1.44e086061892dp-7")     # 0.00991446...: what 0.01 rounds down to
MIXED_KEYS = [b"", b"abc", "abc", "é€", 0, 1, -1, True, 2**63 - 1, -2**63, 2**64, -2**200, bytearray(b"xy"),
              memoryview(b"0123456789")[2:7], "x" * 600, "é" * 600, b"\x00" * 100]


def model_of(f):
    pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
    from reference import model
    return model.ClassicModel(f.num_bits, f.num_hashes, f.seed)


def test_parameters_of_a_default_filter():
    f = BloomFilter(1000)
    assert f.capacity == 1000
    assert f.fpr == GRID_213
    assert f.seed == 0
    assert f.num_bits == 9664
    assert f.num_hashes == 7
    assert f.size_in_bytes == 1208


def test_parameters_follow_the_arguments():
    f = BloomFilter(12345, 2**-15.6, seed=2**64 - 1)       # between grid points 499 and 500: rounds to 500
    assert f.capacity == 12345
    assert f.fpr == float.fromhex("0x1.4bfdad5362a27p-16")
    assert f.seed == 2**64 - 1
    assert f.num_bits == 278400
    assert f.num_hashes == 16
    assert f.size_in_bytes == 34800


def test_argument_names_and_the_limits_of_the_ranges():
    assert BloomFilter(capacity=10, fpr=0.25, seed=3).seed == 3
    assert BloomFilter(1, 0.5).num_hashes == 1
    assert BloomFilter(1, 0.5).num_bits == 64
    assert BloomFilter(1, 2.0**-30).num_hashes == 30
    assert BloomFilter(True, 0.5).capacity == 1            # bool is an int


def test_properties_are_read_only():
    f = BloomFilter(10)
    for name in ("capacity", "fpr", "seed", "num_bits", "num_hashes", "size_in_bytes"):
        with pytest.raises(AttributeError):
            setattr(f, name, 1)
    assert f.capacity == 10


def test_type_identity():
    assert BloomFilter.__module__ == "rodmena_bloomfilter"
    assert BloomFilter.__name__ == "BloomFilter"
    assert rodmena_bloomfilter.BloomFilter is _ext.BloomFilter
    assert repr(BloomFilter(1000, seed=5)) == "BloomFilter(capacity=1000, fpr=0.009914460603060416, seed=5)"
    with pytest.raises(TypeError, match="not an acceptable base type"):
        type("Sub", (BloomFilter,), {})


def test_add_reports_whether_the_key_was_definitely_new():
    f = BloomFilter(1000)
    assert f.add("alpha") is True
    assert f.add("alpha") is False
    assert f.add(b"alpha") is False                        # the same key as the str
    assert f.add(0) is True
    assert f.add(False) is False                           # the same key as 0


def test_membership():
    f = BloomFilter(1000)
    assert "alpha" not in f
    f.add("alpha")
    f.add(42)
    assert "alpha" in f
    assert b"alpha" in f
    assert bytearray(b"alpha") in f
    assert 42 in f
    assert "beta" not in f
    assert 43 not in f
    assert b"" not in f
    assert b"\x2a\0\0\0\0\0\0\0" not in f                  # the bytes of 42 are a different key


def test_no_false_negatives_for_ten_thousand_mixed_keys():
    f = BloomFilter(10_000, 0.001)
    keys = [key for i in range(3334) for key in (i - 1667, f"key-{i}", i.to_bytes(4, "little") + b"!")]
    for key in keys:
        f.add(key)
    assert [key for key in keys if key not in f] == []
    assert len(keys) == 10_002


def test_bits_equal_the_reference_model_after_every_add():
    f = BloomFilter(50, 0.001, seed=7)
    m = model_of(f)
    assert f.to_bytes()[PAYLOAD] == m.payload() == bytes(f.size_in_bytes)
    for key in MIXED_KEYS:
        assert f.add(key) == m.add(key), key
        assert f.to_bytes()[PAYLOAD] == m.payload(), key
    assert f.to_bytes()[PAYLOAD] != bytes(f.size_in_bytes)


def test_membership_equals_the_reference_model_including_false_positives():
    f = BloomFilter(200, 0.25, seed=3)                     # loose on purpose: plenty of false positives
    m = model_of(f)
    for i in range(200):
        f.add(i)
        m.add(i)
    answers = [key in f for key in range(200, 2200)]
    assert answers == [key in m for key in range(200, 2200)]
    assert 300 < sum(answers) < 700                        # about a quarter: the comparison is not trivial


def test_seed_changes_the_bits_and_equal_seeds_agree():
    a, b, c = BloomFilter(500, seed=1), BloomFilter(500, seed=1), BloomFilter(500, seed=2)
    for f in (a, b, c):
        f.update(range(300))
    assert a.to_bytes() == b.to_bytes()
    assert a.to_bytes()[PAYLOAD] != c.to_bytes()[PAYLOAD]


def test_update_counts_the_new_keys():
    f = BloomFilter(1000)
    assert f.update(["a", "b", "a", b"b", 3]) == 3
    assert f.update(["a", "b", 3]) == 0
    assert f.update([]) == 0
    assert f.update(range(100)) == 99                      # 3 is already there
    assert f.update({"x": 1, "y": 2}) == 2                 # any iterable: here the dict's keys


def test_update_equals_repeated_add():
    a, b = BloomFilter(500, seed=1), BloomFilter(500, seed=1)
    keys = [(i, f"s{i}", bytes([i % 256, i // 256]))[i % 3] for i in range(700)] + [5, "s1"]
    counted = a.update(iter(keys))
    assert counted == sum(b.add(key) for key in keys)
    assert a.to_bytes() == b.to_bytes()
    assert 650 < counted <= 700


def test_update_refuses_one_string_or_bytes_object():
    f = BloomFilter(100)
    for single in ("abc", b"abc", bytearray(b"abc"), memoryview(b"abc")):
        with pytest.raises(TypeError, match=r"takes an iterable of keys, not one key"):
            f.update(single)
        with pytest.raises(TypeError, match=r"takes an iterable of keys, not one key"):
            f.contains_many(single)
    with pytest.raises(TypeError, match="not iterable"):
        f.update(5)
    assert f.to_bytes() == BloomFilter(100).to_bytes()


def test_update_adds_the_keys_before_a_bad_one_then_raises():
    f = BloomFilter(1000)
    with pytest.raises(TypeError, match="RBF_E_TYPE: unsupported key type: float"):
        f.update(["a", "b", 1.5, "c"])
    assert f.contains_many(["a", "b", "c"]) == [True, True, False]
    g = BloomFilter(1000)                                  # the same across a chunk boundary
    with pytest.raises(TypeError, match="RBF_E_TYPE: unsupported key type: NoneType"):
        g.update([*range(300), None, 999])
    assert g.contains_many(range(300)) == [True] * 300
    assert 999 not in g


def test_update_passes_on_an_error_from_the_iterable():
    def keys():
        yield 1
        yield 2
        raise RuntimeError("boom")

    f = BloomFilter(1000)
    with pytest.raises(RuntimeError, match="boom"):
        f.update(keys())
    assert f.contains_many([1, 2, 3]) == [True, True, False]
    with pytest.raises(RuntimeError, match="boom"):
        f.contains_many(keys())


def test_update_accepts_an_iterable_that_uses_the_same_filter():
    f = BloomFilter(2000)

    def keys():
        for i in range(600):
            f.add(-i - 1)
            yield i

    assert f.update(keys()) == 600
    assert f.contains_many(range(-600, 600)) == [True] * 1200


def test_contains_many_returns_one_bool_per_key():
    f = BloomFilter(1000)
    f.update(["a", 2, b"c"])
    assert f.contains_many(["a", "zz", 2, 3, b"c", "c"]) == [True, False, True, False, True, True]
    assert f.contains_many([]) == []
    assert f.contains_many(i for i in range(600)) == [i == 2 for i in range(600)]
    with pytest.raises(TypeError, match="RBF_E_TYPE: unsupported key type: float"):
        f.contains_many(["a", 1.5])


def test_clear_empties_the_filter():
    f = BloomFilter(1000)
    f.update(range(500))
    assert f.clear() is None
    assert f.to_bytes() == BloomFilter(1000).to_bytes()
    assert 5 not in f
    assert f.add(5) is True


def test_bad_keys_raise_and_change_nothing():
    f = BloomFilter(100)
    f.add("kept")
    before = f.to_bytes()
    for bad, message in ((1.5, "^RBF_E_TYPE: unsupported key type: float"),
                         (None, "^RBF_E_TYPE: unsupported key type: NoneType"),
                         (("a",), "^RBF_E_TYPE: unsupported key type: tuple"),
                         (memoryview(b"abcdef")[::2], "^RBF_E_BUFFER: buffer keys must be C-contiguous$")):
        with pytest.raises(TypeError, match=message):
            f.add(bad)
        with pytest.raises(TypeError, match=message):
            bad in f  # noqa: B015
    with pytest.raises(UnicodeEncodeError, match="surrogates not allowed"):
        f.add("a\ud800")
    with pytest.raises(UnicodeEncodeError, match="surrogates not allowed"):
        "\udfff" in f  # noqa: B015
    assert f.to_bytes() == before


BAD_ARGUMENTS = [
    ((0,), {}, ValueError, r"RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40"),
    ((-1,), {}, ValueError, r"RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40"),
    ((2**40 + 1,), {}, ValueError, r"RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40"),
    ((2**70,), {}, ValueError, r"RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40"),
    ((-2**70,), {}, ValueError, r"RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40"),
    ((1000.0,), {}, TypeError, "RBF_E_TYPE: capacity must be an int, not float"),
    (("1000",), {}, TypeError, "RBF_E_TYPE: capacity must be an int, not str"),
    ((None,), {}, TypeError, "RBF_E_TYPE: capacity must be an int, not NoneType"),
    ((1000, 0.51), {}, ValueError, r"RBF_E_FPR: fpr must be between 2\*\*-30 and 0.5"),
    ((1000, 0.0), {}, ValueError, r"RBF_E_FPR: fpr must be between 2\*\*-30 and 0.5"),
    ((1000, 1e-10), {}, ValueError, r"RBF_E_FPR: fpr must be between 2\*\*-30 and 0.5"),
    ((1000, -0.01), {}, ValueError, r"RBF_E_FPR: fpr must be between 2\*\*-30 and 0.5"),
    ((1000, float("nan")), {}, ValueError, r"RBF_E_FPR: fpr must be between 2\*\*-30 and 0.5"),
    ((1000, float("inf")), {}, ValueError, r"RBF_E_FPR: fpr must be between 2\*\*-30 and 0.5"),
    ((1000, 1), {}, TypeError, "RBF_E_TYPE: fpr must be a float, not int"),
    ((1000, "0.01"), {}, TypeError, "RBF_E_TYPE: fpr must be a float, not str"),
    ((1000, None), {}, TypeError, "RBF_E_TYPE: fpr must be a float, not NoneType"),
    ((1000,), {"seed": -1}, ValueError, r"RBF_E_ARG: seed must be between 0 and 2\*\*64 - 1"),
    ((1000,), {"seed": 2**64}, ValueError, r"RBF_E_ARG: seed must be between 0 and 2\*\*64 - 1"),
    ((1000,), {"seed": 1.0}, TypeError, "RBF_E_TYPE: seed must be an int, not float"),
    ((1000,), {"seed": None}, TypeError, "RBF_E_TYPE: seed must be an int, not NoneType"),
    ((), {}, TypeError, "capacity"),
    ((1000,), {"bogus": 1}, TypeError, "bogus"),
    ((1000, 0.01, 5), {}, TypeError, "positional"),
    ((0, 0.9), {"seed": -1}, ValueError, "capacity must be"),          # reported in argument order
    ((1000, 0.9), {"seed": -1}, ValueError, "fpr must be"),
]


@pytest.mark.parametrize("args, kwargs, error, message", BAD_ARGUMENTS)
def test_bad_constructor_arguments(args, kwargs, error, message):
    with pytest.raises(error, match=message) as caught:
        BloomFilter(*args, **kwargs)
    assert type(caught.value) is error


@needs_hooks
def test_bad_arguments_are_rejected_before_anything_is_allocated():
    _ext._t_sys_reset_stats()
    for args, kwargs, error, _ in BAD_ARGUMENTS:
        with pytest.raises(error):
            BloomFilter(*args, **kwargs)
    assert _ext._t_sys_calls("alloc") == 0
    BloomFilter(1000)                                      # control: the counter does see an allocation
    assert _ext._t_sys_calls("alloc") == 1
    assert _ext._t_sys_max_alloc() == 1208


@needs_hooks
def test_allocation_failure_raises_memory_error_and_the_next_filter_works():
    _ext._t_fault_arm("alloc", 1)
    try:
        with pytest.raises(MemoryError):
            BloomFilter(1000)
    finally:
        _ext._t_fault_disarm()
    f = BloomFilter(1000)
    assert f.add(1) is True
    assert 1 in f
