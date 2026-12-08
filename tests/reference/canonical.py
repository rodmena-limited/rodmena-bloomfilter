"""The bytes a Bloom filter hashes for a value of each logical type of the lake kernel's contract
(spec/COMMON-CONTRACT.md v1.0, section 4 "Logical types"), in pure Python.

Written from the contract's table and kept naive. The library has no such function: a caller hands
it these bytes as a bytes key (`add`, `add_fixed(..., 8)`, `add_var`). The fixture
tests/fixtures/canonical_golden.json is written from here by tools/gen_golden.py.

  code  type               stored value            bytes hashed
     1  BOOL               1 bit                   1 byte, 00 or 01
     2  INT32              4 B signed              8 B, sign-extended
     3  INT64              8 B signed              8 B
     4  UINT32             4 B unsigned            8 B, zero-extended
     5  UINT64             8 B unsigned            8 B
     6  FLOAT32            4 B IEEE                8 B of the float64 value, normalised
     7  FLOAT64            8 B IEEE                8 B, normalised
     8  DECIMAL(p <= 18)   8 B unscaled signed     8 B unscaled
     9  DATE               4 B signed (days)       8 B, sign-extended
    10  TIMESTAMP_MICROS   8 B signed              8 B
    11  STRING             UTF-8                   the UTF-8 bytes
    12  BINARY             bytes                   the bytes

Integers and floats are little-endian (section 1). Normalised: -0.0 becomes +0.0 and every NaN
becomes 0x7FF8000000000000.
"""
import math
import struct

TYPES = {1: "BOOL", 2: "INT32", 3: "INT64", 4: "UINT32", 5: "UINT64", 6: "FLOAT32", 7: "FLOAT64", 8: "DECIMAL",
         9: "DATE", 10: "TIMESTAMP_MICROS", 11: "STRING", 12: "BINARY"}
CODES = {name: code for code, name in TYPES.items()}
STORED_WIDTH = {"BOOL": 1, "INT32": 4, "INT64": 8, "UINT32": 4, "UINT64": 8, "FLOAT32": 4, "FLOAT64": 8,
                "DECIMAL": 8, "DATE": 4, "TIMESTAMP_MICROS": 8, "STRING": None, "BINARY": None}
HASHED_WIDTH = {"BOOL": 1, "STRING": None, "BINARY": None}        # every other type: 8
CANONICAL_NAN = 0x7FF8000000000000


def hashed_width(name):
    """How many bytes are hashed for a value of this type; None if it varies."""
    return HASHED_WIDTH.get(name, 8)


def normalised(value):
    """The 8 bytes hashed for a float64."""
    if math.isnan(value):
        return CANONICAL_NAN.to_bytes(8, "little")
    if value == 0.0:
        return bytes(8)                                    # -0.0 as +0.0
    return struct.pack("<d", value)


def canonical_bytes(name, stored):
    """The bytes hashed for a value given as its stored bytes (BOOL: one byte, 00 or 01)."""
    stored = bytes(stored)
    width = STORED_WIDTH[name]
    if width is not None and len(stored) != width:
        raise ValueError(f"{name} is stored in {width} byte(s), not {len(stored)}")
    if name == "BOOL":
        if stored not in (b"\x00", b"\x01"):
            raise ValueError("BOOL is 00 or 01")
        return stored
    if name in ("INT32", "DATE"):
        return int.from_bytes(stored, "little", signed=True).to_bytes(8, "little", signed=True)
    if name == "UINT32":
        return int.from_bytes(stored, "little").to_bytes(8, "little")
    if name == "FLOAT32":
        return normalised(struct.unpack("<f", stored)[0])  # float32 to float64 is exact
    if name == "FLOAT64":
        return normalised(struct.unpack("<d", stored)[0])
    if name == "STRING":
        stored.decode("utf-8")                             # not UTF-8: UnicodeDecodeError
    return stored                                          # INT64, UINT64, DECIMAL, TIMESTAMP_MICROS, STRING, BINARY
