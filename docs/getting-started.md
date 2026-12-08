# Getting started

This page takes you from an empty environment to a working filter in about five minutes. Each
block below is a complete program that you can paste into a file and run.

## 1. Install

You need Linux on x86-64 and CPython 3.10 or later.

```sh
pip install rodmena-bloomfilter
```

The package has no dependencies, and `pip` downloads a ready-built wheel. Check the installation:

```python
import rodmena_bloomfilter

assert rodmena_bloomfilter.__version__ == "1.1.0"
```

## 2. Create a filter and add keys

A filter is created for a number of keys and a false-positive rate. This one expects up to 100,000
keys and accepts one wrong "present" in a thousand lookups of keys that were never added.

```python
from rodmena_bloomfilter import BloomFilter

visited = BloomFilter(capacity=100_000, fpr=0.001)

visited.add("https://example.com/")
visited.add("https://example.com/about")

assert "https://example.com/" in visited            # added, so it is found
assert "https://example.com/pricing" not in visited # never added
```

`in` gives one of two answers. `False` is certain, and it means the key was never added. `True` means the key
was added, or, at the rate you chose, that it only looks that way.

Keys can be `str`, `bytes` or `int`.

## 3. Use the answer of `add`

`add` returns `True` when the key was new. One call therefore both tests and records a key, which
is the usual way to skip things you have already handled.

```python
from rodmena_bloomfilter import BloomFilter

seen = BloomFilter(capacity=100_000, fpr=0.001)
handled = []

for url in ["/a", "/b", "/a", "/c", "/b"]:
    if seen.add(url):          # True the first time this url appears
        handled.append(url)

assert handled == ["/a", "/b", "/c"]
```

## 4. Add and test many keys at once

When you have many keys, pass them all in one call. It is faster than a loop, and it accepts any
iterable, including a generator that reads from a file or a database.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(capacity=100_000, fpr=0.001)

new = f.update(f"user-{n}" for n in range(50_000))
assert new == 50_000                                  # how many were new

answers = f.contains_many(["user-7", "user-49999", "user-50000"])
assert answers == [True, True, False]
```

## 5. See what it costs

The memory a filter needs depends on the capacity and the rate. It does not depend on how long the
keys are.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(capacity=1_000_000, fpr=0.001)
assert round(f.size_in_bytes / 2**20, 2) == 1.71      # MiB, for a million keys

f.update(range(250_000))
assert 249_000 < f.estimate_count() < 251_000         # about how many keys are in it
assert f.estimated_fpr() < f.fpr                      # below capacity the rate is lower
```

A Python `set` of a million 24-character strings takes about 94 MiB. The filter takes 1.71 MiB
because it stores no keys, and for the same reason it cannot list them or delete one.

## 6. Keep it between runs

`save` writes the filter to a file and `load` reads it back.

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

path = os.path.join(tempfile.mkdtemp(), "visited.snap")

f = BloomFilter(capacity=100_000, fpr=0.001)
f.update(["/a", "/b", "/c"])
f.save(path)

later = BloomFilter.load(path)                        # in another run of the program
assert "/a" in later and "/z" not in later
```

## Which filter do I need?

`BloomFilter`, used above, is the right choice most of the time. The library has three more:

| If you need | Use |
|---|---|
| to remove keys again | `CountingBloomFilter` |
| a filter that grows, because you cannot say how many keys will come | `ScalableBloomFilter` |
| the fastest lookups in a filter of hundreds of megabytes | `BlockedBloomFilter` |

```python
from rodmena_bloomfilter import CountingBloomFilter, ScalableBloomFilter

sessions = CountingBloomFilter(capacity=10_000)
sessions.add("token-1")
sessions.remove("token-1")
assert "token-1" not in sessions

log = ScalableBloomFilter(initial_capacity=1000)
log.update(range(20_000))                             # twenty times the initial capacity
assert 19_999 in log and log.num_stages > 1
```

## Where to go next

- [Choosing a filter](choosing-a-filter.md) explains capacity, rate and memory, and when each of
  the four classes fits.
- [Keys and batch calls](keys-and-batch-calls.md) covers key types and the calls for large
  volumes.
- [Saving and sharing](saving-and-sharing.md) covers snapshots and filters shared between
  processes through a file.
- [Threads and processes](threads-and-processes.md) says what may run at the same time.
- [Columns of data](columns-of-data.md) is for filters over column values, built from whole
  columns.
- [Limits and safety](limits-and-safety.md) is the page to read before you rely on a filter in
  production.
- The [API reference](api-reference.md) lists every class and method.
