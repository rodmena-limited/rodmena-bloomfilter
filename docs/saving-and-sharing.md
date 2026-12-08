# Saving and sharing

A filter can leave the process in two ways. A snapshot is a copy of the filter at one moment, as
bytes or as a file. A file-backed filter lives in a file the whole time, and other processes can
open that file while you use it.

| | Snapshot | File-backed filter |
|---|---|---|
| Made with | `to_bytes()`, `save(path)` | `create(path, ...)` |
| Read with | `from_bytes(data)`, `load(path)`, `FilterView(data)` | `open(path)` |
| Changes after it is made | none: it is a copy | what one process adds, the others see |
| Damage is detected | yes, by checksum, when it is read | in the header only |
| Size | the filter's bits plus 136 bytes | the filter's bits plus 128 bytes |
| Classes | all four | all but `ScalableBloomFilter` |

## Snapshots

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

folder = tempfile.mkdtemp()
path = os.path.join(folder, "seen.snap")

f = BloomFilter(10_000, 0.01)
f.update(range(5000))
f.save(path)

again = BloomFilter.load(path)
assert 4999 in again and again.to_bytes() == f.to_bytes()
assert os.path.getsize(path) == f.size_in_bytes + 136
```

`to_bytes()` and `from_bytes()` do the same in memory, for a cache, a database column or a
message to another service.

`save` first writes a temporary file next to the target and then renames it over the target. A
reader of `path` therefore finds the old snapshot or the new one, complete. A crash in the middle
of `save` leaves the old file as it was.

A snapshot carries a checksum over its header and another over its bits. `load` and `from_bytes`
raise `CorruptFilterError` for anything that is not an intact snapshot. That includes a truncated
file, a flipped bit, extra bytes at the end, and a header whose numbers do not fit together. They check
before allocating memory for the bits, and a damaged header cannot make them ask for gigabytes.

```pycon
>>> from rodmena_bloomfilter import BloomFilter
>>> data = BloomFilter(1000).to_bytes()
>>> BloomFilter.from_bytes(data[:-1])
Traceback (most recent call last):
    ...
rodmena_bloomfilter.CorruptFilterError: RBF_E_LENGTH: snapshot is truncated or has extra bytes
```

A snapshot remembers which class wrote it. Loading it with another class raises `ValueError`
naming the class to use.

The checksums catch accidental damage and are not a signature, because anyone who wants to hand
you a filter with chosen contents can compute them. Treat a snapshot from an untrusted source like any other
untrusted input ([Limits and safety](limits-and-safety.md)).

## Reading a snapshot without loading it

`from_bytes` copies a snapshot into memory of its own, which costs time and doubles the memory
while both exist. When the snapshot is only going to be asked questions, `FilterView(data)` answers
them from the bytes where they already are, whether that is a `bytes` object from a cache, a slice
of a larger buffer or a memory-mapped file. It is new in 1.1.0 and reads the snapshots of all four
classes.

```python
from rodmena_bloomfilter import BloomFilter, FilterView

f = BloomFilter(100_000, 0.01)
f.update(range(50_000))
record = b"header--" + f.to_bytes() + b"--more"     # a snapshot inside a larger record

view = FilterView(memoryview(record)[8:-6])          # no copy of the bits is made
assert 49_999 in view and view.capacity == 100_000
assert view.contains_many(range(60_000)) == f.contains_many(range(60_000))
```

A view checks the snapshot as `from_bytes` does, checksums included, and raises the same
exceptions for bytes that are not an intact snapshot. It has the lookups (`in`, `contains_many`,
`contains_fixed`, `count_fixed`, `contains_var`, `count_var`) and the properties that describe the
filter. It cannot add, cannot be copied or pickled, and has no `to_bytes`, because the bytes are
already yours.

The view holds on to the buffer for as long as it exists. A `bytearray` under a view cannot be
resized, and a memory-mapped file cannot be closed, until the view is gone. `close()` on a view
only disables it. To release the buffer, drop the last reference to the view.

The view reads the snapshot's header once, when it is made, and never again. If your program
changes the bytes afterwards, lookups answer from the changed bits and stay inside the buffer.
The [API reference](api-reference.md) lists everything a view has.

## Filters that live in a file

`create` makes a new file and returns a filter whose bits are that file, mapped into memory.
`open` attaches to an existing one.

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

path = os.path.join(tempfile.mkdtemp(), "seen.rbf")

writer = BloomFilter.create(path, 10_000, 0.01)
writer.add("kept in the file")

reader = BloomFilter.open(path, readonly=True)    # typically another process
assert "kept in the file" in reader

writer.add("added later")
assert "added later" in reader                    # the reader sees it at once

writer.close()
assert "kept in the file" in BloomFilter.open(path, readonly=True)
```

There is nothing to save. What `add` has written is in the file's pages, and the operating system
writes them to disk in its own time. Call `flush()` when you need the data on disk before you
continue. The file is created with permissions `0600`, readable and writable by its owner only.

