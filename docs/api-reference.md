# API reference

Everything below is imported from `rodmena_bloomfilter`. The same text is available in Python
through `help(BloomFilter)`, and the package ships type stubs for editors and type checkers.

```python
import rodmena_bloomfilter
from rodmena_bloomfilter import (
    BloomFilter, BlockedBloomFilter, CountingBloomFilter, ScalableBloomFilter,
    CorruptFilterError, LockedError, ReadOnlyError,
)

assert rodmena_bloomfilter.__version__ == "1.1.0"
```

In the signatures, a *key* is a `bytes`-like object, a `str` or an `int`, a *buffer* is any
contiguous bytes-like object, and a *path* is a `str`, `bytes` or `os.PathLike`.

## BloomFilter

```text
BloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)
```

The standard filter, held in memory.

| Argument | Type and range | Meaning |
|---|---|---|
| `capacity` | `int`, 1 to 2**40 | number of distinct keys the filter is sized for |
| `fpr` | `float`, 2**-30 to 0.5 | false-positive rate at capacity; rounded down to 2**(-j/32) |
| `seed` | `int`, 0 to 2**64 - 1 | hash seed; filters with different seeds set different bits |
| `concurrent` | `bool` | `True` lets several threads add at the same moment |

A value out of range raises `ValueError`, a value of the wrong type raises `TypeError` (a `float`
capacity, an `int` for `concurrent`), and nothing is allocated in either case.

### Other ways to make one

| Call | Returns |
|---|---|
| `BloomFilter.create(path, capacity, fpr=0.01, *, seed=0, concurrent=False)` | a new filter kept in a file at `path`, which must not exist |
| `BloomFilter.open(path, *, readonly=False, concurrent=False)` | the filter kept in the file at `path` |
| `BloomFilter.from_bytes(data, *, concurrent=False)` | a filter in memory from the output of `to_bytes()` |
| `BloomFilter.load(path, *, concurrent=False)` | a filter in memory from a snapshot file |

`concurrent` belongs to the object you get and is not stored in the snapshot or the file.

### Properties

| Property | Type | Value |
|---|---|---|
| `capacity` | `int` | the capacity the filter was created with |
| `fpr` | `float` | the rate in use: the requested rate rounded down to the grid |
| `seed` | `int` | the hash seed |
| `num_bits` | `int` | size of the bit array |
| `num_hashes` | `int` | bits set for each key |
| `size_in_bytes` | `int` | memory used by the bit array |
| `fill_ratio` | `float` | share of the bits that are set, 0.0 to 1.0 |
| `concurrent` | `bool` | whether several threads may add at once |
| `readonly` | `bool` | `True` for a file opened with `readonly=True` |
| `closed` | `bool` | `True` once `close()` has been called |

### Adding and testing

| Call | Returns | Notes |
|---|---|---|
| `add(key)` | `bool` | `True` if the key was definitely not there before |
| `key in f` | `bool` | `False` means the key was never added |
| `update(keys)` | `int` | adds every key of an iterable; the count of keys that were definitely new |
| `contains_many(keys)` | `list[bool]` | one answer per key, in order |
| `add_fixed(data, itemsize, *, domain="bytes")` | `int` | adds keys laid end to end in a buffer |
| `contains_fixed(data, itemsize, *, domain="bytes")` | `bytes` | one byte per key, 1 or 0 |
| `count_fixed(data, itemsize, *, domain="bytes")` | `int` | how many of the keys may be present |
| `add_var(offsets, data, *, offset_width=4)` | `int` | adds keys of different lengths laid end to end in a buffer |
| `contains_var(offsets, data, *, offset_width=4)` | `bytes` | one byte per key, 1 or 0 |
| `count_var(offsets, data, *, offset_width=4)` | `int` | how many of the keys may be present |

`domain="bytes"` reads each item as a `bytes` key. `domain="int"` reads each item as a
little-endian int64 and needs `itemsize=8`. See [Keys and batch calls](keys-and-batch-calls.md).

