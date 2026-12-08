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
`&=` raise `FilterStateError`, because another thread could be in the middle of adding a key.
Because `FilterStateError` is a `ValueError`, code written for 1.0.0 that catches `ValueError`
still catches it.

A reader that runs while a key is being added may see that key as absent until its `add` returns.
Once `add` has returned, every thread sees the key.

### On builds with a GIL

On the ordinary CPython build only one thread runs Python code at a time. A call that is given
more than 4,096 bytes of input in a buffer releases the GIL while it works through them, and then
it runs in parallel with your other threads on other cores:

- `contains_fixed`, `count_fixed`, `contains_var` and `count_var`, on any filter and on a
  `FilterView`;
- `add_fixed` and `add_var`, on a `concurrent=True` filter with every supported CPython, and on any
  filter with CPython 3.13 or later;
- `add` and `in` with one key longer than 4,096 bytes;
- `from_bytes` and `FilterView(...)` with a snapshot longer than 4,096 bytes.

The threshold is in bytes. Release 1.0.0 counted items, and a buffer of 4,000 keys of 1 KiB each
was worked through there with the GIL held.

Before CPython 3.13 the GIL is what keeps two adds to a default filter apart, which is why
`add_fixed` and `add_var` on such a filter keep it there. From 3.13 the filter has a lock of its
own, and a buffer add that works without the GIL takes it for 256 keys at a time. A call made
with the GIL held takes no lock while no buffer add is at work on the same filter.

When another thread writes to a default filter that a buffer add is working on, the buffer add
takes the GIL back within 256 keys and goes on under it. The two threads then share the GIL as
they did in 1.0.0. After four of its pauses the buffer add leaves the GIL again. Each further
time it is called back within the same call it stays twice as long, up to 64 pauses. Measured
with the CPython 3.13 wheel on a 4-core laptop, one thread adding single keys beside a thread
adding a million keys at a time managed 1.58 million adds a second, and 1.79 million with 1.0.0.
Writers that should add on several cores at the same time need a `concurrent=True` filter.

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

`close()` makes every later call on the filter raise `FilterStateError`, which is a `ValueError`
and a `RuntimeError`. It waits for adds that are in progress on other threads before it returns,
and for a file-backed filter it releases the lock on the file. The memory itself is freed when the object is destroyed. Closing twice is harmless, and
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

After `fork`, a file-backed filter is unusable in the child. Every call raises `FilterStateError`
with a message that says to open the file again, and doing so gives the child its own handle and
its own lock. The parent's handle is unaffected.

The rule exists because a lock inherited through `fork` would belong to both processes, and
neither could then tell whether it was the only writer. Filters in memory are copied into the
child, like any Python object.

A filter in memory works in the child even when another thread of the parent was adding to it at
the moment of the `fork`. The child holds the bits as they were at that moment, and its `add`,
`to_bytes` and `close` return. In release 1.0.0 the child's `close()` of a `concurrent=True` filter
could wait forever in that case, and this is fixed in 1.1.0.

Of the keys that thread was adding, the child may hold some bits of one whose `add` had not
returned. A Scalable filter is the exception. It keeps a count of keys beside the bits of each
stage, and a snapshot whose count and bits disagree is refused. `fork` therefore waits for a
thread that is in the middle of adding to a Scalable filter or clearing one. The wait lasts for
at most 256 keys or one `clear`, and the child then holds each of those keys whole or not at all.

With `multiprocessing`, pass the path to the worker and open the file inside it, as the example
does. That works under every start method.

## Summary

| You want | Do this |
|---|---|
| many threads reading, one adding | nothing special |
| many threads adding | `concurrent=True` |
| buffer lookups in parallel on a GIL build | `contains_fixed` / `count_fixed` over more than 4,096 bytes of keys |
| many processes reading one filter | a file, `open(path, readonly=True)` in each |
| many processes adding | a file, `open(path, concurrent=True)` in each |
| a worker pool | pass the path and open it in the worker |
