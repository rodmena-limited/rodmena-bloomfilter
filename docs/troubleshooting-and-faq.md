# Troubleshooting and FAQ

The first half of this page lists the error messages the library produces and says what each
one means and what to do about it. The second half answers questions that come up often.

## Error messages

### When creating a filter

| Message | Meaning | What to do |
|---|---|---|
| `ValueError: RBF_E_CAPACITY: capacity must be between 1 and 2**40` | the capacity is zero, negative or too large | pass the number of keys you expect, at least 1 |
| `TypeError: RBF_E_TYPE: capacity must be an int, not float` | the capacity is not a whole number | convert it: `int(n)` |
| `ValueError: RBF_E_FPR: fpr must be between 2**-30 and 0.5` | the rate is outside the supported range | choose a rate such as `0.01` or `0.001` |
| `ValueError: RBF_E_FPR: fpr must be between 2**-30 and 2**-4` | a blocked filter was asked for a rate above 0.0625 | lower the rate, or use `BloomFilter` |
| `TypeError: RBF_E_TYPE: fpr must be a float, not int` | the rate was given as an integer | write `0.01`, not a whole number |
| `ValueError: RBF_E_ARG: seed must be between 0 and 2**64 - 1` | the seed is negative or too large | use a non-negative 64-bit integer |
| `TypeError: RBF_E_TYPE: concurrent must be a bool, not int` | `concurrent` was given `1` or `0` | pass `True` or `False` |
| `ValueError: RBF_E_ARG: kind must be 'classic' or 'blocked'` | unknown stage kind for a scalable filter | use one of the two |
| `MemoryError` | the bit array does not fit in memory | lower the capacity, raise the rate, or use a file-backed filter |

### When adding or testing keys

| Message | Meaning | What to do |
|---|---|---|
| `TypeError: RBF_E_TYPE: unsupported key type: float (use bytes-like, str or int)` | the key is not `bytes`, `str` or `int` | convert the key, for example with `str(key)` |
| `BufferContractError: RBF_E_BUFFER: buffer keys must be C-contiguous` | the key is a buffer whose bytes are not next to each other, such as a `memoryview` sliced with a step | pass `bytes(buffer)` |
| `UnicodeEncodeError` | a `str` key contains a lone surrogate | clean the text, or encode it yourself and pass `bytes` |
| `TypeError: RBF_E_TYPE: update() takes an iterable of keys, not one key (str); use a list` | a single string was passed to `update` or `contains_many` | wrap it: `f.update([key])`, or call `f.add(key)` |
| `ValueError: RBF_E_ARG: data length 4000 is not a multiple of itemsize 3` | the buffer does not hold a whole number of items | check `itemsize` |
| `ValueError: RBF_E_ARG: domain 'int' needs itemsize 8` | `domain="int"` reads 8-byte integers only | pass `itemsize=8`, or use `domain="bytes"` |
| `ValueError: RBF_E_OFFSETS: offsets[2] is smaller than offsets[1]` | the offsets given to a `*_var` call go backwards at that place | n keys need n + 1 offsets that never decrease; nothing was added |
| `ValueError: RBF_E_OFFSETS: offsets[1] is past the end of data (5 bytes)` | an offset points beyond the data buffer | pass the buffer the offsets were made for |
| `ValueError: RBF_E_OFFSETS: offsets length 7 is not a multiple of offset_width 4` | the offsets buffer does not hold whole integers | pass `offset_width=8` for 8-byte offsets, or check the buffer |
| `OverflowError` from a scalable filter | it has reached 40 stages, or the next stage would be too large | start a new filter with a larger `initial_capacity` |

### When using a filter that is closed, read-only or shared

| Message | Meaning | What to do |
|---|---|---|
| `FilterStateError: RBF_E_CLOSED: filter is closed` | `close()` was called on this object | create or open a filter again |
| `ReadOnlyError: RBF_E_READONLY: filter is read-only` | a change was attempted on a filter opened with `readonly=True` | open it without `readonly=True` in the process that writes |
| `LockedError: another writer has the filter open` | another process or object holds the file for writing | close the other writer, open with `readonly=True`, or use `concurrent=True` for all writers |
| `FilterStateError: RBF_E_FORKED: a file-backed filter cannot be used in a forked child; open the file again` | the filter was opened before `fork` | call `open` in the child process |
| `FilterStateError: RBF_E_MODE: clear() is not available on a concurrent filter` | `clear()`, `\|=` and `&=` need a single writer | create the filter without `concurrent=True`, or build a new one |

### When loading, opening or combining

