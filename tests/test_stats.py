"""Statistics (A1-A3): fill_ratio, estimate_count(), estimated_fpr() of every class.

Each number is worked out here a second time, in Python, from the snapshot's bits and the formulas
of SPEC 3.5, and held against what the filter says.
"""
import array
import math
import pathlib
import sys

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from reference import decoder

PLAIN = pytest.mark.parametrize("cls", [BloomFilter, BlockedBloomFilter, CountingBloomFilter],
                                ids=["classic", "blocked", "counting"])


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def popcount(data):
    return int.from_bytes(data, "little").bit_count()


def worked(kind, k, units, payload):
    """(positions, occupied, estimate_count, estimated_fpr) from a stage's or filter's bits (SPEC 3.5)."""
    if kind == 3:                                          # Counting: a position is a 4-bit counter
        m, x = units, sum(1 for byte in payload for nibble in (byte & 15, byte >> 4) if nibble)
    else:
        m, x = len(payload) * 8, popcount(payload)
    clamped = min(x, m - 1)                                # a full filter: "at least"
    if kind == 2:                                          # Blocked: k is s, bits per sector
        count = -m / (512 * (1 - (63 / 64) ** k)) * math.log1p(-clamped / m)
        blocks = [payload[i:i + 64] for i in range(0, len(payload), 64)]
        rate = sum(math.prod((popcount(block[j:j + 8]) / 64) ** k for j in range(0, 64, 8)) for block in blocks)
        return m, x, count, rate / len(blocks)
    return m, x, -(m / k) * math.log1p(-clamped / m), (x / m) ** k


def worked_for(f):
    head = decoder.decode(f.to_bytes())
    return worked(head["kind"], head["k"], head["units"], head["payload"])


@PLAIN
@pytest.mark.parametrize("load", [0.0, 0.1, 0.5, 1.0, 3.0])
def test_the_three_numbers_are_the_formulas_of_the_spec_worked_from_the_bits(cls, load):
    f = cls(20_000, 0.01, seed=4)
    f.add_fixed(ints(0, int(20_000 * load)), 8, domain="int")
    m, x, count, rate = worked_for(f)
    assert f.num_bits == m and f.fill_ratio == x / m
    assert f.estimate_count() == pytest.approx(count, rel=1e-9, abs=1e-12)
    assert f.estimated_fpr() == pytest.approx(rate, rel=1e-9, abs=1e-300)
    assert type(f.fill_ratio) is float and type(f.estimate_count()) is float and type(f.estimated_fpr()) is float
    if load == 0.0:
        assert (f.fill_ratio, f.estimate_count(), f.estimated_fpr()) == (0.0, 0.0, 0.0)
    else:
        assert 0.0 < f.fill_ratio < 1.0 and f.estimated_fpr() > 0.0


@PLAIN
@pytest.mark.parametrize("load", [0.1, 0.5, 1.0])
def test_estimate_count_is_within_three_percent_of_the_keys_added(cls, load):
    f = cls(100_000, 0.01)
    keys = int(100_000 * load)
    f.add_fixed(ints(0, keys), 8, domain="int")
    assert abs(f.estimate_count() - keys) <= 0.03 * keys
    if load == 1.0:                                        # at capacity the rate estimate is the rate asked for
        assert 0.9 * f.fpr <= f.estimated_fpr() <= 1.1 * f.fpr


@PLAIN
def test_a_filter_with_every_position_taken_says_at_least(cls):
    f = cls(1, 2.0**-4)                                    # as small as they come: a few words, or one block
    f.add_fixed(ints(0, 20_000), 8, domain="int")
    m, x, count, rate = worked_for(f)
    assert x == m and f.fill_ratio == 1.0 and f.estimated_fpr() == 1.0 == rate
    assert f.estimate_count() == pytest.approx(count, rel=1e-9) and math.isfinite(count) and count > 3


def test_a_removed_key_leaves_the_estimates_of_a_counting_filter():
    f = CountingBloomFilter(1000, 0.01)
    f.update(range(500))
    before = (f.fill_ratio, f.estimate_count(), f.estimated_fpr())
    f.update(range(500, 800))
    assert f.estimate_count() > before[1] + 250
    assert all(f.remove(key) for key in range(500, 800))
    assert (f.fill_ratio, f.estimate_count(), f.estimated_fpr()) == before


@pytest.mark.parametrize("kind", ["classic", "blocked"])
def test_a_scalable_filter_counts_its_keys_and_combines_the_rates_of_its_stages(kind):
    f = ScalableBloomFilter(500, 0.01, kind=kind)
    assert (f.fill_ratio, f.estimate_count(), f.estimated_fpr()) == (0.0, 0.0, 0.0)
    new = f.update(range(10_000))
    stages = decoder.decode_scalable(f.to_bytes())["stages"]
    numbers = [worked(s["kind"], s["k"], s["units"], s["payload"]) for s in stages]
    assert len(stages) == 5 and f.estimate_count() == float(new) == float(sum(s["inserted"] for s in stages))
    assert 9_900 <= new <= 10_000                          # the keys inserted: all but the false positives among them
    assert f.fill_ratio == sum(n[1] for n in numbers) / sum(n[0] for n in numbers)
    assert f.estimated_fpr() == pytest.approx(1 - math.prod(1 - n[3] for n in numbers), rel=1e-9)
    assert 0.0 < f.estimated_fpr() <= f.fpr


def test_statistics_of_a_closed_filter_are_refused_and_of_a_file_are_those_of_its_bits(tmp_path):
    f = BloomFilter.create(tmp_path / "f.rbf", 1000)
    f.update(range(700))
    heap = BloomFilter(1000)
    heap.update(range(700))
    reader = BloomFilter.open(tmp_path / "f.rbf", readonly=True)
    for handle in (f, reader):
        assert (handle.fill_ratio, handle.estimate_count(), handle.estimated_fpr()) == (
            heap.fill_ratio, heap.estimate_count(), heap.estimated_fpr())
    assert 680 < heap.estimate_count() < 720
    for g in (f, reader, heap, CountingBloomFilter(10), ScalableBloomFilter(10)):
        g.close()
        for call in (lambda g=g: g.fill_ratio, g.estimate_count, g.estimated_fpr):
            with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
                call()
