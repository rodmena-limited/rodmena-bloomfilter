# Running in production

This page is for the people who deploy and operate a service that uses the library. It covers how
to size a filter, what to monitor, where to keep the files, and what to do when something goes
wrong.

## Sizing

1. Estimate the largest number of distinct keys the filter will hold during its life. Add
   headroom, 20 to 50 % is usual, because the rate rises quickly beyond capacity.
2. Decide what a false positive costs and choose the rate from that
   ([Concepts](concepts.md)).
3. Check the memory before you deploy:

```python
from rodmena_bloomfilter import BloomFilter

expected_keys, headroom, rate = 40_000_000, 1.25, 0.001
f = BloomFilter(int(expected_keys * headroom), rate)

assert round(f.size_in_bytes / 2**20) == 86          # MiB
```

A filter cannot be resized. When the number of keys outgrows it, build a larger one from the
source of the keys and switch over. If there is no such source, or the growth cannot be
predicted, use `ScalableBloomFilter` from the start.

## What to monitor

Three numbers describe the state of a filter. Export them to your metrics system on a timer.

| Metric | Call | Meaning |
|---|---|---|
| Keys held | `estimate_count()` | estimated number of distinct keys added |
| Fill | `fill_ratio` | share of bits set; about 0.52 for a standard filter at capacity |
| Rate now | `estimated_fpr()` | the false-positive rate at this moment |

```python
from rodmena_bloomfilter import BloomFilter

def health(f):
    used = f.estimate_count() / f.capacity
    return {
        "keys": round(f.estimate_count()),
        "used": round(used, 3),
        "fill": round(f.fill_ratio, 3),
        "rate_now": f.estimated_fpr(),
        "rate_promised": f.fpr,
        "status": "ok" if used < 0.8 else "plan a larger filter" if used < 1.0 else "over capacity",
    }

f = BloomFilter(200_000, 0.01)
f.update(range(170_000))
assert health(f)["status"] == "plan a larger filter"
assert health(f)["rate_now"] < health(f)["rate_promised"]

f.update(range(170_000, 300_000))
assert health(f)["status"] == "over capacity"
assert health(f)["rate_now"] > 5 * health(f)["rate_promised"]
```

Suggested alerts:

- **Warning** when the estimated keys pass 80 % of capacity. There is time to build a
  replacement.
- **Critical** when `estimated_fpr()` exceeds the rate you promised your callers. The filter still
  works and never loses a key, but it now lets through more wasted work than you planned for.

Computing these numbers reads the whole bit array. On a filter of several gigabytes that takes a
moment, and once a minute is a sensible interval.

## Memory

A filter in memory holds `size_in_bytes` bytes for its whole life, allocated when it is created.
The amount does not grow as keys are added. `ScalableBloomFilter` is the exception, because it allocates a
new stage each time it grows.

A file-backed filter is mapped from its file. Its pages count towards the page cache, and the
kernel shares them between every process that has the file open. Ten workers reading one 1 GiB
filter file use 1 GiB between them. Tools that report memory per process will show the mapping in
each of them.

## Where to keep filter files

- **On a local disk.** Writers on NFS are refused, and other network file systems are untested.
- **In a directory the service owns.** Files are created with mode `0600`. Readers must run as the
  same user, or you must change the mode yourself after creating the file.
- **With room for the whole file.** `create` reserves the full size at once and fails with
  `OSError` if the disk cannot hold it. Where the file system honours the reservation, a
  file-backed filter does not fail later for lack of space. ZFS, btrfs and others that compress
  or copy on write may not honour it ([Limits and safety](limits-and-safety.md)).
- **Away from tools that rewrite files.** A program that truncates a mapped filter file ends every
  process that has it open. Exclude the directory from log rotation, cleanup jobs and
  synchronisation tools.

## Deploying with worker processes

Servers that fork workers (gunicorn, uWSGI, `multiprocessing`) need one rule: **open file-backed
filters in the worker, after the fork.** A file-backed filter that was opened before the fork
raises `FilterStateError` in the child.

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

