# Choosing a filter

The library has four classes. They share one set of methods, and they differ in what they cost
and in what you can do with a key after adding it.

| Class | What sets it apart | Bits per key at 1 % | File-backed | Several writers at once |
|---|---|---|---|---|
| `BloomFilter` | the least memory for a given rate | 9.6 | yes | with `concurrent=True` |
| `BlockedBloomFilter` | a lookup touches one 64-byte block of memory | 10.1 | yes | with `concurrent=True` |
| `CountingBloomFilter` | keys can be removed | 38.4 | yes | no |
| `ScalableBloomFilter` | grows when it fills | about 19 after growing | no | no |

## Capacity and rate

Every filter is created from two numbers. `capacity` is how many distinct keys you expect to add.
`fpr` is the false-positive rate you accept once that many keys are in. The default is 0.01,
which is one wrong "present" in a hundred lookups of absent keys.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1_000_000, 0.01)
f.update(range(1_000_000))                               # fill it to capacity

wrong = sum(f.contains_many(range(1_000_000, 1_200_000)))  # 200,000 keys that were never added
assert 0.008 < wrong / 200_000 < 0.012
```

Below capacity the rate is lower than `fpr`, and above capacity it rises. A filter sized for a
million keys at 1 % has a rate of about 0.025 % when half full and about 16 % when it holds two
million. The filter never refuses a key. If you may overshoot by a wide margin, size for the
larger number or use `ScalableBloomFilter`.

```python
from rodmena_bloomfilter import BloomFilter

half, double = BloomFilter(1_000_000, 0.01), BloomFilter(1_000_000, 0.01)
half.update(range(500_000))
double.update(range(2_000_000))

assert 0.0002 < half.estimated_fpr() < 0.0003
assert 0.15 < double.estimated_fpr() < 0.17
```

`capacity` may be anything from 1 to 2**40. `fpr` may be anything from 2**-30 to 0.5, and for the
blocked filter at most 2**-4 (0.0625).

### The rate you get

The rate you ask for is rounded down to the nearest value of the form 2**(-j/32). The filter is
therefore up to 2.1 % stricter than you asked, and the `fpr` property reports the value in use.
Because of this rounding, a given `capacity` and `fpr` produce the same filter on every build of
the library, which is what lets one build read another's files.

```python
from rodmena_bloomfilter import BloomFilter

assert round(BloomFilter(1000, 0.01).fpr, 6) == 0.009914
assert BloomFilter(1000, 0.5).fpr == 0.5
```

## Memory

The cost depends on the rate and hardly at all on the keys themselves. A 16-byte key and a
4-kilobyte key take the same number of bits.

| Rate asked | `BloomFilter` bits per key | `BlockedBloomFilter` bits per key | Blocked costs |
|---|---|---|---|
| 0.05 | 6.3 | 7.1 | 12.6 % more |
| 0.01 | 9.6 | 10.1 | 5.3 % more |
| 0.001 | 14.4 | 15.7 | 9.4 % more |
| 0.0001 | 19.2 | 22.9 | 19.4 % more |
| 0.000001 | 28.8 | 39.0 | 35.7 % more |
| 0.000000001 | 43.1 | 81.1 | 88.0 % more |

`CountingBloomFilter` takes four times the memory of `BloomFilter` at the same rate, because it
keeps a 4-bit counter where `BloomFilter` keeps one bit.

```python
from rodmena_bloomfilter import BloomFilter, BlockedBloomFilter, CountingBloomFilter

million = 1_000_000
assert round(BloomFilter(million, 0.01).num_bits / million, 1) == 9.6
assert round(BlockedBloomFilter(million, 0.01).num_bits / million, 1) == 10.1
assert round(BloomFilter(million, 0.001).size_in_bytes / 2**20, 2) == 1.71
ratio = CountingBloomFilter(million, 0.01).size_in_bytes / BloomFilter(million, 0.01).size_in_bytes
assert abs(ratio - 4) < 0.001
```

`size_in_bytes` is the memory the filter holds for its bits. `num_bits` is the number of
positions, and `num_hashes` is the number of bits set for each key.

## BloomFilter

The standard filter and the right default. Each key sets `num_hashes` bits spread over the whole
array, 7 of them at a rate of 1 %. Once the array is larger than the CPU cache, each of those bits
is likely to be in memory the processor has not loaded yet.

## BlockedBloomFilter

All the bits of a key sit in one block of 64 bytes, the size of a cache line, and a lookup reads
only that block. On filters of 256 MiB the measured cost of a lookup was a quarter of the standard
filter's ([Performance](performance.md)). In return it needs more memory at the same rate, as the
table shows, and it does not accept rates above 2**-4.

Choose it when the filter is far larger than the CPU cache and lookups dominate. For a filter of
a few megabytes the standard one is as fast and smaller.

## CountingBloomFilter

Use it when keys leave the set as well as enter it, for example sessions that expire.

```python
from rodmena_bloomfilter import CountingBloomFilter

sessions = CountingBloomFilter(100_000)
sessions.add("token-1")
sessions.add("token-1")                 # added twice

assert sessions.remove("token-1") is True
assert "token-1" in sessions            # one add is still outstanding
assert sessions.remove("token-1") is True
assert "token-1" not in sessions
assert sessions.remove("token-1") is False   # nothing left to remove
```

Two rules come with it. Remove only keys you added. `remove` cannot tell a key you added from a
false positive, and removing a key that was never added lowers counters that belong to other
keys, which can then be reported absent. The second rule concerns very popular positions. A
counter that reaches 15 stays at 15 from then on, because the filter no longer knows how many
keys share it. No key is lost that way, and the position stays occupied after the keys are
removed.

## ScalableBloomFilter

Use it when you cannot estimate the number of keys. It starts with one stage sized for
`initial_capacity`. When that stage has taken its keys, the filter opens a second stage of twice
the capacity, then a third of twice that. The rate you asked for holds across all the stages
together.

```python
from rodmena_bloomfilter import BloomFilter, ScalableBloomFilter

log = ScalableBloomFilter(1000, 0.01)
log.update(range(50_000))               # fifty times the initial capacity

assert log.num_stages == 6
assert log.capacity == 63_000           # 1000 + 2000 + 4000 + 8000 + 16000 + 32000
assert 49_999 in log

right_sized = BloomFilter(50_000, 0.01)
assert 1.9 < log.size_in_bytes / right_sized.size_in_bytes < 2.0
```

After growing to 50,000 keys this filter uses about twice the memory of a
`BloomFilter` created for 50,000 keys, because each new stage has to be stricter than the last
and the newest stage is partly empty. A lookup may also have to visit every stage. When you can
estimate the number of keys within a factor of two, a `BloomFilter` sized for the upper estimate
is smaller and faster.

`kind="blocked"` builds the stages as blocked filters. A scalable filter lives in memory only,
and it stops growing with `OverflowError` after 40 stages or when the next stage would hold more
than 2**40 keys.

## How full is it

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1_000_000, 0.01)
f.update(range(250_000))

assert 0.15 < f.fill_ratio < 0.17                    # share of the bits that are set
assert 249_000 < f.estimate_count() < 251_000        # distinct keys added, estimated from the bits
assert f.estimated_fpr() < 0.00001                   # the rate the filter has now
```

A filter does not store its keys and cannot list them or count them exactly. `estimate_count()`
works from how full the bit array is, and for a filter at or below capacity it is usually within
a fraction of a percent.
