# Performance

The figures on this page were measured on 5 December 2026 with the published 1.0.0 wheel for
CPython 3.13 on one laptop, an Intel Core i7-6600U. They tell you how the library compares with
others on that machine. Your own hardware will give different absolute numbers.

## How it was measured

Each row compares this library with another one doing the same operation on the same keys.
Both filters are created for the same capacity and rate. The two take turns in alternating order, on
one pinned CPU core. The cost is counted in CPU cycles per key by the processor's own counters,
which are steadier than a clock on a busy machine. A pass that the operating system interrupted
is thrown away together with its partner.

A row is a win when the whole 95 % confidence interval of the ratio is above 1, a loss when it is
entirely below 1, and inconclusive otherwise. Filters hold 100,000 keys at a rate of 1 %. Keys are
16-byte `bytes`, 16-character `str` and `int`, created fresh for every pass.

## Against other libraries

Of 60 planned rows, 48 could be measured. All 48 were wins, and none was inconclusive. The other
12 could not be run because the other library does not offer the operation.

| Library | Rows | Its cost divided by ours, smallest to largest |
|---|---|---|
| rbloom | 12 | 1.45 to 2.72 |
| fastbloom-rs | 12 | 1.44 to 4.50 |
| pybloomfiltermmap3 | 12 | 2.04 to 9.22 |
| simplebloom | 3 | 7.76 to 10.17 |
| pybloom-live | 9 | 30.1 to 58.1 |

The closest row was `update` with `int` keys against fastbloom-rs, at 1.44 with an interval of
1.26 to 1.65.

One point about rbloom deserves a mention. For a key object it has seen before, rbloom reuses the
hash that Python has already cached on the object and does no hashing of its own. The
measurements above create new key objects for every pass. A program that tests the same key
objects again and again will see rbloom do better than these rows suggest.

## What each call costs

Cycles per key for `BloomFilter` with 16-byte `bytes` keys, from the same runs:

| Operation | Cycles per key |
|---|---|
| `add(key)` | about 180 to 195 |
| `key in f`, key present | about 210 to 220 |
| `key in f`, key absent | about 180 |
| `update(keys)` | about 115 |

`update` costs about 35 % less per key than a loop around `add`, because the loop over the keys
runs in C. Absent keys are cheaper to test than present ones because the test stops at the first
bit that is not set.

The buffer calls remove the remaining per-key overhead of Python objects. Counted in machine
instructions per key, which do not depend on how busy the machine is:

| Call | Instructions per key |
|---|---|
| `add(key)`, `bytes` keys | 595 |
| `update(keys)`, `bytes` keys | 341 |
| `BloomFilter.add_fixed` | 251 |
| `BlockedBloomFilter.add_fixed` | 109 |
| `CountingBloomFilter.add_fixed` | 292 |
| `ScalableBloomFilter.add_fixed` | 486 |

## Large filters

Once a filter is much larger than the CPU cache, memory access dominates. Each bit of a key in a
`BloomFilter` is then likely to be a cache miss, and a `BlockedBloomFilter` has one miss per key.

On filters of 256 MiB and more, looking up present keys with `contains_fixed` cost 73 cycles per
key in a `BlockedBloomFilter` and 311 in a `BloomFilter`. The ratio is 0.25, with an interval of
0.23 to 0.29.

For adding, the library tells the processor ahead of time which memory the next few keys will
need. This applies to `update` and `add_fixed` on filters of 1 MiB and more. On 256 MiB filters
it brought `add_fixed` from 448 to 311 cycles per key for `BloomFilter` and from 109 to 65 for
`BlockedBloomFilter`. Those four figures come from development builds compared with each other
and were not repeated with the published wheel. Single calls to `add` cannot benefit, because
they see one key at a time.

## Other threads during a long call

On a build with a GIL, a long `update` gives way to other threads about every 7.5 ms. The table
shows the longest time another thread had to wait during an `update` of three million keys, and
during plain Python code of the same duration, as the median of 40 paired runs with the release
wheels.

| CPython | During `update` | During Python code |
|---|---|---|
| 3.10 | 10 ms | 6 ms |
| 3.12 | 10 ms | 5 ms |
| 3.13 | 25 ms | 16 ms |

The 3.13 run was made while the machine was busier, which lengthened both columns.

## Getting the most out of it

- Add and test in batches. `update` and `contains_many` beat a Python loop, and the `*_fixed`
  calls beat both when the keys are already in a buffer.
