# Recipes

Complete, working answers to common tasks. Each block runs as it stands.

## Remove duplicates from a stream

`add` returns `True` the first time it sees a key. Use that as the test.

```python
from rodmena_bloomfilter import BloomFilter

def unique(items, expected=1_000_000, fpr=0.0001):
    """Yield each item the first time it appears."""
    seen = BloomFilter(expected, fpr)
    for item in items:
        if seen.add(item):
            yield item

events = ["a", "b", "a", "c", "b", "a", "d"]
assert list(unique(events)) == ["a", "b", "c", "d"]
```

At the rate chosen here, about one new item in 10,000 is mistaken for a repeat and dropped once the
filter is full. Lower `fpr` if that is too many, or keep the filter as a first test and confirm
"seen before" against an exact store.

## Keep pointless lookups away from a slow store

Put every key of the store into a filter, and ask the filter first.

```python
from rodmena_bloomfilter import BloomFilter

class Guarded:
    """Wraps a slow lookup and skips it for keys that cannot be there."""

    def __init__(self, fetch, keys, capacity, fpr=0.01):
        self.fetch = fetch
        self.filter = BloomFilter(capacity, fpr)
        self.filter.update(keys)
        self.skipped = 0

    def get(self, key):
        if key not in self.filter:
            self.skipped += 1
            return None
        return self.fetch(key)

    def put(self, key):
        self.filter.add(key)        # call this whenever a key is written to the store

store = {"alice": 1, "bob": 2}
guard = Guarded(store.get, store, capacity=1000)

assert guard.get("alice") == 1
assert guard.get("mallory") is None and guard.skipped == 1
```

Remember to add a key to the filter when you write it to the store. A key that is in the store and
missing from the filter would be reported absent.

## Build once, load everywhere

A job builds the filter and saves a snapshot. Every worker loads the snapshot when it starts.

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

path = os.path.join(tempfile.mkdtemp(), "blocklist.snap")

# The nightly job.
blocklist = BloomFilter(capacity=500_000, fpr=0.001)
blocklist.update(f"bad-domain-{n}.example" for n in range(500_000))
blocklist.save(path)

# Each worker, at start-up.
loaded = BloomFilter.load(path)
assert "bad-domain-1234.example" in loaded
assert "good-domain.example" not in loaded
```

`save` replaces the file in one step. A worker that loads while the job is saving gets the old
snapshot or the new one, complete.

## Share one growing filter between processes

When the filter keeps changing, keep it in a file and let every process open that file.

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

path = os.path.join(tempfile.mkdtemp(), "seen.rbf")

# Once, when the service is set up.
BloomFilter.create(path, capacity=1_000_000, fpr=0.001).close()

# The one process that writes.
writer = BloomFilter.open(path)
writer.add("order-1001")

# Any number of processes that read.
reader = BloomFilter.open(path, readonly=True)
assert "order-1001" in reader

writer.add("order-1002")
assert "order-1002" in reader        # visible at once, without reloading
writer.close()
```

For several writing processes, create and open the file with `concurrent=True`
([Threads and processes](threads-and-processes.md)).

## Merge filters built on several machines

Create the filters with the same capacity, rate and seed. Send snapshots, and combine them with
`|`.

```python
from rodmena_bloomfilter import BloomFilter

def build(keys):
    f = BloomFilter(capacity=100_000, fpr=0.01)    # the same arguments on every machine
    f.update(keys)
    return f.to_bytes()                            # bytes to send over the network

from_machine_a = build(range(0, 30_000))
from_machine_b = build(range(30_000, 60_000))

merged = BloomFilter.from_bytes(from_machine_a)
merged |= BloomFilter.from_bytes(from_machine_b)

assert all(merged.contains_many(range(60_000)))
```

Size each filter for the total number of keys across all machines, since the merged filter holds
them all.

## Track things that expire

`CountingBloomFilter` lets you take a key out again.

