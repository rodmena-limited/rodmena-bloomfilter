"""CountingBloomFilter (K1-K9): sizes, counters, remove, saturation, rates, files, threads.

Expected sizes come from tools/gen_sizing.py (exact arithmetic), expected counters from the
pure-Python reference model or from a multiset kept by the test. Counter `pos` is nibble
`pos & 15` of little-endian word `pos >> 4` (SPEC 3.2), which is nibble `pos` of the payload.
"""
import array
import collections
import json
import math
import pathlib
import sys
import threading

import pytest

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CorruptFilterError,
    CountingBloomFilter,
    LockedError,
    ReadOnlyError,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import filekit  # noqa: E402
import gen_sizing  # noqa: E402
from reference import decoder  # noqa: E402

GOLDEN_SIZES = json.loads((ROOT / "tests" / "fixtures" / "sizing_golden.json").read_text())
GOLDEN = ROOT / "tests" / "fixtures" / "counting_golden.bin"
SEED = 0x1122334455667788
MILLION = 1_000_000


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def counters(f):
    """Every counter of the filter, in position order."""
    payload = f.to_bytes()[128:-8]
    return [(byte >> shift) & 15 for byte in payload for shift in (0, 4)]


def payload(f):
    return f.to_bytes()[128:-8]


# --- K1: sizes ----------------------------------------------------------------------------------

@pytest.mark.parametrize("row", [r for r in GOLDEN_SIZES if r["capacity"] <= MILLION],
                         ids=lambda r: f"{r['capacity']}@{r['grid']}")
