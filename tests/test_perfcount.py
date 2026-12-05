"""The performance gate's instruments: counters must count, the verdict rule must be able to say each outcome."""
import pathlib
import sys
import time
import zlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bench"))
import perfcount


@pytest.fixture(scope="module")
def counters():
    try:
        c = perfcount.Counters()
    except perfcount.Unavailable as e:
        pytest.skip(f"NOT RUN: {e}")
    yield c
    c.close()


def spin(n):
    """n iterations of constant cost: the accumulator stays a small integer.

    (An unbounded `x += i` is not linear in n: once x passes 2^30 every addition
    handles a second digit, so doubling n more than doubles the work.)
    """
    def run():
        x = 0
        for i in range(n):
            x = (x + i) & 0xFFFF
        return x
    return run


def best(counters, fn, reps=7):
    """Lowest instruction count over clean repetitions."""
    samples = [counters.measure(fn) for _ in range(reps)]
    clean = [s for s in samples if s.clean] or samples
    return min(clean, key=lambda s: s.instructions)


def test_instruction_count_doubles_when_the_work_doubles(counters):
    # One C loop (see crc_of): a Python loop moves by up to 1.7 % with the allocator's state, which
    # once put this ratio at 1.948 late in a full run (amendment 9).
    one, two = best(counters, crc_of(4_000_000)), best(counters, crc_of(8_000_000))
    assert one.instructions > 1_000_000
    assert 1.95 < two.instructions / one.instructions < 2.05


def crc_of(nbytes):
    """Work whose instruction count depends on nothing but its input: one C loop, no allocation.

    (A Python loop is not such a workload: its count moves by about 1.7 % with the state of
    the interpreter's allocator, measured here as 218.2M against 221.8M for the same loop.)
    """
    data = bytes(nbytes)
    return lambda: zlib.crc32(data)


def test_instruction_count_repeats_within_one_percent(counters):
    a, b = best(counters, crc_of(8_000_000)), best(counters, crc_of(8_000_000))
    assert a.instructions > 10_000_000
    assert abs(a.instructions - b.instructions) / a.instructions < 0.01
    more = best(counters, crc_of(8_240_000))                 # control: 3 % more work is seen as 3 % more
    assert 0.02 < (more.instructions - a.instructions) / a.instructions < 0.04


def test_cycles_are_counted_and_a_sleep_costs_almost_none(counters):
    busy = best(counters, spin(300_000))
    asleep = counters.measure(lambda: time.sleep(0.05))
    assert busy.cycles > 1_000_000
    assert asleep.cycles < busy.cycles / 20          # CPU work is counted, elapsed time is not


def test_an_empty_measurement_is_small(counters):
    assert best(counters, lambda: None).instructions < 20_000


def test_verdict_says_win_only_when_the_whole_interval_is_above_one():
    wins = [1.30, 1.25, 1.35, 1.28, 1.31, 1.27, 1.33, 1.29]
    assert perfcount.verdict(wins) == "WIN"
    mean, low, high = perfcount.ratio_interval(wins)
    assert 1.28 < mean < 1.31 and 1.0 < low < mean < high < 1.34


def test_verdict_says_loss_only_when_the_whole_interval_is_below_one():
    assert perfcount.verdict([0.80, 0.82, 0.79, 0.81, 0.78, 0.83, 0.80, 0.81]) == "LOSS"


def test_verdict_is_inconclusive_when_the_interval_straddles_one():
    noisy = [0.7, 1.5, 0.9, 1.3, 0.8, 1.4, 1.0, 1.1]
    assert perfcount.verdict(noisy) == "INCONCLUSIVE"
    _, low, high = perfcount.ratio_interval(noisy)
    assert low < 1.0 < high


def test_verdict_is_inconclusive_with_too_few_clean_pairs():
    assert perfcount.MIN_PAIRS == 8
    assert perfcount.verdict([2.0] * 7) == "INCONCLUSIVE"
    assert perfcount.verdict([2.0, 2.01] * 4) == "WIN"


def test_ratio_interval_matches_a_hand_worked_case():
    # logs of (e, e^3): mean 2, sd sqrt(2), n = 2, t(1) = 12.706 -> half width 12.706.
    mean, low, high = perfcount.ratio_interval([2.718281828459045, 20.085536923187668])
    assert mean == pytest.approx(7.38905609893065)             # e^2
    assert low == pytest.approx(2.2410e-05, rel=1e-3)          # e^(2 - 12.706)
    assert high == pytest.approx(2.4363e+06, rel=1e-3)         # e^(2 + 12.706)


def count_up(chunk):
    total = 0
    for value in chunk:
        total += value
    return total


def test_measure_chunks_keeps_every_result_and_counts_all_keys(counters):
    chunks = [list(range(i, i + 2000)) for i in range(0, 40000, 2000)]
    p = perfcount.measure_chunks(counters, count_up, chunks)
    assert p.results == [sum(c) for c in chunks]
    assert p.total_keys == 40000
    assert 0 < p.clean_keys <= 40000 and p.clean_keys % 2000 == 0


def test_chunked_instructions_per_key_match_a_single_measurement(counters):
    chunks = [list(range(2000))] * 20
    p = perfcount.measure_chunks(counters, count_up, chunks)
    everything = list(range(2000)) * 20            # the same values and container type as the chunks
    whole = best(counters, lambda: count_up(everything))
    per_key_chunked, per_key_whole = p.instructions / p.clean_keys, whole.instructions / 40000
    assert per_key_whole > 5
    assert abs(per_key_chunked - per_key_whole) / per_key_whole < 0.10


class PreemptedEveryOtherTime:
    """Stands in for Counters: every second measurement reports a preemption."""

    def __init__(self):
        self.calls = 0

    def measure(self, fn):
        fn()
        self.calls += 1
        return perfcount.Sample(1000, 3000, self.calls % 2, self.calls % 2 == 0)


def test_measure_chunks_drops_exactly_the_preempted_chunks():
    p = perfcount.measure_chunks(PreemptedEveryOtherTime(), len, [[0] * 10] * 6)
    assert p == perfcount.Pass(3000, 9000, 30, 60, [10] * 6)
