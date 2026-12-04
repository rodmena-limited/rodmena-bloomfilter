"""Property tests: the binding's key handling equals the reference model for arbitrary keys."""
import pathlib
import sys

import pytest

from rodmena_bloomfilter import _ext

hypothesis = pytest.importorskip("hypothesis", reason="NOT RUN: hypothesis is not installed")
pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from reference import model  # noqa: E402

pytestmark = pytest.mark.skipif(not _ext.build_info()["testing"],
                                reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")

texts = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=700)
edge_exponents = st.integers(0, 40).map(lambda e: 8 * e + 63)      # where the signed length changes
ints = st.one_of(
    st.integers(-2**63, 2**63 - 1), st.integers(-2**300, 2**300),
    st.sampled_from([2**63 - 1, 2**63, -2**63, -2**63 - 1, 2**64, 2**127, -2**127, -2**127 - 1]),
    edge_exponents.map(lambda b: 2**b), edge_exponents.map(lambda b: -(2**b)),
    edge_exponents.map(lambda b: 2**b - 1), edge_exponents.map(lambda b: -(2**b) - 1),
)
keys = st.one_of(st.binary(max_size=700), texts, ints, st.binary(max_size=64).map(bytearray), st.booleans())
seeds = st.one_of(st.just(0), st.integers(0, 2**64 - 1))


@settings(max_examples=1500, deadline=None)
@given(keys)
def test_canonical_form_equals_the_reference_model(key):
    assert _ext._t_canonical(key) == model.canonical(key)


@settings(max_examples=1500, deadline=None)
@given(keys, seeds)
def test_hash_pair_equals_the_reference_model(key, seed):
    assert _ext._t_hash_key(key, seed) == model.hash_pair(key, seed)


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=300))
def test_text_with_possible_surrogates_agrees_with_the_model_on_value_or_error(s):
    try:
        expected = model.canonical(s)
    except UnicodeEncodeError as e:
        with pytest.raises(UnicodeEncodeError) as info:
            _ext._t_canonical(s)
        assert info.value.start == e.start          # the first surrogate
    else:
        assert _ext._t_canonical(s) == expected