```python
from rodmena_bloomfilter import CountingBloomFilter

active = CountingBloomFilter(capacity=50_000, fpr=0.001)

def log_in(token):
    active.add(token)

def log_out(token):
    active.remove(token)

log_in("session-a")
log_in("session-b")
log_out("session-a")

assert "session-a" not in active and "session-b" in active
```

Call `remove` only for a key you added, and once per `add`.

## Remember only the recent past

A filter cannot forget individual old keys. To keep a window of time, keep several filters, one
per period, and drop the oldest.

```python
from collections import deque
from rodmena_bloomfilter import BloomFilter

class RecentKeys:
    """Remembers the keys of the last `periods` periods."""

    def __init__(self, periods, capacity_per_period, fpr=0.001):
        self.capacity, self.fpr = capacity_per_period, fpr
        self.filters = deque([BloomFilter(self.capacity, self.fpr)], maxlen=periods)

    def add(self, key):
        self.filters[-1].add(key)

    def __contains__(self, key):
        return any(key in f for f in self.filters)

    def next_period(self):
        """Call once per period: the oldest filter falls off the end."""
        self.filters.append(BloomFilter(self.capacity, self.fpr))

recent = RecentKeys(periods=3, capacity_per_period=10_000)
recent.add("monday")
recent.next_period()
recent.add("tuesday")
assert "monday" in recent and "tuesday" in recent

recent.next_period()
recent.next_period()                  # monday's filter is now gone
assert "monday" not in recent and "tuesday" in recent
```

The false-positive rate of the whole window is about the rate of one filter multiplied by the
number of filters.

## Load millions of fixed-size keys quickly

When the keys are numbers or fixed-length records in one block of memory, pass the block.

```python
import array
from rodmena_bloomfilter import BlockedBloomFilter

user_ids = array.array("q", range(1, 2_000_001))        # two million int64 values
f = BlockedBloomFilter(capacity=2_000_000, fpr=0.001)

f.add_fixed(user_ids, 8, domain="int")

assert 1_500_000 in f                                    # the same key as the Python int
assert f.count_fixed(user_ids, 8, domain="int") == 2_000_000
```

You can pass a NumPy array with `dtype=int64`, or a memory-mapped file of 8-byte records, in place
of the `array`.

## Grow without knowing the final size

```python
from rodmena_bloomfilter import ScalableBloomFilter

seen = ScalableBloomFilter(initial_capacity=10_000, fpr=0.001)
for batch_start in range(0, 200_000, 10_000):            # keys keep arriving
    seen.update(range(batch_start, batch_start + 10_000))

assert 199_999 in seen
assert seen.num_stages == 5 and seen.capacity == 310_000
```

## Watch how full a filter is

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(capacity=100_000, fpr=0.01)
f.update(range(120_000))                                 # more than it was built for

report = {
    "keys (estimated)": round(f.estimate_count()),
    "share of capacity": round(f.estimate_count() / f.capacity, 2),
    "rate now": round(f.estimated_fpr(), 4),
    "rate promised": round(f.fpr, 4),
}
assert report["share of capacity"] == 1.2
assert report["rate now"] > report["rate promised"]      # time to build a larger filter
```

[Running in production](running-in-production.md) says which of these numbers to alert on.

## Use keys from people you do not trust

If outsiders choose the keys, pass each key through a keyed hash first. The filter then sees
values an attacker cannot predict.

```python
import hashlib, hmac, os
from rodmena_bloomfilter import BloomFilter

secret = os.urandom(32)                                  # keep this private, and keep it between runs

def protect(key: str) -> bytes:
    return hmac.new(secret, key.encode(), hashlib.sha256).digest()

f = BloomFilter(capacity=100_000, fpr=0.001)
f.add(protect("user-supplied-value"))

assert protect("user-supplied-value") in f
assert protect("something-else") not in f
```

The reason is explained under [Limits and safety](limits-and-safety.md).