- For a filter far larger than the CPU cache, use `BlockedBloomFilter` if you can afford the extra
  memory.
- Size the filter for the keys you expect. An overfull filter is as fast as any other, but its
  false-positive rate climbs, and every false positive costs you the work the filter was meant to
  save.
- On a GIL build with several threads doing lookups, `contains_fixed`, `count_fixed`,
  `contains_var` and `count_var` run in parallel when given more than 4,096 bytes of keys.
- To ask a stored snapshot a few questions, use `FilterView`. It reads the bits in place where
  `from_bytes` first copies them all.
- Prefer `BloomFilter` over `ScalableBloomFilter` when you can estimate the number of keys. A
  scalable filter that has grown checks several stages for each key.

## Release 1.1.0 against 1.0.0

The figures above are those of 1.0.0. On 8 December 2026 a wheel of 1.1.0 for CPython 3.13, built
in the image the release wheels are built in, was measured against the 1.0.0 wheel on the same
laptop in the same session.

Against the other libraries the result is that of 1.0.0. Of the 60 planned rows, 48 rows could be
measured and all 48 were wins. The closest was `rbloom` on lookups of absent `int` keys, at
1.41 with an interval of 1.38 to 1.44.

One call with a 16-byte `bytes` key, in CPU cycles with the cost of the loop taken off. The two
wheels were measured in turn six times, and each figure is the median of the six rounds:

| Call | Cycles, 1.0.0 | Cycles, 1.1.0 | Change | Instructions, 1.0.0 / 1.1.0 |
|---|---|---|---|---|
| `add(key)` | 127 | 130 | +2.4 % | 409 / 432 |
| `add(key)`, `BlockedBloomFilter` | 79 | 84 | +6.1 % | 260 / 284 |
| `add(key)`, `CountingBloomFilter` | 167 | 181 | +8.3 % | 364 / 435 |
| `add(key)`, `ScalableBloomFilter` | 204 | 198 | -2.9 % | 464 / 494 |
| `add(key)`, `concurrent=True` | 283 | 281 | -0.7 % | 444 / 464 |
| `key in f`, key present | 151 | 152 | +0.6 % | 471 / 471 |

A single `add` takes more instructions than it did. It takes 2 % longer on a `BloomFilter`, 6 %
longer on a `BlockedBloomFilter` and 8 % longer on a `CountingBloomFilter`. On this laptop the
six rounds read between +3.8 % and +9.1 % for the Blocked filter and between +5.1 % and +10.4 %
for the Counting filter.

Machine instructions per key, which do not vary between runs:

| Call | 1.0.0 | 1.1.0 | Change |
|---|---|---|---|
| `add(key)` of a `bytes` key | 595 | 618 | +3.9 % |
| `update(keys)` of `bytes` keys | 341 | 346 | +1.5 % |
| `add_fixed`, `BloomFilter` | 251 | 223 | -11.3 % |
| `add_fixed`, `BlockedBloomFilter` | 109 | 82 | -25.2 % |
| `add_fixed`, `CountingBloomFilter` | 292 | 266 | -9.0 % |
| `add_fixed`, `ScalableBloomFilter` | 486 | 449 | -7.5 % |
| `add_fixed`, `concurrent=True` | 281 | 253 | -9.8 % |

The buffer calls take fewer instructions because the hash is compiled into their loop again.

The calls that go over a whole filter were timed on filters of 1 MiB and 64 MiB. `clear()` takes
1.8 to 2.4 times as long as in 1.0.0, 52 microseconds against 22 for 1 MiB of a `BloomFilter`,
because each word is now written atomically and another thread may read the filter meanwhile. `to_bytes` of
a `concurrent=True` filter of 1 MiB took 1.23 times as long. The other 23 rows of `copy`, `to_bytes`
and `save` took between 0.90 and 1.03 times what they took in 1.0.0.

One thread adding single keys to a filter while another adds a million keys at a time to it
manages 88 to 95 % of the adds per second it managed with 1.0.0
([Threads and processes](threads-and-processes.md)).

## What was not measured

- Any interpreter other than CPython 3.13 for the comparison with other libraries.
- Another library on a filter larger than the cache.
- `CountingBloomFilter`, `ScalableBloomFilter`, file-backed and `concurrent=True` filters against
  another library. No library in the comparison offers the same thing, and for these there are
  instruction counts only.
- Huge pages, because the test machine uses them for all memory and their effect could not be
  separated.
- Processors other than the one named at the top, and any ARM processor.

The measurement tool and its raw results are in the source repository, under `bench/`.