path = os.path.join(tempfile.mkdtemp(), "shared.rbf")
BloomFilter.create(path, 100_000).close()

_filter = None

def get_filter():
    """Opens the file the first time it is needed in this process."""
    global _filter
    if _filter is None:
        _filter = BloomFilter.open(path, readonly=True)
    return _filter

assert get_filter() is get_filter()
assert "anything" not in get_filter()
```

Call a function like `get_filter()` from request handlers, or open the file in the server's
worker-start hook. Do not open it at import time in the parent.

Filters in memory behave differently. A filter loaded in the parent before the fork is inherited
by each worker as its own copy, and that is a good way to give read-only workers a prebuilt
filter.

## Backups and copies

A snapshot is a complete, checksummed copy. To back up a filter that lives in memory or in a file,
save a snapshot and back that up.

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

folder = tempfile.mkdtemp()
live = BloomFilter.create(os.path.join(folder, "live.rbf"), 10_000)
live.update(range(5000))

live.save(os.path.join(folder, "backup.snap"))          # safe while the filter is in use

restored = BloomFilter.load(os.path.join(folder, "backup.snap"))
assert all(restored.contains_many(range(5000)))
```

`save` can run while other threads add keys. The snapshot it writes is valid and holds every key
whose `add` had returned before `save` began.

Do not back up a live filter file by copying it with `cp` while a writer is active. The copy has no
checksum over its bits, and nothing would tell you if it were torn.

To restore into a live file, create a new file and add the snapshot to it:

```python
import os, tempfile
from rodmena_bloomfilter import BloomFilter

folder = tempfile.mkdtemp()
original = BloomFilter(10_000)
original.update(range(5000))
original.save(os.path.join(folder, "backup.snap"))

snapshot = BloomFilter.load(os.path.join(folder, "backup.snap"))
live = BloomFilter.create(os.path.join(folder, "live.rbf"), snapshot.capacity, snapshot.fpr, seed=snapshot.seed)
live |= snapshot                                         # the bits of the snapshot, into the file

assert live.to_bytes() == snapshot.to_bytes()
```

## Replacing a filter without downtime

1. Build the new filter under a new file name.
2. Tell the workers to open the new file. A configuration reload or a restart both do it.
3. Delete the old file when no process has it open any more.

For snapshots the swap is simpler. `save` over the old path replaces it in one step, and workers
pick up the new version the next time they call `load`.

## Durability

| Event | Effect on a file-backed filter |
|---|---|
| The writing process crashes or is killed | nothing is lost: every key whose `add` returned is in the file |
| The machine loses power | keys added since the last `flush()` may be lost; the file itself stays valid |
| The disk corrupts a byte of the header | `open` raises `CorruptFilterError` |
| The disk corrupts a byte of the bits | not detected; restore from a snapshot if you suspect it |

Call `flush()` at the points where your service must not lose what it has added, for example at
the end of a batch. The power-loss row describes the design, and it has not been tested by cutting
the power ([Limits and safety](limits-and-safety.md)).

## Upgrading the library

Releases within 1.x read each other's files and keep the documented interface. Upgrade the
package, restart the workers, and keep using the same files. A mixed fleet, with some workers on
an older 1.x release, can share one filter file during the rollout.

## When something goes wrong

| Symptom | Likely cause | Action |
|---|---|---|
| `LockedError` when a writer starts | another writer still has the file open | find it; if it has gone, the lock goes with it within a second |
| `FilterStateError` mentioning a forked child | the file was opened before the fork | open it in the worker |
| `CorruptFilterError` on `load` or `open` | the file is damaged or is not a filter | restore from the last good snapshot or rebuild |
| More false positives than promised | the filter is over capacity | check `estimate_count()`; build a larger filter |
| A process ends with `SIGBUS` | another program truncated the filter file | restore the file; keep other tools away from it |
| `MemoryError` at creation | the bit array does not fit in memory | lower the capacity or raise the rate; consider a file-backed filter |

The [Troubleshooting and FAQ](troubleshooting-and-faq.md) page lists every error message with its
cause.
