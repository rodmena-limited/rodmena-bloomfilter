# Concepts

This page explains the ideas the rest of the documentation relies on. It assumes no earlier
knowledge of Bloom filters.

## What a Bloom filter is

A Bloom filter is a compact stand-in for a set. You add keys to it and later ask whether a key is
in it. Unlike a `set`, it does not keep the keys. It keeps a block of bits, and each key you add
switches a few of those bits on. To test a key, the filter looks at the bits that key would have
switched on.

- If one of those bits is off, the key was certainly never added.
- If all of them are on, the key was probably added. It is also possible that other keys happened
  to switch on the same bits.

The second case is called a **false positive**: the filter says "present" for a key that was never
added. The opposite mistake, saying "absent" for a key that was added, does not happen.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(capacity=1000, fpr=0.01)
f.update(f"member-{n}" for n in range(1000))

# Every key that was added is found.
assert all(f.contains_many(f"member-{n}" for n in range(1000)))

# Of 100,000 keys that were never added, about 1 % are reported present.
false_positives = sum(f.contains_many(f"stranger-{n}" for n in range(100_000)))
assert 500 < false_positives < 1500
```

## What you gain and what you give up

| | A Python `set` | A Bloom filter |
|---|---|---|
| Memory for a million 24-character strings | about 94 MiB | 1.15 MiB at a rate of 1 % |
| "Not in the set" | always correct | always correct |
| "In the set" | always correct | correct, except for the false-positive rate you chose |
| List or count the keys exactly | yes | no |
| Remove a key | yes | only with `CountingBloomFilter` |
| Share between processes | by copying | through a file, without copying |

A filter is the right tool when a wrong "present" only costs you some wasted work. It is the wrong
tool when a wrong "present" would be an error in itself, for example when deciding whether a
payment has already been made.

## The usual pattern

A filter sits in front of something slow or expensive and answers "is it worth asking?".

```python
from rodmena_bloomfilter import BloomFilter

database = {f"user-{n}": {"id": n} for n in range(10_000)}    # stands for a slow store
known = BloomFilter(capacity=10_000, fpr=0.01)
known.update(database)

queries = 0

def lookup(key):
    global queries
    if key not in known:        # certain: not in the store, so do not ask it
        return None
    queries += 1
    return database.get(key)    # asked for real; a false positive finds nothing here

assert lookup("user-42") == {"id": 42}
for n in range(10_000):
    lookup(f"visitor-{n}")      # 10,000 keys the store does not have

assert queries < 300            # the store was asked about 100 times in 10,000, plus the one hit
```

The filter turned 10,000 pointless queries into about a hundred. The false positives were
harmless, because the store itself gave the final answer for them.

## Capacity

`capacity` is the number of distinct keys the filter is built for. Adding the same key twice
counts once. The filter does not stop you at capacity, and nothing breaks when you pass it, but
the false-positive rate begins to climb. A filter at twice its capacity has a rate many times the
one you asked for.

Choose the capacity from the largest number of keys you expect and add some headroom. If you cannot
estimate it, use `ScalableBloomFilter`, which adds space as keys arrive.

## The false-positive rate

`fpr` is the share of absent keys that the filter wrongly reports present once it holds
`capacity` keys. With `fpr=0.01`, one lookup in a hundred of a key that was never added says
"present".

A lower rate costs more memory, though not much. Each factor of ten costs about 4.8 more bits
per key.

| Rate | Wrong "present" once in | Bits per key |
|---|---|---|
| 0.01 | 100 lookups | 9.6 |
| 0.001 | 1,000 lookups | 14.4 |
| 0.0001 | 10,000 lookups | 19.2 |
| 0.000001 | a million lookups | 28.8 |

To choose a rate, work out what a false positive costs you. If the filter guards a database query
that takes 5 ms and you look up a million absent keys a day, a rate of 1 % wastes 10,000 queries,
which is 50 seconds of database time. A rate of 0.1 % wastes 5 seconds and costs 0.6 MiB more per
million keys.

## "Definitely new"

`add` and `update` tell you which keys were new. Their answer follows the same one-sided rule.
When `add` returns `True`, the key was certainly not in the filter before. When it returns
`False`, the key was there already, or it is a new key that looked present. Counts of new keys are
therefore never too high, and near capacity they are slightly low.

## The seed

Every filter has a `seed`, 0 unless you choose another. Two filters with the same capacity, rate
and seed set exactly the same bits for the same keys, on any machine. That is what makes it
possible to combine filters built in different places, and to check one filter against another.

Change the seed when you want two filters whose false positives are independent of each other. A
key that is a false positive in one filter is then very unlikely to be one in the other.

## What a filter cannot do

- It cannot list its keys, return a key, or store a value alongside a key.
- It cannot tell you the exact number of keys. It can estimate it, usually within a fraction of a
  percent.
- It cannot be resized, and to change the capacity or the rate you build a new filter from the
  keys.
- Apart from `CountingBloomFilter`, it cannot forget a key.

## The four classes in one sentence each

- `BloomFilter` is the standard filter and the one to start with.
- `BlockedBloomFilter` answers lookups faster in very large filters and uses somewhat more memory.
- `CountingBloomFilter` lets you remove keys and uses four times the memory.
- `ScalableBloomFilter` grows by itself when you cannot say how many keys will come.

[Choosing a filter](choosing-a-filter.md) compares them in detail.
