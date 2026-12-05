# rodmena-bloomfilter 1.0.0 - release checklist

**State on 2026-12-05: released.** The 17 files are on PyPI
(https://pypi.org/project/rodmena-bloomfilter/1.0.0/), uploaded on the owner's word, and the
commit that records this is tagged `v1.0.0`. What was checked after the upload is in the next
section.

This file was written after the artifacts were built, so it is in the repository and not in the
source distribution. The requirements it answers are R1-R7 in `SPECS/1-bloomfilter-v1.md`.

## After the upload

- PyPI serves 17 files for 1.0.0 and the SHA-256 of each is the one in the table below
  (compared through PyPI's JSON API). `Requires-Python >=3.10`, no dependency, Apache-2.0.
- Installed from the index into clean environments and all four classes exercised (add, lookup,
  remove, growth, snapshot round trip, a file-backed filter reopened read-only):
  the manylinux wheels on CPython 3.10.22, 3.13.18 and free-threaded 3.14.10; the source
  distribution built by pip on 3.12.16 (`--no-binary`); the musllinux wheel on 3.13.18 inside
  the musllinux_1_2 image.
- Not done: TestPyPI (the owner chose to go straight to PyPI); an install on any machine but
  the build machine; the other eleven wheels from the index (their files are byte-identical to
  the ones tested before the upload).

## Artifacts

17 files: one source distribution and 16 wheels (CPython 3.10 to 3.15, free-threaded 3.14 and
3.15; x86-64; glibc and musl).

- Built from commit `dfdd4ea`. The commits after it change the `Makefile`, one test of the
  committed benchmark results, the benchmark results themselves and documents; none of them
  changes a file of the library.
- The source distribution was built once (`uv build --sdist`); every wheel was built from that
  file by cibuildwheel 4.3.5 under podman, in
  `quay.io/pypa/manylinux_2_28_x86_64@sha256:e0adf18521ad35192df733a6c62d35df7801957d24e0470238aacecfab2188a3`
  and
  `quay.io/pypa/musllinux_1_2_x86_64@sha256:04e877afa939007f6784f9076d2aa797d1156f31281cfe19f203945d7b624970`.
- Each wheel was installed in its build container and the whole test suite run against the
  installed copy, from outside the source tree. The last column is that run. No test failed.
- The files are in `dist/` and `wheelhouse/` on the build machine (both git-ignored).

| File | Bytes | SHA-256 | Suite in the build container |
|---|---|---|---|
| `rodmena_bloomfilter-1.0.0.tar.gz` | 413,076 | `ac567e97a5417185cbdbe071b3c4f857e906f39747358f6bcf50651197eb5beb` | - |
| `rodmena_bloomfilter-1.0.0-cp310-cp310-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 340,131 | `ce13c61d301d1afc78c86060767e6261ef0ee814fb81556b81f6ddd8fd74f0ef` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp310-cp310-musllinux_1_2_x86_64.whl` | 335,933 | `34dcd17e580ef48eefd94d71de876d8656c5718de3300b1f124793341dd10898` | 939 passed, 277 skipped |
| `rodmena_bloomfilter-1.0.0-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 343,236 | `7322bd605d78bbbfc3799af97fa482d0e8d923f726849c70d2a4f2950e0941f1` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp311-cp311-musllinux_1_2_x86_64.whl` | 339,502 | `1ecd9c5495d62185be8ca1d3f57904885781919b90339c25150ee9e845ae4c80` | 939 passed, 277 skipped |
| `rodmena_bloomfilter-1.0.0-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 343,087 | `cb739a45654428451e45906e1e5766c18dbfa61aa16865498232c7f61d308836` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp312-cp312-musllinux_1_2_x86_64.whl` | 339,562 | `32e656a740f7f145498a875cf30bbe3a69c61239a951ed661ef474e0c37b95d9` | 939 passed, 277 skipped |
| `rodmena_bloomfilter-1.0.0-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 343,040 | `2bb2730c86f53e13d407836c904991b4b0e7309ca852dec37a9a62d258f9019e` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp313-cp313-musllinux_1_2_x86_64.whl` | 339,605 | `cc1aa9f9069916964040355e24c8cee7dbbb890d76e034a64a9b1692fb880201` | 939 passed, 277 skipped |
| `rodmena_bloomfilter-1.0.0-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 343,130 | `a36ab290da8e8cf4f701d2f2e9c331ba164b36e0ea575df649aed2c1694eb677` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp314-cp314-musllinux_1_2_x86_64.whl` | 339,574 | `50f6e9fa576ad59b556418302e7a579b19eb4ee433df3829452ad68aa57feede` | 939 passed, 277 skipped |
| `rodmena_bloomfilter-1.0.0-cp314-cp314t-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 362,485 | `02a384754a8e09963fef28584c5bc202a81e5dc442dfdacb2eee7fb49955bd03` | 941 passed, 275 skipped |
| `rodmena_bloomfilter-1.0.0-cp314-cp314t-musllinux_1_2_x86_64.whl` | 355,062 | `51a51442776e06848a4d2cdad9acdb12374867d984633a21e1ffb0df2e40e603` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp315-cp315-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 343,968 | `3eedfe10169ffa0f3e90277ad752b482de02bf5b4348a1eb4cd42b3409f44132` | 940 passed, 276 skipped |
| `rodmena_bloomfilter-1.0.0-cp315-cp315-musllinux_1_2_x86_64.whl` | 341,124 | `5c5592a5894e5b51aae378879f614378916ce2bce036a5335b345bf8f2cbb598` | 939 passed, 277 skipped |
| `rodmena_bloomfilter-1.0.0-cp315-cp315t-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 364,397 | `8783c3695762cc03584fadc690b6fe6961c2011c022597b02052d886a408f958` | 941 passed, 275 skipped |
| `rodmena_bloomfilter-1.0.0-cp315-cp315t-musllinux_1_2_x86_64.whl` | 356,639 | `1736d0aa91a67a8dcb9dc1cb4083a23567a28b0f2b1666c7c6050c20124deb9c` | 940 passed, 276 skipped |

What the container runs skip (about 276 tests each): the 35 that need a build with test hooks,
the slow ones, those that need the PyPI `xxhash` package as an independent oracle (21), the
performance counters (not permitted in a container), clang, strace, valgrind and the rival
libraries. The oracle tests are covered by the next table.

Checked on every wheel (R3, R4): no `.c`, `.h` or `.inc` file; one extension module; no test
hook in it; the type stubs and `py.typed`; shared libraries needed are `libc.so.6`, `libm.so.6`
and `libpthread.so.0` (manylinux) or the musl libc alone (musllinux); version 1.0.0,
`Requires-Python >=3.10`, no dependency. `twine check` passes on all 17 files, and all 15
classifiers are known to PyPI.

The manylinux wheels are tagged `manylinux2014` / `manylinux_2_17` as well as `manylinux_2_28`:
auditwheel found no symbol newer than glibc 2.17 in them. They were run on glibc 2.28 (the
container) and 2.34 (the build machine), not on anything older.

## The release wheels on the build machine

The eight manylinux wheels, each installed in a fresh environment together with `pytest`,
`hypothesis` and `xxhash`, the suite run from the installed copy (CentOS Stream 9, glibc 2.34):

| Wheel | Suite | |
|---|---|---|
| cp311-cp311 | 1056 passed, 201 skipped | ok |
| cp310-cp310 | 1056 passed, 201 skipped | ok |
| cp313-cp313 | 1056 passed, 201 skipped | ok |
| cp312-cp312 | 1056 passed, 201 skipped | ok |
| cp314-cp314t | 1057 passed, 200 skipped | ok |
| cp314-cp314 | 1056 passed, 201 skipped | ok |
| cp315-cp315 | 1056 passed, 201 skipped | ok |
| cp315-cp315t | 1057 passed, 200 skipped | ok |

The musllinux wheels were run in their containers only.

## What was run, and on which tree

1. **The heavy gate round**, once, on commit `7d1fcb9` (3 h 25 min): coverage, ASan + UBSan,
   TSan and valgrind on the C harness, the static analyzers, mutation, the slow tests, every
   planted defect, fuzzing for 900 s per harness, the dev suites on three interpreters, the
   installed wheel on nine. Its table is in section 7 of the specification. Mutation: 258
   killed, 9 timeouts, 28 survived, 2 justified equivalents - kill rate 0.911 against 0.80.
   It found three things; see below.
2. **After the fixes**, on the release tree (`dfdd4ea`, and `f8125a9` for coverage):

   | Check | Result |
   |---|---|
   | C harness | 123 tests, 2970 checks, 0 failures |
   | clang --analyze, clang-tidy | nothing reported |
   | Lint, type stubs against the module | clean |
   | Assertion density | 5.18 over 481 tests |
   | Suite with the slow tests (3.13, dev build) | 1249 passed, 16 skipped |
   | ASan + UBSan, Python suite | 1199 passed, 27 skipped, nothing reported |
   | Coverage | core 97.9 % lines, 94.5 % branches; binding 98.9 % lines, 85.0 % branches |
   | Planted defects, Python-visible | 71 of 71 detected |
   | Planted defects, C harness | 19 of 19 detected |
   | Planted decoder bugs under fuzzing | 11 of 11 found |
   | Fuzzing, 120 s per harness | nothing reported |
   | Dev suites | 3.10: 1231 passed; 3.14t: 1232; 3.15t: 1232 |
   | Planted defects on 3.14t without the GIL | 9 of the 10 that apply; see the note |

   Note on the last row: the Counting filter without its mutex was detected by one of its two
   tests in a run made while two other jobs loaded the machine, and by both in three runs made
   afterwards and in the heavy round - 4 runs of 5. That test shows a race, and a race needs the
   threads to meet.
3. **The wheels in their containers** and **on the build machine**: the two tables above.
4. **Performance**, with the manylinux cp313 wheel (R5): next section.

Not run again after the fixes: the full mutation run, valgrind, TSan and the 900 s of fuzzing.
Nothing under `src/c/core` changed after the heavy round, and those four look at the core and
its C harness only. A sample of 24 mutants went through the changed mutation runner.

## Performance (CPython 3.13.7, the manylinux cp313 wheel, one pinned CPU, i7-6600U)

Paired passes, ours and the rival's in alternating order, cycles per key from the CPU's
counters; a row is a WIN when the whole 95 % interval of rival / ours is above 1.

- **F1** - 48 rows measured: 48 WIN, 0 inconclusive, 0 lost. 12 rows not run: the rival has
  no such operation. The closest row: fastbloom-rs int update: 1.44 [1.26, 1.65].

  | Rival | Rows | Smallest ratio | Largest ratio |
  |---|---|---|---|
  | rbloom | 12 | 1.45 | 2.72 |
  | fastbloom-rs | 12 | 1.44 | 4.50 |
  | simplebloom | 3 | 7.76 | 10.17 |
  | pybloomfiltermmap3 | 12 | 2.04 | 9.22 |
  | pybloom-live | 9 | 30.06 | 58.05 |

- **F2** - lookups of present keys in filters of 256 MiB and more: Blocked / Classic =
  0.254 [0.226, 0.286] (73 against 311 cycles per key, 15 of 15 pairs clean); the limit is 0.75.
- **F3** - instructions per key recorded for this compiler (GCC 14.2.1) in
  `bench/baselines/m11-instructions-cp313-manylinux.json`, 16 rows. There is nothing to compare
  them with yet: the earlier baseline is of another compiler.
- **T6b** - how long another thread waits during a long `update`, against Python code of the
  same length, with the release wheels (40 paired runs each; the requirement is a median of
  at most 2.5 times Python's):

  ```
  3.10.22 update: quarters {4: 40}; call 370 ms median; longest wait ms: median 10, p90 23, worst 38
  3.10.22 python: quarters {4: 40}; call 372 ms median; longest wait ms: median 6, p90 13, worst 30
  3.12.16 update: quarters {4: 40}; call 368 ms median; longest wait ms: median 10, p90 23, worst 30
  3.12.16 python: quarters {4: 40}; call 368 ms median; longest wait ms: median 5, p90 12, worst 20
  3.13.18 update: quarters {4: 40}; call 660 ms median; longest wait ms: median 25, p90 41, worst 50
  3.13.18 python: quarters {4: 40}; call 661 ms median; longest wait ms: median 16, p90 26, worst 36
  ```

These are measurements on one laptop that another project kept busy. The verdicts held from
run to run; the cycle counts moved by tens of percent. rbloom reads CPython's cached `hash()`
for key objects it has seen and then does no hashing: every pass here makes its keys anew.

## What the heavy round found

1. **A long call starved other threads on builds with a GIL** (ticket #15) - a defect of the
   library. `update` and the batch calls paused about every 4.8 ms; the interpreter's switch
   interval is 5 ms, and CPython hands the GIL over for certain only to a thread that has
   waited a whole interval - which each pause started again. Another thread's longest wait
   during `update(range(3_000_000))` had a median of 57 ms, against 13 ms during Python code
   of the same length; `contains_many` did not pause at all. Now a pause is due 1.5 switch
   intervals after the call last got the GIL (SPEC T6a-T6c). After: 11 ms against 5 ms.
   Test amendment 16 had put the first sign of this down to a busy machine and loosened the
   test. That was wrong and is undone.
2. **The mutation runner left 22.6 GiB in `/tmp`** (ticket #14) - test tooling. Runs now get a
   directory under `out/` that is removed however they end, and a file-size limit of 1 GiB.
3. **The fuzzing control missed one planted off-by-one in one run of two** - test tooling. The
   harness that builds headers from recipes was seeded with images and allowed long inputs. With
   recipes as seeds and inputs of at most 64 bytes it found the defect in 12 runs of 12, in 2 to
   20 s.

Python 3.9 was dropped during the round by the owner's decision.

## Not verified

The specification keeps the whole list (section 7). What matters most for a release:

- Nothing has run this library in production. The classifier says "Beta".
- aarch64, macOS and FreeBSD: no wheels, and building from source there has not been tried.
- `pip install` from an index: the wheels were installed from files. TestPyPI would show it.
- Power loss, network file systems other than the refusal of NFS, another program truncating
  a mapped file (documented as fatal).
- Thread sanitizing of the binding (it needs a TSan-built CPython); the core is TSan-checked.
- The pacing of long calls rests on how CPython hands the GIL over. Measured on 3.10, 3.12
  and 3.13; on 3.11, 3.14 and 3.15 with a GIL only the tests speak for it.
- Rival numbers on any interpreter but CPython 3.13; any filter larger than the cache against
  a rival; Counting, Scalable, file-backed and concurrent filters have no rival to compare with.
- The manylinux wheels on glibc older than 2.28.
- Huge pages were not tried; prefetching was tuned for batch adds only.

## Steps left for a person

1. The PyPI token in `~/.pypirc` is account-wide, by its own comment: replace it with one scoped
   to this project and revoke the old one.
2. "Development Status :: 4 - Beta" was kept for 1.0.0. Moving to "Production/Stable" is a
   matter for a later release, once something has run this in production.
3. The snapshot format and the hashing scheme are frozen from this release on: every 1.x reads
   what 1.0.0 writes. A file name on PyPI cannot be used twice: any correction is 1.0.1.

## Left on the build machine

Git-ignored and safe to delete: `dist/`, `wheelhouse/` (the artifacts - keep until uploaded),
`out/` (logs of every run named here), `build/`, `.venv`, `.venvs/`. Outside the project: the
two build images (about 3.5 GB in podman's store) and the interpreters and cache of `uv`.
