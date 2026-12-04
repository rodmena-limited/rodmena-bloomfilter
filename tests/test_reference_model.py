"""The reference model is itself checked against hand-worked values from SPEC 3.

Expected values here are literals worked out by hand (or by an unrelated tool,
noted where used), never produced by the model.
"""
import array
import pathlib
import re
import sys

import pytest

xxhash = pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from reference import model  # noqa: E402

HEADER = pathlib.Path(__file__).resolve().parent.parent / "src" / "c" / "core" / "rbf_const.h"
T1B, T2B = 0xE4C6620D617E5ED2, 0x10B43F819D034B02
# XXH3-128 of the empty input, seed 0, from the xxHash specification:
# high64 = 99AA06D3014798D8, low64 = 6001C324468D497F.
EMPTY_LOW, EMPTY_HIGH = 0x6001C324468D497F, 0x99AA06D3014798D8


@pytest.mark.parametrize("key,domain,data", [
    (b"abc", 0, b"abc"),
    ("abc", 0, b"abc"),
    ("é", 0, b"\xc3\xa9"),
    (bytearray(b"xy"), 0, b"xy"),
    (memoryview(b"xyz")[1:], 0, b"yz"),
    (b"", 0, b""),
    (0, 1, bytes(8)),
    (1, 1, b"\x01" + bytes(7)),
    (True, 1, b"\x01" + bytes(7)),
    (-1, 1, b"\xff" * 8),
    (2**63 - 1, 1, b"\xff" * 7 + b"\x7f"),
    (-2**63, 1, bytes(7) + b"\x80"),
    (2**63, 2, bytes(7) + b"\x80\x00"),
    (-2**63 - 1, 2, b"\xff" * 7 + b"\x7f\xff"),
    (2**71, 2, bytes(8) + b"\x80\x00"),
    (2**71 - 1, 2, b"\xff" * 8 + b"\x7f"),
])
def test_canonical_form_of_each_key_kind(key, domain, data):
    assert model.canonical(key) == (domain, data)


@pytest.mark.parametrize("key", [1.5, None, (1, 2), [b"a"], object()])
def test_unsupported_key_types_raise_type_error(key):
    with pytest.raises(TypeError):
        model.canonical(key)


def test_multibyte_and_non_contiguous_buffers_raise_type_error():
    with pytest.raises(TypeError, match="one-byte items"):
        model.canonical(array.array("H", [1, 2]))
    with pytest.raises(TypeError, match="C-contiguous"):
        model.canonical(memoryview(b"abcdef")[::2])


def test_lone_surrogate_raises_unicode_encode_error():
    with pytest.raises(UnicodeEncodeError):
        model.canonical("a\ud800b")


def test_hash_pair_is_xxh3_128_low_high_xor_the_domain_tags():
    assert model.hash_pair(b"") == (EMPTY_LOW ^ T1B, EMPTY_HIGH ^ T2B)
    assert model.hash_pair("") == model.hash_pair(b"")


def test_hash_pair_depends_on_seed_and_domain():
    assert model.hash_pair(b"k", 1) != model.hash_pair(b"k", 0)
    raw_int_bytes = (1).to_bytes(8, "little")
    h1b, h2b = model.hash_pair(raw_int_bytes)
    h1i, h2i = model.hash_pair(1)
    # Same bytes hashed, different domain: the pairs differ by exactly the tag difference.
    assert h1b ^ h1i == T1B ^ 0xD0BBFD3DE305DFC0
    assert h2b ^ h2i == T2B ^ 0xF2114CBCE335062B


def test_classic_positions_match_the_hand_worked_probe():
    # h1 = 1, h2 = 0, units = 2^32: probe 0 is x = 1 -> 0x9E3779B97F4A7C15 -> top 32 bits;
    # probe 1 is x = 1 + (0 | 1) = 2 -> 0x3C6EF372FE94F82A -> top 32 bits.
    assert model.classic_positions(1, 0, 2, 1 << 32) == [0x9E3779B9, 0x3C6EF372]
    # x ^= x >> 32 matters: x = 2^32 becomes 2^32 + 1, times the mix, top 32 bits of the low 64.
    assert model.classic_positions(1 << 32, 0, 1, 1 << 32) == [((0x9E3779B97F4A7C15 * 0x100000001) & (2**64 - 1)) >> 32]
    assert model.classic_positions(1 << 32, 0, 1, 1 << 32) == [0x1D81F5CE]


