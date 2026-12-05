"""False-positive behaviour of the Blocked filter (C3, C5, C8), each with a control that must fail.

Every number is deterministic: fixed keys, fixed seeds. The limits come from the requirement
text and from the sizing generator's model (tools/gen_sizing.py), not from what the library
happens to produce.
"""
import array
import pathlib
import sys

import pytest

from rodmena_bloomfilter import BlockedBloomFilter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gen_sizing  # noqa: E402

MILLION = 10**6
CHUNK = 500_000
# The share of blocks to take away for 1.2 times the target rate, by the block-load model.
BLOCKS_REMOVED = {7: 0.0365, 10: 0.0327, 13: 0.0219}


def int_block(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def filled(capacity, fpr, keys=MILLION, seed=0):
    f = BlockedBloomFilter(capacity, fpr, seed=seed)
    f.add_fixed(int_block(0, keys), 8, domain="int")
    return f


def computed_fpr(f):
    """The rate implied by the bits themselves: the mean over blocks of the chance that a key
    sent to that block finds its s bits set in each of the 8 sectors."""
    s = f.num_hashes // 8
    words = array.array("Q")
    words.frombytes(f.to_bytes()[128:-8])
    counts = [bin(word).count("1") for word in words]
    total = 0.0
    for first in range(0, len(counts), 8):
        product = 1
        for count in counts[first:first + 8]:
            product *= count
        total += (product / 64.0**8) ** s
    return total / (len(counts) // 8)


def model_of(f, keys=MILLION):
    """(expected rate, its relative standard deviation) of a filter of this size holding `keys`."""
    s, blocks = f.num_hashes // 8, f.num_bits // 512
    return gen_sizing.exact_blocked_fpr(blocks, s, keys), gen_sizing.blocked_cv(s, blocks, keys)


def false_positives(f, start, count):
    """How many of the integers start .. start+count-1 (none of them added) the filter reports."""
    total = 0
    for a in range(start, start + count, CHUNK):
        total += f.count_fixed(int_block(a, min(CHUNK, start + count - a)), 8, domain="int")
    return total


def test_the_three_ways_of_asking_count_the_same_false_positives():
    f = filled(100_000, 2.0**-7, keys=100_000)
    by_count = false_positives(f, 100_000, 300_000)
    assert by_count == sum(f.contains_many(range(100_000, 400_000)))
    assert by_count == sum(key in f for key in range(100_000, 400_000))
    assert 2000 < by_count < 2700                          # about 300,000 / 128


@pytest.mark.parametrize("exponent", range(4, 31))
def test_rate_computed_from_the_bits_is_within_five_sigma_of_target(exponent):
    fpr = 2.0**-exponent
    f = filled(MILLION, fpr)
    expected, sigma = model_of(f)
    ratio = computed_fpr(f) / fpr
    assert ratio <= 1 + 5 * sigma                          # C5
    assert 0.999 < expected / fpr <= 1.0                   # the table sizes for the target, no more
    assert ratio >= expected / fpr - 5 * sigma             # and the bits are not sparser than the model


@pytest.mark.parametrize("exponent", [7, 10, 13])
def test_control_a_filter_with_blocks_removed_fails_the_computed_rate_check(exponent):
    fpr = 2.0**-exponent
    f = filled(int(MILLION * (1 - BLOCKS_REMOVED[exponent])), fpr)
    ratio = computed_fpr(f) / fpr
    assert ratio > 1 + 5 * model_of(f)[1]
    assert 1.12 < ratio < 1.28                             # the control is the 1.2x it was built to be


@pytest.mark.parametrize("exponent", [7, 10, 13])
def test_sampled_false_positives_at_capacity(exponent):
    fpr = 2.0**-exponent
    hits = false_positives(filled(MILLION, fpr), MILLION, round(2512 / fpr))
    assert hits <= 2754                                    # 2512 expected at exactly the target, + 4.8 sigma
    assert hits >= 2270                                    # and the filter is not simply saying no


@pytest.mark.parametrize("exponent", [7, 10, 13])
def test_control_a_filter_with_blocks_removed_fails_the_sampling_check(exponent):
    fpr = 2.0**-exponent
    f = filled(int(MILLION * (1 - BLOCKS_REMOVED[exponent])), fpr)
    assert false_positives(f, MILLION, round(2512 / fpr)) > 2754


@pytest.mark.parametrize("make_key", [lambda i: f"key-{i}", lambda i: i.to_bytes(5, "little") + b"/"],
                         ids=["str", "bytes"])
def test_sampled_false_positives_with_text_and_bytes_keys(make_key):
    f = BlockedBloomFilter(MILLION, 2.0**-7)
    f.update(make_key(i) for i in range(MILLION))
    hits = sum(f.contains_many(make_key(i) for i in range(MILLION, MILLION + 321_536)))
    assert 2270 <= hits <= 2754


# (exponent, s, seeds, queries per seed). The rate of a filter this small varies a great deal from
# one seed to the next (more so for s = 2), so the s = 2 case spreads its queries over more seeds.
@pytest.mark.parametrize(("exponent", "s", "seeds", "queries"), [(10, 1, 200, 500_000), (15, 2, 600, 170_000)])
def test_small_filters_match_the_exact_model_over_many_seeds(exponent, s, seeds, queries):
    """Filters of a few blocks, where the load of a block is far from its large-filter shape."""
    fpr = 2.0**-exponent
    hits = 0
    for seed in range(seeds):
        f = filled(1000, fpr, keys=1000, seed=seed)
        hits += false_positives(f, 1000, queries)
    assert f.num_hashes == 8 * s and f.num_bits // 512 < 64
    rate, sigma = model_of(f, keys=1000)
    expected = rate * seeds * queries
    spread = (expected + (expected * sigma) ** 2 / seeds) ** 0.5       # sampling, and filter to filter
    assert abs(hits - expected) <= 5 * spread
    assert hits <= fpr * seeds * queries + 5 * spread                  # the target itself is kept
    assert 5 * spread < 0.2 * expected                                 # the band is tight enough to mean something


def twin_rates(fpr, overfill, capacity, pairs):
    """(rate for twins, rate for unrelated keys, twin events) of 8- or 9-byte keys against a
    filter of integers. A twin is the bytes object holding exactly the bytes an added integer is
    hashed from."""
    twin_hits = other_hits = queries = 0
    for seed in range(4):
        f = BlockedBloomFilter(capacity, fpr, seed=seed)
        added = [pairs(i)[0] for i in range(int(capacity * overfill))]
        f.update(added)
        twin_hits += sum(f.contains_many(pairs(i)[1] for i in range(len(added))))
        other_hits += sum(f.contains_many(pairs(i)[1] for i in range(len(added), 2 * len(added))))
        queries += len(added)
    return twin_hits / queries, other_hits / queries, twin_hits


def int64_pair(i):
    return i, i.to_bytes(8, "little")


def big_int_pair(i):
    value = 2**64 + i
    return value, value.to_bytes(9, "little")


# s: (fpr, keys added as a multiple of capacity, capacity). Each leaves 2 % or more of queries positive.
TWIN_CASES = {1: (2.0**-7, 1.5, 200_000), 2: (2.0**-15, 2.5, 300_000), 3: (2.0**-28, 6.0, 150_000)}
TWIN_PARAMS = [pytest.param(s, pairs, id=f"s={s}-{name}", marks=[pytest.mark.slow] if name == "big int" else [])
               for s in TWIN_CASES for name, pairs in (("int64", int64_pair), ("big int", big_int_pair))]


@pytest.mark.parametrize(("s", "pairs"), TWIN_PARAMS)
def test_cross_domain_twins_collide_like_unrelated_keys(s, pairs):
    fpr, overfill, capacity = TWIN_CASES[s]
    assert BlockedBloomFilter(capacity, fpr).num_hashes == 8 * s
    twin, other, events = twin_rates(fpr, overfill, capacity, pairs)
    assert events > 20_000                                 # enough events for a 5 % comparison
    assert 0.95 <= twin / other <= 1.05


def test_control_the_twin_measure_sees_keys_that_really_are_the_same():
    twin, other, _ = twin_rates(2.0**-7, 1.0, 100_000, lambda i: (f"k{i}", f"k{i}".encode()))
    assert twin == 1.0                                     # str and its UTF-8 bytes are one key by design
    assert twin / other > 50
