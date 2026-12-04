"""False-positive behaviour of the Classic filter (C3, C4, C5, C8), each with a control that must fail.

Every number here is deterministic: fixed keys, fixed seeds. The limits come
from the requirement text, not from what the library happens to produce.
"""
import math

import pytest

from rodmena_bloomfilter import BloomFilter

MILLION = 10**6
CHUNK = 500_000


def popcount(data):
    return bin(int.from_bytes(data, "little")).count("1")


def computed_fpr(f):
    """The rate implied by the bits themselves: (fraction of bits set) ^ k."""
    return (popcount(f.to_bytes()[128:-8]) / f.num_bits) ** f.num_hashes


def false_positives(f, start, count):
    """How many of the integers start .. start+count-1 (none of them added) the filter reports."""
    total = 0
    for a in range(start, start + count, CHUNK):
        total += sum(f.contains_many(range(a, min(a + CHUNK, start + count))))
    return total


def undersized_capacity(fpr):
    """A capacity that leaves a filter of 10^6 keys at 1.2x its target (the must-fail control)."""
    return int(MILLION * (1 - math.log(1.2) / math.log(1 / fpr)))


def filled(capacity, fpr, keys=MILLION, seed=0):
    f = BloomFilter(capacity, fpr, seed=seed)
    f.update(range(keys))
    return f


@pytest.mark.parametrize("exponent", [1, 7, 30])
def test_update_count_is_bounded_by_the_bits_that_were_set(exponent):
    """A key counted as new set between 1 and k new bits; a key not counted set none."""
    f = BloomFilter(100_000, 2.0**-exponent)
    counted = f.update(range(100_000))
    bits = popcount(f.to_bytes()[128:-8])
    assert bits / f.num_hashes <= counted <= min(bits, 100_000)
    assert counted > 60_000


@pytest.mark.parametrize("exponent", range(1, 31))
def test_rate_computed_from_the_bits_is_within_two_percent_of_target(exponent):
    fpr = 2.0**-exponent
    ratio = computed_fpr(filled(MILLION, fpr)) / fpr
    assert ratio <= 1.02
    assert ratio >= 0.97                                   # and not oversized either


@pytest.mark.parametrize("exponent", [1, 10, 30])
def test_control_an_undersized_filter_fails_the_computed_rate_check(exponent):
    fpr = 2.0**-exponent
    ratio = computed_fpr(filled(undersized_capacity(fpr), fpr)) / fpr
    assert ratio > 1.02
    assert 1.12 < ratio < 1.28                             # the control is the 1.2x it was built to be


@pytest.mark.parametrize("exponent", [7, 10, 13])
def test_sampled_false_positives_at_capacity(exponent):
    fpr = 2.0**-exponent
    queries = round(2512 / fpr)
    hits = false_positives(filled(MILLION, fpr), MILLION, queries)
    assert hits <= 2754                                    # 2512 expected at exactly the target, + 4.8 sigma
    assert hits >= 2270                                    # and the filter is not simply saying no


@pytest.mark.parametrize("exponent", [7, 10, 13])
def test_control_an_undersized_filter_fails_the_sampling_check(exponent):
    fpr = 2.0**-exponent
    queries = round(2512 / fpr)
    hits = false_positives(filled(undersized_capacity(fpr), fpr), MILLION, queries)
    assert hits > 2754


@pytest.mark.parametrize("make_key", [lambda i: f"key-{i}", lambda i: i.to_bytes(5, "little") + b"/"],
                         ids=["str", "bytes"])
def test_sampled_false_positives_with_text_and_bytes_keys(make_key):
    f = BloomFilter(MILLION, 2.0**-7)
    f.update(make_key(i) for i in range(MILLION))
    hits = sum(f.contains_many(make_key(i) for i in range(MILLION, MILLION + 321_536)))
    assert 2270 <= hits <= 2754


@pytest.mark.slow
def test_small_filter_at_a_tight_rate_over_two_hundred_seeds():
    """C4. A filter without the probe-mixing step measures about 586 here; a correct one about 92."""
    hits = 0
    for seed in range(200):
        f = BloomFilter(1000, 2.0**-20, seed=seed)
        f.update(range(1000))
        hits += false_positives(f, 1000, 500_000)
    assert hits <= 150
    assert hits >= 45


def twin_rates(k_exponent, overfill, capacity, pairs):
    """(rate for twins, rate for unrelated keys) of 8- or 9-byte keys against a filter of integers.

    A twin is the bytes object holding exactly the bytes an added integer is hashed from.
    """
    twin_hits = other_hits = queries = 0
    for seed in range(4):
        f = BloomFilter(capacity, 2.0**-k_exponent, seed=seed)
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


# (k, keys added as a multiple of capacity, capacity): each leaves roughly 1 % or more of queries positive.
TWIN_CASES = [(1, 1.0, 100_000), (7, 1.0, MILLION), (30, 2.74, 400_000)]


TWIN_PARAMS = [pytest.param(*case, pairs, id=f"k={case[0]}-{name}",
                            marks=[pytest.mark.slow] if case[0] == 30 or name == "big int" else [])
               for case in TWIN_CASES for name, pairs in (("int64", int64_pair), ("big int", big_int_pair))]


@pytest.mark.parametrize("k, overfill, capacity, pairs", TWIN_PARAMS)
def test_cross_domain_twins_collide_like_unrelated_keys(k, overfill, capacity, pairs):
    twin, other, events = twin_rates(k, overfill, capacity, pairs)
    assert events > 20_000                                 # enough events for a 5 % comparison
    assert 0.95 <= twin / other <= 1.05


def test_control_the_twin_measure_sees_keys_that_really_are_the_same():
    twin, other, _ = twin_rates(7, 1.0, 100_000, lambda i: (f"k{i}", f"k{i}".encode()))
    assert twin == 1.0                                     # str and its UTF-8 bytes are one key by design
    assert twin / other > 50
