"""Property test (G4): for arbitrary parameters and keys a Scalable filter is the reference model -
stage count, stage sizes, inserted counts and every bit - as read from its snapshot."""
import pathlib
import sys

import pytest

from rodmena_bloomfilter import ScalableBloomFilter

hypothesis = pytest.importorskip("hypothesis", reason="NOT RUN: hypothesis is not installed")
pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import gen_sizing  # noqa: E402
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from reference import decoder, model  # noqa: E402

keys = st.one_of(st.integers(0, 400), st.integers(-2**70, 2**70), st.binary(max_size=6), st.text(max_size=4))
# (kind, fpr): a few rates each, so that the sizing generator works out a few dozen rows, not hundreds
shapes = st.sampled_from([("classic", 0.5), ("classic", 0.01), ("classic", 2.0**-10), ("classic", 2.0**-30),
                          ("blocked", 2.0**-4), ("blocked", 0.01), ("blocked", 2.0**-20)])


def stage_maker(kind, seed):
    def classic(capacity, grid):
        k, bpk_q16 = gen_sizing.classic_row(grid)
        return model.ClassicModel(gen_sizing.classic_units(capacity, k, bpk_q16), k, seed)

    def blocked(capacity, grid):
        s, bpk_q16 = gen_sizing.blocked_row(grid)
        return model.BlockedModel(gen_sizing.blocked_units(capacity, bpk_q16), s, seed)
    return classic if kind == "classic" else blocked


def snapshot_of(m, kind, grid, seed, initial):
    """What to_bytes() must return for the model's state, assembled by the independent decoder."""
    stages = []
    for i, (stage, inserted) in enumerate(zip(m.stages, m.inserted, strict=False)):
        common = {"grid": grid + 88 + 8 * i, "seed": seed, "capacity": initial << i, "payload": stage.payload()}
        if kind == "classic":
            stages.append((inserted, decoder.build(k=stage.k, **common)))
        else:
            stages.append((inserted, decoder.build(kind=2, k=stage.s, units=stage.nblocks, **common)))
    return decoder.build_scalable(stage_kind=1 if kind == "classic" else 2, grid=grid, seed=seed, capacity=initial,
                                  stages=stages)


@settings(max_examples=200, deadline=None)
@given(initial=st.integers(1, 6), shape=shapes, seed=st.one_of(st.just(0), st.integers(0, 2**64 - 1)),
       added=st.lists(keys, max_size=150), probes=st.lists(keys, max_size=30))
def test_scalable_filter_equals_the_reference_model(initial, shape, seed, added, probes):
    kind, fpr = shape
    grid = gen_sizing.round_to_grid(fpr)
    f = ScalableBloomFilter(initial, fpr, seed=seed, kind=kind)
    m = model.ScalableModel(initial, grid, stage_maker(kind, seed))
    for key in added:
        assert f.add(key) is m.add(key)
    assert f.num_stages == len(m.stages)
    assert f.to_bytes() == snapshot_of(m, kind, grid, seed, initial)
    assert f.contains_many(added + probes) == [key in m for key in added + probes]
    assert all(key in f for key in added)


def test_the_model_itself_opens_a_stage_for_the_key_after_the_last_that_fits():
    m = model.ScalableModel(2, 213, stage_maker("classic", 0))
    assert [m.add(key) for key in ("a", "b")] == [True, True] and len(m.stages) == 1
    assert m.add("a") is False and len(m.stages) == 1
    assert m.add("c") is True and m.inserted == [2, 1]
    assert (m.stages[0].units, m.stages[0].k, m.stages[1].units, m.stages[1].k) == (64, 9, 128, 10)
    assert all(key in m for key in "abc") and "d" not in m