`create` refuses a path that already exists (`FileExistsError`). It reserves the whole file on
disk before returning, and a full disk shows up as `OSError` at that point. A file system that
compresses or copies on write may not honour the reservation
([Limits and safety](limits-and-safety.md)).

### Who may write

| Opened with | May add | Others at the same time |
|---|---|---|
| `open(path)` | yes | readers only; a second writer gets `LockedError` |
| `open(path, concurrent=True)` | yes | other `concurrent=True` writers, and readers |
| `open(path, readonly=True)` | no: `ReadOnlyError` | anyone |

```pycon
>>> import os, tempfile
>>> from rodmena_bloomfilter import BloomFilter
>>> path = os.path.join(tempfile.mkdtemp(), "f.rbf")
>>> first = BloomFilter.create(path, 1000)
>>> BloomFilter.open(path)                      # doctest: +ELLIPSIS
Traceback (most recent call last):
    ...
rodmena_bloomfilter.LockedError: [Errno 11] another writer has the filter open: '...'
>>> BloomFilter.open(path, readonly=True).add("x")
Traceback (most recent call last):
    ...
rodmena_bloomfilter.ReadOnlyError: RBF_E_READONLY: filter is read-only
```

A writer holds its lock until `close()` or until the object is destroyed. `open` never waits for a
lock. It succeeds or raises at once, and a program that wants to wait retries in its own loop.

A writer that is killed leaves the file usable. Its lock goes with the process, the next `open`
succeeds, and every key whose `add` had returned is there. If the writer had just started a child
with `fork`, the lock is free once that child has run, which takes less than a second.

`CountingBloomFilter` has `create` and `open` too and allows one writer at a time.
`ScalableBloomFilter` exists in memory only. Save it as a snapshot.

### Which form to use

A snapshot suits a filter that is built once and then read, for example one produced by a nightly
job and loaded by the web workers. A file-backed filter suits one that keeps changing while other
processes read it, or one too large to rebuild after a restart.

## Copies and pickling

`copy()` returns a new filter in memory with the same bits. `copy.copy` and `copy.deepcopy` do the
same. Filters in memory can be pickled, which also lets `multiprocessing` send them to a worker.

```python
import copy, pickle
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1000)
f.update(range(100))

assert copy.deepcopy(f).to_bytes() == f.to_bytes()
assert pickle.loads(pickle.dumps(f)).to_bytes() == f.to_bytes()
```

A file-backed filter is not pickled, because the receiver would get a private copy where you
meant a shared file. Pass the path and call `open` there. `copy()` of a file-backed filter gives
an ordinary filter in memory.

## Combining two filters

`a | b` is the filter that holds the keys of both. `a & b` holds, roughly, the keys they have in
common. Both work on two `BloomFilter` objects, or on two `BlockedBloomFilter` objects, created
with the same `capacity`, `fpr` and `seed`.

```python
from rodmena_bloomfilter import BloomFilter

monday, tuesday = BloomFilter(1000), BloomFilter(1000)
monday.update(range(0, 100))
tuesday.update(range(50, 150))

either = monday | tuesday
both = monday & tuesday

together = BloomFilter(1000)
together.update(range(0, 150))
assert either.to_bytes() == together.to_bytes()       # exactly the filter of all 150 keys
assert all(key in both for key in range(50, 100))
```

The union is bit for bit the filter you would get by adding both sets of keys to one filter. The intersection keeps every common key, and it can also keep a few keys that were in
only one of the two. `|=` and `&=` change the left filter in place.

This is how filters built on several machines are merged. Each machine fills a filter created
with the same three arguments, sends a snapshot, and the receiver combines them with `|`.

Two filters whose size, number of hashes or seed differ raise `ValueError`, and filters of
different classes raise `TypeError`. `CountingBloomFilter` and `ScalableBloomFilter` cannot be
combined.

## After `fork`

A file-backed filter cannot be used in a child process created by `fork`. Every call raises
`FilterStateError` there, and the child opens the file again to get its own handle. Filters in memory
work in the child like any other object, as a private copy.

## Errors on this page

| Exception | Raised when |
|---|---|
| `CorruptFilterError` (a `ValueError`) | the bytes or the file are damaged, truncated or not a filter |
| `ValueError` | a snapshot was given to `open`, a filter file to `load`, or the file belongs to another class |
| `LockedError` (an `OSError`) | another writer has the file open |
| `ReadOnlyError` (a `ValueError`) | a change was attempted through a `readonly=True` handle |
| `FilterStateError` (a `ValueError` and a `RuntimeError`) | the filter is closed, or is a file-backed filter in a forked child |
| `BufferContractError` (a `TypeError` and a `BufferError`) | `FilterView` or `from_bytes` was given a buffer that is not C-contiguous |
| `FileExistsError`, `FileNotFoundError`, other `OSError` | as for any file; `filename` holds the path |
| `TypeError` | a file-backed filter was pickled |
