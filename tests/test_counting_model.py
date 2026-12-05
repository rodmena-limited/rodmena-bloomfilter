"""Property test (K2): for arbitrary parameters and any sequence of add, remove and membership
tests, the Counting filter is the reference model - counter for counter and answer for answer."""
import pathlib
import sys

import pytest

from rodmena_bloomfilter import CountingBloomFilter

hypothesis = pytest.importorskip("hypothesis", reason="NOT RUN: hypothesis is not installed")
pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from reference import model  # noqa: E402

# Few keys, so that they are added and removed again and again and share counters up to 15.
keys = st.one_of(st.integers(0, 12), st.sampled_from([b"", "", b"a", "a", -1, 2**63, -2**70, "é", b"\x00" * 40]),
                 st.binary(max_size=3))
# Each step is done 1 to 20 times over: sixteen adds of one key are what takes a counter to 15 and beyond.
steps = st.lists(st.tuples(st.sampled_from(["add", "add", "add", "remove", "remove", "in"]), keys, st.integers(1, 20)),
                 max_size=120)
fprs = st.one_of(st.sampled_from([0.5, 0.25, 0.01, 2.0**-20, 2.0**-30]), st.floats(2.0**-30, 0.5))


@settings(max_examples=400, deadline=None)
@given(capacity=st.integers(1, 12), fpr=fprs, seed=st.one_of(st.just(0), st.integers(0, 2**64 - 1)), steps=steps)
def test_counting_filter_equals_the_reference_model(capacity, fpr, seed, steps):
    f = CountingBloomFilter(capacity, fpr, seed=seed)
    m = model.CountingModel(f.num_bits, f.num_hashes, seed)
    for op, key, times in steps:
        for _ in range(times):
            if op == "add":
                assert f.add(key) is m.add(key)
            elif op == "remove":
                assert f.remove(key) is m.remove(key)
            else:
                assert (key in f) is (key in m)
    assert f.to_bytes()[128:-8] == m.payload()
    assert f.contains_many([key for _, key, _ in steps]) == [key in m for _, key, _ in steps]


def test_the_model_itself_on_a_case_worked_by_hand():
    # 16 counters, 2 probes: a key's two counters go 0 -> 1 -> 2 -> 1 -> 0; a second key is refused.
    m = model.CountingModel(16, 2, seed=1)
    assert m.add("a") is True and m.add("a") is False
    assert sorted(c for c in m.counters if c) in ([2, 2], [4])        # two counters, or one hit by both probes
    assert m.payload() == bytes(m.counters[j] | m.counters[j + 1] << 4 for j in range(0, 16, 2))
    other = next(k for k in range(100) if any(m.counters[p] == 0 for p in m._positions(k)))
    assert m.remove(other) is False and sum(m.counters) == 4
    assert m.remove("a") is True and m.remove("a") is True and m.payload() == bytes(8)
    assert m.remove("a") is False and "a" not in m
