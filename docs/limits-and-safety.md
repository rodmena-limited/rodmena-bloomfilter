# Limits and safety

This page states what the library promises, where each promise ends, and what has not been
verified. Read it before you put a filter in the path of something that matters.

## The promises

**A key that was added is found.** Once `add` has returned for a key, that key is reported present
by every thread and every process that reads the filter. This holds until you call `clear()`, use
`&=`, or remove the key from a `CountingBloomFilter`.

For `CountingBloomFilter` the promise depends on how you use `remove`. It holds as long as you
remove only keys you added, as many times as you added them. Removing a key that was never added
takes counts away from other keys, and those keys can then be reported absent.

**The rate holds at capacity.** With `capacity` distinct keys in the filter, a key that was never
added is reported present at a rate of at most `fpr`. With fewer keys the rate is lower, and with
more it rises. `ScalableBloomFilter` keeps to `fpr` however many keys are added, across all its
stages together.

The rate is a statement about many lookups of keys chosen without knowledge of the filter. See
"Untrusted input" below for what happens when someone chooses keys on purpose.

**`add` returns `True` only for a new key.** `True` means the key was definitely absent before the
call. `False` means it may have been present.

**Formats are stable.** Every 1.x release reads the snapshots and filter files of every other 1.x
release. A given `capacity`, `fpr` and `seed` produce the same bits for the same keys on every
build. That covers glibc and musl, every supported Python version, and processors with and without
AVX2.

## Platforms

Version 1.0.0 supports Linux on x86-64, with CPython 3.10 to 3.15 and the free-threaded builds of
3.14 and 3.15. Wheels exist for glibc 2.17 and later and for musl 1.2 and later.

There are no wheels for macOS, Windows, FreeBSD or ARM, and building from source on those systems
has not been tried. PyPy is not supported either.

## Untrusted input

**A snapshot or filter file from someone else.** The checksums in a snapshot detect accidental
damage. They are not a signature. Whoever builds the file chooses its bits and can compute valid
checksums for them, and such a filter can claim to contain keys it should not or omit keys it
should contain. If the source is not trusted, authenticate the file by your own means before
loading it.

Loading a hostile file does not endanger the process. A file that is not a well-formed filter is
refused with `CorruptFilterError`, and the readers were tested against truncated, extended,
bit-flipped and deliberately inconsistent files, and by fuzzing.

**A valid file can be large.** `load` needs as much memory as the file is long, and a sparse file
costs its author almost nothing to make. Check the size of a file you did not write before you
load it.

**Keys chosen by an attacker.** The hash function, XXH3, is fast and is not a cryptographic hash.
Someone who can choose the keys may be able to construct keys that land on the same bits, and so
fill the filter or provoke false positives much faster than chance would. A `seed` the attacker
does not know makes that harder. XXH3 was never designed to resist such an attack, and the library
gives no guarantee against it. If outsiders control the keys and this would hurt you, pass each key through a
keyed cryptographic hash first, for example `hmac` with SHA-256 or keyed BLAKE2 from `hashlib`,
and give the filter the digest.

## Files and durability

**A crashed process.** A writer that is killed leaves its filter file usable. Every key whose
`add` had returned is in the file, and the next `open` succeeds.

**Power loss.** Because `save` and `create` sync the data to disk before the file gets its name,
a file is either complete or absent. This is how the code is designed, and each
of the system calls involved is tested to happen. It has not been tested by cutting the power.
For a file-backed filter, `flush()` forces what has been added onto the disk. Without it, recent
adds may be lost when the machine loses power.

**Counting filters in a file.** An `add` or `remove` on a `CountingBloomFilter` changes several
counters. A crash of the machine in the middle can leave some of them changed and others not.

**A flipped bit in a filter file.** A file-backed filter has a checksum over its header only. A
bit of the payload that changes on disk goes unnoticed, and it shows up as one more false positive
or, for a bit that was set, as a key that is no longer found. Use snapshots, which are fully
checksummed, where that matters.

**Another program truncating the file.** If a program shortens a filter file while your process
has it mapped, your process is ended by the operating system (`SIGBUS`). The library's locks are
advisory and bind only programs that use the library.

**Network file systems.** Opening a filter file for writing on NFS is refused, because its locks
cannot be relied on. Other network and FUSE file systems have not been tried.

## Fixed limits

| Limit | Value |
|---|---|
| `capacity` | 1 to 2**40 keys |
| `fpr` | 2**-30 to 0.5; at most 2**-4 for blocked filters |
| `seed` | 0 to 2**64 - 1 |
| Stages of a `ScalableBloomFilter` | 40, or fewer once a stage would exceed 2**40 keys |
| Counter of a `CountingBloomFilter` | 15; a counter that gets there stays there |
| Largest filter | bounded by memory, or by disk for a file-backed filter |

A scalable filter that starts at a capacity of 1,000 can take about 2 x 10**12 keys before it
stops with `OverflowError`.

## What has not been verified

The library was built test-first and passed the checks described in its release record. These
things were not done, and you should know that when you judge the risk:

- No one has run it in production yet. The package is classified as beta for that reason.
- Power-loss behaviour was designed and not tested, as described above.
- The very lowest rates, near 2**-30, were checked by calculation from the bits and not by
  sampling, which would need around 10**12 lookups.
- Thread safety was checked with a thread sanitizer for the C core. The same check on the Python
  binding needs a specially built interpreter and was not made. The binding is covered by stress
  tests on the ordinary and the free-threaded builds.
- Performance was measured on one laptop model.
- The glibc wheels are tagged for glibc 2.17 and later. They were run on glibc 2.28 and 2.34.

The source repository has the full record: `RELEASE.md` for what was run on the released files,
and section 7 of `SPECS/1-bloomfilter-v1.md` for everything that is known not to have been
verified.

## Reporting a problem

A useful report names the version (`rodmena_bloomfilter.__version__`) and the Python version, and
includes the smallest program that shows the problem. For a wrong answer, a snapshot of the filter
(`to_bytes()`) and the key in question are usually enough to reproduce it.