def test_every_build_reports_the_size_the_generator_works_out(row):
    k, bpk_q16 = gen_sizing.classic_row(row["grid"])
    exact = -(-row["capacity"] * bpk_q16 // 65536) + k
    f = CountingBloomFilter(row["capacity"], float.fromhex(row["fpr"]))
    assert f.num_bits == -(-exact // 16) * 16
    assert f.size_in_bytes * 2 == f.num_bits and f.size_in_bytes % 8 == 0
    assert f.num_hashes == row["num_hashes"] == k
    assert f.fpr == float.fromhex(row["grid_fpr"])
    assert 0 <= row["num_bits"] - f.num_bits < 64          # the Classic size, less its coarser rounding


def test_sizes_worked_by_hand_and_the_arguments_of_the_class():
    f = CountingBloomFilter(1000, 0.01, seed=5)
    assert (f.num_bits, f.size_in_bytes, f.num_hashes) == (9632, 4816, 7)      # ceil(9610.3) + 7 = 9618 -> 9632
    assert (f.capacity, f.seed, f.fpr) == (1000, 5, 2.0 ** (-213 / 32))
    assert (f.concurrent, f.closed, f.readonly) == (False, False, False)
    assert repr(f) == "CountingBloomFilter(capacity=1000, fpr=0.009914460603060416, seed=5)"
    assert CountingBloomFilter(1, 0.5).num_bits == 16                           # ceil(1.44) + 1 = 3 -> 16
    assert CountingBloomFilter(10, 2.0**-30).num_hashes == 30
    for bad, error in ((lambda: CountingBloomFilter(0), ValueError), (lambda: CountingBloomFilter(10, 0.6), ValueError),
                       (lambda: CountingBloomFilter(10, seed=-1), ValueError),
                       (lambda: CountingBloomFilter(10.0), TypeError), (lambda: CountingBloomFilter(10, 1), TypeError)):
        with pytest.raises(error):
            bad()
    with pytest.raises(ValueError, match=r"^RBF_E_FPR: fpr must be between 2\*\*-30 and 0\.5$"):
        CountingBloomFilter(10, 0.6)


# --- K4-K6: what add and remove do to the counters -------------------------------------------------

def test_counters_go_up_with_add_and_down_with_remove():
    f = CountingBloomFilter(200, 0.01)
    empty = payload(f)
    assert empty == bytes(f.size_in_bytes) and "key" not in f
    assert f.add("key") is True
    once = counters(f)
    assert sum(once) == f.num_hashes == 7 and "key" in f   # one count per probe, wherever the probes land
    assert f.add("key") is False                           # it was there
    assert counters(f) == [2 * c for c in once]
    assert f.remove("key") is True
    assert counters(f) == once and "key" in f
    assert f.remove("key") is True
    assert payload(f) == empty and "key" not in f          # K4: as it was before the key came
    assert f.remove("key") is False                        # nothing to take out
    assert payload(f) == empty


@pytest.mark.parametrize("times", range(1, 8))
def test_a_key_added_n_times_and_removed_n_times_leaves_the_filter_as_it_was(times):
    f = CountingBloomFilter(500, 0.001, seed=times)
    f.update(range(300))                                   # other keys are in, some sharing its counters
    before = payload(f)
    for _ in range(times):
        f.add("the key")
    assert max(counters(f)) < 15                           # the condition of K4: nothing saturated
    assert payload(f) != before
    assert [f.remove("the key") for _ in range(times)] == [True] * times
    assert payload(f) == before
    assert f.count_fixed(ints(0, 300), 8, domain="int") == 300


def test_remove_of_a_key_that_is_not_there_changes_nothing():
    f = CountingBloomFilter(100, 0.01)
    f.update(range(100))
    before = payload(f)
    absent = [key for key in range(1000, 3000) if key not in f]
    assert len(absent) > 1900                              # nearly all of them: the filter is at its rate
    assert [f.remove(key) for key in absent] == [False] * len(absent)
    assert payload(f) == before                            # although most of them share counters with keys present
    assert f.count_fixed(ints(0, 100), 8, domain="int") == 100


def test_a_counter_at_fifteen_stays_at_fifteen():
    f = CountingBloomFilter(200, 0.01)
    assert [f.add("often") for _ in range(20)] == [True] + [False] * 19
    high = counters(f)
    assert set(high) == {0, 15} and 1 <= high.count(15) <= 7           # its counters, and no carry into a neighbour
    assert [f.remove("often") for _ in range(20)] == [True] * 20
    assert counters(f) == high and "often" in f            # none came down: the key cannot be lost, nor freed
    g = CountingBloomFilter(200, 0.01)
    g.add("seldom")
    assert counters(g).count(1) == 7                       # this key's probes are seven different counters
    for _ in range(13):                                    # fourteen is not fifteen
        g.add("seldom")
    assert set(counters(g)) == {0, 14}
    assert [g.remove("seldom") for _ in range(14)] == [True] * 14
    assert payload(g) == bytes(g.size_in_bytes) and "seldom" not in g


def test_all_key_kinds_and_the_batch_methods_work_on_counters():
    f = CountingBloomFilter(1000, 0.001)
    keys = [b"bytes", "text", 7, -1, 2**70, bytearray(b"ba"), memoryview(b"mv")]
    assert f.update(keys) == len(keys) and f.contains_many(keys) == [True] * len(keys)
    assert "bytes" in f and b"text" in f                   # str is hashed as its UTF-8 bytes
    assert f.add_fixed(ints(100, 500), 8, domain="int") == 500
    assert f.count_fixed(ints(100, 500), 8, domain="int") == 500 and 100 in f and 599 in f
    assert f.contains_fixed(ints(598, 4), 8, domain="int") == b"\x01\x01" + bytes(
        [600 in f, 601 in f])
    assert all(f.remove(key) is True for key in keys) and f.contains_many(keys[:3]) == [False] * 3
    assert all(f.remove(key) for key in range(100, 600))
    assert payload(f) == bytes(f.size_in_bytes)
    for bad in (1.5, None, (1,), object()):
        with pytest.raises(TypeError):
            f.remove(bad)
    f.add(1)
    assert f.clear() is None and payload(f) == bytes(f.size_in_bytes)
    f.close()
    for call in (lambda: f.remove(1), lambda: f.add(1), lambda: 1 in f):
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            call()


# --- K3: no key with an outstanding add is ever reported absent ------------------------------------

def test_no_key_with_an_outstanding_add_is_lost_over_many_adds_and_legal_removes():
    """The multiset of adds not yet removed is kept here; only its keys are removed. The filter is
    small and far over capacity, so counters are shared widely and many reach 15."""
    import random
    rng = random.Random(20261205)
    f = CountingBloomFilter(40, 0.05, seed=3)
    out = collections.Counter()
    removed = 0
    for step in range(30000):
        key = rng.randrange(120)
        if out[key] and rng.random() < 0.45:
            assert f.remove(key) is True                   # a legal remove is never refused
            out[key] -= 1
            removed += 1
        else:
            f.add(key)
            out[key] += 1
        if step % 97 == 0:
            assert all(k in f for k, n in out.items() if n > 0)
    assert all(k in f for k, n in out.items() if n > 0)
    assert removed > 8000 and 15 in counters(f)            # the run went through removal and through saturation


# --- K7: rates -----------------------------------------------------------------------------------

def computed_fpr(f):
    """The rate implied by the counters themselves: (share of non-zero counters) ^ k."""
    values = counters(f)
    return ((len(values) - values.count(0)) / f.num_bits) ** f.num_hashes


def filled(capacity, fpr, keys=MILLION):
    f = CountingBloomFilter(capacity, fpr)
    assert f.add_fixed(ints(0, keys), 8, domain="int") > keys * 0.4
    return f


@pytest.mark.parametrize("exponent", [1, 2, 4, 7, 10, 13, 16, 20, 25, 30])
def test_rate_computed_from_the_counters_is_within_two_percent_of_target(exponent):
    fpr = 2.0**-exponent
    ratio = computed_fpr(filled(MILLION, fpr)) / fpr
    assert 0.97 <= ratio <= 1.02


def test_control_an_undersized_filter_fails_the_computed_rate_check():
    fpr = 2.0**-10
    small = int(MILLION * (1 - math.log(1.2) / math.log(1 / fpr)))     # 1.2x the target, as in test_fpr.py
    ratio = computed_fpr(filled(small, fpr)) / fpr
    assert 1.12 < ratio < 1.28


@pytest.mark.parametrize("exponent", [7, 10, 13])
def test_sampled_false_positives_at_capacity(exponent):
    fpr = 2.0**-exponent
    f, hits = filled(MILLION, fpr), 0
    for start in range(MILLION, MILLION + round(2512 / fpr), MILLION):
        hits += f.count_fixed(ints(start, min(MILLION, MILLION + round(2512 / fpr) - start)), 8, domain="int")
    assert 2270 <= hits <= 2754                            # 2512 expected at the target, +- 4.8 sigma


@pytest.mark.slow
def test_small_filter_at_a_tight_rate_over_two_hundred_seeds():
    """C4 for Counting: 10^8 absent keys against filters of 1000 keys at 2^-20; 95 expected."""
    hits = 0
    for seed in range(200):
        f = CountingBloomFilter(1000, 2.0**-20, seed=seed)
        f.update(range(1000))
        hits += f.count_fixed(ints(1000, 500_000), 8, domain="int")
    assert 45 <= hits <= 150


def test_a_filter_emptied_key_by_key_is_empty_again():
    f = CountingBloomFilter(100_000, 2.0**-10)
    assert f.update(range(100_000)) > 99_000
    assert max(counters(f)) < 15                           # nothing saturated, so nothing can stay behind
    assert all(f.remove(key) for key in range(100_000))
    assert payload(f) == bytes(f.size_in_bytes)
    assert f.count_fixed(ints(0, 100_000), 8, domain="int") == 0


# --- K8: no concurrent mode; one writer at a time ----------------------------------------------------

def test_there_is_no_concurrent_argument_anywhere(tmp_path):
    f = CountingBloomFilter(100)
    f.save(tmp_path / "snap")
    CountingBloomFilter.create(tmp_path / "live", 100).close()
    for call in (lambda: CountingBloomFilter(100, concurrent=False),
                 lambda: CountingBloomFilter.create(tmp_path / "x", 100, concurrent=True),
                 lambda: CountingBloomFilter.open(tmp_path / "live", concurrent=False),
                 lambda: CountingBloomFilter.from_bytes(f.to_bytes(), concurrent=False),
                 lambda: CountingBloomFilter.load(tmp_path / "snap", concurrent=True)):
        with pytest.raises(TypeError, match=r"concurrent|argument"):
            call()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["live", "snap"]      # the refused create made no file
    assert CountingBloomFilter.load(tmp_path / "snap").concurrent is False
    assert BloomFilter(100, concurrent=True).concurrent is True                # the other classes still take it


def run_threads(work, count=4):
    errors = []

    def guarded(index):
        try:
            work(index)
        except BaseException as error:                     # reported below, in the main thread
            errors.append(error)
    threads = [threading.Thread(target=guarded, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_four_threads_adding_disjoint_keys_leave_what_one_thread_leaves():
    shared, alone = CountingBloomFilter(2000, 0.01), CountingBloomFilter(2000, 0.01)
    run_threads(lambda i: [shared.add(key) for key in range(i * 20000, i * 20000 + 5000)])
    alone.update(key for i in range(4) for key in range(i * 20000, i * 20000 + 5000))
    assert payload(shared) == payload(alone)               # every count is there: 20,000 keys in 2,000 keys' room
    assert 15 in counters(alone) and 1 in counters(alone)  # and there was something to lose


def test_four_threads_adding_and_removing_their_own_keys_leave_an_empty_filter():
    f = CountingBloomFilter(20000, 0.01)

    def work(i):
        for round_ in range(3):
            keys = range(i * 100000 + round_ * 4000, i * 100000 + round_ * 4000 + 4000)
            assert f.update(keys) > 3900
            assert all(f.remove(key) for key in keys)
    run_threads(work)
    assert payload(f) == bytes(f.size_in_bytes)            # a lost count in either direction would show


# --- K9: snapshots and files -------------------------------------------------------------------------

def golden_keys():
    """The key list of tools/gen_golden.py, repeated here so this test needs nothing but the fixture."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**63, -2**63 - 1, 2**200, "é€\U0001f600", b"\x00" * 600]
    for i in range(1, 290):
        out.append((i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3])
    return out


def golden_filter():
    """The filter of tools/gen_golden.py render_counting(), built through the library."""
    f = CountingBloomFilter(1000, 0.01, seed=SEED)
    keys = golden_keys()
    f.update(keys)
    f.update(keys[:60])
    for key in keys[20:50]:
        assert f.remove(key) is True
    return f


def test_snapshot_is_byte_identical_to_the_committed_golden_and_the_decoder_reads_it():
    data = golden_filter().to_bytes()
    assert len(data) == 128 + 4816 + 8 and data == GOLDEN.read_bytes()
    head = decoder.decode(data)
    assert (head["magic"], head["version"], head["kind"], head["scheme"], head["file_type"]) == (
        decoder.MAGIC, 1, 3, 1, 1)
    assert (head["k"], head["grid"], head["seed"], head["capacity"], head["units"], head["payload_bytes"]) == (
        7, 213, SEED, 1000, 9632, 4816)
    assert head["reserved"] == bytes(72) and head["trailing"] == b""


def test_golden_fixture_matches_its_generator():
    pytest.importorskip("xxhash", reason="NOT RUN: the golden generator needs the PyPI xxhash package")
    import gen_golden
    assert gen_golden.render_counting() == GOLDEN.read_bytes()
    assert gen_golden.keys() == golden_keys()


def test_snapshots_round_trip_and_the_classes_refuse_each_other(tmp_path):
    f = golden_filter()
    data = f.to_bytes()
    f.save(tmp_path / "snap")
    for back in (CountingBloomFilter.from_bytes(data), CountingBloomFilter.load(tmp_path / "snap")):
        assert type(back) is CountingBloomFilter and back.to_bytes() == data
        assert (back.capacity, back.seed, back.num_bits, back.num_hashes) == (1000, SEED, 9632, 7)
        assert back.remove("key-100") is True and back.to_bytes() != data      # a heap filter of its own
    for other in (BloomFilter, BlockedBloomFilter):
        with pytest.raises(ValueError, match=r"^RBF_E_KIND: this snapshot holds a CountingBloomFilter; load it with "
                                             r"CountingBloomFilter\.from_bytes\(\)$") as caught:
            other.from_bytes(data)
        assert type(caught.value) is ValueError
        with pytest.raises(ValueError, match=r"^RBF_E_KIND: this snapshot holds a CountingBloomFilter; load it with "
                                             r"CountingBloomFilter\.load\(\)$"):
            other.load(tmp_path / "snap")
        name = other.__name__
        with pytest.raises(ValueError,
                           match=rf"^RBF_E_KIND: this snapshot holds a {name}; load it with {name}\.from_bytes\(\)$"):
            CountingBloomFilter.from_bytes(other(1000, 0.01).to_bytes())
    flipped = bytearray(data)
    flipped[700] ^= 0x10                                   # one count of one counter
    with pytest.raises(CorruptFilterError, match=r"^RBF_E_PAYLOAD: payload checksum mismatch$"):
        CountingBloomFilter.from_bytes(bytes(flipped))


def test_a_file_backed_counting_filter_has_one_writer_and_keeps_its_counts(tmp_path):
    path = tmp_path / "f.rbf"
    f = CountingBloomFilter.create(path, 1000, 0.01, seed=9)
    heap = CountingBloomFilter(1000, 0.01, seed=9)
    for target in (f, heap):
        target.update(range(500))
        assert all(target.remove(key) for key in range(100))
    with pytest.raises(LockedError):
        CountingBloomFilter.open(path)
    reader = CountingBloomFilter.open(path, readonly=True)             # a reader never waits
    assert reader.readonly is True and 499 in reader and 5 not in reader
    for change in (lambda: reader.remove(499), lambda: reader.add(1), reader.clear):
        with pytest.raises(ReadOnlyError, match=r"^RBF_E_READONLY: filter is read-only$"):
            change()
    assert f.flush() is None
    f.close()
    data = filekit.read(path)
    assert len(data) == 128 + heap.size_in_bytes and data[128:] == payload(heap)
    assert decoder.decode(data + bytes(8))["kind"] == 3 and data[12] == 2
    assert 499 in reader                                               # the mapping outlives the writer's close
    reader.close()
    again = CountingBloomFilter.open(path)
    assert again.remove(499) is True and 499 not in again and again.remove(499) is False
    again.close()
    for other in (BloomFilter, BlockedBloomFilter):
        with pytest.raises(ValueError, match=r"^RBF_E_KIND: this file holds a CountingBloomFilter; open it with "
                                             r"CountingBloomFilter\.open\(\)$"):
            other.open(path)
    BloomFilter.create(tmp_path / "classic", 1000).close()
    with pytest.raises(ValueError,
                       match=r"^RBF_E_KIND: this file holds a BloomFilter; open it with BloomFilter\.open\(\)$"):
        CountingBloomFilter.open(tmp_path / "classic")
    assert filekit.unlocked(path) and filekit.unlocked(tmp_path / "classic")