def test_blocked_positions_match_the_hand_worked_sectors():
    # h2 = 2^32 + 1 puts x = 1 in both halves, so p = C[j].
    # C[0] = 0x730906C3 = 0111 0011 0000 1001 0000 0110 1100 0011:
    #   bits 31-26 = 011100 = 28, bits 25-20 = 110000 = 48, bits 19-14 = 100100 = 36.
    pos = model.blocked_positions(0, (1 << 32) + 1, 3, 1000)
    assert pos[:3] == [28, 48, 36]
    assert len(pos) == 24 and [p // 64 for p in pos] == [j for j in range(8) for _ in range(3)]
    # C[7] = 0xA3383E13 -> 1010 0011 0011 1000 0011 1110 0001 0011: bits 31-26 = 101000 = 40.
    assert pos[21] == 7 * 64 + 40
    # s limits how many bits each sector takes.
    assert model.blocked_positions(0, (1 << 32) + 1, 1, 1000) == pos[::3]
    # The block comes from h1: h1 = 2^63 is the middle block.
    assert model.blocked_positions(1 << 63, (1 << 32) + 1, 1, 1000)[0] == 500 * 512 + 28


def test_blocked_sectors_4_to_7_use_the_high_half_of_h2():
    # h2 = 2 * 2^32 + 1: sectors 0-3 see x = 1, sectors 4-7 see x = 2.
    # Sector 4: p = 2 * C[4] = 0x383B0C42 = 0011 1000 ...: bits 31-26 = 001110 = 14.
    # (Had it used the low half, p = C[4] = 0x1C1D8621 would give 000111 = 7.)
    pos = model.blocked_positions(0, (2 << 32) + 1, 1, 1)
    assert pos[0] == 28
    assert pos[4] == 4 * 64 + 14


def test_model_constants_equal_the_c_header():
    found = dict(re.findall(r"#define RBF_(\w+)\s+UINT(?:32|64)_C\((0x[0-9A-Fa-f]+)\)", HEADER.read_text()))
    h = {k: int(v, 16) for k, v in found.items()}
    assert tuple(h[f"BLOCKED_C{j}"] for j in range(8)) == model.BLOCKED_C
    assert (h["TAG1_BYTES"], h["TAG1_INT"], h["TAG1_BIGINT"]) == model.TAG1
    assert (h["TAG2_BYTES"], h["TAG2_INT"], h["TAG2_BIGINT"]) == model.TAG2
    assert h["PROBE_MIX"] == model.PROBE_MIX


@pytest.mark.parametrize("make", [
    lambda: model.ClassicModel(4096, 5, seed=3),
    lambda: model.BlockedModel(8, 2, seed=3),
    lambda: model.CountingModel(4096, 5, seed=3),
])
def test_models_have_no_false_negatives_and_add_reports_new_keys(make):
    f = make()
    keys = [b"k%d" % i for i in range(150)] + list(range(150)) + [f"s{i}" for i in range(100)]
    assert "never added" not in f
    first = [f.add(k) for k in keys]
    assert all(k in f for k in keys)
    assert sum(first) >= 380            # nearly every first add sets a new bit
    assert [f.add(k) for k in keys[:20]] == [False] * 20


def test_classic_payload_puts_bit_pos_in_byte_pos_div_8():
    f = model.ClassicModel(128, 1)
    f.bits = (1 << 0) | (1 << 9) | (1 << 127)
    assert f.payload() == b"\x01\x02" + bytes(13) + b"\x80"


def test_counting_sticks_at_15_and_remove_refuses_absent_keys():
    f = model.CountingModel(64, 1)
    (pos,) = f._positions(b"a")
    assert f.remove(b"a") is False and f.counters == [0] * 64
    for n in range(1, 20):
        f.add(b"a")
        assert f.counters[pos] == min(n, 15)
    assert f.remove(b"a") is True and f.counters[pos] == 15      # stuck: never decremented
    g = model.CountingModel(64, 3)
    before = g.payload()
    for _ in range(5):
        g.add(b"a")
    assert g.payload() != before
    assert [g.remove(b"a") for _ in range(5)] == [True] * 5
    assert g.payload() == before and g.remove(b"a") is False


def test_counting_payload_packs_two_counters_per_byte_low_nibble_first():
    f = model.CountingModel(16, 1)
    f.counters[0], f.counters[1], f.counters[15] = 3, 10, 15
    assert f.payload() == b"\xa3" + bytes(6) + b"\xf0"


def false_positives(f, n_absent):
    return sum(1 for i in range(n_absent) if f"absent-{i}" in f)


def test_classic_false_positive_rate_is_near_theory_and_a_one_probe_filter_is_not():
    # n = 2000 keys at 2^-7 with k = 7: m = ceil(-k n / ln(1 - fpr^(1/k))) + k = 20205 -> 20224.
    n, k, units, queries = 2000, 7, 20224, 60000
    good, degenerate = model.ClassicModel(units, k), model.ClassicModel(units, 1)
    for i in range(n):
        good.add(i)
        degenerate.add(i)
    expected = queries / 128                       # 468.75, sigma about 21.6
    assert abs(false_positives(good, queries) - expected) < 6 * 21.6
    assert false_positives(degenerate, queries) > 10 * expected   # control: about 9.4 % fill
