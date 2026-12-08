# Release notes

## 1.1.0, December 2026

Release 1.1.0 is 1.0.0 with additions and three fixes. It reads the snapshots, files and pickles
that 1.0.0 wrote, and the same arguments and keys give the same bits.

### What is new

- **`FilterView`** answers lookups from a snapshot where its bytes already are, for example in a
  `bytes` object, in part of a larger buffer or in a memory-mapped file. It makes no copy of the
  bits and reads the snapshots of all four classes ([Saving and sharing](saving-and-sharing.md)).
- **`add_var`, `contains_var` and `count_var`** take keys of different lengths as one buffer of
  offsets and one buffer of data, the layout of an Apache Arrow string column
  ([Keys and batch calls](keys-and-batch-calls.md)).
- **Every exception names its cause.** An exception raised by the library has a `status`
  attribute such as `"RBF_E_CLOSED"`, and its message starts with that name. Two classes are new:
  `FilterStateError` for a filter that is closed, left behind by a `fork` or in the wrong mode,
  and `BufferContractError` for a buffer that is not C-contiguous. An `except` written for 1.0.0
  still catches both, because the first is a `ValueError` as well as a `RuntimeError` and the
  second a `TypeError` as well as a `BufferError` ([API reference](api-reference.md)).
- **A buffer of wider items can be a key.** `add(array.array("q", [1, 2]))` hashes the 16 bytes.
  Release 1.0.0 refused a buffer whose items were wider than a byte.
- **The GIL is released by the amount of input.** A call that is given more than 4,096 bytes in a
  buffer works through them without the GIL: the `*_fixed` and `*_var` calls, one long key,
  `from_bytes` and `FilterView`. Release 1.0.0 counted items, and only the `*_fixed` calls did it.
  With CPython 3.13 or later, `add_fixed` and `add_var` on a default filter release it too
  ([Threads and processes](threads-and-processes.md)).
- **`WIRE_VERSION`** is the format version the release writes, 1.
- A guide to filters for column values, with a fixture and a model for checking another
  implementation ([Columns of data](columns-of-data.md)).

### What is fixed

- **A forked child could hang.** If one thread was adding to a `concurrent=True` filter at the
  moment another thread called `fork`, the child's `close()` of that filter waited forever for a
  writer that does not exist in the child. The child's filter now works. For a Scalable filter,
  `fork` waits until an add or a `clear` that is in progress has finished
  ([Threads and processes](threads-and-processes.md)).
- **Copies raced with writers.** `to_bytes`, `copy` and `save` of a filter that other threads were
  adding to, and `clear` under readers, copied or zeroed the bits with `memcpy` and `memset` next
  to lock-free access. The C standard calls that a data race, and ThreadSanitizer reports it. They
  now read and write one word at a time with atomic operations. No wrong answer from 1.0.0 is
  known to come from this.
- **A snapshot's header was read twice.** `from_bytes` checked some fields and then read them
  again from the caller's buffer. It now reads each field once.

### What you may notice

- Messages changed. Each now starts with its status name, as in
  `RBF_E_CAPACITY: capacity must be between 1 and 2**40`. Code that catches by class is
  unaffected. Code that compares the whole message text needs the new text.
- A closed filter raises `FilterStateError` where 1.0.0 raised a plain `ValueError`, and a
  non-contiguous buffer raises `BufferContractError` where 1.0.0 raised a plain `TypeError`.
- `add` of one key takes 3 to 6 % more machine instructions than in 1.0.0 and about the same
  time. Measured in CPU cycles on the CPython 3.13 wheel, an `add` of a 16-byte key moved by
  under 1 % on a default filter and rose by 5 to 6 % on a Blocked and on a Counting filter.
  `update` takes 0.5 to 2 % more instructions, and the buffer adds take 7 to 25 % fewer
  ([Performance](performance.md)).
- With CPython 3.13 or later the default filter has a lock of its own, which a buffer add takes
  while it works without the GIL. A call made with the GIL held takes it only while such a
  buffer add is at work on the same filter
  ([Threads and processes](threads-and-processes.md)).
- `clear()` takes 1.8 to 2.4 times as long as it did and `to_bytes` of a `concurrent=True` filter
  of 1 MiB 1.2 times, for the atomic reads and writes named above. `copy`, `save` and the other
  `to_bytes` calls take within 3 % of what they took, apart from one row that got 10 % faster.

### Where it runs

Linux on x86-64, with CPython 3.10 to 3.15 and the free-threaded builds of 3.14 and 3.15: the same
16 wheels and source distribution as 1.0.0. Linux on 64-bit ARM is planned for 1.2.0 and was not
built or run for this release.

```sh
pip install rodmena-bloomfilter==1.1.0
```

## 1.0.0, 5 December 2026

This is the first release.

### What it contains

- Four filter classes: `BloomFilter`, `BlockedBloomFilter`, `CountingBloomFilter` and
  `ScalableBloomFilter`.
- Keys of type `bytes`, `str` and `int`, and batch calls for iterables and for buffers of
  fixed-size keys.
- Checksummed snapshots in memory and on disk, and filters that live in a memory-mapped file
  shared between processes.
- Union and intersection of filters, copying, pickling, and estimates of how full a filter is.
- Safe use from several threads, an optional mode for several simultaneous writers, and support
  for the free-threaded builds of CPython.
- No dependency on any other package.

### Where it runs

Linux on x86-64, with CPython 3.10, 3.11, 3.12, 3.13, 3.14 and 3.15, and the free-threaded builds
of 3.14 and 3.15. There are 16 wheels, for glibc and for musl, and a source distribution that
needs only a C compiler.

```sh
pip install rodmena-bloomfilter==1.0.0
```

### How it was checked

The library was written test-first. Before release, every wheel was installed inside the container
that built it and passed the test suite there, on every supported interpreter. The C core was also run
under memory, undefined-behaviour and thread sanitizers and under valgrind, examined by two
static analyzers, fuzzed, and subjected to mutation testing, in which the tests caught 267 of
293 deliberately introduced faults (91 %).

The last round of checks before release found that a long `update` could keep other threads
waiting far longer than plain Python code does. The defect was fixed before publication, and the
[Performance](performance.md) page has the figures after the fix.

The complete record, including what was not verified, is `RELEASE.md` in the source repository.
[Limits and safety](limits-and-safety.md) summarises what matters to a user.

### Maturity

The package is classified as beta. Its formats and its interface are final for the 1.x series.
"Beta" says that the library has not yet been run in production by anyone.

## What later 1.x releases will keep

- **Files.** Every 1.x release reads the snapshots and filter files written by 1.0.0. From 1.1.0
  the test suite holds files, snapshots and pickles written by the published 1.0.0 and reads
  them on every run.
- **Bits.** The same `capacity`, `fpr`, `seed` and keys give the same bits in every 1.x release.
  A filter built with one release can be combined with one built by another.
- **Interface.** The classes, methods, arguments and exceptions documented in the
  [API reference](api-reference.md) stay. A 1.x release may add to them.

A change that breaks any of these would be released as 2.0.

## Planned

Linux on 64-bit ARM (aarch64) is planned for 1.2.0. Support for macOS and FreeBSD is intended for
a later release and has no date yet.
