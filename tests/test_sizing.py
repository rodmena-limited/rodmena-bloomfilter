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
