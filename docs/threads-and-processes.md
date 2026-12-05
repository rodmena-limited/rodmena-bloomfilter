# Threads and processes

## Threads

Any number of threads may read a filter while one thread adds to it, and reading takes no lock.

What happens when two threads add at the same moment depends on how the filter was created.

| Created with | Two threads adding at once |
|---|---|
| nothing extra (the default) | adds are done one at a time, and no key is lost |
| `concurrent=True` | both proceed together, and no key is lost |

Both settings are safe, and they differ in speed when several threads add heavily. With
`concurrent=True` the threads do not queue behind one another. `BloomFilter` and `BlockedBloomFilter`
accept the argument. `CountingBloomFilter` and `ScalableBloomFilter` do their adds one at a time.

```python
import threading
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(400_000, 0.01, concurrent=True)

def worker(start):
    f.update(range(start, start + 100_000))

threads = [threading.Thread(target=worker, args=(n * 100_000,)) for n in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()

assert all(f.contains_many(range(400_000)))     # nothing was lost
```

A `concurrent=True` filter has two restrictions: `clear()` and the in-place operators `|=` and
`&=` raise `ValueError`, because another thread could be in the middle of adding a key.

A reader that runs while a key is being added may see that key as absent until its `add` returns.
Once `add` has returned, every thread sees the key.

### On builds with a GIL

On the ordinary CPython build only one thread runs Python code at a time. The calls that work
through a buffer release the GIL when they have 4,096 items or more, and then they run in parallel
with your other threads on other cores:

- `contains_fixed` and `count_fixed`, on any filter;
- `add_fixed`, on a `concurrent=True` filter.

The other calls keep the GIL while they run. A long `update` or `contains_many` pauses about
every 1.5 switch intervals, which is 7.5 ms with Python's default setting, to let waiting threads
run. Measured with the release wheels on CPython 3.10 and 3.12, the longest wait of another thread
during a 3-million-key `update` had a median of 10 ms. During plain Python code of the same
duration it was 5 to 6 ms ([Performance](performance.md)).

### On free-threaded builds

Wheels are provided for the free-threaded builds of CPython 3.14 and 3.15, and the library runs
there without bringing the GIL back. The table above holds unchanged. The default filter
serialises its adds with a lock of its own, and a `concurrent=True` filter lets threads add in
parallel on separate cores.

### Signals

A long batch call notices signals at each pause. Ctrl-C interrupts a long `update` or `add_fixed`
with `KeyboardInterrupt` within a tenth of a second, and the keys processed before the
interruption stay in the filter.

### Closing

`close()` makes every later call on the filter raise `ValueError`. It waits for adds that are in
progress on other threads before it returns, and for a file-backed filter it releases the lock on
the file. The memory itself is freed when the object is destroyed. Closing twice is harmless, and
the properties (`capacity`, `fpr`, `closed` and the rest) stay readable.

## Processes

Processes share a filter through a file ([Saving and sharing](saving-and-sharing.md)). Each
process calls `open` on the same path and gets its own handle on the same bits.

| Pattern | How to open |
|---|---|
| one writer, many readers | the writer with `open(path)`, the readers with `open(path, readonly=True)` |
| several writers | every writer with `open(path, concurrent=True)` |

```python
import multiprocessing, os, tempfile
from rodmena_bloomfilter import BloomFilter

def add_range(path, start):
    f = BloomFilter.open(path, concurrent=True)
    f.update(range(start, start + 10_000))
    f.close()

if __name__ == "__main__":
    path = os.path.join(tempfile.mkdtemp(), "shared.rbf")
    BloomFilter.create(path, 40_000, 0.01, concurrent=True).close()

    context = multiprocessing.get_context("spawn")
    workers = [context.Process(target=add_range, args=(path, n * 10_000)) for n in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()

    assert all(BloomFilter.open(path, readonly=True).contains_many(range(40_000)))
```

Four processes writing to one `concurrent=True` file leave exactly the bits that one process
would have written with the same keys.

The locks that keep a second ordinary writer out are advisory. They bind programs that use this
library and do nothing against a program that opens the file by other means.

### `fork`

After `fork`, a file-backed filter is unusable in the child. Every call raises `ValueError` with
a message that says to open the file again, and doing so gives the child its own handle and its
own lock. The parent's handle is unaffected.

The rule exists because a lock inherited through `fork` would belong to both processes, and
neither could then tell whether it was the only writer. Filters in memory are copied into the
child, like any Python object.

With `multiprocessing`, pass the path to the worker and open the file inside it, as the example
does. That works under every start method.

## Summary

| You want | Do this |
|---|---|
| many threads reading, one adding | nothing special |
| many threads adding | `concurrent=True` |
| buffer lookups in parallel on a GIL build | `contains_fixed` / `count_fixed` with 4,096 items or more |
| many processes reading one filter | a file, `open(path, readonly=True)` in each |
| many processes adding | a file, `open(path, concurrent=True)` in each |
| a worker pool | pass the path and open it in the worker |
