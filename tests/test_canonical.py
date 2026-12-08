"""The lake kernel's canonical hash bytes (SPEC 17 L3; contract section 4, "Logical types").

tests/fixtures/canonical_golden.json holds, for each of the 12 logical types, values, the bytes
hashed for them and the snapshots of a Classic and a Blocked filter that were given those bytes.
The pure-Python model wrote it (tools/gen_golden.py). Here the extension must give the same
snapshots through add, add_fixed and add_var, on every build, from the fixture alone.

KNOWN is typed by hand from the contract's table: it is what the fixture's `hashed` column is
checked against, so the fixture is not only compared with the code that wrote it.

The last tests are the local half of the contract's scenario I-5: a filter built for an INT32,
UINT32, DATE or FLOAT32 column answers when the column has been widened.
"""
import array
import json
import pathlib
import struct
import sys

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, FilterView

ROOT = pathlib.Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "tests" / "fixtures" / "canonical_golden.json").read_text())
TYPES = {entry["type"]: entry for entry in GOLDEN["types"]}
CLASSES = {"classic": BloomFilter, "blocked": BlockedBloomFilter}
CAPACITY, FPR, SEED = GOLDEN["filter"]["capacity"], GOLDEN["filter"]["fpr"], GOLDEN["filter"]["seed"]

# (type, stored bytes, bytes hashed), in hex, from the contract's table and its note on floats.
KNOWN = [
    ("BOOL", "00", "00"), ("BOOL", "01", "01"),
    ("INT32", "ffffffff", "ffffffffffffffff"),                    # -1, sign-extended
    ("INT32", "00000080", "00000080ffffffff"),                    # INT32_MIN
    ("INT32", "ffffff7f", "ffffff7f00000000"),                    # INT32_MAX
    ("INT64", "0000000000000080", "0000000000000080"),            # INT64_MIN
    ("INT64", "00000080ffffffff", "00000080ffffffff"),            # INT32_MIN as an INT64: the same 8 bytes
    ("UINT32", "ffffffff", "ffffffff00000000"),                   # zero-extended
    ("UINT32", "00000080", "0000008000000000"),
    ("UINT64", "ffffffffffffffff", "ffffffffffffffff"),           # UINT64_MAX
    ("FLOAT32", "0000c03f", "000000000000f83f"),                  # 1.5f is 1.5
    ("FLOAT32", "00000080", "0000000000000000"),                  # -0.0f
    ("FLOAT32", "0000807f", "000000000000f07f"),                  # +inf
    ("FLOAT32", "000080ff", "000000000000f0ff"),                  # -inf
    ("FLOAT32", "0000c07f", "000000000000f87f"),                  # a quiet NaN
    ("FLOAT32", "0100807f", "000000000000f87f"),                  # a signalling NaN
    ("FLOAT32", "4523c1ff", "000000000000f87f"),                  # a negative NaN with a payload
    ("FLOAT32", "cdcccc3d", "000000a09999b93f"),                  # 0.1f widened exactly: not the float64 0.1
    ("FLOAT64", "9a9999999999b93f", "9a9999999999b93f"),          # the float64 0.1
    ("FLOAT64", "0000000000000080", "0000000000000000"),          # -0.0
    ("FLOAT64", "000000000000f07f", "000000000000f07f"),
    ("FLOAT64", "000000000000f0ff", "000000000000f0ff"),
    ("FLOAT64", "000000000000f87f", "000000000000f87f"),
    ("FLOAT64", "010000000000f07f", "000000000000f87f"),          # a signalling NaN
    ("FLOAT64", "010000000000f8ff", "000000000000f87f"),          # a negative NaN
    ("DECIMAL", "ffffffffffffffff", "ffffffffffffffff"),          # unscaled -1
    ("DATE", "ffffffff", "ffffffffffffffff"), ("DATE", "204e0000", "204e000000000000"),
    ("TIMESTAMP_MICROS", "00401e18240a0600", "00401e18240a0600"),   # 1,700,000,000,000,000 = 0x60A24181E4000
    ("STRING", "", ""), ("STRING", "c3a9", "c3a9"), ("STRING", "f09f9880", "f09f9880"),
    ("BINARY", "", ""), ("BINARY", "ff", "ff"),
]


