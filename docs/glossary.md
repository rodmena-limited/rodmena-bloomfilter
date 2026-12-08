# Glossary

**Bit array.** The block of memory a filter consists of. Adding a key switches some of its bits
on.

**Block.** In a `BlockedBloomFilter`, a group of 512 bits (64 bytes) that holds all the bits of a
key. A lookup reads one block.

**Bloom filter.** A compact structure that answers "have I seen this key?" with either a certain
"no" or a probable "yes". Named after Burton H. Bloom, who described it in 1970.

**Capacity.** The number of distinct keys a filter is built to hold. The promised false-positive
rate applies when the filter holds that many keys.

**Concurrent filter.** A filter created with `concurrent=True`. Several threads or processes may
add to it at the same moment.

**Counter.** In a `CountingBloomFilter`, the 4-bit number kept at each position in place of a
single bit. It counts up when a key is added and down when one is removed.

**False negative.** A filter saying "absent" for a key that was added. The library does not
produce false negatives, with the one exception described for `CountingBloomFilter.remove`.

**False positive.** A filter saying "present" for a key that was never added.

**False-positive rate (`fpr`).** The share of lookups of absent keys that come back "present".
You choose it when you create a filter.

**File-backed filter.** A filter whose bits live in a file mapped into memory, made with `create`
and attached to with `open`. Several processes can share it.

**Fill ratio.** The share of a filter's bits that are switched on, from 0.0 to 1.0. A standard
filter at capacity has a fill ratio of about 0.52.

**Free-threaded build.** A build of CPython without the global interpreter lock, in which threads
run Python code in parallel. The library supports the free-threaded builds of 3.14 and 3.15.

**GIL.** The global interpreter lock of the ordinary CPython build, which lets one thread at a
time run Python code.

**Key.** A value you add to a filter or test for: `bytes`, `str` or `int`.

**Lock.** The mark a writer places on a filter file to keep a second writer out. Readers do not
take one.

**Offsets.** In the `*_var` calls, the buffer of integers that says where each key starts and
ends in the data buffer. n keys have n + 1 offsets.

**Rate.** Short for false-positive rate.

**Seed.** A 64-bit number that varies the hash function. Filters with the same seed set the same
bits for the same keys.

**Snapshot.** A checksummed copy of a filter at one moment, as bytes (`to_bytes`) or as a file
(`save`).

**Stage.** One of the filters inside a `ScalableBloomFilter`. A new stage, twice the size of the
last, is added each time the filter fills.

**View.** A `FilterView`: an object that answers lookups from the bytes of a snapshot where they
are, without copying them. It cannot add keys.

**Wheel.** A ready-built package file that `pip` installs without compiling anything.

**XXH3.** The hash function the library uses to turn a key into bit positions. It is fast and is
not a cryptographic hash.
