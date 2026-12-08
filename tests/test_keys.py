"""Key canonicalisation and hashing in the binding (SPEC 3.1, C12), against the reference model.

These go through test hooks, which exist only in a dev build; the public API
that exercises the same code in release wheels arrives with the first filter.
"""
import array
import pathlib
import sys

import pytest

from rodmena_bloomfilter import BufferContractError, _ext

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

pytestmark = pytest.mark.skipif(not _ext.build_info()["testing"],
                                reason="NOT RUN: needs a dev build with test hooks (a release wheel has none)")

DOMAIN_BYTES = 0

CASES = [
    (b"abc", 0, b"abc"),
    ("abc", 0, b"abc"),
    ("", 0, b""),
    (b"", 0, b""),
    ("é", 0, b"\xc3\xa9"),                       # 1-byte storage, not ASCII
    ("€", 0, b"\xe2\x82\xac"),                   # 2-byte storage
    ("\U0001f600", 0, b"\xf0\x9f\x98\x80"),           # 4-byte storage
    ("aé€\U0001f600z", 0, b"a\xc3\xa9\xe2\x82\xac\xf0\x9f\x98\x80z"),
    ("퟿", 0, b"\xed\x9f\xbf\xee\x80\x80"),  # the code points either side of the surrogates
    (bytearray(b"xy"), 0, b"xy"),
    (memoryview(b"xyz")[1:], 0, b"yz"),
    (array.array("B", [1, 2, 255]), 0, b"\x01\x02\xff"),
    (array.array("b", [-1, 2]), 0, b"\xff\x02"),
    (memoryview(b"abcdef").cast("B", (2, 3)), 0, b"abcdef"),
    (0, 1, bytes(8)),
    (1, 1, b"\x01" + bytes(7)),
    (True, 1, b"\x01" + bytes(7)),
    (False, 1, bytes(8)),
    (-1, 1, b"\xff" * 8),
    (258, 1, b"\x02\x01" + bytes(6)),
    (2**63 - 1, 1, b"\xff" * 7 + b"\x7f"),
    (-2**63, 1, bytes(7) + b"\x80"),
    (2**63, 2, bytes(7) + b"\x80\x00"),
    (-2**63 - 1, 2, b"\xff" * 7 + b"\x7f\xff"),
    (2**64 - 1, 2, b"\xff" * 8 + b"\x00"),
    (2**71 - 1, 2, b"\xff" * 8 + b"\x7f"),
    (2**71, 2, bytes(8) + b"\x80\x00"),
    (-2**71, 2, bytes(8) + b"\x80"),
    (-2**71 - 1, 2, b"\xff" * 8 + b"\x7f\xff"),
    (2**200, 2, bytes(25) + b"\x01"),
]


@pytest.mark.parametrize("key,domain,data", CASES, ids=[repr(c[0])[:40] for c in CASES])
def test_canonical_form_of_each_key_kind(key, domain, data):
    assert _ext._t_canonical(key) == (domain, data)


class MyInt(int):
    def to_bytes(self, *a, **k):
        return b"hijacked"

    def bit_length(self):
        return 1

    def __invert__(self):
        return 0


class MyStr(str):
    def encode(self, *a, **k):
        return b"hijacked"


class MyBytes(bytes):
    pass


def test_subclasses_are_keyed_by_their_value_not_their_overrides():
    assert _ext._t_canonical(MyInt(5)) == (1, b"\x05" + bytes(7))
    assert _ext._t_canonical(MyInt(2**70)) == _ext._t_canonical(2**70) == (2, bytes(8) + b"\x40")
    assert _ext._t_canonical(MyInt(-2**70)) == _ext._t_canonical(-2**70) == (2, bytes(8) + b"\xc0")
    assert _ext._t_canonical(MyStr("hé")) == (0, b"h\xc3\xa9")
    assert _ext._t_canonical(MyBytes(b"sub")) == (0, b"sub")


