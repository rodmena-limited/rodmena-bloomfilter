# rodmena-bloomfilter

Bloom filters for Python with a C core and no runtime dependencies. Linux x86-64, CPython 3.10
and later, including the free-threaded builds.

A Bloom filter is a set that can be wrong in one direction only: it may say a key is present
when it was never added (a false positive, at a rate you choose), and it never says a key is
absent when it was added. In exchange it needs a few bits per key, however large the keys are.

```python
from rodmena_bloomfilter import BloomFilter

seen = BloomFilter(capacity=1_000_000, fpr=0.001)
seen.add("alice@example.com")
assert "alice@example.com" in seen          # always: a key that was added is never missed
assert "bob@example.com" not in seen        # nearly always: wrong about once in 1,000 at capacity
```

## The four classes

| Class | Use it when | Costs |
|---|---|---|
| `BloomFilter(capacity, fpr=0.01)` | you know roughly how many keys there will be | 1.44 x log2(1/fpr) bits per key: 9.6 at 1 %, 14.4 at 0.1 % |
| `BlockedBloomFilter(capacity, fpr=0.01)` | the filter is larger than the CPU cache and lookups must be fast: a key's bits are in one 64-byte block | more memory at the same rate: about 5 % at 1 %, 19 % at 1e-4, 88 % at 1e-9; `fpr` at most 2**-4 |
| `CountingBloomFilter(capacity, fpr=0.01)` | keys must be removable | 4 times the memory of `BloomFilter` (a 4-bit counter per position) |
| `ScalableBloomFilter(initial_capacity, fpr=0.01)` | the number of keys is not known | opens a stage of twice the capacity whenever the last is full; more memory per key than a filter sized right at the start |

Keys are `bytes`-like objects, `str` and `int`. A `str` is hashed as its UTF-8 bytes, so
`"abc"` and `b"abc"` are the same key; an `int` is never the same key as its text. Anything else
raises `TypeError`.

```python
from rodmena_bloomfilter import BlockedBloomFilter, CountingBloomFilter, ScalableBloomFilter

fast = BlockedBloomFilter(10_000_000, 0.01)
fast.update(range(1000))                    # returns how many were definitely new: 1000
assert fast.contains_many([5, 999, 5000]) == [True, True, False]

sessions = CountingBloomFilter(100_000)
sessions.add("token-1")
assert sessions.remove("token-1") is True and "token-1" not in sessions

log = ScalableBloomFilter(1000, 0.01)
log.update(range(50_000))                   # far beyond the first stage
assert log.num_stages == 6 and 49_999 in log
```

Many keys of one size can be passed in a single buffer, without a Python object per key:

```python
import array
from rodmena_bloomfilter import BloomFilter

ids = array.array("q", range(100_000))      # int64 keys, the same keys as the ints themselves
f = BloomFilter(100_000, 0.01)
f.add_fixed(ids, 8, domain="int")
assert f.count_fixed(ids, 8, domain="int") == 100_000 and 99_999 in f
```

Keys of different lengths go in one call too, as a buffer of offsets and a buffer of data, the
layout of an Apache Arrow string column: `add_var(offsets, data)`, `contains_var`, `count_var`.

## What is guaranteed

- **No false negatives.** A key whose `add` has returned is reported present, until `clear()`,
  `&=`, or (Counting) a `remove`. For `CountingBloomFilter` this holds as long as you only
  remove keys you added: removing a key that was never added takes counts away from others.
- **The rate.** At `capacity` distinct keys the false-positive rate is at most `fpr`; below
  capacity it is lower, above it rises. The rate you ask for is rounded down to a grid of
  2**(-j/32), so the filter is at most 2.1 % tighter than asked: `BloomFilter(n, 0.01).fpr` is
  0.00991. `ScalableBloomFilter` keeps to `fpr` across all its stages together.
- **`add` returns `True` only for a key that was definitely not there.** `False` means "may
  have been".
- **Sizes are the same everywhere.** A given `(capacity, fpr)` gives the same number of bits
  on every build; a snapshot written by one build is read by every other.

`fill_ratio`, `estimate_count()` and `estimated_fpr()` tell how full a filter is, about how
many distinct keys went in, and what its rate is now.

## Saving, loading, sharing

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

folder = tempfile.mkdtemp()
f = BloomFilter(10_000, 0.01)
f.update(range(5000))

f.save(os.path.join(folder, "filter.snap"))              # written to a temporary file, then renamed
again = BloomFilter.load(os.path.join(folder, "filter.snap"))
assert again.to_bytes() == f.to_bytes()                  # to_bytes() / from_bytes() do the same in memory

