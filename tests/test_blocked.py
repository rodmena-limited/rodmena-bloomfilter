"""The Blocked filter through the public API (B1-B4, B6), against the reference model.

Tests that take `path` run once on the scalar code and once on the AVX2 code (dev builds;
a release wheel runs whichever the CPU selects).
"""
import array
import json
import pathlib
import struct
import sys
import threading

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CorruptFilterError, _ext

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import gen_sizing  # noqa: E402

HOOKS = _ext.build_info()["testing"]
needs_hooks = pytest.mark.skipif(not HOOKS,
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
PAYLOAD = slice(128, -8)
GRID_213 = float.fromhex("0x1.44e086061892dp-7")
RATE_FOR_S = {1: 2.0**-7, 2: 2.0**-15, 3: 2.0**-28}      # one rate in each range of s
GOLDEN_SIZES = json.loads((ROOT / "tests" / "fixtures" / "sizing_golden.json").read_text())
GOLDEN_FILE = ROOT / "tests" / "fixtures" / "blocked_golden.bin"
SIZES = pytest.mark.parametrize("s", [1, 2, 3])


def mixed_keys(n, start=0):
    return [(i * 7919, f"key-{i}", i.to_bytes(4, "little") * (i % 5 + 1))[i % 3] for i in range(start, start + n)]


def int_block(start, n):
    return array.array("q", range(start, start + n)).tobytes()


@pytest.fixture(params=["scalar", "avx2"] if HOOKS else ["auto"])
def path(request):
    """Run the test on one code path, and say which really ran."""
    if request.param != "auto":
        if not _ext._t_force_impl(request.param):
            pytest.skip("NOT RUN: this CPU has no AVX2")
        assert _ext.build_info()["simd"] == request.param
    yield request.param
    if request.param != "auto":
        _ext._t_force_impl("auto")


def model_of(f):
    pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
    from reference import model
    return model.BlockedModel(f.num_bits // 512, f.num_hashes // 8, f.seed)


def test_parameters_of_a_default_filter():
    f = BlockedBloomFilter(1000)
    assert f.capacity == 1000
    assert f.fpr == GRID_213
    assert f.seed == 0
    assert f.num_bits == 10240                 # 20 blocks of 512 bits
    assert f.num_hashes == 8                   # one bit in each of the 8 sectors
    assert f.size_in_bytes == 1280
    assert f.concurrent is False
    assert f.closed is False


def test_parameters_follow_the_arguments():
    f = BlockedBloomFilter(12345, 2.0**-15, seed=2**64 - 1, concurrent=True)
    assert (f.capacity, f.fpr, f.seed, f.concurrent) == (12345, 2.0**-15, 2**64 - 1, True)
    assert f.num_bits == 636 * 512
    assert f.num_hashes == 16
    assert f.size_in_bytes == 40704


@pytest.mark.parametrize(("grid", "bits_per_key"), [(128, 8), (397, 8), (398, 16), (818, 16), (819, 24), (960, 24)])
def test_bits_per_sector_follow_the_rate(grid, bits_per_key):
    f = BlockedBloomFilter(5, gen_sizing.grid_double(grid))
    assert f.num_hashes == bits_per_key
    assert f.fpr == gen_sizing.grid_double(grid)


@pytest.mark.parametrize("row", [r for r in GOLDEN_SIZES if r.get("blocked")],
                         ids=lambda r: f"{r['capacity']}@{r['grid']}")
def test_every_build_reports_the_golden_blocked_size(row):
    f = BlockedBloomFilter(row["capacity"], float.fromhex(row["fpr"]))
    assert f.num_bits == 512 * row["blocked"]["num_blocks"]
    assert f.num_hashes == 8 * row["blocked"]["bits_per_sector"]
    assert f.fpr == float.fromhex(row["grid_fpr"])


BAD_RATES = [0.5, 0.1, 0.064, gen_sizing.grid_double(127), 2.0**-31, 0.0, -0.01, 1.0, float("nan"), float("inf")]


@pytest.mark.parametrize("fpr", BAD_RATES)
def test_rates_outside_the_blocked_range_are_refused(fpr):
    with pytest.raises(ValueError, match=r"^RBF_E_FPR: fpr must be between 2\*\*-30 and 2\*\*-4$"):
        BlockedBloomFilter(100, fpr)


def test_the_ends_of_the_range_are_accepted_and_other_arguments_checked_as_for_bloomfilter():
    assert BlockedBloomFilter(100, 2.0**-4).fpr == 0.0625
    assert BlockedBloomFilter(100, 2.0**-30).fpr == 2.0**-30
    assert BlockedBloomFilter(2, fpr=0.0626).fpr == 0.0625       # rounds down to the grid, like every request
    with pytest.raises(ValueError, match=r"^RBF_E_CAPACITY: capacity must be between 1 and 2\*\*40$"):
        BlockedBloomFilter(0)
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: capacity must be an int, not float$"):
        BlockedBloomFilter(10.0)
    with pytest.raises(TypeError, match=r"^RBF_E_TYPE: concurrent must be a bool, not int$"):
        BlockedBloomFilter(10, concurrent=1)
    with pytest.raises(ValueError, match=r"^RBF_E_ARG: seed must be between 0 and 2\*\*64 - 1$"):
        BlockedBloomFilter(10, seed=-1)
    with pytest.raises(TypeError, match="BlockedBloomFilter"):
        BlockedBloomFilter()


@needs_hooks
def test_bad_arguments_are_rejected_before_anything_is_allocated():
    _ext._t_sys_reset_stats()
    for fpr in BAD_RATES:
        with pytest.raises(ValueError):
            BlockedBloomFilter(1000, fpr)
    assert _ext._t_sys_calls("alloc") == 0
    BlockedBloomFilter(1000)                               # control: the counter does see an allocation
    assert _ext._t_sys_calls("alloc") == 1
    assert _ext._t_sys_max_alloc() == 1280


def test_type_identity():
    f = BlockedBloomFilter(10, 0.0625, seed=3)
    assert type(f) is BlockedBloomFilter is rodmena_bloomfilter.BlockedBloomFilter
    assert BlockedBloomFilter is not BloomFilter
    assert not isinstance(f, BloomFilter) and not isinstance(BloomFilter(10), BlockedBloomFilter)
    assert (BlockedBloomFilter.__name__, BlockedBloomFilter.__module__) == ("BlockedBloomFilter", "rodmena_bloomfilter")
    assert repr(f) == "BlockedBloomFilter(capacity=10, fpr=0.0625, seed=3)"
    assert repr(BloomFilter(10, 0.0625, seed=3)) == "BloomFilter(capacity=10, fpr=0.0625, seed=3)"
    with pytest.raises(TypeError):
        type("Sub", (BlockedBloomFilter,), {})


@SIZES
def test_bits_and_answers_equal_the_reference_model(path, s):
    f = BlockedBloomFilter(600, RATE_FOR_S[s], seed=11)
    m = model_of(f)
    assert f.num_hashes == 8 * s
    assert f.to_bytes()[PAYLOAD] == m.payload() == bytes(f.size_in_bytes)
    keys = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**64, "é€", b"\x00" * 600, *mixed_keys(900)]
    for key in keys[:120]:
        assert f.add(key) == m.add(key), key
        assert f.to_bytes()[PAYLOAD] == m.payload(), key
    assert f.update(keys[120:]) == sum(m.add(key) for key in keys[120:])
    assert f.to_bytes()[PAYLOAD] == m.payload()
    assert f.to_bytes()[PAYLOAD].count(0) < f.size_in_bytes
    assert [key for key in keys if key not in f] == []


def test_membership_equals_the_reference_model_including_false_positives(path):
    f = BlockedBloomFilter(300, 2.0**-4, seed=3)           # the loosest rate: plenty of false positives
    m = model_of(f)
    f.update(range(900))                                   # three times the capacity
    for i in range(900):
        m.add(i)
    probes = list(range(900, 3900))
    answers = f.contains_many(probes)
    assert answers == [key in m for key in probes]
    assert answers == [key in f for key in probes]
    assert 300 < sum(answers) < 2700                       # some of each: the comparison is not trivial


@SIZES
def test_every_way_of_adding_and_of_testing_agrees(path, s):
    fresh = lambda: BlockedBloomFilter(20_000, RATE_FOR_S[s], seed=5)      # noqa: E731
    one_by_one, updated, fixed, concurrent = fresh(), fresh(), fresh(), BlockedBloomFilter(
        20_000, RATE_FOR_S[s], seed=5, concurrent=True)
    count = sum(one_by_one.add(i) for i in range(20_000))
    assert updated.update(range(20_000)) == count
    assert fixed.add_fixed(int_block(0, 20_000), 8, domain="int") == count
    assert concurrent.add_fixed(int_block(0, 20_000), 8, domain="int") == count
    assert count > 19_900
    assert one_by_one.to_bytes() == updated.to_bytes() == fixed.to_bytes() == concurrent.to_bytes()
    probes = int_block(10_000, 20_000)                     # half present, half absent
    flags = fixed.contains_fixed(probes, 8, domain="int")
    assert flags == bytes(fixed.contains_many(range(10_000, 30_000)))
    assert flags == bytes(key in fixed for key in range(10_000, 30_000))
    assert flags[:10_000] == b"\x01" * 10_000
    assert fixed.count_fixed(probes, 8, domain="int") == sum(flags)
    assert 10_000 <= sum(flags) < 10_000 + 400


def test_no_false_negatives_for_ten_thousand_mixed_keys(path):
    f = BlockedBloomFilter(10_000, 0.001)
    keys = mixed_keys(10_000)
    for key in keys[:5000]:
        f.add(key)
    f.update(keys[5000:])
    assert [key for key in keys if key not in f] == []
    assert sum(f.contains_many(mixed_keys(10_000, start=10_000))) < 100


def test_seed_changes_the_bits_and_clear_empties_the_filter():
    a, b, c = BlockedBloomFilter(100, seed=1), BlockedBloomFilter(100, seed=2), BlockedBloomFilter(100, seed=1)
    for f in (a, b, c):
        f.update(range(50))
    assert a.to_bytes() == c.to_bytes()
    assert a.to_bytes()[PAYLOAD] != b.to_bytes()[PAYLOAD]
    assert a.clear() is None
    assert a.to_bytes()[PAYLOAD] == bytes(a.size_in_bytes)
    assert 7 not in a and 7 in c


@SIZES
def test_snapshot_header_as_read_by_the_independent_decoder(s):
    pytest.importorskip("xxhash", reason="NOT RUN: the decoder checks checksums with the PyPI xxhash package")
    from reference import decoder
    f = BlockedBloomFilter(5000, RATE_FOR_S[s], seed=0xABCDEF)
    f.update(mixed_keys(3000))
    data = f.to_bytes()
    fields = decoder.decode(data)
    blocks = f.num_bits // 512
    assert (fields["kind"], fields["scheme"], fields["file_type"], fields["version"]) == (2, 1, 1, 1)
    assert fields["k"] == s
    assert fields["grid"] == gen_sizing.round_to_grid(RATE_FOR_S[s])
    assert (fields["seed"], fields["capacity"]) == (0xABCDEF, 5000)
    assert fields["units"] == blocks == gen_sizing.blocked_units(5000, gen_sizing.blocked_row(fields["grid"])[1])
    assert fields["payload_bytes"] == blocks * 64 == len(data) - 136
    assert decoder.seal(data) == data                      # both checksums are the ones xxhash computes


def test_from_bytes_restores_an_equal_filter_and_refuses_the_other_kind():
    f = BlockedBloomFilter(2000, 2.0**-15, seed=8)
    f.update(mixed_keys(2000))
    data = f.to_bytes()
    g = BlockedBloomFilter.from_bytes(data, concurrent=True)
    assert type(g) is BlockedBloomFilter and g.concurrent is True
    assert g.to_bytes() == data
    assert (g.capacity, g.fpr, g.seed, g.num_bits, g.num_hashes) == (2000, 2.0**-15, 8, f.num_bits, 16)
    assert all(g.contains_many(mixed_keys(2000)))
    with pytest.raises(ValueError, match=r"^RBF_E_KIND: this snapshot holds a BlockedBloomFilter; load it with "
                                         r"BlockedBloomFilter\.from_bytes\(\)$") as caught:
        BloomFilter.from_bytes(data)
    assert type(caught.value) is ValueError               # a different kind is not damage
    classic = BloomFilter(2000, 2.0**-15, seed=8).to_bytes()
    with pytest.raises(ValueError,
                       match=r"^RBF_E_KIND: this snapshot holds a BloomFilter; load it with "
                             r"BloomFilter\.from_bytes\(\)$"):
        BlockedBloomFilter.from_bytes(classic)


def sealed(data, offset, fmt, value):
    pytest.importorskip("xxhash", reason="NOT RUN: resealing needs the PyPI xxhash package")
    from reference import decoder
    changed = bytearray(data)
    struct.pack_into(fmt, changed, offset, value)
    return decoder.seal(bytes(changed))


def test_damaged_and_forged_blocked_snapshots_are_rejected():
    f = BlockedBloomFilter(700, 2.0**-15)                  # s = 2
    f.update(range(700))
    data = f.to_bytes()
    blocks = f.num_bits // 512
    for cut in (0, 127, 128, len(data) - 1):
        with pytest.raises(CorruptFilterError):
            BlockedBloomFilter.from_bytes(data[:cut])
    with pytest.raises(CorruptFilterError):
        BlockedBloomFilter.from_bytes(data + b"\0")
    rejected = 0
    for bit in range(0, len(data) * 8, 61):
        flipped = bytearray(data)
        flipped[bit // 8] ^= 1 << (bit % 8)
        with pytest.raises(CorruptFilterError):
            BlockedBloomFilter.from_bytes(bytes(flipped))
        rejected += 1
    assert rejected == -(-len(data) * 8 // 61)
    # Headers with correct checksums whose sizes do not follow from (kind, capacity, grid).
    forged = [(13, "<B", 1), (13, "<B", 3), (32, "<Q", blocks + 1), (32, "<Q", blocks * 512), (40, "<Q", blocks * 8),
              (14, "<H", 127), (24, "<Q", 701 * 1000), (10, "<B", 3), (10, "<B", 1)]
    for offset, fmt, value in forged:
        with pytest.raises(CorruptFilterError, match=r"^RBF_E_FIELD: header fields are inconsistent$"):
            BlockedBloomFilter.from_bytes(sealed(data, offset, fmt, value))
    assert BlockedBloomFilter.from_bytes(sealed(data, 16, "<Q", 5)).seed == 5      # control: a valid change loads


def test_snapshot_is_byte_identical_to_the_committed_golden(path):
    sys.path.insert(0, str(ROOT / "tools"))
    pytest.importorskip("xxhash", reason="NOT RUN: the golden's key list lives with its generator, which needs xxhash")
    import gen_golden
    f = BlockedBloomFilter(gen_golden.BLOCKED_CAPACITY, gen_sizing.grid_double(gen_golden.BLOCKED_GRID),
                           seed=gen_golden.SEED)
    f.update(gen_golden.keys())
    assert f.to_bytes() == GOLDEN_FILE.read_bytes()
    assert f.num_hashes == 16 and len(GOLDEN_FILE.read_bytes()) == 136 + f.size_in_bytes


def test_golden_fixture_matches_its_generator():
    pytest.importorskip("xxhash", reason="NOT RUN: the generator needs the PyPI xxhash package")
    import gen_golden
    assert gen_golden.render_blocked() == GOLDEN_FILE.read_bytes()


@pytest.mark.parametrize("concurrent", [True, False], ids=["concurrent", "plain"])
@pytest.mark.parametrize("method", ["add", "update", "add_fixed"])
def test_four_threads_adding_disjoint_keys_equal_one_thread(method, concurrent):
    n = {"add": 40_000, "update": 300_000, "add_fixed": 1_000_000}[method]
    serial = BlockedBloomFilter(4 * n, 2.0**-15)
    assert serial.add_fixed(int_block(0, 4 * n), 8, domain="int") > 3.9 * n
    expected = serial.to_bytes()

    def job(f, start):
        if method == "add":
            return lambda: [f.add(i) for i in range(start, start + n)]
        if method == "update":
            return lambda: f.update(range(start, start + n))
        block = int_block(start, n)
        return lambda: f.add_fixed(block, 8, domain="int")

    for _ in range(3):
        f = BlockedBloomFilter(4 * n, 2.0**-15, concurrent=concurrent)
        barrier = threading.Barrier(4)
        jobs = [job(f, t * n) for t in range(4)]
        threads = [threading.Thread(target=lambda j=j, b=barrier: (b.wait(60), j())) for j in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(300)
        assert not any(t.is_alive() for t in threads)
        assert f.to_bytes() == expected


def test_close_and_clear_follow_the_rules_of_bloomfilter():
    f = BlockedBloomFilter(100, concurrent=True)
    f.add(b"key")
    with pytest.raises(ValueError, match=r"^RBF_E_MODE: clear\(\) is not available on a concurrent filter$"):
        f.clear()
    assert b"key" in f
    f.close()
    assert f.closed is True
    assert repr(f) == f"<closed BlockedBloomFilter(capacity=100, fpr={GRID_213!r}, seed=0, concurrent=True)>"
    for call in (lambda: f.add(b"x"), lambda: b"key" in f, lambda: f.update([1]), lambda: f.contains_many([1]),
                 f.to_bytes, lambda: f.add_fixed(b"12345678", 8), lambda: f.count_fixed(b"12345678", 8)):
        with pytest.raises(ValueError, match=r"^RBF_E_CLOSED: filter is closed$"):
            call()
    assert (f.capacity, f.num_bits, f.num_hashes) == (100, 1024, 8)
