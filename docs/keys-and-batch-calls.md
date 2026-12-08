# Keys and batch calls

## What can be a key

A key is a `bytes`-like object, a `str` or an `int`, and any other object raises `TypeError`.

| You pass | What is hashed | Notes |
|---|---|---|
| `bytes`, `bytearray`, `memoryview`, `array` | the bytes | the buffer must be C-contiguous; items wider than a byte are read as their raw bytes |
| `str` | its UTF-8 encoding | `"abc"` and `b"abc"` are the same key |
| `int` from -2**63 to 2**63 - 1 | 8 bytes, little-endian | `True` is the key `1` |
| any larger `int` | its shortest signed little-endian form | |

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1000)
f.add("abc")
f.add(7)

assert b"abc" in f and bytearray(b"abc") in f     # a str and its UTF-8 bytes are one key
assert "7" not in f and b"\x07" not in f          # an int is never the same key as its text or a byte
assert 2**70 not in f and -1 not in f
```

Integers are kept apart from byte strings on purpose. A program that adds the number 7 and later
asks about the text "7" is asking about a different key, and the filter says so.

A `float`, `None`, a `tuple` or any other object is refused with `TypeError`. A `str` holding a
lone surrogate, which has no UTF-8 encoding, raises `UnicodeEncodeError`. To use a composite key,
join its parts into one `bytes` or `str` value yourself and put a separator between them that
cannot occur inside a part.

```pycon
>>> from rodmena_bloomfilter import BloomFilter
>>> f = BloomFilter(1000)
>>> f.add(1.5)
Traceback (most recent call last):
    ...
TypeError: RBF_E_TYPE: unsupported key type: float (use bytes-like, str or int)
>>> user, item = "u-1841", "sku-77"
>>> f.add(f"{user}\x00{item}")
True
>>> f"{user}\x00{item}" in f
True
```

## One key at a time

`add(key)` returns `True` when the key was definitely not in the filter before, and `False` when
it may have been. To test a key, write `key in filter`.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(100_000)
assert f.add("first") is True
assert f.add("first") is False          # already there
assert "first" in f and "second" not in f
```

A `False` from `add` usually means a repeat. Now and then a new key gets `False`
because other keys had already set all its bits. This makes `add` usable as a "have I seen this?"
test that records the key in the same call.

## Many keys in one call

`update(keys)` adds every key of an iterable and returns how many were definitely new.
`contains_many(keys)` tests every key and returns a list of `bool` in the same order. Both take
any iterable, including a generator. In the measurements `update` cost about 35 % less per key
than a Python loop around `add` ([Performance](performance.md)).

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(100_000)
assert f.update(["a", "b", "a"]) == 2               # the second "a" is not new
assert f.update(str(n) for n in range(1000)) == 1000
assert f.contains_many(["a", "999", "nope"]) == [True, True, False]
```

A single `str` or `bytes` is refused, because iterating it would add its characters one by one:

```pycon
>>> from rodmena_bloomfilter import BloomFilter
>>> BloomFilter(100).update("abc")
Traceback (most recent call last):
    ...
TypeError: RBF_E_TYPE: update() takes an iterable of keys, not one key (str); use a list
```

If a key in the middle is of the wrong type, or the iterable itself raises, the exception reaches
you and the keys before that point have been added.

## Keys in one buffer

When the keys already sit in memory side by side, the three `*_fixed` calls read them straight
from the buffer. No Python object is created per key, which makes these the fastest calls in the
library.

- `add_fixed(data, itemsize)` adds the keys and returns how many were definitely new.
- `contains_fixed(data, itemsize)` returns `bytes` with one byte per key: 1 for "may be present",
  0 for "not present".
- `count_fixed(data, itemsize)` returns how many of the keys may be present.

`data` is any contiguous buffer: `bytes`, `array.array`, a NumPy array, a memory-mapped file.
`itemsize` is the length of one key in bytes and must divide the length of the buffer.

```python
import array
from rodmena_bloomfilter import BloomFilter

ids = array.array("q", range(100_000))          # 100,000 int64 values in one block of memory
f = BloomFilter(100_000, 0.01)
added = f.add_fixed(ids, 8, domain="int")

