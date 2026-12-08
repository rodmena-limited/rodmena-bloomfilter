"""Snapshots: to_bytes / from_bytes (P1, C9, and the cheap part of P2), read by an independent decoder."""
import pathlib
import struct
import sys

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import BloomFilter, CorruptFilterError, _ext

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "tools"))
from reference import decoder  # noqa: E402

needs_hooks = pytest.mark.skipif(not _ext.build_info()["testing"],
                                 reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")
GOLDEN = (HERE / "fixtures" / "classic_golden.bin").read_bytes()
SEED = 0x1122334455667788


def golden_keys():
    """The key list of tools/gen_golden.py, repeated here so this test needs nothing but the fixture."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**63, -2**63 - 1, 2**200, "é€\U0001f600", b"\x00" * 600]
    for i in range(1, 290):
        out.append((i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3])
    return out


def golden_filter():
    f = BloomFilter(1000, 0.01, seed=SEED)
    f.update(golden_keys())
    return f


def sealed(snapshot, offset=None, fmt=None, value=None):
    """A copy with one header field replaced and both checksums recomputed (needs PyPI xxhash)."""
    pytest.importorskip("xxhash", reason="NOT RUN: re-sealing an edited snapshot needs the PyPI xxhash package")
    raw = bytearray(snapshot)
    if offset is not None:
        struct.pack_into(fmt, raw, offset, value)
    return decoder.seal(raw)


def test_snapshot_is_byte_identical_to_the_committed_golden():
    data = golden_filter().to_bytes()
    assert type(data) is bytes
    assert len(data) == 1344
    assert data == GOLDEN


def test_golden_fixture_matches_its_generator():
    pytest.importorskip("xxhash", reason="NOT RUN: the golden generator needs the PyPI xxhash package")
    import gen_golden
    assert gen_golden.render() == GOLDEN
    assert gen_golden.keys() == golden_keys()


def test_every_header_field_as_read_by_the_independent_decoder():
    d = decoder.decode(golden_filter().to_bytes())
    assert d["magic"] == b"RDMNBLM\0"
    assert d["version"] == 1
    assert d["kind"] == 1
    assert d["scheme"] == 1
    assert d["file_type"] == 1
    assert d["k"] == 7
    assert d["grid"] == 213
    assert d["seed"] == SEED
    assert d["capacity"] == 1000
    assert d["units"] == 9664
    assert d["payload_bytes"] == 1208
    assert d["reserved"] == bytes(72)
    assert len(d["payload"]) == 1208
    assert decoder.popcount(d["payload"]) == 1872          # printed by tools/gen_golden.py from the model
    assert d["trailing"] == b""


def test_checksums_verify_with_an_independent_xxh3():
    pytest.importorskip("xxhash", reason="NOT RUN: needs the PyPI xxhash package")
    data = golden_filter().to_bytes()
    d = decoder.decode(data)
    assert d["header_sum"] == decoder.checksum(data[:120])
    assert d["payload_sum"] == decoder.checksum(d["payload"])


def test_an_empty_filter_has_an_all_zero_payload():
    d = decoder.decode(BloomFilter(5, 0.5).to_bytes())
    assert (d["k"], d["grid"], d["units"], d["payload_bytes"]) == (1, 32, 64, 8)
    assert d["payload"] == bytes(8)
    assert d["seed"] == 0


def test_from_bytes_restores_an_equal_filter():
    f = golden_filter()
    g = BloomFilter.from_bytes(f.to_bytes())
    assert type(g) is BloomFilter
    assert g.to_bytes() == GOLDEN
    assert (g.capacity, g.fpr, g.seed, g.num_bits, g.num_hashes) == (1000, f.fpr, SEED, 9664, 7)
    assert g.contains_many(golden_keys()) == [True] * 300
    probes = range(10_000, 12_000)
    assert g.contains_many(probes) == f.contains_many(probes)
    assert g.add("only in the copy") is True               # the copy owns its bits
    assert "only in the copy" not in f
    assert f.to_bytes() == GOLDEN


def test_from_bytes_reads_any_bytes_like_object():
    for wrap in (bytes, bytearray, memoryview):
        assert BloomFilter.from_bytes(wrap(GOLDEN)).to_bytes() == GOLDEN
    padded = memoryview(b"xx" + GOLDEN + b"yy")[2:-2]
    assert BloomFilter.from_bytes(padded).to_bytes() == GOLDEN
    for bad in ("text", None, 5, [1, 2]):
        with pytest.raises(TypeError, match=r"^RBF_E_TYPE: data must be a C-contiguous buffer, not "):
            BloomFilter.from_bytes(bad)


def test_corrupt_filter_error_is_a_value_error():
    assert issubclass(CorruptFilterError, ValueError)
    assert CorruptFilterError.__module__ == "rodmena_bloomfilter"
    assert CorruptFilterError.__name__ == "CorruptFilterError"
    assert rodmena_bloomfilter.CorruptFilterError is CorruptFilterError


@pytest.mark.parametrize("length", [0, 1, 8, 127, 128, 129, 135, 136, 1335, 1336, 1343])
def test_truncated_snapshots_are_rejected(length):
    reason = "shorter than a header" if length < 128 else "truncated or has extra bytes"
    with pytest.raises(CorruptFilterError, match=reason):
        BloomFilter.from_bytes(GOLDEN[:length])


@pytest.mark.parametrize("extra", [b"\0", b"\0" * 8, GOLDEN])
def test_extended_snapshots_are_rejected(extra):
    with pytest.raises(CorruptFilterError, match="truncated or has extra bytes"):
        BloomFilter.from_bytes(GOLDEN + extra)


def test_every_single_bit_flip_is_rejected():
    snapshot = BloomFilter(5, 0.5, seed=9).to_bytes()      # 128 + 8 + 8 bytes: small enough to flip every bit
    assert len(snapshot) == 144
    assert BloomFilter.from_bytes(snapshot).seed == 9      # control: untouched, it loads
    accepted = []
    for bit in range(len(snapshot) * 8):
        raw = bytearray(snapshot)
        raw[bit // 8] ^= 1 << (bit % 8)
        try:
            BloomFilter.from_bytes(raw)
            accepted.append(bit)
        except CorruptFilterError:
            pass
    assert accepted == []


def test_bit_flips_in_a_larger_payload_are_rejected():
    for bit in range(128 * 8, len(GOLDEN) * 8, 131):
        raw = bytearray(GOLDEN)
        raw[bit // 8] ^= 1 << (bit % 8)
        with pytest.raises(CorruptFilterError, match="payload checksum"):
            BloomFilter.from_bytes(raw)


SEALED_BAD_FIELDS = [
    (10, "<B", 0), (10, "<B", 9),                          # kind
    (11, "<B", 0), (11, "<B", 2),                          # scheme
    (12, "<B", 0), (12, "<B", 3),                          # file type
    (13, "<B", 6), (13, "<B", 8),                          # k that does not belong to the grid index
    (14, "<H", 31), (14, "<H", 961), (14, "<H", 230),      # grid index outside the table / wrong for the size
    (24, "<Q", 0), (24, "<Q", 2**40 + 1), (24, "<Q", 2024), (24, "<Q", 2**64 - 1),   # capacity
    (32, "<Q", 9600), (32, "<Q", 2**63),                   # units
    (40, "<Q", 1200), (40, "<Q", 2**62),                   # payload bytes
    (48, "<B", 1), (119, "<B", 128),                       # reserved bytes
]


@pytest.mark.parametrize("offset, fmt, value", SEALED_BAD_FIELDS)
def test_bad_fields_under_valid_checksums_are_rejected(offset, fmt, value):
    forged = sealed(GOLDEN, offset, fmt, value)
    with pytest.raises(CorruptFilterError, match="RBF_E_FIELD: header fields are inconsistent"):
        BloomFilter.from_bytes(forged)
    assert BloomFilter.from_bytes(sealed(GOLDEN)).to_bytes() == GOLDEN     # control: sealing itself is sound


def test_a_newer_format_version_is_reported_as_such_not_as_corruption():
    with pytest.raises(ValueError, match="RBF_E_VERSION: format version 2 is not supported") as caught:
        BloomFilter.from_bytes(sealed(GOLDEN, 8, "<H", 2))
    assert type(caught.value) is ValueError


def test_a_live_file_image_is_refused_by_from_bytes():
    with pytest.raises(ValueError, match="live filter file, not a snapshot") as caught:
        BloomFilter.from_bytes(sealed(GOLDEN, 12, "<B", 2))
    assert type(caught.value) is ValueError


@needs_hooks
def test_corrupt_input_never_reaches_the_allocator():
    _ext._t_sys_reset_stats()
    huge = bytearray(GOLDEN)
    struct.pack_into("<QQ", huge, 32, 2**40, 2**37)        # claims a 128 GiB payload (header checksum now stale)
    flipped = bytearray(GOLDEN)
    flipped[700] ^= 1
    for bad in (GOLDEN[:-1], GOLDEN + b"\0", bytes(huge), GOLDEN[:128], b"", bytes(flipped)):
        with pytest.raises(CorruptFilterError):
            BloomFilter.from_bytes(bad)
    assert _ext._t_sys_calls("alloc") == 0
    assert _ext._t_sys_max_alloc() == 0
    BloomFilter.from_bytes(GOLDEN)                         # control: a good snapshot allocates exactly its payload
    assert _ext._t_sys_calls("alloc") == 1
    assert _ext._t_sys_max_alloc() == 1208


@needs_hooks
def test_allocation_failure_while_loading_raises_memory_error():
    _ext._t_fault_arm("alloc", 1)
    try:
        with pytest.raises(MemoryError):
            BloomFilter.from_bytes(GOLDEN)
    finally:
        _ext._t_fault_disarm()
    assert BloomFilter.from_bytes(GOLDEN).to_bytes() == GOLDEN