def hashed(name):
    return [bytes.fromhex(value["hashed"]) for value in TYPES[name]["values"]]


def column(values):
    """Arrow's layout for add_var: n + 1 offsets of 4 bytes and the keys end to end."""
    ends = [0]
    for value in values:
        ends.append(ends[-1] + len(value))
    return struct.pack(f"<{len(ends)}I", *ends), b"".join(values)


def test_the_fixture_has_the_twelve_types_and_the_values_the_contract_names():
    assert [(entry["code"], entry["type"]) for entry in GOLDEN["types"]] == list(enumerate(
        ["BOOL", "INT32", "INT64", "UINT32", "UINT64", "FLOAT32", "FLOAT64", "DECIMAL", "DATE", "TIMESTAMP_MICROS",
         "STRING", "BINARY"], start=1))
    assert (CAPACITY, FPR, SEED) == (64, 0.01, 0x1122334455667788)
    stored = {name: {value["stored"] for value in entry["values"]} for name, entry in TYPES.items()}
    assert {"00000080"} <= stored["INT32"] and {"ffffffffffffffff"} <= stored["UINT64"]      # INT32_MIN, UINT64_MAX
    for floats, zero, infinities in (("FLOAT32", "00000080", {"0000807f", "000080ff"}),
                                     ("FLOAT64", "0000000000000080", {"000000000000f07f", "000000000000f0ff"})):
        assert zero in stored[floats] and infinities <= stored[floats]
        nans = [v["stored"] for v in TYPES[floats]["values"] if v["hashed"] == "000000000000f87f"]
        assert len(set(nans)) == 3
    assert "" in stored["STRING"] and any(not s.isascii() for s in
                                          (bytes.fromhex(h).decode("utf-8") for h in stored["STRING"]))
    assert sum(len(entry["values"]) for entry in GOLDEN["types"]) == 88
    widths = {name: {len(v["hashed"]) // 2 for v in entry["values"]} for name, entry in TYPES.items()}
    assert {name: entry["hashed_width"] for name, entry in TYPES.items()} == {
        name: (None if name in ("STRING", "BINARY") else next(iter(widths[name]))) for name in TYPES}
    assert widths["BOOL"] == {1} and all(widths[name] == {8} for name in TYPES if TYPES[name]["hashed_width"] == 8)


def test_the_bytes_hashed_are_those_of_the_contract_typed_here_by_hand():
    found = {(name, value["stored"]): value["hashed"] for name, entry in TYPES.items() for value in entry["values"]}
    assert {(name, stored): found.get((name, stored)) for name, stored, _ in KNOWN} == {
        (name, stored): expected for name, stored, expected in KNOWN}
    assert len(KNOWN) == 34 and {name for name, _, _ in KNOWN} == set(TYPES)


@pytest.mark.parametrize("kind", list(CLASSES))
@pytest.mark.parametrize("name", list(TYPES))
def test_the_bytes_of_a_type_give_the_fixtures_snapshot_through_every_way_in(name, kind):
    keys, expected = hashed(name), bytes.fromhex(TYPES[name][kind])
    one_by_one = CLASSES[kind](CAPACITY, FPR, seed=SEED)
    for key in keys:
        one_by_one.add(key)
    assert one_by_one.to_bytes() == expected
    by_update = CLASSES[kind](CAPACITY, FPR, seed=SEED)
    by_update.update(keys)
    assert by_update.to_bytes() == expected
    by_var = CLASSES[kind](CAPACITY, FPR, seed=SEED)
    by_var.add_var(*column(keys))
    assert by_var.to_bytes() == expected
    width = TYPES[name]["hashed_width"]
    if width is not None:
        by_fixed = CLASSES[kind](CAPACITY, FPR, seed=SEED)
        by_fixed.add_fixed(b"".join(keys), width)
        assert by_fixed.to_bytes() == expected
        assert by_fixed.count_fixed(b"".join(keys), width) == len(keys)
    view = FilterView(expected)
    assert view.contains_many(keys) == [True] * len(keys) and view.count_var(*column(keys)) == len(keys)
    assert CLASSES[kind](CAPACITY, FPR, seed=SEED).to_bytes() != expected       # an empty filter is not it


@pytest.mark.parametrize("kind", list(CLASSES))
def test_an_integer_given_as_a_python_int_is_another_key_than_its_eight_bytes(kind):
    """The contract hashes bytes. add(5) hashes the integer 5 in a domain of its own (SPEC 1 K2), so a
    kernel column goes in as bytes: add_fixed(..., 8) with the default domain, never domain='int'."""
    values = [struct.unpack("<q", key)[0] for key in hashed("INT64")]
    as_ints = CLASSES[kind](CAPACITY, FPR, seed=SEED)
    as_ints.update(values)
    assert as_ints.to_bytes() != bytes.fromhex(TYPES["INT64"][kind])
    in_the_int_domain = CLASSES[kind](CAPACITY, FPR, seed=SEED)
    in_the_int_domain.add_fixed(b"".join(hashed("INT64")), 8, domain="int")
    assert in_the_int_domain.to_bytes() == as_ints.to_bytes()


WIDENED = {"INT32": ("<i", "q"), "DATE": ("<i", "q"), "UINT32": ("<I", "Q")}


@pytest.mark.parametrize("kind", list(CLASSES))
@pytest.mark.parametrize("name", list(WIDENED))
def test_a_filter_built_for_a_four_byte_column_answers_once_the_column_is_eight_bytes_wide(name, kind):
    narrow_format, wide_code = WIDENED[name]
    stored = [bytes.fromhex(value["stored"]) for value in TYPES[name]["values"]]
    old = FilterView(bytes.fromhex(TYPES[name][kind]))               # written while the column was 4 bytes wide
    wide = array.array(wide_code, [struct.unpack(narrow_format, s)[0] for s in stored])   # the widened column
    if sys.byteorder == "big":
        wide.byteswap()
    assert old.count_fixed(wide, 8) == len(stored) and bytes(old.contains_fixed(wide, 8)) == b"\1" * len(stored)
    # The 4 stored bytes are not what was hashed: a filter that hashed them would find all of these.
    assert old.count_fixed(b"".join(stored), 4) < len(stored) // 2


@pytest.mark.parametrize("kind", list(CLASSES))
def test_a_filter_built_for_a_float32_column_answers_the_same_values_as_float64(kind):
    old = FilterView(bytes.fromhex(TYPES["FLOAT32"][kind]))
    stored = [bytes.fromhex(value["stored"]) for value in TYPES["FLOAT32"]["values"]]
    widened = [struct.unpack("<f", s)[0] for s in stored]             # float32 to float64 is exact
    finite = [value for value in widened if value == value and value != 0.0]
    assert len(finite) == 7
    assert old.count_fixed(struct.pack(f"<{len(finite)}d", *finite), 8) == len(finite)
    assert old.count_fixed(struct.pack("<d", 0.0), 8) == 1            # +0.0 and -0.0 went in as +0.0
    assert old.count_fixed(bytes.fromhex("000000000000f87f"), 8) == 1    # every NaN went in as this one
    # and what was not normalised is not there: -0.0 as it is stored, a NaN with its own payload, 0.1 as a float64
    assert old.count_fixed(struct.pack("<d", -0.0) + bytes.fromhex("010000000000f07f") + struct.pack("<d", 0.1), 8) == 0


def test_the_model_writes_the_fixture_and_the_encoder_refuses_what_is_no_value():
    pytest.importorskip("xxhash", reason="NOT RUN: the reference model needs the PyPI xxhash package")
    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
    import gen_golden
    from reference import canonical
    assert gen_golden.render_canonical() == (ROOT / "tests" / "fixtures" / "canonical_golden.json").read_text()
    assert [canonical.canonical_bytes(name, bytes.fromhex(stored)).hex() for name, stored, _ in KNOWN] == [
        expected for _, _, expected in KNOWN]
    for name, stored in (("BOOL", b"\2"), ("INT32", b"\0" * 8), ("FLOAT64", b"\0" * 4), ("DATE", b"")):
        with pytest.raises(ValueError, match=r"^(BOOL is 00 or 01|\w+ is stored in \d byte)"):
            canonical.canonical_bytes(name, stored)
    with pytest.raises(UnicodeDecodeError):
        canonical.canonical_bytes("STRING", b"\xff")