assert added == 99_831                           # see the note on this number below
assert f.count_fixed(ids, 8, domain="int") == 100_000
assert 99_999 in f                               # the same key as the int 99999
assert f.contains_fixed(array.array("q", [5, 10**9]), 8, domain="int") == b"\x01\x00"
```

`domain` says what an item is. With `domain="int"` each item is a little-endian int64, the same
key as that Python `int`, and `itemsize` must be 8. With `domain="bytes"`, the default, each item
is a `bytes` key of `itemsize` bytes:

```python
from rodmena_bloomfilter import BloomFilter

digests = b"".join(n.to_bytes(4, "big") for n in range(1000))   # 1000 keys of 4 bytes each
f = BloomFilter(1000)
assert f.add_fixed(digests, 4) == 1000
assert (5).to_bytes(4, "big") in f
```

The number `add_fixed` and `update` return counts the keys that were definitely new. A new key
whose bits were already set by earlier keys is not counted, and a full filter therefore reports a
little under the true number: 99,831 for the 100,000 distinct integers above.

Mistakes in the arguments raise `ValueError`: a buffer whose length is not a multiple of
`itemsize`, an `itemsize` below 1, a `domain` other than `"bytes"` or `"int"`, or `domain="int"`
with an `itemsize` other than 8. Passing something that is not a buffer raises `TypeError`.

## Keys of different lengths in one buffer

Strings and other keys of different lengths can also be given in one call, in the layout Apache
Arrow uses for a column of strings. `data` holds the keys end to end and `offsets` says where each
one starts. Key `i` is `data[offsets[i]:offsets[i + 1]]`, and n keys therefore need n + 1 offsets.

- `add_var(offsets, data)` adds the keys and returns how many were definitely new.
- `contains_var(offsets, data)` returns `bytes` with one byte per key, 1 or 0.
- `count_var(offsets, data)` returns how many of the keys may be present.

```python
import struct
from rodmena_bloomfilter import BloomFilter

names = ["ada", "grace", "", "barbara"]
data = "".join(names).encode()                        # b"adagracebarbara"
offsets = struct.pack("<5I", 0, 3, 8, 8, 15)          # five offsets for four keys

f = BloomFilter(1000)
assert f.add_var(offsets, data) == 4
assert "grace" in f and "" in f                       # each is the same key as the str or bytes
assert f.contains_var(offsets, data) == b"\x01\x01\x01\x01"
assert f.count_var(struct.pack("<3I", 0, 3, 6), b"adaeve") == 1
```

The offsets are unsigned little-endian integers of 4 bytes each. Pass `offset_width=8` for offsets
of 8 bytes, which Arrow's `large_string` and `large_binary` columns have. Each key is hashed as a
`bytes` key, so a column of UTF-8 strings gives the keys that `add` gives for the same `str`
values. Two equal offsets are the empty key. The first offset need not be 0, which lets you pass
part of a column: the offsets of rows 100 to 200 and the whole of `data`.

Every offset is checked before the first key is added. Offsets that go backwards, that point past
the end of `data`, or whose buffer is not a whole number of integers raise `ValueError`, and the
filter is left as it was:

```pycon
>>> import struct
>>> from rodmena_bloomfilter import BloomFilter
>>> BloomFilter(100).add_var(struct.pack("<3I", 0, 5, 2), b"abcde")
Traceback (most recent call last):
    ...
ValueError: RBF_E_OFFSETS: offsets[2] is smaller than offsets[1]
```

Both buffers stay pinned for the length of the call and are released when it returns. If another
thread of yours rewrites the offsets while the call runs, the call stays inside `data`: it reads
each offset once and checks it again where it uses it.

## Which call to use

| You have | Use |
|---|---|
| one key now and then | `add`, `in` |
| a list, a set, a generator, rows from a database | `update`, `contains_many` |
| fixed-size keys in an array, a NumPy column or a binary file | `add_fixed`, `contains_fixed`, `count_fixed` |
| strings or byte strings as a column: offsets and one data buffer | `add_var`, `contains_var`, `count_var` |

A long batch call does not shut out the rest of your program. It pauses regularly to let other
threads run and to notice Ctrl-C, as described under
[Threads and processes](threads-and-processes.md).
