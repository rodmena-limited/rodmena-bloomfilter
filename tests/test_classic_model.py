"""Property tests: for arbitrary parameters and key sequences the Classic filter is, bit for bit,
the reference model - and therefore never misses a key (C2)."""
import pathlib
import sys

import pytest

from rodmena_bloomfilter import BloomFilter

hypothesis = pytest.importorskip("hypothesis", reason="NOT RUN: hypothesis is not installed")
pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from reference import model  # noqa: E402

keys = st.one_of(
    st.integers(-2**63, 2**63 - 1), st.integers(-2**80, 2**80), st.integers(0, 40),
    st.binary(max_size=40), st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=20),
)
fprs = st.one_of(st.sampled_from([0.5, 0.25, 0.01, 2.0**-20, 2.0**-30]), st.floats(2.0**-30, 0.5))
seeds = st.one_of(st.just(0), st.integers(0, 2**64 - 1))


@settings(max_examples=300, deadline=None)
@given(capacity=st.integers(1, 300), fpr=fprs, seed=seeds, added=st.lists(keys, max_size=120),
       probes=st.lists(keys, max_size=60))
def test_filter_equals_the_reference_model(capacity, fpr, seed, added, probes):
    f = BloomFilter(capacity, fpr, seed=seed)
    m = model.ClassicModel(f.num_bits, f.num_hashes, seed)
    assert [f.add(key) for key in added] == [m.add(key) for key in added]
    assert f.to_bytes()[128:-8] == m.payload()
    assert f.contains_many(added) == [True] * len(added)                # no false negatives
    assert f.contains_many(probes) == [key in m for key in probes]      # false positives included
    assert [key in f for key in probes] == [key in m for key in probes]


@settings(max_examples=150, deadline=None)
@given(capacity=st.integers(1, 300), fpr=fprs, seed=seeds, first=st.lists(keys, max_size=300),
       second=st.lists(keys, max_size=300))
def test_update_and_snapshots_equal_the_reference_model(capacity, fpr, seed, first, second):
    f = BloomFilter(capacity, fpr, seed=seed)
    m = model.ClassicModel(f.num_bits, f.num_hashes, seed)
    assert f.update(first) == sum(m.add(key) for key in first)
    g = BloomFilter.from_bytes(f.to_bytes())                            # a snapshot taken half way
    assert f.update(iter(second)) == sum(m.add(key) for key in second)
    assert f.to_bytes()[128:-8] == m.payload()
    g.update(second)                                                    # the copy catches up
    assert g.to_bytes() == f.to_bytes()