live = BloomFilter.create(os.path.join(folder, "filter.rbf"), 10_000, 0.01)
live.add("kept in the file")                             # the file is the filter: other processes can open it
live.close()
assert "kept in the file" in BloomFilter.open(os.path.join(folder, "filter.rbf"), readonly=True)
```

- A **snapshot** (`to_bytes`, `save`) is a header, the bits and a checksum. Every 1.x release
  reads the snapshots of every other 1.x release. `from_bytes` and `load` raise
  `CorruptFilterError` for anything that is not an intact snapshot.
- `FilterView(data)` answers lookups from a snapshot where its bytes already are (a `bytes`
  object, part of a larger buffer, a memory-mapped file) without copying the bits. It reads the
  snapshots of all four classes and cannot add.
- A **file-backed filter** (`create`, `open`) is memory-mapped: what one process adds, others
  see at once. One process may write, or any number with `concurrent=True`; a second writer
  gets `LockedError`. `open(readonly=True)` never waits. `ScalableBloomFilter` has no
  file-backed form.
- Filters in memory can be pickled and copied (`copy()`, `copy.deepcopy`). A file-backed
  filter is not pickled - pass its path - and `copy()` of one gives a filter in memory.
- `a | b` and `a & b` combine two `BloomFilter`s (or two `BlockedBloomFilter`s) made with the
  same capacity, rate and seed. `a | b` is exactly the filter of both key sets.

## Threads, processes, fork

- Any number of threads may read while one adds. With `concurrent=True` (`BloomFilter`,
  `BlockedBloomFilter`) any number may add at the same moment and no key is lost; without it,
  adds are done one at a time. This holds on free-threaded Python too.
- A long batch call (`update`, `contains_many`, the `*_fixed` and `*_var` calls) pauses about
  every 1.5 switch intervals (7.5 ms by default) to let other threads run and to notice signals
  such as Ctrl-C. A call given more than 4,096 bytes of keys in a buffer works through them
  without the GIL.
- `close()` makes every later call raise `FilterStateError`, which is a `ValueError`. Use it to
  release a file's lock.
- After `fork()`, a file-backed filter cannot be used in the child (`FilterStateError`): open the
  file again there. Filters in memory work in the child as any other object.
- Every exception the library raises has a `status` attribute, such as `"RBF_E_CLOSED"`, and its
  message starts with that name.
- A writer that is killed leaves its file usable: the next `open` succeeds and finds every key
  whose `add` had returned. If the writer had just forked, the lock is free once its child has
  run (within a second).

## Things to know before relying on it

- **The checksums are not a signature.** They detect damage, not forgery. A snapshot or filter
  file from someone you do not trust can hold any bits its author chose.
- **A valid file can be large.** `load` needs as much memory as the file is long, and a sparse
  file costs its author nothing. Look at the size of a file you did not write before loading it.
- **Power loss.** `save` and `create` are written so that a file is either complete or absent
  (data synced before the name appears). This is designed, and each call is tested to be made;
  it has not been tested by cutting power. `flush()` writes a file-backed filter through
  (`msync`). A `CountingBloomFilter` in a file can be left with a half-applied `add` or
  `remove` by a crash.
- **Another program truncating a mapped file** ends your process (SIGBUS). The locks are
  advisory: they keep out other users of this library, not other programs.
- **Network file systems.** Writers on NFS are refused (its locks cannot be relied on); other
  network and FUSE file systems have not been tried.
- **`ScalableBloomFilter`** stops growing (`OverflowError`) at 40 stages, or earlier when the
  next stage would hold more than 2**40 keys: with an initial capacity of 1,000 that is after
  about 2 x 10^12 keys.
- **A saturated counter stays.** In a `CountingBloomFilter` a counter that reaches 15 is never
  lowered again, so that no key can be lost; the position stays occupied.
- Linux on x86-64 only in this release. Types are not subclassable.

## Installing and building

```
pip install rodmena-bloomfilter
```

Wheels are built for CPython 3.10 to 3.15 and the free-threaded 3.14 and 3.15, for glibc 2.17+
(manylinux, built and run on glibc 2.28) and musl 1.2+ (musllinux). Building from source needs a
C compiler and nothing else.

The full documentation is at https://kb.rodmena.co.uk/docs/platform/rodmena-bloomfilter and its
source is in `docs/`. The specification, with every requirement, what was measured and what was not
verified, is in `SPECS/1-bloomfilter-v1.md`. Apache-2.0. The hash is XXH3 from xxHash (BSD-2-Clause), vendored.
