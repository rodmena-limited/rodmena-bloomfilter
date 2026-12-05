# 01 - Introduction

`rodmena-bloomfilter` provides Bloom filters for Python with a C core. Version 1.0.0 runs on Linux
x86-64 under CPython 3.10 to 3.15, including the free-threaded builds, and it installs without any
other package.

```sh
pip install rodmena-bloomfilter
```

A Bloom filter tells you whether you have seen a key before. It keeps a few bits for each
key, however large the keys are. A key you added is reported present every time. A key you never
added is sometimes reported present as well, at a rate you choose when you create the filter.

```python
from rodmena_bloomfilter import BloomFilter

seen = BloomFilter(capacity=1_000_000, fpr=0.001)
seen.add("alice@example.com")

assert "alice@example.com" in seen
assert "bob@example.com" not in seen
assert round(seen.size_in_bytes / 2**20, 2) == 1.71   # a million keys in 1.71 MiB
```

People use one to skip work for keys they have already handled and to keep lookups for absent
keys away from a slow store. It also finds duplicates in a stream that is too large to hold in a
set.

## The four filters

| Class | Use it when | Memory for a million keys at 1 % |
|---|---|---|
| `BloomFilter` | you know roughly how many keys there will be | 1.15 MiB |
| `BlockedBloomFilter` | the filter is larger than the CPU cache and lookups must be fast | 1.21 MiB |
| `CountingBloomFilter` | keys have to be removed again | 4.58 MiB |
| `ScalableBloomFilter` | you cannot say how many keys there will be | grows as keys arrive |

[Choosing a filter](choosing-a-filter.md) explains the differences and how to size each one.

## The guide

- [Getting started](getting-started.md): install the package and build your first filter in five
  minutes.
- [Choosing a filter](choosing-a-filter.md): the four classes, capacity, the false-positive rate
  and memory.
- [Keys and batch calls](keys-and-batch-calls.md): what can be a key, adding and testing many keys
  in one call, and the buffer calls for the largest workloads.
- [Saving and sharing](saving-and-sharing.md): snapshots, filters that live in a file, copies,
  pickling, and combining two filters.
- [Threads and processes](threads-and-processes.md): what may run at the same time, `fork`, and
  several processes on one file.
- [API reference](api-reference.md): every class, method, property and exception.
- [Performance](performance.md): what was measured, against which libraries, and how to get the
  most out of the library.
- [Limits and safety](limits-and-safety.md): what to know before you rely on it, and what has not
  been verified.
- [How it works](how-it-works.md): hashing, the layout of each filter, sizing, and the file format.
- [Release notes](release-notes.md): what 1.0.0 contains and what later 1.x versions keep.

## What the library promises

A key whose `add` has returned is reported present until you remove it, clear the filter or
intersect it with another. At `capacity` distinct keys the false-positive rate is at most `fpr`.
A given `capacity` and `fpr` give the same number of bits on every build, and every 1.x release
reads the snapshots and filter files written by every other 1.x release.

The exact wording of each promise, and the conditions under which it stops holding, is on the
[Limits and safety](limits-and-safety.md) page.

## Project

- Package: [rodmena-bloomfilter on PyPI](https://pypi.org/project/rodmena-bloomfilter/)
- Source: [github.com/rodmena-limited/rodmena-bloomfilter](https://github.com/rodmena-limited/rodmena-bloomfilter)
- Licence: Apache-2.0. The hash function is XXH3 from xxHash (BSD-2-Clause), included in the source.
- Made by Rodmena Limited.
