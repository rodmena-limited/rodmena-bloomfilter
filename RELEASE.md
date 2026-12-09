# rodmena-bloomfilter - release record

This file is written after the artifacts of a release are built, so it is in the repository and
not in the source distribution. The record of 1.1.0 comes first and the record of 1.0.0 follows
it unchanged.

# 1.1.0

**State on 2026-12-09: released.** The 17 files are on PyPI
(https://pypi.org/project/rodmena-bloomfilter/1.1.0/), uploaded on the owner's word, and the
commit that records this is tagged `v1.1.0`. The files were built and checked on 8 December.
What was checked after the upload is in the next section.

The requirements this release answers are L1 to L22 in `SPECS/17-lake-kernel-contract.md`.
Section 5 of that file has the full record of each work package, and this file has what
concerns the released files.

## After the upload

- PyPI serves 17 files for 1.1.0, and the name, size and SHA-256 of each are those of the table
  below (compared through PyPI's JSON API). `Requires-Python >=3.10`, no dependency,
  Apache-2.0. The same comparison was run for 1.0.0 first, where it passes, and for 1.1.0
  before the upload, where it failed with a 404.
- All 17 files were downloaded from `files.pythonhosted.org` and hashed here: 17 of 17 have
  the SHA-256 of the table.
- Installed from the index with `pip --isolated --no-cache-dir --only-binary=:all:` into new
  environments for CPython 3.10.22, 3.11.18, 3.12.16, 3.13.18, 3.14.10, 3.15.2 and
  free-threaded 3.14.10 and 3.15.2. In each: the version and `WIRE_VERSION`; all four classes
  through add, lookup, snapshot and `from_bytes`; a `FilterView` at an odd alignment; `add_var`;
  a file-backed filter reopened read-only; `save` and `load`; the status of a closed filter's
  exception. The golden, canonical and 1.0.0-compatibility tests then passed against the
  installed copy, 81 of 81 on each.
- The source distribution, built by pip on CPython 3.12.16 (`--no-binary`), and the musllinux
  wheels for CPython 3.13 and free-threaded 3.14, installed from the index inside the
  musllinux_1_2 image: the same script passed.
- Not done: an install on any machine but the build machine; the other six musllinux wheels
  from the index, whose files have the hashes of the ones tested before the upload.

## Artifacts

17 files: one source distribution and 16 wheels (CPython 3.10 to 3.15, free-threaded 3.14 and
3.15; x86-64; glibc and musl), the same set as 1.0.0.

- Built from commit `68af1be`.
- The source distribution was built once (`uv build --sdist`). Every wheel was built from that
  file by cibuildwheel 4.3.5 under podman, in the two images that built 1.0.0:
  `quay.io/pypa/manylinux_2_28_x86_64@sha256:e0adf18521ad35192df733a6c62d35df7801957d24e0470238aacecfab2188a3`
  and
  `quay.io/pypa/musllinux_1_2_x86_64@sha256:04e877afa939007f6784f9076d2aa797d1156f31281cfe19f203945d7b624970`.
- Each wheel was installed in its build container and the whole test suite run against the
  installed copy, from outside the source tree, with `RBF_REQUIRE=wheel`. Under that setting
  the 44 tests of the wheel tier in `tests/must_run.txt` fail the run if they are skipped. The
  last column is that run. No test failed.
- The files are in `dist/` and `wheelhouse/` on the build machine (both git-ignored).

| File | Bytes | SHA-256 | Suite in the build container |
|---|---|---|---|
| `rodmena_bloomfilter-1.1.0.tar.gz` | 737,804 | `21335b5255cf5248b856e6904f918676a028f15b3dce1872bf412369cee494c2` | - |
| `rodmena_bloomfilter-1.1.0-cp310-cp310-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 407,025 | `0b6c0456d81142cc258d5eb6ba70828ebc66b7272ed111bb0ea4ea147b54680d` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp310-cp310-musllinux_1_2_x86_64.whl` | 394,251 | `99a221585f18b8df245c035a6026f7c7fa4c1b55d76efc92cf935f78b7b90fc3` | 1480 passed, 341 skipped |
| `rodmena_bloomfilter-1.1.0-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 412,909 | `bd526a4b4117eea5b9ee77202f0695178890a1da012b1c9987c7aba5a8b12c8e` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp311-cp311-musllinux_1_2_x86_64.whl` | 399,973 | `0a6b0b8d02457d54f06d98a4814b36c41f41dbeb0cb951d71c4641cf5c8aad63` | 1480 passed, 341 skipped |
| `rodmena_bloomfilter-1.1.0-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 414,040 | `475a9302eb584a8910e5ff4632b47b4fd4ed6294bdb4b59a5e06313cef221ede` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp312-cp312-musllinux_1_2_x86_64.whl` | 401,142 | `3bddc4f84179557dfb2bad468eb3b30178aca9b414bb94faf7434d7400aaf3f4` | 1480 passed, 341 skipped |
| `rodmena_bloomfilter-1.1.0-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 420,826 | `f49b91bae91884998610c499b94cce39031e6425668ed22e567984733197f6c0` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp313-cp313-musllinux_1_2_x86_64.whl` | 409,837 | `4e3950d3d3b3f75459f805c8c477d2d4763bfec0da38523dbb1713ffbf8a51ce` | 1480 passed, 341 skipped |
| `rodmena_bloomfilter-1.1.0-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 420,617 | `fb3a55e26c0fb248a98b4d56a63a2caf9aadc740bd99e8f15ab0e43a7989f34c` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp314-cp314-musllinux_1_2_x86_64.whl` | 409,885 | `4e17286d3ba64613bf4d7e3745d2daf8eb2f8064e65176d04673585e0f28718a` | 1480 passed, 341 skipped |
| `rodmena_bloomfilter-1.1.0-cp314-cp314t-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 414,866 | `7a3b5c4c9f9c76733f94ba12751e05665baf47a515c895cb9d0ac8720b8840ec` | 1482 passed, 339 skipped |
| `rodmena_bloomfilter-1.1.0-cp314-cp314t-musllinux_1_2_x86_64.whl` | 402,616 | `cb5795f7c5a48da4fd6b3cb49b209577043a6c167e036f8d972c806ea0828bc3` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp315-cp315-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 423,780 | `c3a5bc9117a224e76cf0624b6ee9e96be1482b0843c4ccdabcbbbd8641354c28` | 1481 passed, 340 skipped |
| `rodmena_bloomfilter-1.1.0-cp315-cp315-musllinux_1_2_x86_64.whl` | 412,737 | `1c1e1f4588a760ecf3b0717fdd46619dfd6615121c5665966b6d12a623a3439e` | 1480 passed, 341 skipped |
| `rodmena_bloomfilter-1.1.0-cp315-cp315t-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 416,221 | `fa3556166551f7e290e51f326f76a2cf9fc6cbc52ac221379fce60bbfe15dd35` | 1482 passed, 339 skipped |
| `rodmena_bloomfilter-1.1.0-cp315-cp315t-musllinux_1_2_x86_64.whl` | 404,579 | `b0e5b03e8bd0e478c48729c2129d99d521a64692341184f6d0d5b45fdfd49ce8` | 1481 passed, 340 skipped |

What a container run skips, 340 in the manylinux container for CPython 3.13: 292 that need the
test hooks of a dev build, 15 slow ones, 7 that read the CPU's counters (not permitted in a
container), 18 that need clang, clang-tidy, strace or mypy, 5 that need a rival library, 2 for a
build without a GIL and 1 whose control is the dev build. The musllinux images have no valgrind
either, which is one test more.

Checked on every wheel (`out/w14/audit.py`): no `.c`, `.h` or `.inc` file; one extension module
with a symbol table; none of the dev build's test hooks in it; the type stubs and `py.typed`;
version 1.1.0, `Requires-Python >=3.10`, no dependency; no import of a socket or
thread-creation symbol; the writable symbols are those of the allow-list of L13 (7 in a
manylinux wheel, 9 in a musllinux wheel). Shared libraries needed are `libc.so.6`, `libm.so.6`
and `libpthread.so.0` (manylinux) or the musl libc alone (musllinux). The same script was run
on the 16 wheels of 1.0.0 first and failed each of them, as it should: a wheel of 1.0.0 has
three writable symbols outside the allow-list. `twine check` passes on the 17 files.

`-ffp-contract=off` is on the compiler command line of each of the 16 builds (L12).

## The release wheels on the build machine

The eight manylinux wheels, each installed in a new environment together with `pytest`,
`hypothesis` and `xxhash`, the suite run from the installed copy with `RBF_REQUIRE=wheel`
(CentOS Stream 9, glibc 2.34):

| Wheel | Interpreter | Suite |
|---|---|---|
| cp310-cp310 | 3.10.22 | 1504 passed, 317 skipped |
| cp311-cp311 | 3.11.18 | 1504 passed, 317 skipped |
| cp312-cp312 | 3.12.16 | 1504 passed, 317 skipped |
| cp313-cp313 | 3.13.18 | 1504 passed, 317 skipped |
| cp314-cp314 | 3.14.10 | 1504 passed, 317 skipped |
| cp314-cp314t | 3.14.10 | 1505 passed, 316 skipped |
| cp315-cp315 | 3.15.2 | 1504 passed, 317 skipped |
| cp315-cp315t | 3.15.2 | 1505 passed, 316 skipped |

These runs skip 23 tests fewer than the containers, because the build machine has clang, strace
and the CPU's counters. The musllinux wheels were run in their containers only.

## What was run, and on which tree

No file under `src/` has changed since commit `867dd2f`. The commits after it change tests,
tools, the fuzz corpus, benchmark results and documents.

1. **The heavy gate round**, once, on commit `aab7bb2`, which already said 1.1.0. Passed there:
   ASan and UBSan on the Python suite (1754 passed, 28 skipped); the C harness under TSan and
   under valgrind (140 tests, 4447 checks); `clang --analyze` and clang-tidy; 43 of 43 planted
   defects through the C harness and 17 of 17 planted decoder defects under the fuzzers; gate 4
   (13 scenarios of 13) on CPython 3.13 and on free-threaded 3.14; the suite of L11 on a
   CPython built with TSan, 0 reports; mutation with a kill rate of 0.896 against 0.80; fuzzing
   for 3600 s on each of the five harnesses, nothing reported.
2. **Six steps of that round failed**, each for a cause in a test or a tool. They were fixed and
   run again: the full suite with the slow tests (1808 passed, 17 skipped), the table of
   planted defects (124 of 125 detected, and the last one on its own after it got a test that
   does not depend on timing), the suites on CPython 3.10 and on free-threaded 3.14 and 3.15,
   ASan and UBSan again (1759 passed, 28 skipped), and coverage (core 97.8 % of lines and
   94.1 % of branches, binding 97.0 % and 83.7 %).
3. **The house CI** (`ci.rodmena.co.uk`): the suite on CPython 3.12, 3.13 and 3.14, the
   sanitizer build and 60 s of fuzzing on every push. The operator ran eight pipelines on
   `867dd2f`, of which seven passed and one failed in a test that has since been corrected.
   Pipelines 8901 and 8918 passed on the commits after it. Pipeline 8934 failed in one job of
   five, for the block count described in the next section, and pipeline 8936 passed
   on the release commit.
4. **The release build** stopped once, in the musllinux container for CPython 3.11. See the
   next section.
5. **ASan and UBSan on CPython 3.10 and 3.11**, the versions on which the GIL is the writers'
   lock, for the first time: 1729 passed and 59 skipped on each, nothing reported.
6. **The wheels in their containers** and **on the build machine**: the two tables above.
7. **Performance**, with the manylinux wheel for CPython 3.13: the section after next.

Not run again after the heavy round: TSan and valgrind on the C harness, the static analysis,
the planted defects of the C harness, gate 4, the suite under the TSan CPython, mutation and
the hour of fuzzing per harness. They ran on `aab7bb2`, and `git diff aab7bb2..HEAD -- src` is
empty.

## What the round and the build found

1. **A crash in CPython 3.11, reached by a test tool.** The first release build died with
   signal 11 in the musllinux container for CPython 3.11. The core shows the fault inside
   CPython's getter of `f_back`, reading another thread's stack memory after that thread had
   ended, with no frame of the library on the stack. `tools/gate4.py` asks for those frames when
   it notes what a thread that outlived its deadline was doing. 40 lines of Python with no
   extension loaded crash CPython 3.11.18 at the same place every time, and leave 3.10, 3.12,
   3.13 and 3.14 unharmed. The tool now takes the frames with the garbage collector off. The
   crash happened once. The test file alone then ran 47 times in that image without it.
2. **A torn filter in a forked child** (ticket #34) - a defect of the library, found by the
   house CI before any release had it. An add of more than 4,096 bytes to a Scalable filter
   works without the GIL on CPython 3.13 and later, and a `fork` in another thread could copy
   the process half-way through one add. `fork` now waits for such an add or `clear` to end.
3. **A lock on every `add`** (L20, L22). The first design of 1.1.0 took a mutex for each write
   on CPython 3.13 and later, and a single `add` cost 26 % more cycles than in 1.0.0. In the
   released design the GIL covers the writers of a default filter, and the mutex is taken
   only while a buffer add works on the same filter without the GIL.
4. **One planted defect went unseen in one run** of the table, because both of its tests
   needed two threads to meet. It has a third test now that fails 15 times of 15 with the
   defect in.
5. **The sanitizers had run on CPython 3.13 only.** They have now run on 3.10 and 3.11 as well.
6. **A block count that moves by itself.** One CI node has a file system that copies on write
   and counts a file's blocks when it next syncs. A check of the C harness compared two
   readings of one sparse file and got 2 blocks and then 610. The three checks of that kind
   now ask for equality only where the file system counts blocks at once.

## Performance (the manylinux wheel for CPython 3.13, one pinned CPU, i7-6600U)

The extension module in the released wheel is byte for byte the one these figures were
measured on (SHA-256 `64f590dd51ef5968fc83220b64fac2e60511ad2e3df9545542271fee9be0af52`).

- **Against the other libraries**: 48 rows measured, 48 WIN, no LOSS, 12 not run because the
  rival has no such operation. The closest row is `rbloom` on lookups of absent `int` keys at
  1.41 with an interval of 1.38 to 1.44. Lookups in a filter of 256 MiB, Blocked against
  Classic: 0.234, where the limit is 0.75.
- **Instructions per key**: the 16 rows of the release wheel are within 2 % of
  `bench/baselines/m12-instructions-cp313-manylinux.json`. Against 1.0.0 a single `add` of a
  `bytes` key rose from 595 to 618 (+3.9 %), and the buffer adds fell by 7.5 to 26.4 %.
- **One call with a 16-byte key against 1.0.0**, in CPU cycles, six rounds of the two wheels
  in turn under CPython 3.13.18:

  | Call | Cycles, 1.0.0 | Cycles, 1.1.0 | Median change | Single rounds |
  |---|---|---|---|---|
  | `add` | 127.1 | 130.1 | +2.4 % | +0.7 to +4.3 % |
  | `add`, Blocked | 79.0 | 83.8 | +6.1 % | +3.8 to +9.1 % |
  | `add`, Counting | 166.7 | 180.6 | +8.3 % | +5.1 to +10.4 % |
  | `add`, Scalable | 203.7 | 197.8 | -2.9 % | -19.5 to +2.5 % |
  | `add`, `concurrent=True` | 282.8 | 280.8 | -0.7 % | -2.4 to +0.6 % |
  | `in`, key present | 151.2 | 152.1 | +0.6 % | -2.7 to +4.9 % |

  L20 allows a single `add` 10 % more. The medians keep to it, and one round of six read
  +10.4 % for the Counting filter. Three rounds made earlier in the day under CPython 3.13.7,
  while the laptop carried other work, read +11 % for the Blocked filter in two rounds and
  +40 % in the third. They are not in the table, because the third also read +21 % for a
  lookup, which runs the same 510 instructions in both releases.
- **Calls over a whole filter**: `clear` takes 1.8 to 2.4 times as long as in 1.0.0 and
  `to_bytes` of a `concurrent=True` filter of 1 MiB 1.23 times, for the atomic reads and writes
  that ended a data race. The other 23 rows of `copy`, `to_bytes` and `save` are between 0.90
  and 1.03.

These are measurements on one laptop.

## Not verified

- Nothing has run 1.1.0 in production. The classifier says "Beta".
- **aarch64**: no wheels, nothing run there. Planned for 1.2.0 (ticket #19). macOS and FreeBSD
  likewise.
- The sanitizers on CPython 3.12, 3.14 and 3.15. They ran on 3.10, 3.11 and 3.13.
- TSan cannot see a lost update, which the payload-equality tests of gate 4 look for, and
  clang's TSan does not instrument the AVX2 kernels.
- Gate 4 under a TSan CPython on the house CI. The first nightly run there, pipeline 8954 on
  9 December after the upload, passed its hour of fuzzing per harness and failed in the other
  job while configuring CPython itself, before any code of the library ran. Gate 4 under TSan
  ran on the build machine in the heavy round.
- The 4-to-64 doubling of a bulk add's patience when it is called back is not under test.
- The kernel team's answers to the two contract questions (REQ-SYS-001 for the file API,
  REQ-SYS-009 for the lock). The release does not claim conformance with either.
- Integration scenario I-5, which is the integrator's. The canonical fixture and the model are
  in the repository for it.
- The manylinux wheels on glibc older than 2.28. Sub-interpreters.
- What 1.0.0's record lists and this release did not revisit: power loss, network file
  systems, huge pages, rivals on any interpreter but CPython 3.13.

## Steps left for a person

1. The source distribution of 1.0.0 on PyPI holds six benchmark result files that name a
   directory of the build machine. The files of 1.1.0 do not. A file on PyPI cannot be changed,
   and yanking 1.0.0 is the owner's choice.

## Left on the build machine

Git-ignored and safe to delete: `dist/`, `wheelhouse/`, `out/` (logs of every
run named here, and the earlier builds of 1.1.0 under `out/w14/`),
`build/`, `.venv`, `.venvs/`.

---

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