@pytest.mark.parametrize("n_chars", [0, 1, 255, 256, 257, 511, 512, 513, 170, 171, 172, 127, 128, 129, 5000])
@pytest.mark.parametrize("char", ["a", "é", "€", "\U0001f600"])
def test_strings_of_every_width_encode_like_utf8_across_the_stack_buffer_edge(char, n_chars):
    s = char * n_chars
    assert _ext._t_canonical(s) == (0, s.encode("utf-8"))
    mixed = "x" + s + "ÿ"
    assert _ext._t_canonical(mixed) == (0, mixed.encode("utf-8"))


@pytest.mark.parametrize("key", [1.5, None, (1, 2), [b"a"], object(), {1}, 1j])
def test_unsupported_key_types_raise_type_error(key):
    with pytest.raises(TypeError, match="RBF_E_TYPE: unsupported key type"):
        _ext._t_canonical(key)
    with pytest.raises(TypeError, match="RBF_E_TYPE: unsupported key type"):
        _ext._t_hash_key(key)


def test_a_buffer_of_wider_items_is_the_key_of_its_raw_bytes():
    for typed in (array.array("H", [1, 2]), array.array("d", [1.0, -0.0]), memoryview(b"abcdefgh").cast("I"),
                  array.array("q", [-1]), array.array("i")):
        raw = bytes(memoryview(typed).cast("B"))
        assert len(raw) == len(typed) * memoryview(typed).itemsize
        assert _ext._t_canonical(typed) == (DOMAIN_BYTES, raw)
        assert _ext._t_hash_key(typed, 7) == _ext._t_hash_key(raw, 7)


def test_a_buffer_that_is_not_contiguous_is_refused_as_a_buffer_and_as_a_type_error():
    for bad in (memoryview(b"abcdef")[::2], memoryview(b"abcdefgh").cast("I")[::-1]):
        with pytest.raises(BufferContractError, match=r"^RBF_E_BUFFER: buffer keys must be C-contiguous$") as caught:
            _ext._t_canonical(bad)
        assert isinstance(caught.value, TypeError) and isinstance(caught.value, BufferError)
        assert caught.value.status == "RBF_E_BUFFER"


@pytest.mark.parametrize("s,start", [("\ud800", 0), ("ab\udfffcd", 2), ("€" * 300 + "\udc00", 300),
                                     ("\U0001f600\ud83d", 1), ("x" * 600 + "\ud800" + "y", 600)])
def test_lone_surrogate_raises_unicode_encode_error_at_its_position(s, start):
    with pytest.raises(UnicodeEncodeError) as info:
        _ext._t_canonical(s)
    e = info.value
    assert (e.encoding, e.start, e.end, e.reason, e.object) == ("utf-8", start, start + 1, "surrogates not allowed", s)
    with pytest.raises(UnicodeEncodeError):
        _ext._t_hash_key(s)


def test_a_buffer_error_from_the_exporter_becomes_type_error():
    if sys.version_info < (3, 12):
        pytest.skip("NOT RUN: a Python-level __buffer__ needs 3.12")

    class Refuses:
        def __buffer__(self, flags):
            raise BufferError("no")

    with pytest.raises(TypeError, match=r"^RBF_E_BUFFER: buffer keys must be C-contiguous$"):
        _ext._t_canonical(Refuses())


def test_buffer_is_released_after_the_key_is_read():
    b = bytearray(b"abc")
    assert _ext._t_canonical(b) == (0, b"abc")
    assert _ext._t_hash_key(b) == _ext._t_hash_key(b"abc")
    b.extend(b"d")                                   # would raise BufferError if an export were still held
    assert _ext._t_canonical(b) == (0, b"abcd")


