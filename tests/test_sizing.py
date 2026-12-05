"""The sizing generator and what every build must report for a request (SPEC 3.4, C6)."""
import json
import pathlib
import sys

import pytest

from rodmena_bloomfilter import BloomFilter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gen_sizing  # noqa: E402

GOLDEN = json.loads((ROOT / "tests" / "fixtures" / "sizing_golden.json").read_text())


def test_committed_table_and_golden_match_the_generator():
    assert gen_sizing.OUT.read_text() == gen_sizing.render(gen_sizing.rows())
    assert gen_sizing.GOLDEN.read_text() == gen_sizing.render_golden()
    assert len(GOLDEN) == 117


def test_grid_values_are_the_nearest_doubles():
    assert gen_sizing.grid_double(32) == 0.5
    assert gen_sizing.grid_double(224) == 2.0**-7
    assert gen_sizing.grid_double(960) == 2.0**-30
    assert gen_sizing.grid_double(48) == float.fromhex("0x1.6a09e667f3bcdp-2")     # 2^-1.5 = sqrt(2)/4
    assert gen_sizing.round_to_grid(0.5) == 32
    assert gen_sizing.round_to_grid(0.01) == 213
    assert gen_sizing.round_to_grid(2.0**-30) == 960


def test_rows_worked_by_hand():
    # p = 1/2, k = 1: -1 / ln(1 - 1/2) = 1 / ln 2 = 1.442695...; x 65536 = 94548.5 -> 94549
    assert gen_sizing.classic_row(32) == (1, 94549)
    # p = 1/4, k = 2: -2 / ln(1 - 1/2) = 2.885390...; x 65536 = 189096.9 -> 189097
    assert gen_sizing.classic_row(64) == (2, 189097)
    # p = 2^-30, k = 30: 30 / ln 2 = 43.280851...; x 65536 = 2836453.9 -> 2836454
    assert gen_sizing.classic_row(960) == (30, 2836454)
    assert gen_sizing.classic_units(1, 1, 94549) == 64                 # ceil(1.44) + 1 = 3 -> 64
    assert gen_sizing.classic_units(1000, 7, 629821) == 9664           # ceil(9610.3) + 7 = 9618 -> 9664
    assert gen_sizing.classic_units(1000, 7, 629821, plus_k=False) == 9664
    assert gen_sizing.classic_units(44, 1, 94549) == 128               # ceil(63.48) + 1 = 65 -> 128
    assert gen_sizing.classic_units(44, 1, 94549, plus_k=False) == 64


def test_k_is_the_one_with_the_fewest_bits_per_key():
    for j in (32, 100, 213, 500, 960, 1360):
        k, _ = gen_sizing.classic_row(j)
        best = gen_sizing.classic_bits_per_key(j, k)
        assert all(gen_sizing.classic_bits_per_key(j, other) >= best for other in range(1, 96))
        assert k < 95                                                   # the search range was not the limit


def test_exact_occupancy_on_cases_small_enough_to_enumerate():
    assert gen_sizing.exact_classic_fpr(1, 1, 1) == 1.0                 # one bit: always set
    assert gen_sizing.exact_classic_fpr(2, 1, 1) == 0.5
    assert gen_sizing.exact_classic_fpr(2, 1, 2) == 0.75                # X = 1 or 2, half each
    assert gen_sizing.exact_classic_fpr(4, 2, 1) == 13 / 64             # X = 1 (1/4) or 2 (3/4)