The `*_var` calls take the layout of an Arrow binary or string column. `data` holds the keys end
to end, and `offsets` holds one more unsigned little-endian integer than there are keys, each of
`offset_width` bytes (4 or 8). Key `i` is `data[offsets[i]:offsets[i + 1]]` and is hashed as a
`bytes` key, so the UTF-8 bytes of a string are the same key as the `str`. The first offset need
not be 0 and the last need not be `len(data)`. The offsets are checked before any key is used.

### Statistics

| Call | Returns |
|---|---|
| `estimate_count()` | `float`: about how many distinct keys were added, worked out from the bits |
| `estimated_fpr()` | `float`: the false-positive rate the filter has now |

### Saving, copying, combining

| Call | Returns | Notes |
|---|---|---|
| `to_bytes()` | `bytes` | a checksummed snapshot |
| `save(path)` | `None` | writes a snapshot; an existing file is replaced in one step |
| `copy()` | `BloomFilter` | a new filter in memory with the same bits; also `copy.copy`, `copy.deepcopy` |
| `pickle.dumps(f)` | | works for filters in memory; `TypeError` for a file-backed one |
| `a \| b`, `a & b` | `BloomFilter` | union and intersection of two filters made with the same arguments |
| `a \|= b`, `a &= b` | | the same, into `a` |

### Housekeeping

| Call | Effect |
|---|---|
| `clear()` | removes every key; `ValueError` on a `concurrent=True` filter |
| `flush()` | writes a file-backed filter through to its file; does nothing for a filter in memory |
| `close()` | stops the filter: later calls raise `ValueError`; releases the lock of a file-backed filter |

### Errors

| Call | Raises |
|---|---|
| the constructor | `TypeError` for an argument of the wrong type, `ValueError` for one out of range, `MemoryError` |
| `create` | as the constructor, and `FileExistsError`, or another `OSError` when the file cannot be made or the disk is full |
| `open` | `FileNotFoundError`, `LockedError`, `CorruptFilterError`, `ValueError` for a snapshot or a file of another class |
| `from_bytes`, `load` | `CorruptFilterError`, `ValueError` for a filter file or a snapshot of another class, `TypeError` for data that is not a buffer, `OSError` from `load` |
| `add`, `key in f` | `TypeError` for an unsupported key, `UnicodeEncodeError` for text without a UTF-8 encoding |
| `update`, `contains_many` | as `add`, `TypeError` for a single `str` or `bytes`, and whatever the iterable itself raises |
| `add_fixed`, `contains_fixed`, `count_fixed` | `TypeError` for data that is not a buffer, `ValueError` for a wrong `itemsize` or `domain` |
| `add_var`, `contains_var`, `count_var` | `TypeError` for offsets or data that are not a buffer, `ValueError` for an `offset_width` other than 4 or 8 and for offsets that are not a whole number of integers, are empty, decrease or pass `len(data)`; nothing is added |
| `add`, `update`, `add_fixed`, `add_var`, `clear`, `\|=`, `&=` | `ReadOnlyError` on a filter opened with `readonly=True` |
| `clear`, `\|=`, `&=` | `ValueError` on a `concurrent=True` filter |
| `a \| b`, `a & b` | `TypeError` for filters of different classes, `ValueError` for filters made with different arguments |
| `save` | `OSError` when the file cannot be written, `ValueError` when the path is the filter's own file |
| pickling | `TypeError` for a file-backed filter |
| any method, and `fill_ratio`, after `close()` | `ValueError`; `close` itself and the other properties still work |
| any call on a file-backed filter in a forked child | `ValueError` |

A long batch call can also be interrupted by a signal handler that raises, such as
`KeyboardInterrupt` on Ctrl-C. The keys processed before the interruption stay in the filter.

## BlockedBloomFilter

```text
BlockedBloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)
```

It has the same constructor, class methods, properties and methods as `BloomFilter` and differs in
four points:

- `fpr` must be between 2**-30 and 2**-4.
- All the bits of a key are in one 64-byte block. `num_hashes` is 8, 16 or 24.
- At the same rate it uses more memory ([Choosing a filter](choosing-a-filter.md)).
- `|` and `&` combine two `BlockedBloomFilter` objects, never a blocked filter with a standard one.