| Message | Meaning | What to do |
|---|---|---|
| `CorruptFilterError: RBF_E_LENGTH: snapshot is truncated or has extra bytes` | the data is not the length its header declares | the file was cut short or appended to; restore it |
| `CorruptFilterError: RBF_E_SHORT: snapshot is shorter than a header` | the data is not a snapshot at all | check what you are loading |
| `CorruptFilterError: RBF_E_CHECKSUM: header checksum mismatch` | the first 128 bytes are damaged | restore from a backup |
| `ValueError: RBF_E_FILETYPE: this file is a live filter file, not a snapshot; open it with open()` | `load` was given a file made by `create` | use `open` |
| `ValueError: RBF_E_FILETYPE: this file is a snapshot, not a live filter file; read it with load()` | `open` was given a file made by `save` | use `load` |
| `ValueError: RBF_E_KIND: this snapshot holds a BloomFilter; load it with BloomFilter.load()` | the snapshot belongs to another class | use the class the message names |
| `ValueError: RBF_E_MISMATCH: the filters differ in size, number of hashes or seed` | `\|` or `&` on filters made with different arguments | create both with the same capacity, rate and seed |
| `TypeError: unsupported operand type(s) for \|` | the two filters are of different classes, or of a class without set operations | combine only two `BloomFilter` or two `BlockedBloomFilter` objects |
| `TypeError: RBF_E_TYPE: a file-backed filter cannot be pickled` | a filter that lives in a file was pickled or sent to another process | send the path and open it there, or send `f.copy()` |
| `FileExistsError` from `create` | the path already exists | use `open`, or choose another path |

## Frequently asked questions

### The filter said a key is present, and I never added it. Is that a bug?

No. That is a false positive, and every Bloom filter produces them at the rate you chose. Design
the code around it by treating "present" as "probably" and letting the real store give the final
answer.
If the rate you see is far above the one you asked for, the filter holds more keys than its
capacity.

### Can a key I added ever be reported absent?

Not by a `BloomFilter`, `BlockedBloomFilter` or `ScalableBloomFilter`. With `CountingBloomFilter`
it can happen if you remove a key that was never added, or remove a key more often than you added
it.

### How do I delete a key?

Use `CountingBloomFilter`, which has `remove`. The other classes cannot forget a key. For data
that expires by time, the rotating-filters recipe on the [Recipes](recipes.md) page is usually the
better answer.

### How many keys are in my filter?

`estimate_count()` gives a close estimate. The filter does not keep an exact count, and `len()`
is not defined.

### Why does `update` return a smaller number than the keys I gave it?

It counts the keys that were definitely new. Repeats are not counted, and neither is the
occasional new key that looked present. On a filter near capacity, expect a count slightly below
the true number of new keys.

### Why is `f.fpr` not exactly the rate I asked for?

The rate is rounded down to a fixed grid, and `fpr` reports the value in use. It is never higher
than what you asked for and at most 2.1 % lower.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1000, 0.01)
assert 0.0099 < f.fpr <= 0.01
```

### Can I change the capacity of an existing filter?

No. Build a new filter with the capacity you need and add the keys again. If the number of keys
cannot be predicted, start with `ScalableBloomFilter`.

### Can I get the keys back out, or store a value with each key?

No. A filter stores neither keys nor values. It answers membership questions only. Keep the keys
and values in a store of your own and use the filter in front of it.

### Do two machines get the same filter from the same keys?

Yes. With the same class, capacity, rate and seed, the same keys produce the same bits on every
supported system. Snapshots can be compared byte for byte.

```python
from rodmena_bloomfilter import BloomFilter

a, b = BloomFilter(1000, 0.01), BloomFilter(1000, 0.01)
a.update(["x", "y", "z"])
b.update(["z", "y", "x"])                  # the order of adding does not matter
assert a.to_bytes() == b.to_bytes()
```

### Is it safe to use from several threads?

Yes. Reading is always safe. Adding from several threads is safe as well, and `concurrent=True`
makes it faster ([Threads and processes](threads-and-processes.md)).

### Does it work with asyncio?

Yes. Only `save`, `load`, `create`, `open` and `flush` touch the disk, and the other calls do not
block on input or output. A single `add` or `in` takes well under a microsecond. Run
very large batch calls in a thread, as you would any long computation.

### Does it work on macOS, Windows or ARM?

Not in version 1.1.0. Linux on x86-64 only ([Installation](installation.md)).

### What happens to my files when I upgrade?

Nothing. Every 1.x release reads the files of every other 1.x release
([Versioning, support and licence](versioning-and-support.md)).

### How large can a filter be?

Up to 2**40 keys. In practice the limit is your memory or, for a file-backed filter, your disk.

### Which filter should I start with?

`BloomFilter`. Move to another class only when you need what it offers
([Choosing a filter](choosing-a-filter.md)).
