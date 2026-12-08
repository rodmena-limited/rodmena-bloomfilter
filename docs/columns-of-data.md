# Columns of data

A filter per data file, or per group of rows, lets a reader skip the files that cannot hold the
value it is looking for. This page says which bytes to hash for a value of each column type. It
then shows how to give a whole column in one call and how to answer from stored filters without
loading them. The calls used here are new in 1.1.0.

## Agree on the bytes

A filter written by one program and read by another works only if both hash the same bytes for
the same value. Decide those bytes once for each column type and give them to the filter as
`bytes` keys. The library is tested against the convention below, which widens every number to 8
bytes. A filter built while a column was 32 bits wide then still answers after the column has
been widened to 64 bits.

| Column type | Bytes to hash |
|---|---|
| boolean | 1 byte, `00` or `01` |
| int32, date in days | 8 bytes: the value as an int64, little-endian |
| int64, timestamp in microseconds, unscaled decimal | its 8 bytes, little-endian |
| uint32 | 8 bytes: the value as a uint64, little-endian |
| uint64 | its 8 bytes, little-endian |
| float32 | the 8 bytes of the same value as a float64, normalised |
| float64 | its 8 bytes, little-endian, normalised |
| string | its UTF-8 bytes |
| binary | the bytes |

Normalised means that -0.0 is hashed as +0.0 and every NaN as the one NaN `0x7FF8000000000000`.
Without that, two values a query treats as equal would be two keys.

## Numbers

Widen the column to 8 bytes per value and pass the buffer to `add_fixed` with `itemsize` 8.

```python
import array
import struct

from rodmena_bloomfilter import BloomFilter

days = array.array("i", [19_000, -1, 2_000_000_000])        # an int32 column
f = BloomFilter(1000, 0.01)
assert f.add_fixed(array.array("q", days), 8) == 3           # widened to int64, 8 bytes a value

# Later the column is stored as int64. The old filter answers for it unchanged.
wider = array.array("q", [19_000, -1, 2_000_000_000, 5])
assert f.contains_fixed(wider, 8) == b"\x01\x01\x01\x00"
assert struct.pack("<q", -1) in f                            # one value, as the same 8 bytes
assert -1 not in f                                           # the int -1 is another key
```

Leave `domain` at its default here. `domain="int"` and `add(-1)` hash the Python integer, which
the library keeps apart from every byte string ([Keys and batch calls](keys-and-batch-calls.md)).
Both ways are correct inside one program. Between programs, bytes are the convention that another
implementation can follow without knowing this library.

For floats, normalise before you pack:

```python
import math
import struct

from rodmena_bloomfilter import BloomFilter

def float_key(value):
    if math.isnan(value):
        return bytes.fromhex("000000000000f87f")             # every NaN is this one
    return struct.pack("<d", value + 0.0)                    # -0.0 + 0.0 is +0.0

assert float_key(-0.0) == float_key(0.0) == bytes(8)
assert float_key(float("nan")) == float_key(-float("nan"))

f = BloomFilter(1000, 0.01)
f.update(float_key(v) for v in (1.5, -0.0, float("nan"), float("inf")))
assert float_key(0.0) in f and float_key(1.5) in f and float_key(2.5) not in f
```

A float32 value becomes a float64 exactly, so `float_key` serves both widths. Note that the
float32 nearest to 0.1 is not the float64 nearest to 0.1: they are two values and two keys.

## Strings and binary values

A column of strings is already one buffer of UTF-8 bytes and one buffer of offsets in Apache
Arrow and in most column formats. `add_var`, `contains_var` and `count_var` take the two buffers
as they are ([Keys and batch calls](keys-and-batch-calls.md)).

```python
import struct

from rodmena_bloomfilter import BloomFilter

data = "parisoslo".encode() + "zürich".encode()
offsets = struct.pack("<4I", 0, 5, 9, 16)                    # "paris", "oslo", "zürich"

f = BloomFilter(1000, 0.01)
assert f.add_var(offsets, data) == 3
assert "zürich" in f and b"oslo" in f
```

## Answering from stored filters

A reader that holds many stored filters, one per file, usually asks each a few questions and moves
on. `FilterView` answers from the stored bytes in place, without copying the bits
([Saving and sharing](saving-and-sharing.md)). Its `kind` says which class wrote the snapshot, so
one reader serves filters of every class.

```python
import array

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, FilterView

stored = {}                                                  # file name -> snapshot bytes
for name, cls, values in (("a.dat", BloomFilter, range(0, 1000)),
                          ("b.dat", BlockedBloomFilter, range(5000, 6000))):
    f = cls(1000, 0.01)
    f.add_fixed(array.array("q", values), 8)
    stored[name] = f.to_bytes()

wanted = array.array("q", [5500])
may_hold = [name for name, snapshot in stored.items() if FilterView(snapshot).count_fixed(wanted, 8)]
assert may_hold == ["b.dat"]
assert [FilterView(snapshot).kind for snapshot in stored.values()] == ["classic", "blocked"]
```

`rodmena_bloomfilter.WIRE_VERSION` is the format version this release writes. It is 1, and it is
the two bytes at offset 8 of every snapshot.

```python
import rodmena_bloomfilter
from rodmena_bloomfilter import BloomFilter

snapshot = BloomFilter(100).to_bytes()
assert rodmena_bloomfilter.WIRE_VERSION == 1 == int.from_bytes(snapshot[8:10], "little")
```

## Checking another implementation

The source repository holds what a second implementation needs to check itself against this one.

- `tests/fixtures/canonical_golden.json` lists, for 12 column types, 88 values with the bytes
  hashed for each, and the snapshots of a `BloomFilter` and a `BlockedBloomFilter` that were given
  those bytes. The values include -0.0, three NaNs, both infinities, the smallest int32 and the
  largest uint64, the empty string and strings outside ASCII.
- `tests/reference/` is a model of the hashing, the layouts and the snapshot format in plain
  Python. It needs the `xxhash` package and nothing of this library.

The library's own tests build each fixture snapshot through `add`, `update`, `add_fixed` and
`add_var` and compare the bytes. They also compare the library with the model over 12,000 random
cases on every run.