## CountingBloomFilter

```text
CountingBloomFilter(capacity, fpr=0.01, *, seed=0)
CountingBloomFilter.create(path, capacity, fpr=0.01, *, seed=0)
CountingBloomFilter.open(path, *, readonly=False)
CountingBloomFilter.from_bytes(data)
CountingBloomFilter.load(path)
```

The properties and methods of `BloomFilter`, plus `remove`, without a `concurrent` argument and
without the operators `|` and `&`. The `concurrent` property exists and is always `False`.

| Call | Returns | Notes |
|---|---|---|
| `remove(key)` | `bool` | takes out one earlier `add` of the key; `False`, and no change, if the key is definitely absent |

Each position is a 4-bit counter. `num_bits` is the number of counters, and `size_in_bytes` is
four times that of a `BloomFilter` with the same arguments. Remove only keys you added, and note
that a counter which has reached 15 is not lowered again.

## ScalableBloomFilter

```text
ScalableBloomFilter(initial_capacity, fpr=0.01, *, seed=0, kind="classic")
ScalableBloomFilter.from_bytes(data)
ScalableBloomFilter.load(path)
```

| Argument | Type and range | Meaning |
|---|---|---|
| `initial_capacity` | `int`, 1 to 2**40 | capacity of the first stage |
| `fpr` | `float`, 2**-30 to 0.5 | rate kept across all stages; at most 2**-4 with `kind="blocked"` |
| `seed` | `int`, 0 to 2**64 - 1 | hash seed |
| `kind` | `"classic"` or `"blocked"` | what the stages are |

| Property | Type | Value |
|---|---|---|
| `initial_capacity` | `int` | capacity of the first stage |
| `capacity` | `int` | keys the stages in use hold between them before the next stage opens |
| `fpr` | `float` | the rate the filter keeps to, rounded down to the grid |
| `seed` | `int` | the hash seed |
| `kind` | `str` | `"classic"` or `"blocked"` |
| `num_stages` | `int` | stages in use: 1 for a new filter, at most 40 |
| `num_bits` | `int` | size of the bit arrays of the stages in use, together |
| `size_in_bytes` | `int` | memory used by those bit arrays |
| `fill_ratio` | `float` | share of those bits that are set |
| `closed` | `bool` | `True` once `close()` has been called |

| Call | Returns | Notes |
|---|---|---|
| `add(key)` | `bool` | `True` if the key was definitely new; a key that may be present is not inserted again |
| `key in f` | `bool` | |
| `update(keys)` | `int` | |
| `contains_many(keys)` | `list[bool]` | |
| `add_fixed`, `contains_fixed`, `count_fixed` | | as for `BloomFilter` |
| `add_var`, `contains_var`, `count_var` | | as for `BloomFilter` |
| `estimate_count()` | `float` | the number of keys inserted: the adds that returned `True` |
| `estimated_fpr()` | `float` | the rate the filter has now, worked out from the bits of its stages |
| `to_bytes()`, `save(path)` | | a snapshot of every stage |
| `copy()`, `copy.deepcopy`, pickling | | a filter of its own with the same stages |
| `clear()` | `None` | removes every key and leaves one empty stage |
| `close()` | `None` | later calls raise `ValueError` |

`add` and `update` raise `OverflowError` when the filter cannot grow any further. That happens
after 40 stages, or earlier if the next stage would hold more than 2**40 keys. The keys already added stay. A
scalable filter has no file-backed form, no `concurrent` mode, no `flush` and no `|` or `&`.

## FilterView

```text
FilterView(data)
```

A `FilterView` answers lookups from a snapshot without loading it. `data` is the bytes that
`to_bytes()` or `save()` of any of the four classes wrote, held in any C-contiguous buffer:
`bytes`, a `bytearray`, a `memoryview`, an `mmap`. `from_bytes()` copies the snapshot into memory
of its own. A view reads the bits where they are, at whatever address the buffer starts, and
allocates about 2 KiB for itself however large the snapshot is. New in 1.1.0.