def test_hash_key_is_xxh3_128_xor_tags_for_each_domain():
    # XXH3-128 of the empty input, seed 0: low 6001C324468D497F, high 99AA06D3014798D8 (C test: same literals).
    assert _ext._t_hash_key(b"") == (0x84C7A12927F317AD, 0x891E39529C44D3DA)
    assert _ext._t_hash_key("") == (0x84C7A12927F317AD, 0x891E39529C44D3DA)
    assert _ext._t_hash_key(b"", 0) == _ext._t_hash_key(b"")
    assert _ext._t_hash_key(b"", 1) != _ext._t_hash_key(b"", 0)
    assert _ext._t_hash_key(b"", 2**64 - 1) != _ext._t_hash_key(b"", 0)


def test_int_and_its_byte_twin_differ_by_exactly_the_tag_difference():
    for n in (0, 1, -1, 2**62, -2**63):
        h1i, h2i = _ext._t_hash_key(n, 7)
        h1b, h2b = _ext._t_hash_key(n.to_bytes(8, "little", signed=True), 7)
        assert h1i ^ h1b == 0xD0BBFD3DE305DFC0 ^ 0xE4C6620D617E5ED2
        assert h2i ^ h2b == 0xF2114CBCE335062B ^ 0x10B43F819D034B02
    big = 2**64 + 3
    h1g, h2g = _ext._t_hash_key(big, 7)
    h1b, h2b = _ext._t_hash_key(big.to_bytes(9, "little", signed=True), 7)
    assert h1g ^ h1b == 0x50C1A8C3B447FAB3 ^ 0xE4C6620D617E5ED2
    assert h2g ^ h2b == 0x81B0E410A8381C76 ^ 0x10B43F819D034B02


def test_equal_keys_of_different_python_types_hash_equal_and_unequal_ones_do_not():
    same = [_ext._t_hash_key(k, 3) for k in ("abc", b"abc", bytearray(b"abc"), memoryview(b"abc"), MyStr("abc"))]
    assert len(set(same)) == 1
    assert _ext._t_hash_key(True, 3) == _ext._t_hash_key(1, 3) == _ext._t_hash_key(MyInt(1), 3)
    distinct = [_ext._t_hash_key(k, 3) for k in (1, "1", b"\x01", 2**64, -1, "", 0)]
    assert len(set(distinct)) == 7


def test_scratch_allocation_failure_raises_memory_error_and_recovers():
    long_non_ascii = "€" * 400                 # 1200 bytes: does not fit the 512-byte stack buffer
    short_non_ascii = "€" * 100                # 300 bytes: fits, never allocates
    _ext._t_fault_arm("scratch", 1)
    try:
        with pytest.raises(MemoryError):
            _ext._t_canonical(long_non_ascii)
        _ext._t_fault_arm("scratch", 1)
        with pytest.raises(MemoryError):
            _ext._t_hash_key(long_non_ascii)
        _ext._t_fault_arm("scratch", 1)
        assert _ext._t_canonical(short_non_ascii) == (0, short_non_ascii.encode())
        assert _ext._t_canonical("a" * 5000) == (0, b"a" * 5000)      # ASCII is read in place
    finally:
        _ext._t_fault_disarm()
    assert _ext._t_canonical(long_non_ascii) == (0, long_non_ascii.encode())


def test_fault_hook_rejects_an_unknown_call_name():
    with pytest.raises(ValueError, match="unknown fault point 'nonsense'"):
        _ext._t_fault_arm("nonsense", 1)


@pytest.mark.parametrize("char,encoded", [
    ("\x7f", b"\x7f"), ("\x80", b"\xc2\x80"),                          # 1 | 2 bytes
    ("߿", b"\xdf\xbf"), ("ࠀ", b"\xe0\xa0\x80"),              # 2 | 3 bytes
    ("￿", b"\xef\xbf\xbf"), ("\U00010000", b"\xf0\x90\x80\x80"),  # 3 | 4 bytes
    ("\U0010ffff", b"\xf4\x8f\xbf\xbf"),                               # the last code point
])
def test_utf8_length_boundaries_encode_exactly(char, encoded):
    assert _ext._t_canonical(char) == (0, encoded)
    assert _ext._t_canonical("a" + char + "b") == (0, b"a" + encoded + b"b")
