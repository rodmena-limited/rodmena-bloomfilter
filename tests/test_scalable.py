"""ScalableBloomFilter (G1-G11): stages, growth, limits, rates, snapshots, threads.

Stage sizes come from tools/gen_sizing.py; what a snapshot holds is read with the independent
decoder (tests/reference/decoder.py), never by asking the filter about its own stages.
"""
import array
import errno
import math
import pathlib
import struct
import sys
import threading

import pytest

from rodmena_bloomfilter import (
    BlockedBloomFilter,
    BloomFilter,
    CorruptFilterError,
    CountingBloomFilter,
    ScalableBloomFilter,
    _ext,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import gen_sizing  # noqa: E402
from reference import decoder  # noqa: E402

HOOKS = _ext.build_info()["testing"]
needs_hooks = pytest.mark.skipif(not HOOKS,
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
KINDS = pytest.mark.parametrize("kind", ["classic", "blocked"])
GOLDEN = ROOT / "tests" / "fixtures" / "scalable_golden.bin"
SEED = 0x1122334455667788
STAGES_WRONG = "RBF_E_FIELD: the stages are not those of a filter"


def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()


def stages(f):
    return decoder.decode_scalable(f.to_bytes())["stages"]


def popcount(data):
    return int.from_bytes(data, "little").bit_count()


# --- G1, G9, G11: arguments and what the object reports -----------------------------------------------

def test_arguments_and_properties_of_a_new_filter():
    f = ScalableBloomFilter(1000, 0.01, seed=7)
    assert (f.initial_capacity, f.capacity, f.seed, f.kind, f.num_stages) == (1000, 1000, 7, "classic", 1)
    assert f.fpr == 2.0 ** (-213 / 32) and f.closed is False
    # stage 0 is BloomFilter(1000) at grid 213 + 88 = 301: 9 probes, 13588 -> 13632 bits (gen_sizing)
    k, bpk = gen_sizing.classic_row(301)
    assert (k, gen_sizing.classic_units(1000, k, bpk)) == (9, 13632)
    assert (f.num_bits, f.size_in_bytes) == (13632, 1704)
    assert repr(f) == "ScalableBloomFilter(initial_capacity=1000, fpr=0.009914460603060416, seed=7, kind='classic')"
    b = ScalableBloomFilter(1000, 2.0**-10, kind="blocked")
    s, blocked_bpk = gen_sizing.blocked_row(320 + 88)
    assert (b.kind, b.num_bits, b.size_in_bytes) == ("blocked", 512 * gen_sizing.blocked_units(1000, blocked_bpk),
                                                     64 * gen_sizing.blocked_units(1000, blocked_bpk))
    assert stages(b)[0]["k"] == s and stages(b)[0]["kind"] == 2
    assert ScalableBloomFilter(1).capacity == 1 and ScalableBloomFilter(1, 2.0**-30).num_stages == 1


@pytest.mark.parametrize(("args", "kwargs", "error", "message"), [
    ((0,), {}, ValueError, r"^RBF_E_CAPACITY: initial_capacity must be between 1 and 2\*\*40$"),
    ((2**40 + 1,), {}, ValueError, r"^RBF_E_CAPACITY: initial_capacity must be between 1 and 2\*\*40$"),
    ((10.0,), {}, TypeError, r"^RBF_E_TYPE: initial_capacity must be an int, not float$"),
    ((10, 0.6), {}, ValueError, r"^RBF_E_FPR: fpr must be between 2\*\*-30 and 0\.5$"),
    ((10, 0.1), {"kind": "blocked"}, ValueError, r"^RBF_E_FPR: fpr must be between 2\*\*-30 and 2\*\*-4$"),
    ((10, 1), {}, TypeError, r"^RBF_E_TYPE: fpr must be a float, not int$"),
    ((10,), {"seed": -1}, ValueError, r"^RBF_E_ARG: seed must be between 0 and 2\*\*64 - 1$"),
    ((10,), {"kind": "counting"}, ValueError, r"^RBF_E_ARG: kind must be 'classic' or 'blocked'$"),
    ((10,), {"kind": 1}, TypeError, r"^RBF_E_TYPE: kind must be a str, not int$"),
    ((10,), {"concurrent": False}, TypeError, r"concurrent"),
    ((), {}, TypeError, r"initial_capacity"),
])
def test_arguments_that_are_refused(args, kwargs, error, message):
    if HOOKS:
        _ext._t_sys_reset_stats()
    with pytest.raises(error, match=message) as caught:
        ScalableBloomFilter(*args, **kwargs)
    assert type(caught.value) is error
    assert not HOOKS or _ext._t_sys_calls("alloc") == 0    # refused before memory is asked for


def test_what_the_class_does_not_have():
    f = ScalableBloomFilter(10)
    for name in ("create", "open", "flush", "remove", "concurrent", "readonly", "__or__", "__and__", "__len__"):
        assert not hasattr(f, name), name
    with pytest.raises(TypeError):
        class Sub(ScalableBloomFilter):                    # not a base class: the lifetime rules could not be kept
            pass


# --- G2, G3: growth -------------------------------------------------------------------------------

@KINDS
def test_a_new_stage_opens_for_the_key_after_the_last_one_that_fits(kind):
    f = ScalableBloomFilter(16, 0.01, seed=1, kind=kind)
    assert [f.add(key) for key in range(16)] == [True] * 16
    assert (f.num_stages, f.capacity) == (1, 16)           # full, and nothing opened for nobody
    assert f.add(3) is False and f.add("3") is True        # a key that is in opens nothing; the 17th key does
    assert (f.num_stages, f.capacity) == (2, 48)
    parts = stages(f)
    assert [(s["inserted"], s["capacity"], s["grid"]) for s in parts] == [(16, 16, 301), (1, 32, 309)]
    assert all((s["kind"], s["seed"], s["file_type"]) == ({"classic": 1, "blocked": 2}[kind], 1, 1) for s in parts)
    before = f.num_bits
    assert f.update(range(100, 200)) == 100 and f.num_stages == 4 and f.capacity == 240
    assert [s["inserted"] for s in stages(f)] == [16, 32, 64, 5]         # 117 keys: only the last stage has room
    assert f.num_bits > before and f.size_in_bytes * 8 == f.num_bits
    assert sum(len(s["payload"]) for s in stages(f)) == f.size_in_bytes


@KINDS
def test_no_key_is_lost_through_many_stages_and_the_rate_holds(kind):
    f = ScalableBloomFilter(16, 0.01, kind=kind)
    new = f.add_fixed(ints(0, 20000), 8, domain="int")
    assert 19800 <= new <= 20000                           # a key the filter already reports is not inserted
    assert f.num_stages == 11                              # 16 x (2^10 - 1) = 16368 < new <= 32752
    assert sum(s["inserted"] for s in stages(f)) == new
    assert [s["inserted"] == s["capacity"] for s in stages(f)[:-1]] == [True] * 10
    assert f.count_fixed(ints(0, 20000), 8, domain="int") == 20000         # G3
    assert f.contains_fixed(ints(19998, 2), 8, domain="int") == b"\x01\x01" and 0 in f and 19999 in f
    assert f.contains_many(range(5)) == [True] * 5
    strangers = f.count_fixed(ints(10**6, 200_000), 8, domain="int")
    assert strangers <= 0.01 * 200_000                     # under the rate asked for, eleven stages in
    assert strangers >= 200                                # and it is a Bloom filter, not a set


# --- G5: the compound rate -------------------------------------------------------------------------

def compound(parts):
    """(rate computed from the stages' bits, rate predicted from their sizes and inserted counts)."""
    stay_out_computed = stay_out_predicted = 1.0
    for s in parts:
        m, k, n = s["units"], s["k"], s["inserted"]
        stay_out_computed *= 1 - (popcount(s["payload"]) / m) ** k
        stay_out_predicted *= 1 - (1 - (1 - 1 / m) ** (k * n)) ** k
    return 1 - stay_out_computed, 1 - stay_out_predicted


@pytest.mark.parametrize("exponent", [7, 10, 20])
def test_compound_rate_of_five_stages_is_what_their_sizes_and_counts_predict(exponent):
    fpr, initial = 2.0**-exponent, 100_000
    f = ScalableBloomFilter(initial, fpr)
    assert f.add_fixed(ints(0, 16 * initial), 8, domain="int") > 15.9 * initial
    parts = stages(f)
    assert len(parts) == 5 and [s["capacity"] for s in parts] == [initial << i for i in range(5)]
    computed, predicted = compound(parts)
    assert computed <= 1.02 * predicted
    assert 0.3 * fpr < computed <= fpr                     # below the rate asked for, and not by a silly margin
    if exponent == 7:
        queries = 14_000_000
        hits = sum(f.count_fixed(ints(start, 1_000_000), 8, domain="int")
                   for start in range(10**8, 10**8 + queries, 1_000_000))
        assert abs(hits - computed * queries) <= 4.8 * math.sqrt(computed * queries)


def test_blocked_stages_keep_to_the_rate_as_sampled():
    fpr, initial, queries = 2.0**-7, 100_000, 14_000_000
    f = ScalableBloomFilter(initial, fpr, kind="blocked")
    assert f.add_fixed(ints(0, 16 * initial), 8, domain="int") > 15.8 * initial and f.num_stages == 5
    hits = sum(f.count_fixed(ints(start, 1_000_000), 8, domain="int")
               for start in range(10**8, 10**8 + queries, 1_000_000))
    assert 0.3 * fpr * queries < hits <= fpr * queries


# --- G6: a filter that cannot grow -------------------------------------------------------------------

@needs_hooks
def test_no_memory_for_the_next_stage_is_a_memoryerror_and_changes_nothing():
    f = ScalableBloomFilter(8, 0.01)
    assert f.update(range(8)) == 8
    before = f.to_bytes()
    _ext._t_fault_arm("alloc", 1, errno.ENOMEM)
    try:
        with pytest.raises(MemoryError):
            f.add("one more")
    finally:
        _ext._t_fault_disarm()
    assert f.to_bytes() == before and f.num_stages == 1 and "one more" not in f
    assert f.add(3) is False                               # a key that is in is still answered
    assert f.add("one more") is True and f.num_stages == 2  # and the next attempt opens the stage
    g = ScalableBloomFilter(8, 0.01)
    _ext._t_fault_arm("alloc", 1, errno.ENOMEM)
    try:
        with pytest.raises(MemoryError):
            g.update(range(100))                           # in the middle of an update: the keys before are in
    finally:
        _ext._t_fault_disarm()
    assert g.num_stages == 1 and g.contains_many(range(8)) == [True] * 8 and 50 not in g


@needs_hooks
def test_a_filter_that_cannot_grow_any_further_raises_overflowerror_and_keeps_answering():
    f = ScalableBloomFilter(8, 0.01)
    assert f.update(range(5)) == 5
    _ext._t_scalable_exhaust(f)                            # as if stage 0 were full and stage 1 beyond 2**40 keys
    for attempt in (lambda: f.add("new"), lambda: f.update(["new"]), lambda: f.add_fixed(b"new!", 4)):
        with pytest.raises(OverflowError, match=r"^RBF_E_FULL: the filter cannot grow any further") as caught:
            attempt()
        assert type(caught.value) is OverflowError
    assert f.num_stages == 1 and "new" not in f and b"new!" not in f
    assert f.add(3) is False and f.contains_many(range(5)) == [True] * 5


# --- G7, G8: snapshots ---------------------------------------------------------------------------------

def golden_keys():
    """The key list of tools/gen_golden.py, repeated here so this test needs nothing but the fixture."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**63, -2**63 - 1, 2**200, "é€\U0001f600", b"\x00" * 600]
    for i in range(1, 290):
        out.append((i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3])
    return out


def golden_filter():
    f = ScalableBloomFilter(50, 0.01, seed=SEED)
    f.update(golden_keys())
    return f


def test_snapshot_is_byte_identical_to_the_committed_golden_and_the_decoder_reads_it():
    data = golden_filter().to_bytes()
    assert data == GOLDEN.read_bytes()
    head = decoder.decode_scalable(data)
    assert (head["magic"], head["version"], head["kind"], head["scheme"], head["file_type"]) == (
        decoder.MAGIC, 1, 4, 1, 1)
    assert (head["k"], head["grid"], head["seed"], head["capacity"], head["units"]) == (1, 213, SEED, 50, 3)
    assert head["payload_bytes"] == len(data) - 136 and head["reserved"] == bytes(72) and head["trailing"] == b""
    assert [(s["capacity"], s["grid"], s["kind"], s["seed"]) for s in head["stages"]] == [
        (50, 301, 1, SEED), (100, 309, 1, SEED), (200, 317, 1, SEED)]
    assert [s["inserted"] for s in head["stages"]][:2] == [50, 100] and 145 <= head["stages"][2]["inserted"] <= 150
    for s in head["stages"]:
        k, bpk = gen_sizing.classic_row(s["grid"])
        assert (s["k"], s["units"], s["payload_bytes"]) == (k, gen_sizing.classic_units(s["capacity"], k, bpk),
                                                            gen_sizing.classic_units(s["capacity"], k, bpk) // 8)
        assert s["inserted"] <= popcount(s["payload"]) <= s["inserted"] * k


def test_golden_fixture_matches_its_generator():
    pytest.importorskip("xxhash", reason="NOT RUN: the golden generator needs the PyPI xxhash package")
    import gen_golden
    assert gen_golden.render_scalable() == GOLDEN.read_bytes()
    assert gen_golden.keys() == golden_keys()


@KINDS
def test_a_snapshot_is_read_back_and_goes_on_growing_as_the_original(kind, tmp_path):
    f = ScalableBloomFilter(20, 0.01, seed=9, kind=kind)
    f.update(range(200))
    data = f.to_bytes()
    assert f.save(tmp_path / "snap") is None and (tmp_path / "snap").read_bytes() == data
    assert sorted(p.name for p in tmp_path.iterdir()) == ["snap"]
    for back in (ScalableBloomFilter.from_bytes(data), ScalableBloomFilter.load(tmp_path / "snap"),
                 ScalableBloomFilter.from_bytes(bytearray(data))):
        assert type(back) is ScalableBloomFilter and back.to_bytes() == data
        assert (back.initial_capacity, back.seed, back.kind, back.num_stages, back.capacity) == (20, 9, kind, 4, 300)
    twin = ScalableBloomFilter.from_bytes(data)
    assert twin.update(range(200, 700)) == f.update(range(200, 700))
    assert twin.to_bytes() == f.to_bytes() and twin.num_stages == 6       # the same keys from here on, the same filter


def test_the_classes_refuse_each_other_and_damage_is_reported(tmp_path):
    f = golden_filter()
    data = f.to_bytes()
    f.save(tmp_path / "snap")
    for other in (BloomFilter, BlockedBloomFilter, CountingBloomFilter):
        with pytest.raises(ValueError, match=r"^RBF_E_KIND: this snapshot holds a ScalableBloomFilter; load it with "
                                             r"ScalableBloomFilter\.from_bytes\(\)$") as caught:
            other.from_bytes(data)
        assert type(caught.value) is ValueError
        with pytest.raises(ValueError, match=r"^RBF_E_KIND: this snapshot holds a ScalableBloomFilter; load it with "
                                             r"ScalableBloomFilter\.load\(\)$"):
            other.load(tmp_path / "snap")
        name = other.__name__
        plain = other(100, 0.01)
        plain.save(tmp_path / "plain")
        with pytest.raises(ValueError,
                           match=rf"^RBF_E_KIND: this snapshot holds a {name}; load it with {name}\.from_bytes\(\)$"):
            ScalableBloomFilter.from_bytes(plain.to_bytes())
        with pytest.raises(ValueError,
                           match=rf"^RBF_E_KIND: this snapshot holds a {name}; load it with {name}\.load\(\)$"):
            ScalableBloomFilter.load(tmp_path / "plain")
    BloomFilter.create(tmp_path / "live", 100).close()
    with pytest.raises(ValueError,
                       match=r"^RBF_E_FILETYPE: this file is a live filter file, not a snapshot; "
                             r"open it with open\(\)$"):
        ScalableBloomFilter.load(tmp_path / "live")
    with pytest.raises(FileNotFoundError):
        ScalableBloomFilter.load(tmp_path / "missing")
    for bit in range(0, len(data) * 8, 211):               # a flipped bit anywhere: header, counts, stages, checksums
        flipped = bytearray(data)
        flipped[bit // 8] ^= 1 << (bit % 8)
        want = ("RBF_E_MAGIC: not a rodmena_bloomfilter snapshot (bad magic)" if bit < 64 else
                "RBF_E_CHECKSUM: header checksum mismatch" if bit < 1024 else
                "RBF_E_PAYLOAD: payload checksum mismatch")
        (tmp_path / "flipped").write_bytes(flipped)
        for read in (lambda flipped=flipped: ScalableBloomFilter.from_bytes(bytes(flipped)),
                     lambda: ScalableBloomFilter.load(tmp_path / "flipped")):
            with pytest.raises(CorruptFilterError) as caught:
                read()
            assert str(caught.value) == want
    for cut in (data[:-1], data + b"\0", data[:500], data[:128], data[:100], b""):
        with pytest.raises(CorruptFilterError, match=r"truncated or has extra bytes|shorter than a header"):
            ScalableBloomFilter.from_bytes(cut)


def reseal(image):
    """The outer checksum of an edited snapshot made right again (needs PyPI xxhash)."""
    pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    return decoder.seal(image)


def test_stages_that_no_filter_could_have_are_refused_although_every_checksum_is_right(tmp_path):
    f = ScalableBloomFilter(20, 0.01, seed=9)
    f.update(range(100))                                   # stages of 20, 40, 80 keys; the last holds 40
    data = f.to_bytes()
    parts = stages(f)
    assert [s["inserted"] for s in parts] == [20, 40, 40]
    at = [128, 128 + 8 + 136 + parts[0]["payload_bytes"]]
    at.append(at[1] + 8 + 136 + parts[1]["payload_bytes"])
    assert [struct.unpack_from("<Q", data, a)[0] for a in at] == [20, 40, 40]

    def with_count(stage, count):
        raw = bytearray(data)
        struct.pack_into("<Q", raw, at[stage], count)
        return reseal(raw)
    forged = {
        "a stage before the last that is not full": with_count(1, 39),
        "more keys than the stage holds": with_count(2, 81),
        "a later stage opened for no key": with_count(2, 0),
        "another seed in a stage's header": reseal(data[:at[1] + 8 + 16] + b"\xff" + data[at[1] + 8 + 17:]),
    }
    for what, image in forged.items():
        (tmp_path / "forged").write_bytes(image)
        for read in (lambda image=image: ScalableBloomFilter.from_bytes(image),
                     lambda: ScalableBloomFilter.load(tmp_path / "forged")):
            with pytest.raises(CorruptFilterError) as caught:
                read()
            assert str(caught.value) == STAGES_WRONG, what
    assert ScalableBloomFilter.from_bytes(with_count(2, 41)).to_bytes() == with_count(2, 41)   # control: 41 can be


# --- G9: clear and close -------------------------------------------------------------------------------

def test_clear_leaves_one_empty_stage_and_close_stops_everything(tmp_path):
    f = ScalableBloomFilter(8, 0.01)
    f.update(range(100))
    empty = ScalableBloomFilter(8, 0.01).to_bytes()
    assert f.num_stages == 4 and f.clear() is None
    assert (f.num_stages, f.capacity, f.to_bytes()) == (1, 8, empty) and f.contains_many(range(100)) == [False] * 100
    if HOOKS:
        _ext._t_sys_reset_stats()
    assert f.update(range(500, 600)) == 100 and f.num_stages == 4
    assert not HOOKS or _ext._t_sys_calls("alloc") == 0    # the stages it grew into were still there
    assert f.close() is None and f.close() is None and f.closed is True
    assert (f.initial_capacity, f.num_stages) == (8, 4) and repr(f).startswith("<closed ScalableBloomFilter(")
    for call in (lambda: f.add(1), lambda: 1 in f, lambda: f.update([1]), lambda: f.contains_many([1]), f.clear,
                 f.to_bytes, lambda: f.save(tmp_path / "x"), lambda: f.add_fixed(b"ab", 2),
                 lambda: f.count_fixed(b"ab", 2), lambda: f.contains_fixed(b"ab", 2)):
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            call()
    assert list(tmp_path.iterdir()) == []


def test_keys_and_arguments_are_checked_as_for_the_other_classes():
    f = ScalableBloomFilter(8, 0.01)
    assert f.update([b"k", "k", 7, -1, 2**70]) == 4 and "k" in f and b"k" in f     # 'k' and b'k' are one key
    for bad in (1.5, None, (1,)):
        with pytest.raises(TypeError):
            f.add(bad)
        with pytest.raises(TypeError):
            f.contains_many([bad])
    with pytest.raises(TypeError, match=r"takes an iterable of keys, not one key"):
        f.update("abc")
    with pytest.raises(ValueError, match=r"^RBF_E_ARG: domain 'int' needs itemsize 8$"):
        f.add_fixed(b"abcd", 4, domain="int")
    with pytest.raises(ValueError, match=r"^RBF_E_ARG: data length 5 is not a multiple of itemsize 2$"):
        f.count_fixed(b"abcde", 2)
    with pytest.raises(TypeError):
        f.update([1, 2.5])                                 # the keys before the bad one are in
    assert 1 in f


# --- G10: threads --------------------------------------------------------------------------------------

def test_four_threads_adding_disjoint_keys_lose_none_and_count_them_all():
    f = ScalableBloomFilter(64, 0.01)
    new, seen_stages, errors = [0] * 4, [], []

    def work(i):
        try:
            for start in range(i * 10**6, i * 10**6 + 6000, 500):
                new[i] += f.update(range(start, start + 500))
                seen_stages.append(f.num_stages)
                mine = start + 500 - i * 10**6             # this thread's keys so far: every one is reported
                assert f.count_fixed(ints(i * 10**6, mine), 8, domain="int") == mine
        except BaseException as error:                     # reported below, in the main thread
            errors.append(error)
    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert all(f.count_fixed(ints(i * 10**6, 6000), 8, domain="int") == 6000 for i in range(4))
    parts = stages(f)
    assert sum(s["inserted"] for s in parts) == sum(new) and 23700 <= sum(new) <= 24000
    assert [s["inserted"] == s["capacity"] for s in parts[:-1]] == [True] * (len(parts) - 1)
    assert f.num_stages == len(parts) == 9 and max(seen_stages) == 9 and min(seen_stages) >= 1