def test_the_plus_k_term_is_what_keeps_small_filters_within_target():
    over_with, over_without, points = 0, 0, 0
    for j in range(32, 961, 32):
        k, bpk_q16 = gen_sizing.classic_row(j)
        target = gen_sizing.grid_double(j)
        for n in (1, 2, 5, 20):
            bare = -(-n * bpk_q16 // gen_sizing.Q16)                    # the formula before rounding to 64
            points += 1
            over_without += gen_sizing.exact_classic_fpr(bare, k, n) > target
            over_with += gen_sizing.exact_classic_fpr(bare + k, k, n) > target
    assert points == 120
    assert over_with == 0
    assert over_without > 100


@pytest.mark.parametrize("row", GOLDEN, ids=lambda r: f"{r['capacity']}@{r['grid']}")
def test_every_build_reports_the_golden_size(row):
    f = BloomFilter(row["capacity"], float.fromhex(row["fpr"]))
    assert f.num_bits == row["num_bits"]
    assert f.num_hashes == row["num_hashes"]
    assert f.fpr == float.fromhex(row["grid_fpr"])
    assert f.size_in_bytes * 8 == row["num_bits"]


# --- Blocked (SPEC 3.3, 3.4, B5) ---------------------------------------------------------------

def occupancy_moment(r, t):
    """E[(X/64)^r] after t throws into 64 bits, by the step-by-step recurrence: a second
    method, to check the generator's closed form."""
    dist = [1.0] + [0.0] * 64
    for _ in range(t):
        dist = [dist[x] * x / 64 + (dist[x - 1] * (65 - x) / 64 if x else 0.0) for x in range(65)]
    return sum(p * (x / 64) ** r for x, p in enumerate(dist))


def test_sector_moments_worked_by_hand():
    exact = gen_sizing.sector_moment
    assert exact(1, 0) == 0 and exact(3, 0) == 0                       # nothing thrown: nothing set
    assert exact(1, 1) == gen_sizing.D(1) / 64                         # one bit of 64 is set
    assert exact(2, 1) == gen_sizing.D(1) / 4096                       # both query positions must be that bit
    assert exact(1, 2) == gen_sizing.D(127) / 4096                     # 1 - (63/64)^2
    assert exact(2, 2) == gen_sizing.D(253) / 262144                   # X=1 (1/64): 1/4096; X=2 (63/64): 4/4096


@pytest.mark.parametrize(("r", "t"), [(1, 30), (2, 34), (3, 36), (4, 50), (6, 48), (6, 300), (2, 1000)])
def test_sector_moments_equal_the_occupancy_recurrence(r, t):
    assert float(gen_sizing.sector_moment(r, t)) == pytest.approx(occupancy_moment(r, t), rel=1e-11)
    assert 0 < gen_sizing.sector_moment(r, t) < 1


def test_a_block_is_eight_independent_sectors():
    assert gen_sizing.blocked_block_fpr(1, 0) == 0
    assert gen_sizing.blocked_block_fpr(1, 1) == gen_sizing.D(1) / 64**8
    assert gen_sizing.blocked_block_fpr(2, 1) == gen_sizing.sector_moment(2, 2) ** 8
    assert gen_sizing.blocked_block_fpr(3, 16) == gen_sizing.sector_moment(3, 48) ** 8


def poisson_mixture(s, bpk_q16):
    """The model again, in floats and with the recurrence: sum over block loads of Poisson x block rate."""
    lam, total, weight = 512 * 65536 / bpk_q16, 0.0, None
    for load in range(400):
        weight = 2.718281828459045 ** -lam if load == 0 else weight * lam / load
        total += weight * occupancy_moment(s, s * load) ** 8
    return total


@pytest.mark.parametrize("j", [128, 213, 320, 426, 640, 960, 1360])
def test_blocked_rows_are_the_smallest_size_that_meets_the_target(j):
    s, bpk_q16 = gen_sizing.blocked_row(j)
    target = gen_sizing.grid_fpr(j)
    assert gen_sizing.blocked_fpr(s, bpk_q16) <= target < gen_sizing.blocked_fpr(s, bpk_q16 - 1)
    assert float(gen_sizing.blocked_fpr(s, bpk_q16)) == pytest.approx(poisson_mixture(s, bpk_q16), rel=1e-9)
    # No other s does it with fewer bits.
    assert all(gen_sizing.blocked_fpr(other, bpk_q16 - 1) > target for other in (1, 2, 3))
    # Never fewer bits than Classic needs, and capacity x bpk_q16 cannot overflow 64 bits.
    assert gen_sizing.classic_row(j)[1] < bpk_q16 < 2**24


def test_blocked_memory_cost_over_classic_is_what_the_plan_stated():
    # Figures derived independently when the plan was reviewed: +5 %, +9 %, +19 %, +36 %, +88 %.
    measured = {}
    for fpr, s_expected in ((1e-2, 1), (1e-3, 1), (1e-4, 2), (1e-6, 2), (1e-9, 3)):
        j = gen_sizing.round_to_grid(fpr)
        s, bpk_q16 = gen_sizing.blocked_row(j)
        assert s == s_expected
        measured[fpr] = round(100 * (bpk_q16 / gen_sizing.classic_row(j)[1] - 1), 1)
    assert measured == {1e-2: pytest.approx(5, abs=1), 1e-3: pytest.approx(9, abs=1), 1e-4: pytest.approx(19, abs=1),
                        1e-6: pytest.approx(36, abs=1), 1e-9: pytest.approx(88, abs=1)}


def test_s_never_goes_down_as_the_rate_tightens_and_sizes_never_shrink():
    table = [gen_sizing.blocked_row(j) for j in range(gen_sizing.BLOCKED_J_MIN, gen_sizing.J_MAX + 1)]
    assert len(table) == 1233
    assert [s for s, _ in table] == sorted(s for s, _ in table)
    assert {s for s, _ in table} == {1, 2, 3}
    assert [b for _, b in table] == sorted(b for _, b in table)
    assert len({b for _, b in table}) == 1233


def test_blocked_units_worked_by_hand():
    assert gen_sizing.blocked_units(1, 10 * 65536) == 1                 # 10 bits: one block
    assert gen_sizing.blocked_units(51, 10 * 65536) == 1                # 510 bits
    assert gen_sizing.blocked_units(52, 10 * 65536) == 2                # 520 bits
    assert gen_sizing.blocked_units(1000, 663043) == 20                 # 1000 x 10.117 = 10117.3 bits = 19.76 blocks
    assert gen_sizing.blocked_units(2**40, 2**24 - 1) == 2**39 - 2**15       # 2^15 x (2^24 - 1): the largest request


def test_small_blocked_filters_meet_the_target_with_the_exact_load_distribution():
    # The table assumes Poisson block loads; a real filter has n keys over a few blocks (binomial).
    worst = 0.0
    for j in range(128, 961, 32):
        s, bpk_q16 = gen_sizing.blocked_row(j)
        for n in (1, 2, 7, 64, 200, 1000):
            ratio = gen_sizing.exact_blocked_fpr(gen_sizing.blocked_units(n, bpk_q16), s, n) / gen_sizing.grid_double(j)
            worst = max(worst, ratio)
    assert 0.5 < worst <= 1.0
    # One block holding 40 keys with s = 1 is exactly the block rate at load 40.
    one_block = float(gen_sizing.blocked_block_fpr(1, 40))
    assert gen_sizing.exact_blocked_fpr(1, 1, 40) == pytest.approx(one_block, rel=1e-12)
    # Two blocks, two keys: loads (0,2), (1,1), (2,0) with probability 1/4, 1/2, 1/4, seen from one block.
    by_hand = 0.25 * float(gen_sizing.blocked_block_fpr(1, 2)) + 0.5 * float(gen_sizing.blocked_block_fpr(1, 1))
    assert gen_sizing.exact_blocked_fpr(2, 1, 2) == pytest.approx(by_hand, rel=1e-12)


def test_blocked_spread_between_filters_is_the_block_spread_over_root_blocks():
    one, hundred = gen_sizing.blocked_cv(1, 1, 30), gen_sizing.blocked_cv(1, 100, 3000)
    # One block with a fixed load: only the occupancy of its sectors varies.
    assert one == pytest.approx((occupancy_moment(2, 30) ** 8 / occupancy_moment(1, 30) ** 16 - 1) ** 0.5, rel=1e-9)
    assert 0.01 < hundred < 0.5
    assert gen_sizing.blocked_cv(1, 400, 12000) == pytest.approx(hundred / 2, rel=0.05)


def test_golden_rows_carry_the_blocked_sizes():
    with_blocked = [row for row in GOLDEN if row.get("blocked") is not None]
    assert len(with_blocked) == 90 and all(row["grid"] >= 128 for row in with_blocked)
    assert all(row.get("blocked", 0) is None for row in GOLDEN if row["grid"] < 128)
    row = next(r for r in GOLDEN if r["capacity"] == 1000 and r["grid"] == 213)
    assert row.get("blocked") == {"bits_per_sector": 1, "num_blocks": 20}
