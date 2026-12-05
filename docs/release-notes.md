# Release notes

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

- **Files.** Every 1.x release reads the snapshots and filter files written by 1.0.0.
- **Bits.** The same `capacity`, `fpr`, `seed` and keys give the same bits in every 1.x release.
  A filter built with one release can be combined with one built by another.
- **Interface.** The classes, methods, arguments and exceptions documented in the
  [API reference](api-reference.md) stay. A 1.x release may add to them.

A change that breaks any of these would be released as 2.0.

## Planned

Support for macOS and FreeBSD is intended for a later release and has no date yet.
