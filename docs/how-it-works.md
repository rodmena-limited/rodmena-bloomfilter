# How it works

You do not need this page to use the library. It is for readers who want to know what happens to
a key, why a filter has the size it has, and what is inside a snapshot.

## From a key to bits

A key is first turned into bytes. A `str` becomes its UTF-8 encoding, an `int` that fits 64 bits
becomes 8 little-endian bytes, and a larger `int` becomes its shortest signed little-endian form.

The bytes are hashed once with XXH3, in its 128-bit form, using the filter's `seed`. The result is
split into two 64-bit numbers, `h1` and `h2`. All the positions of the key are derived from these
two numbers, and the key is hashed only that once however many bits it sets.

Before use, `h1` and `h2` are each combined with a constant that depends on the kind of key.
There is one pair of constants for bytes and text, one for 64-bit integers and one for larger
integers. This is what keeps the integer 7 apart from
the byte `b"\x07"`, although both could be written with the same bits.

## BloomFilter

The filter is one array of `num_bits` bits. A key sets `num_hashes` of them. Position number `i`
is computed from `h1 + i * h2`, mixed once more, and scaled to the size of the array.

The extra mixing step matters. Without it, the positions of a key in a small filter at a low rate
are too regular, and a filter of 1,000 keys at a rate of one in a million was measured at 6.6
times its target rate. With the step it was measured at the target.

A lookup computes the same positions and stops at the first bit that is not set.

## BlockedBloomFilter

The array is divided into blocks of 512 bits, which is 64 bytes and the size of one cache line on
x86-64. `h1` selects the block and `h2` selects the bits within it. The block is treated as eight
64-bit words, and depending on the rate the key sets one, two or three bits in each word.
`num_hashes` is therefore 8, 16 or 24.

A lookup reads one block and nothing else. On processors with AVX2 the eight words are handled
together in two 256-bit operations, and the library chooses that code when it starts. Both
versions of the code set the same bits.

Keys are not spread evenly over the blocks. Some blocks receive more keys than the average, and
those blocks produce more false positives. The sizing of a blocked filter accounts for this, and
that is why it needs more memory than the standard filter at the same rate, increasingly so at
low rates.

## CountingBloomFilter

The layout is that of `BloomFilter` with a 4-bit counter in place of each bit. `add` raises the
counters of a key and `remove` lowers them. A key is present while all its counters are above
zero.

A counter that reaches 15 is left there for good. Lowering it could bring it to zero while keys
that share it are still in the filter, and those keys would be lost. `remove` changes the filter only after
it has found all counters of the key above zero.

## ScalableBloomFilter

A scalable filter is a list of filters, called stages. Stage `i` has room for
`initial_capacity * 2**i` keys. A key is hashed once and looked up in every stage, newest first.
A key found nowhere is inserted into the newest stage, and when that stage has received its
capacity in keys a new one is opened.

Every stage adds its own false positives, and the stages are therefore created stricter than the
rate you asked for. The first stage aims at about 15 % of your rate and each later stage at 84 %
of the one before. Summed over any number of stages, the total stays below your rate.

## Sizing

For a `BloomFilter`, the textbook size for `n` keys at rate `p` is about `1.44 * n * log2(1/p)`
bits with `log2(1/p)` hash positions per key. The library follows this closely and refines it in two ways.

The rate is first rounded down to a grid of values 2**(-j/32), 32 steps for each halving. The
size and the number of hashes for each grid value come from a table built into the library, and
were calculated in advance with exact arithmetic. No floating-point logarithm is evaluated when a
filter is created, and that is why every build arrives at the same size.

The second refinement is a small allowance for tiny filters. The textbook formula is an
approximation that undersizes a filter of a handful of keys, and the library adds `num_hashes`
bits to compensate.

The blocked filter is sized from an exact model of how keys distribute over blocks. That model
was checked against real filters of a million keys at nine rates from 2**-4 to 2**-30, and the
measured rate agreed with it each time.

## Estimating the contents

`fill_ratio` is the share of bits that are set. From it the filter can work backwards. If `X` of
`m` bits are set and each key sets `k` bits, then about `-(m / k) * ln(1 - X / m)` distinct keys
were added, and the current false-positive rate is `(X / m) ** k`. `estimate_count()` and
`estimated_fpr()` return these two numbers, and the blocked layout has corresponding
formulas of its own. A scalable filter knows how many keys it inserted and returns that number.

## The snapshot format

A snapshot consists of a 128-byte header, the bits, and an 8-byte checksum of the bits. All numbers
in it are stored little-endian.

| Offset | Size | Field |
|---|---|---|
| 0 | 8 | the bytes `RDMNBLM` followed by a zero byte |
| 8 | 2 | format version, 1 |
| 10 | 1 | class: 1 `BloomFilter`, 2 `BlockedBloomFilter`, 3 `CountingBloomFilter`, 4 `ScalableBloomFilter` |
| 11 | 1 | hashing scheme, 1 |
| 12 | 1 | 1 for a snapshot, 2 for a filter file |
| 13 | 1 | bits per key (per word, for a blocked filter) |
| 14 | 2 | the rate, as its grid index `j`: the rate is 2**(-j/32) |
| 16 | 8 | seed |
| 24 | 8 | capacity |
| 32 | 8 | number of positions |
| 40 | 8 | length of the bits, in bytes |
| 48 | 72 | zero |
| 120 | 8 | checksum of bytes 0 to 119 (XXH3, 64 bits) |

```python
import struct
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1000, 0.01, seed=7)
f.add("x")
data = f.to_bytes()

fields = struct.unpack_from("<8sHBBBBHQQQQ", data, 0)
magic, version, kind, scheme, file_type, hashes, grid, seed, capacity, positions, length = fields

assert magic == b"RDMNBLM\x00" and (version, kind, scheme, file_type) == (1, 1, 1, 1)
assert (hashes, seed, capacity) == (7, 7, 1000)
assert positions == f.num_bits and length == f.size_in_bytes
assert abs(2 ** (-grid / 32) - f.fpr) < 1e-15
assert len(data) == 128 + length + 8
```

A reader does not trust the header. It recomputes the number of positions, the length and the
bits per key from the class, the capacity and the rate, and refuses the snapshot if they differ
from what the header says. Only then does it allocate memory.

A filter file starts with the same header, in which the byte at offset 12 is 2, and the bits
follow. It has
no trailing checksum, because the bits change while the file is in use.

The snapshot of a scalable filter is a header of class 4 followed by its stages. Each stage is the
number of keys it holds and a complete snapshot of that stage, and one checksum covers the lot.

### What stays fixed

The header layout, the hashing scheme and its constants do not change within version 1 of the
format. A future format would carry a different version number, and a reader that does not know a
version refuses it with `ValueError` and never guesses.

## Files, locks and memory

A file-backed filter maps its file into memory, and adding a key writes to that mapping. The
kernel shares the pages between all the processes that have the file open, which is why one
process sees another's keys at once and without any system call.

A writer takes a lock on the file with `flock`. An ordinary writer's lock is exclusive, the lock
of a `concurrent=True` writer is shared with other such writers, and a reader takes no lock. With `concurrent=True`, setting a
bit is a single atomic "or" instruction on the word that holds it. Two writers that touch the same
word at the same moment both succeed, whether they are threads of one process or separate
processes.

## Further reading

The specification in the source repository, `SPECS/1-bloomfilter-v1.md`, has the exact formulas,
the constants, and the measurements behind the statements on this page.