```python
import mmap
import os
import tempfile

from rodmena_bloomfilter import BlockedBloomFilter, FilterView

path = os.path.join(tempfile.mkdtemp(), "ids.rbf")
f = BlockedBloomFilter(100_000, 0.01)
f.update(range(50_000))
f.save(path)

with open(path, "rb") as file:
    mapped = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
view = FilterView(mapped)
assert view.kind == "blocked" and view.capacity == 100_000
assert 42 in view and view.contains_many([1, 2, 3]) == [True, True, True]
assert view.contains_many(range(60_000)) == f.contains_many(range(60_000))

del view            # the mapping can be closed once no view reads it
mapped.close()
```

| Property | Type | Value |
|---|---|---|
| `kind` | `str` | `"classic"`, `"blocked"`, `"counting"` or `"scalable"`: the class that wrote the snapshot |
| `capacity` | `int` | as the filter reports it |
| `fpr` | `float` | as the filter reports it |
| `seed` | `int` | the hash seed |
| `num_bits` | `int` | as the filter reports it |
| `size_in_bytes` | `int` | bytes of the snapshot that hold the bits or counters |
| `closed` | `bool` | `True` once `close()` has been called |

| Call | Returns | Notes |
|---|---|---|
| `key in v` | `bool` | the answer the filter that wrote the snapshot gives |
| `contains_many(keys)` | `list[bool]` | |
| `contains_fixed(data, itemsize, *, domain="bytes")` | `bytes` | as for `BloomFilter` |
| `count_fixed(data, itemsize, *, domain="bytes")` | `int` | as for `BloomFilter` |
| `contains_var(offsets, data, *, offset_width=4)` | `bytes` | as for `BloomFilter` |
| `count_var(offsets, data, *, offset_width=4)` | `int` | as for `BloomFilter` |
| `close()` | `None` | later lookups raise `FilterStateError`; the properties stay readable |

The snapshot is checked when the view is made, with the checks and the exceptions of
`from_bytes()`: `CorruptFilterError` for damaged, truncated or foreign bytes, `ValueError` for a
live filter file or a later format version, `BufferContractError` for a buffer that is not
C-contiguous. A snapshot that is refused leaves the buffer free.

A view has no call that changes a filter, and it cannot be copied or pickled (`TypeError`): pass
the snapshot and make a view where it is needed. Any number of threads may use one view, and a
`contains_fixed`, `count_fixed`, `contains_var` or `count_var` call with more than 4096 bytes of
input releases the GIL.

Three things follow from reading memory that belongs to the caller:

- The buffer stays exported until the view object is destroyed. Until then a `bytearray` under a
  view cannot change size and an `mmap` cannot be closed. `close()` stops the lookups and does not
  end the export, because another thread may be in the middle of one.
- If the bytes change while a view exists, lookups answer for the changed bytes. Sizes and
  positions were fixed when the view was made, and no lookup reads outside the buffer.
- A view over an `mmap` of a file that is truncated afterwards can end the process with
  `SIGBUS`, as any use of such a mapping can.

## Exceptions

| Exception | Base | Raised when |
|---|---|---|
| `CorruptFilterError` | `ValueError` | bytes or a file are not an intact filter: damaged, truncated, or not one of ours |
| `FilterStateError` | `ValueError` and `RuntimeError` | the filter is closed, was left behind by a `fork`, or is in a mode that does not have the operation |
| `ReadOnlyError` | `FilterStateError` | a change was attempted on a filter opened with `readonly=True` |
| `BufferContractError` | `BufferError` and `TypeError` | a buffer is not C-contiguous |
| `LockedError` | `OSError` | another writer has the filter's file open |

`FilterStateError` and `BufferContractError` are new in 1.1.0. Each has two base classes, and code
written for 1.0.0 that catches `ValueError` for a closed filter or `TypeError` for a buffer still
catches them.

Every exception the library raises has a `status` attribute, a string such as `"RBF_E_CLOSED"`
that names the reason. The message starts with the same name:

```python
from rodmena_bloomfilter import BloomFilter, FilterStateError

f = BloomFilter(100)
f.close()
try:
    f.add("key")
except FilterStateError as error:
    assert error.status == "RBF_E_CLOSED"
    assert str(error) == "RBF_E_CLOSED: filter is closed"
```

`OSError` and `UnicodeEncodeError` keep the message Python gives them and carry the name in
`status` only. An exception that Python raises before the library runs, such as the `TypeError`
for a missing argument, has no `status`.

| `status` | Exception | Raised when |
|---|---|---|
| `RBF_E_CAPACITY` | `ValueError` | the capacity is outside 1 to 2**40 |
| `RBF_E_FPR` | `ValueError` | the rate is outside the range the class supports |
| `RBF_E_ARG` | `ValueError` | another argument has a value the call does not take |
| `RBF_E_TYPE` | `TypeError` | a key, an argument or an operand has the wrong type |
| `RBF_E_BUFFER` | `BufferContractError` | a buffer is not C-contiguous |
| `RBF_E_ENCODING` | `UnicodeEncodeError` | a `str` key has no UTF-8 encoding |
| `RBF_E_CLOSED` | `FilterStateError` | the filter was closed |
| `RBF_E_FORKED` | `FilterStateError` | a file-backed filter is used in a forked child |
| `RBF_E_MODE` | `FilterStateError` | `clear()`, `\|=` or `&=` on a concurrent filter |
| `RBF_E_READONLY` | `ReadOnlyError` | a change to a filter opened with `readonly=True` |
| `RBF_E_MISMATCH` | `ValueError` | two filters made with different arguments are combined |
| `RBF_E_FULL` | `OverflowError` | a scalable filter cannot grow |
| `RBF_E_NOMEM` | `MemoryError` | memory could not be allocated |
| `RBF_E_OFFSETS` | `ValueError` | the offsets of a `*_var` call do not describe keys inside `data` |
| `RBF_E_MAGIC`, `RBF_E_CHECKSUM`, `RBF_E_FIELD`, `RBF_E_SHORT`, `RBF_E_LENGTH`, `RBF_E_PAYLOAD` | `CorruptFilterError` | a snapshot or a file is damaged, truncated or not one of ours |
| `RBF_E_VERSION` | `ValueError` | the data has a format version this release does not read |
| `RBF_E_FILETYPE` | `ValueError` | a live file was given where a snapshot is expected, or the reverse |
| `RBF_E_KIND` | `ValueError` | the data belongs to another filter class |
| `RBF_E_OWNFILE` | `ValueError` | `save()` was given the path of the file the filter lives in |
| `RBF_E_OS`, `RBF_E_NFS` | `OSError` or a subclass | a file could not be created, opened, written or synced |
| `RBF_E_LOCKED` | `LockedError` | another writer has the file open |

The library also raises the built-in exceptions in their usual meaning:

| Exception | Raised when |
|---|---|
| `TypeError` | a key, an argument or an operand has the wrong type |
| `ValueError` | an argument is out of range; a file is of the other form or class; two filters cannot be combined |
| `UnicodeEncodeError` | a `str` key has no UTF-8 encoding |
| `OverflowError` | a scalable filter cannot grow |
| `MemoryError` | the bit array could not be allocated |
| `OSError` and its subclasses | a file could not be created, opened, locked, written or synced |

## What a filter is not

A filter does not store keys. It has no `len()`, it cannot be iterated, and a key cannot be read
back out of it. Two filter objects compare equal only if they are the same object. To compare
contents, compare `to_bytes()`.

The classes cannot be subclassed. Wrap a filter in a class of your own if you need to add
behaviour.

`repr()` shows the arguments that would recreate the filter:

```python
from rodmena_bloomfilter import BloomFilter, ScalableBloomFilter

assert repr(BloomFilter(1000, 0.5, seed=3)) == "BloomFilter(capacity=1000, fpr=0.5, seed=3)"
assert repr(ScalableBloomFilter(10, 0.5)) == "ScalableBloomFilter(initial_capacity=10, fpr=0.5, seed=0, kind='classic')"
```
