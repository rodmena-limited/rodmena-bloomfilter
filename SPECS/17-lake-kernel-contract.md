# 17 - Release 1.1.0: the lake kernel's contract

Ticket #17 (epic) and its work packages. Requested by the owner on 2026-12-07: close the ten gaps
the lake kernel team listed against commit `70d67ae`, run the plan through falsification, release.

The contract is `spec/COMMON-CONTRACT.md` v1.0 of `rodmena-limited/lake-kernel`, read at commit
`963149c`. Its section 5 obliges the Bloom filter to hash the canonical bytes of section 4, to
travel under payload type `0x09`, and to meet REQ-SYS-001 to REQ-SYS-011 at its Python boundary.

Owner's decisions (2026-12-07): aarch64 is not in 1.1.0 and follows in 1.2.0 once hardware is
arranged (ticket #19); questions about the contract go to `lake-kernel-team-a906d3` over AgentBus.

## 1. EARS requirements

- **L1** (UBIQ) Release 1.1.0 shall consist of one sdist and 16 wheels for Linux x86_64: glibc
  and musl 1.2+, CPython 3.10 to 3.15 and the free-threaded 3.14t and 3.15t.
- **L2** (UBIQ) In every wheel container, `to_bytes()` shall equal each of the five committed
  golden fixtures byte for byte, tested by fixture-only tests that cannot be skipped. The XXH3
  vectors of contract section 3 shall pass in the C harness.
- **L3** (UBIQ) For each of the 12 logical types of contract section 4, the canonical hash bytes
  added through `add` and through `add_fixed` shall give the snapshot recorded in
  `tests/fixtures/canonical_golden.json`, which the pure-Python model writes. The values shall
  include `-0.0`, three NaN payloads, both infinities, `INT32_MIN`, `UINT64_MAX`, the empty string
  and a non-ASCII string. A filter built from the canonical bytes of INT32 values shall answer the
  canonical bytes of the same values as INT64.
- **L4** (EVENT) When `FilterView(data)` is given a valid snapshot of any of the four kinds in a
  C-contiguous buffer, at any of the 8 byte alignments, the view shall answer `in`,
  `contains_many`, `contains_fixed`, `count_fixed`, `contains_var` and `count_var` exactly as the
  filter that wrote the snapshot. It shall copy no payload byte: flipping a payload bit in `data`
  afterwards changes the view's answer, and the `tracemalloc` peak of construction stays under
  4 KiB for a snapshot of any size.
- **L5** (UNWNT) If `data` is not a valid snapshot, then `FilterView` shall raise what `from_bytes`
  raises for the same bytes and shall hold no buffer export afterwards. Every decoder shall read
  each length, count, offset and flag once into a local and use only the local. While another
  thread rewrites the buffer, no byte outside `[0, len)` shall be read.
- **L6** (STATE) While a `FilterView` exists, the buffer it was given shall stay exported.
  Destroying the view shall release it. `close()` shall only disable the view's methods.
- **L7** (UBIQ) Every exception the library raises shall carry `.status`, the name of one member
  of the C status enum, and its message shall start with that name. The exceptions are `OSError`
  and `UnicodeEncodeError`, whose text CPython builds, and which still carry `.status`. Errors
  from CPython's argument parsing, from a caller's iterator and from a signal handler shall pass
  through unchanged. One status shall map to one exception class.
- **L8** (UNWNT) If a buffer is not C-contiguous, then the library shall raise
  `BufferContractError`, a subclass of both `BufferError` and `TypeError`. If a filter is closed,
  is used in a forked child where that is refused, or is asked for an operation its mode refuses,
  then the library shall raise `FilterStateError`, a subclass of both `ValueError` and
  `RuntimeError`. `ReadOnlyError` shall be a subclass of `FilterStateError`.
- **L9** (EVENT) When one key is given as a buffer whose items are wider than one byte, the
  library shall hash its raw bytes.
- **L10** (STATE) While a C computation runs over more than 4096 input bytes, the library shall
  have the thread state released and every input pinned by a `Py_buffer` or by an owned reference
  to an immutable `bytes` or `str`. This covers `*_fixed`, `*_var`, `from_bytes`, `FilterView`
  and a single `add` or `in` of one long key. For adds to a filter without `concurrent=True` it
  holds on CPython 3.13 and later. `update` and `contains_many` stay attached per key and pause
  as T6a says.
- **L11** (UBIQ) With 16 threads for 10 s over shared views and over shared filters of each class
  (add, query, snapshot, `clear`, `remove`, set operations, `close`), no add that returned shall
  later be reported absent. Classic and Blocked shall end byte-equal to the serial result, and
  so shall Counting on a workload in which no counter reaches 15 (a saturated counter stays).
  Scalable shall end with every key present and a snapshot that loads. No thread shall
  still run 30 s after the deadline. This shall hold on CPython 3.13 and 3.14t, and on a
  TSAN-built 3.14t with zero reports under CPython's own suppression file only.
- **L12** (UBIQ) The module shall expose `WIRE_VERSION == 1`, equal to bytes 8-9 of a fresh
  snapshot. Every build shall compile with `-ffp-contract=off` and without `-ffast-math`.
- **L13** (UBIQ) A release extension shall keep its symbol table and shall have no symbol in
  `.data`, `.bss`, `.tdata` or `.tbss` outside a committed allow-list.
- **L14** (STATE) While a process exercises only the in-memory API of every class, it shall make
  no file, network or process system call outside a path-exact allow-list of the interpreter's
  own calls and shall start no thread. The extension shall import no socket and no
  thread-creation symbol.
- **L15** (EVENT) When `add_var(offsets, data, *, offset_width=4)`, `contains_var` or
  `count_var` is called, the result shall equal `update` or `contains_many` over the same
  values. `offsets` holds n+1 little-endian unsigned integers of 4 or 8 bytes. If its length is
  wrong, it is empty, it decreases or it passes `len(data)`, then the call shall raise
  `ValueError` and add nothing.
- **L16** (UBIQ) Each of the five decode entry points (snapshot raw, sealed and fields, view,
  `*_var` offsets) shall be fuzzed under ASan and UBSan for 60 s on each push and 3600 s nightly
  from the committed corpus, with no report and at least the measured input floor per harness.
- **L17** (UBIQ) At least 10,000 executed randomised cases, counted by the test, shall compare
  the extension with the pure-Python model. They shall include empty and 1-byte keys and the
  canonical bytes of NaN, -0.0, the infinities and `UINT64_MAX`.
- **L18** (UNWNT) If a process forks while another thread is writing or saving a filter, then in
  the child that filter shall still accept `add`, `to_bytes` and `close` within 5 s. (Ticket #18:
  in 1.0.0 `close()` in the child hangs for a `concurrent=True` filter.)
- **L21** (UNWNT, added 8 December, ticket #34) If a process forks while another thread adds to
  a Scalable filter or clears it, then the child's filter shall be one that a sequence of calls
  produces: its snapshot shall equal that of a new filter given a first part of the same keys in
  the same order. `fork` shall wait for the change in progress, which is at most 256 keys or
  one `clear`. A change asked for while a fork is under way shall begin after it.
- **L19** (UBIQ) Every promise of 1.0.0 shall still hold. A live file, a snapshot and a pickle
  written by 1.0.0 installed from PyPI shall be read by 1.1.0. A test that must change is changed
  in a test-only commit and shown red first.
- **L20** (UBIQ) Measured on the CPython 3.13 wheel against 1.0.0 in the same session: no
  must-win row of the rival gate shall become a LOSS; `add` on a filter without
  `concurrent=True` shall cost at most 10 % more CPU cycles; rows that move more than 2 % shall
  be listed with their cause. (Until 8 December this line said "instructions". The cost of a
  lock is in cycles: the lock that failed this bound added 6 % to the instructions of an `add`
  and 26 % to its cycles.)
- **L22** (STATE, added 8 December, tickets #31 and #33) On a build with a GIL and CPython 3.13
  or later, while no thread works on a filter without the GIL, a call on that filter by a
  thread that holds the GIL shall take no lock. While a thread does work on it without the
  GIL, a thread that writes single keys (`add`, `remove`, a chunk of `update`) shall give up
  the GIL before it waits for the filter's mutex and shall ask for the GIL again only after it
  has released the mutex. A bulk add that waits for the GIL at a pause counts as not at work.
  No thread shall hold a filter's mutex without the GIL unless it has announced itself on that
  filter while it held the GIL. When a call by a thread that holds the GIL needs the mutex
  because a bulk add works without the GIL, the bulk add shall take the GIL back after the
  chunk of at most 256 keys it is at and go on under it. It shall give the GIL up again after
  4 pauses, and after 8, 16, 32 and then 64 pauses each further time it is called back within
  the same call. A bulk add that was called back shall keep the GIL while it waits for the
  mutex and shall call no other bulk add back. A thread that adds single keys to a filter
  beside a bulk add to it shall manage at least 70 % of the adds per second it manages with
  1.0.0, measured in the same session with `bench/beside_bulk.py`.

## 2. Synthesis

### 2.1 Technical problems (priority order is build order)

1. One mapping from C status to Python exception, with the status visible to the caller (L7-L9).
2. No mutable process-wide state at the Python boundary (L13).
3. Reading a filter in place from memory we do not own, at any alignment, when the owner may be
   rewriting it (L4-L6).
4. Writers that run without the interpreter lock on every build, and survive `fork` (L10, L11,
   L18).
5. A batch of variable-length keys in one call (L15).
6. Showing absence: no I/O, no thread, no copy, no race (L14, L4, L11).
7. Canonical bytes agreed with a second implementation (L3, L17).
8. Fuzzing that keeps what it learns (L16).

### 2.2 Solution domains

- CPython extension practice: multi-phase init with module state and heap types (PEP 489, 573,
  630); `Py_buffer` for pinning; `PyMutex` (public from 3.13, usable without an attached thread
  state); exception classes with two bases.
- Lock-free bit sets: relaxed atomic word loads and `fetch_or` (already here, SPEC 1 T1-T6).
- Unaligned access in C: `memcpy` loads, which compilers turn into one move on x86-64.
- POSIX `pthread_atfork` for state inherited across `fork`.
- Arrow's variable-length layout: n+1 offsets and one data buffer.
- libFuzzer with a persistent corpus and `-merge=1`.
- `strace` for system calls, ELF section tables (`readelf`) for writable data.

### 2.3 Alternatives

| Concept | Chosen | Rejected, and why |
|---|---|---|
| Zero-copy loader | A new read-only class `FilterView(data)` for all four kinds | A read-only mode inside the four classes: ownership and alignment branches in every method. A `verify=False` switch on `from_bytes`: skips the checksum and still copies. |
| Probe code for owned and borrowed memory | One template `.c` file included twice: atomic aligned load for owned filters, `memcpy` load for views. `rbf_word_load` is poisoned in the view instantiation. | `memcpy` loads everywhere: a data race on owned memory with a lock-free writer. Two hand-written copies: they drift. |
| View lifetime | The buffer is released at destruction only; `close()` disables the methods | Release at `close()`: a reader in another thread would touch freed memory (SPEC 1, 2.3 "Lifetime"). |
| Exception classes | `BufferContractError(BufferError, TypeError)`, `FilterStateError(ValueError, RuntimeError)` | Raising plain `BufferError` and `RuntimeError`: breaks every 1.0.0 caller that catches `TypeError` or `ValueError`. Keeping 1.0.0's classes: fails REQ-SYS-002 and 006. |
| Writer lock | Readers stay lock-free. Writers without `concurrent=True` take a per-object `PyMutex` per 256-key chunk on CPython 3.13+, on default and free-threaded builds alike. On 3.10-3.12 the GIL stays the lock and those adds do not detach. | REQ-SYS-009 as written (one mutex for the whole of every method): serialises readers and removes `concurrent=True`; put to the kernel as a question. A heap lock for 3.10-3.12: the kernel needs 3.13+. Holding the mutex across a whole bulk call: changes `close()` (SPEC 1 T4). |
| Where the mutex is taken (L22, added 8 December) | On a build with a GIL, a thread that holds the GIL enters a write section, a copy or `close()` without the mutex while no thread is announced as working on the filter without the GIL. A bulk add announces itself under the GIL before it gives the GIL up, and withdraws after its last section and during each pause. A writer of single keys that finds somebody announced announces itself, gives up the GIL, takes the mutex, writes, releases the mutex and only then asks for the GIL. Its knock on the gate calls the bulk add back under the GIL, where both write without the mutex as in 1.0.0. | A writer of single keys that steps out for every key while the bulk add stays away, as first built for L22: one thread beside a bulk add managed 38,777 adds a second where 1.0.0 managed 1,290,291. A bulk add that was called back and gives the GIL up for a chunk when it finds the other writer still at its key: it is then announced itself, the other writer's next key gives the GIL up in turn, and 26 to 361 of the next 1,000 single adds needed the mutex. The mutex for every write section, as built in W6: 34 cycles of 162 for one `add` on the 3.13 wheel, against L20. It also let a thread wait for the GIL as the owner of the mutex. The mutex is handed on in order of arrival, so with snapshots being taken every writer queued behind such an owner (pipelines 8833 to 8850, below). The GIL as the lock while nobody is announced, and the mutex taken with the GIL held otherwise: meets L20 and keeps the queue. A lock of our own with a try-lock: CPython 3.13 has no public one, and a second lock implementation is a second thing to prove. Bulk adds that keep the GIL, as 1.0.0 had: gives up L10 for adds. |
| State after `fork` | One process-wide epoch raised in the existing atfork child handler; a filter that sees a new epoch resets its mutex and in-flight count once | Per-filter atfork handlers: unbounded registrations. Refusing writes in every child: breaks 1.0.0. |
| Global state | Heap types and exceptions in module state; counters only in test builds; the rest on an allow-list | Static types: mutable `PyTypeObject` in `.data`. |
| File API and REQ-SYS-001 | Keep it; ask for an exemption scoped to it; prove the in-memory subset clean | Remove it: breaks 1.0.0. A second distribution without it: two packages to keep equal. |
| TSAN findings | Fix them (word-wise atomic copy and clear) | Suppressions: hides real reports. |
| Fuzz corpus | Committed under `tests/fuzz/corpus/`, grown by merge | Kept only in `out/`: lost with the directory. |
| CI | House CI, `.rodmena/ci.yml` | GitHub Actions: prohibited. |

## 3. Falsification record

Three passes: the kernel's message against our code, the message against the contract text, and
the draft plan attacked by two independent reviewers. 29 findings were folded in. Those that
changed the design:

1. The contract binds the loader to REQ-SYS-007 and 008 as well. Our decoder read `units`,
   `payload bytes`, `k`, the version and Scalable's `inserted` twice from the caller's buffer.
2. `PyMutex` is public only from 3.13.
3. A mutex held with the thread state released is inherited locked by a forked child. 1.0.0
   already has a smaller form of this (ticket #18).
4. TSAN cannot see a missing mutex here, because every word access is atomic. Clang's TSAN does
   not instrument 256-bit AVX2 accesses. Both planned controls could not have failed and were
   replaced: the no-mutex build must fail payload equality, and the TSAN control is a planted
   plain store.
5. TSAN does report `memcpy` and `memset` next to atomic access: `to_bytes`, `copy`, `save`,
   `clear`, and three plain fields in Scalable.
6. The contract wants `RuntimeError` for invalid object state.
7. CPython 3.14t itself opens `/proc/self/status`; "no file call at all" is false for a process.
8. In every wheel container of 1.0.0 the Blocked golden test was skipped for want of `xxhash`.
9. xxHash enables its NEON path by itself on aarch64 (recorded for 1.2.0).
10. `nm` cannot tell writable data from data that is read-only after relocation.
11. A template file would drop out of mutation testing unless the tool is taught about it.
12. The draft uploaded before part of the evidence existed.

## 4. Not in 1.1.0

- aarch64: no wheels, nothing run there (kernel item 1; gates 1 and 4 for aarch64). Ticket #19.
- What TSAN cannot see: lost updates (covered by payload-equality tests) and the AVX2 kernels.
- `from_bytes` still copies. A buffer changed during `from_bytes` gives an unspecified,
  memory-safe result. A view over an `mmap` of a file truncated later can raise SIGBUS.
- REQ-SYS-003 for adds without `concurrent=True` on CPython 3.10 to 3.12.
- Sub-interpreters. An output-buffer API.
- Integration scenario I-5 (the integrator's).
- House CI running: the pipeline is written and runs once the operator enables the repository.
- Conformance with REQ-SYS-001 and REQ-SYS-009 as written, while the two questions are open.

## 5. Verification

Kept current as work packages close. Each line says what ran; what did not run is in section 4
or named here.

### W1 (ticket #20): L2 in part, L12

- `tests/test_golden.py`: the four committed snapshots are rebuilt and compared byte for byte
  with no optional package. Control: another seed gives other bytes.
- `tests/test_wire.py`: `WIRE_VERSION == 1` and equals bytes 8-9 of a fresh snapshot of each
  class. The compiler switches are read from the built file (`.GCC.command.line`). Control: a
  file compiled without `-frecord-gcc-switches` has no such section and the reader says so.
- `tests/test_mustrun.py`: a session with `RBF_REQUIRE` set fails when a listed test is skipped,
  deselected or absent.
- Not run yet: the wheel containers (W14), where the `wheel` tier of the list applies.

### W3 and W4 (tickets #21, #22): L7, L8, L9, L13

- `tests/test_status.py` reads `RBF_STATUS_LIST` from `rbf_filter.h` and raises each of the 26
  statuses: class, `status`, message prefix. A status with no way to raise it fails the test.
  Three statuses (`RBF_E_NFS`, `RBF_E_FULL`, `RBF_E_NOMEM`) need the test hooks and run on the
  dev build only.
- The enum, the names and the class of each status come from the one list, so a status
  without a name or a class does not compile.
- `tests/test_typed_keys.py`: a buffer of wider items is the key of its raw bytes, in all four
  classes, through `add`, `in`, `update` and `contains_many`.
- `tools/check_globals.py` reads symbols by ELF section. Green on the release build of this
  tree: 7 writable symbols, all on the allow-list (`ext_def`, `rbf_registry`,
  `rbf_temp_counter`, four from the toolchain). Red on the published 1.0.0 wheel for CPython
  3.13 from PyPI: 27 symbols outside the list. Red on a file with a counter, exit 2 on a
  stripped file, red on the dev build for its test hooks.
- 133 pinned messages in 16 test files were amended in a test-only commit (`604b7eb`), red
  against the previous sources with 182 failures and 2 collection errors.
- Fast checks on the implementation, 8 December: C harness 124 tests and 2977 checks; `clang
  --analyze` and clang-tidy report nothing; dev build on CPython 3.13 with the `dev` tier of the
  must-run list, 1367 passed and 32 skipped; dev builds made by CPython 3.10 and 3.14t, 1364
  and 1365 passed. The ASan and UBSan build ran 1331 tests with one failure, in the dev-build
  control of the globals gate: clang names the members of a small struct one by one
  (`rbf_fault_state.0`), and the control looked for the whole name. The control was corrected
  in commit `769bde6` and passes on a sanitizer build.
- Not run in this package: mutation testing and the full planted-defect table (W13). The
  three planted defects whose source text moved were re-run and are found
  (`k-field-unchecked`, `in-place-on-a-concurrent-filter`, fuzz control `units-not-compared`).

### W5 (ticket #23): L4, L5, L6, and L10 for views

- `tests/test_view.py` (79 tests): a `FilterView` over the snapshot of each of the four classes,
  at 8 byte alignments and in `bytes`, `bytearray`, `memoryview`, a slice, `mmap` and `array`,
  answers `in`, `contains_many`, `contains_fixed` and `count_fixed` as the filter that wrote
  the snapshot. Clearing a payload bit in the caller's buffer changes the view's answer; the
  same change does nothing to a filter made by `from_bytes`, which is the control. Making a
  view over a 4.8 MiB snapshot peaks below 4 KiB in `tracemalloc`, and the allocator hooks of
  the dev build count no payload-sized request.
- The buffer stays exported after `close()` and is released when the view is destroyed. What
  `from_bytes` refuses, the view refuses with the same class, status and message, and the
  caller's buffer is free again afterwards.
- L5: the header is decoded from a copy of its 128 bytes, and each stage count of a Scalable
  snapshot is read once and handed on. A test hook overwrites the caller's header the moment
  the copy has been taken, and the result is unchanged. Controls: a build that decodes from the
  caller's bytes is refused by that test (`header-decoded-in-place`), and the C harness sees a
  stage count read twice (`stage-count-read-again`, `stage-count-not-handed-on`).
- One text for the lookups: `rbf_probe.c` is compiled once for a filter's own words (atomic
  loads) and once for a view (`memcpy` loads from any address). An atomic load written into the
  view's copy does not compile, and a test compiles that case to show it.
- `tests/c/test_view.c` (8 tests): the same parity at the C level on the scalar and the AVX2
  path, with the snapshot at the end of its heap block under ASan.
- `tests/fuzz/fuzz_view.c`, a fourth fuzz harness: a view and the copying loader must agree on
  every input, the view must ask for no memory, and its answers must not change when the
  caller's buffer is overwritten afterwards with sizes the view no longer reads. 25 s run:
  112,373 inputs, 68,408 accepted as views, 24,772 of those over Scalable snapshots, no
  report. `tools/fuzz.py control`: 4 of 4 planted defects found, three of them new for views.
- Planted defects: 12 of 12 through the Python suite (`tools/degenerate.py`: the five lookup
  defects that moved to `rbf_probe.c`, and seven new ones in `tools/degenerate_views.py`); 7
  of 7 new ones through the C harness (`tools/degenerate_c.py`).
- The tests were committed first (`002f0d2`) and failed against the sources of that moment:
  the C harness did not compile, `test_view.py` and `test_docs.py` failed at import, and the
  must-run list reported 19 problems.
- Fast checks on the implementation, 8 December: C harness 132 tests and 3672 checks; `clang
  --analyze` and clang-tidy report nothing; `ruff` and `mypy.stubtest` clean; no file over 500
  lines; dev build on CPython 3.13 with the `dev` tier of the must-run list, 1447 passed and 32
  skipped; ASan and UBSan build, 1412 passed and 28 skipped; dev builds made by CPython 3.10
  and 3.14t, 1444 and 1445 passed. The release build has 7 writable symbols, all on the
  allow-list.
- Not in this package: `contains_var` and `count_var` on a view (W7), a single long key hashed
  with the thread state released (W6), views shared by 16 threads for 10 s (W6), mutation
  testing over `rbf_probe.c` and `rbf_view.c` (W13), the 60 s and 3600 s fuzz runs (W11, W13).

### W6 (tickets #24 and #18): L10, L11, L18, and the measurement L20 asks for

- L18, ticket #18: `tests/test_fork.py` forks 25 times while two threads write one filter. Each
  child first calls `close()`, `to_bytes()` or `add`, in turn, and the first child forks again.
  All 25 children and the grandchild finish, for Classic and Blocked with and without
  `concurrent=True`, Counting and Scalable. Against the previous sources the child's `close()`
  of a concurrent Classic or Blocked filter never returned and the alarm ended the child. That
  is the bug of 1.0.0.
- How it is fixed: the core counts forks in its `pthread_atfork` child handler. A filter
  remembers the count it was last used under. When the count has moved on, the filter frees
  its mutex and zeroes its in-flight count before it locks or waits. `tests/c/test_gate.c`
  checks the count in a child, a grandchild and the parent.
- L10: `tests/test_detach.py` reads a dev-build counter of thread-state releases. Lookups and
  adds over 4104 bytes of keys release it once and over 4096 bytes not at all. Two items of 4104
  bytes release it, and 4096 items of one byte do not, which is what a threshold in items got
  wrong. One key longer than 4096 bytes is hashed released, whether it is `bytes`, `bytearray`,
  `memoryview`, `str` or `array`. `from_bytes` releases it for the check and for the copy, and a
  Scalable snapshot a third time for its stages. Adds to a filter without `concurrent=True`
  release it on CPython 3.13 and later and keep it on 3.10 to 3.12, and the test asserts each.
- L11 on CPython 3.13 and 3.14t: `tools/gate4.py`, 13 scenarios with 16 threads. Five compare
  the payload with the one a single thread leaves, round after round, while other threads read
  and take snapshots. Two fill a Scalable filter and count every add. One shares views. Five
  run every operation at once around a `close()` and accept nothing but `FilterStateError`.
  `tests/test_gate4.py` runs them for 1 to 2 s in every suite run. One more test shows that a
  scenario which did nothing fails.
- L11 under ThreadSanitizer: `tools/tsan_python.py` builds CPython 3.14.10 free-threaded with
  `--with-thread-sanitizer` and the extension with `RBF_BUILD=tsan`. The suppressions are the
  file CPython ships for itself and nothing else. Two planted races are reported first, or a clean
  run would mean nothing: `clear` by `memset` (3 reports) and a concurrent filter's snapshot by
  `memcpy` (2 reports), with none on the unbroken build under the same scripts. Then the 13
  scenarios for 4 s each: 13 passed, 0 reports. Then the five scenarios that use a Blocked
  filter or a view again with the scalar code: 5 passed, 0 reports. `make tsan-py` runs all of
  it.
- Races that existed in 1.0.0 and are gone: `to_bytes`, `copy` and `save` copied a payload with
  `memcpy` while lock-free writers changed it, and `clear` zeroed one with `memset` while
  readers loaded it. A payload that another thread may touch is now copied and cleared one
  word at a time with atomic loads and stores. `save` takes the writer lock for each block of
  1 MiB it copies and lets go of it before it writes that block to the file.
- What ThreadSanitizer cannot see here: two writers that both use atomic operations and still
  lose each other's bits, which the byte comparison of gate 4 catches, and the AVX2 code of
  the Blocked filter, whose 256-bit loads and stores clang does not instrument. The second TSAN
  run takes the Blocked filter's scalar code for that reason.
- Planted defects, through the Python suite on CPython 3.13: 12 of 12 (`fork-not-counted`,
  `close-trusts-an-inherited-count`, `threshold-in-items`, `never-detaches`,
  `long-key-hashed-attached`, `from-bytes-attached`, `scalable-lookups-attached`,
  `plain-adds-keep-the-thread-state`, `writers-not-kept-apart`, `fork-leaves-the-mutex-taken`,
  `close-does-not-wait`, `scalable-fixed-never-pauses`). On 3.14t the six that
  concern the mutex: 6 of 6 (`no-mutex`, `no-mutex-scalable`, `no-mutex-counting`,
  `writers-not-kept-apart`, `fork-leaves-the-mutex-taken`, `plain-adds-keep-the-thread-state`).
  Through the C harness: 8 of 8, among them a save that holds the guard while it writes and a
  fork counted in the parent.
- The tests were committed first (`5748b7a`). Against the sources of that moment the C harness
  did not compile and 66 Python tests failed: 2 of `test_fork.py`, 62 of `test_detach.py`, the
  planted-defect table and the dev-build control of the globals gate.
- L20, measured so far on the dev build of CPython 3.13 against the previous commit, in
  instructions per key (`bench/gate.py instructions`): `add` of one key costs 36 more, which is
  5.3 % to 6.0 % (598.17 to 634.16 for `bytes`, 605.17 to 641.17 for `str`, 660.79 to 696.79
  for `int`). The bound is 10 %. `update` moves by 0.5 % to 0.6 % and the `*_fixed` rows of
  Classic, Blocked, Counting and the concurrent filter by 0.1 % to 0.3 %. Scalable `add_fixed`
  costs 1.6 % less. The 36 instructions are the lock and unlock of the filter's mutex, which a
  build with a GIL did not take before.
- L20, the whole-payload calls on 1 MiB, in cycles: `clear` takes 1.7 to 2.3 times as long
  (Classic: 75 to 170 thousand), `save` 1.2 to 1.4 times, `to_bytes` of a concurrent filter 1.4
  times. `to_bytes` and `copy` of a filter without `concurrent=True` are unchanged, because
  there the writer lock makes `memcpy` safe.
- Fast checks on the implementation, 8 December: C harness 137 tests and 4338 checks;
  `ruff` and `mypy.stubtest` clean; no file over 500 lines; dev build on CPython 3.13 with the
  `dev` tier of the must-run list, 1529 passed and 32 skipped; ASan and UBSan build, 1494 passed
  and 28 skipped; dev builds made by CPython 3.10 and 3.14t, 1526 and 1527 passed. The release
  build has 7 writable symbols, all on the allow-list. `clang --analyze` and clang-tidy report
  nothing after two changes to tests: two tests of `test_gate.c` now stop where their setup
  fails, and one older test body in `test_scalable.c` is kept from the analyzer, which follows a
  stage that has memory and no description and reports the test's edits as outside the image.
- Not run in this package: gate 4 for 10 s a scenario on the three interpreters (W13), the L20
  comparison of the 3.13 wheel with 1.0.0 and the rival gate (W13), mutation testing over
  `ext_gate.c` (W13), gate 4 with the `*_var` calls (W7 adds them to the suite, not to the
  gate), anything on aarch64.

### W7 (ticket #25): L15

- `add_var`, `contains_var` and `count_var` are on the four filter classes, and the two lookups
  are on `FilterView`. `offsets` holds n + 1 unsigned little-endian integers of `offset_width`
  4 or 8 bytes and `data` holds the keys end to end, as an Arrow string or binary column does.
  Key i is `data[offsets[i]:offsets[i + 1]]`, hashed as a `bytes` key.
- How it is built: `rbf_var_open` in the new `core/rbf_var.c` reads every offset before a key
  is hashed and refuses a length that is no whole number of offsets, an empty buffer, an offset
  smaller than the one before and an offset past `len(data)`. It reports which offset.
  `rbf_var_hash` reads each offset once more into a local and checks it again where it uses
  it, because the caller's buffer may have been rewritten since. The binding parses the two
  buffers in the new `ext/ext_var.c` and then runs the loops of the `*_fixed` calls, with both
  buffers pinned for the call. The new status `RBF_E_OFFSETS` is a `ValueError`.
- `tests/test_var.py`, 121 tests: each call against `update` and `contains_many` over the same
  values, for every class, both widths, by snapshot bytes and by returned count; a column of
  UTF-8 strings gives the keys of the `str` values; a first offset above 0 and a last one before
  the end of `data`; one offset and no key; `bytes`, `bytearray`, `memoryview`, `array` and
  `mmap` for both arguments; each kind of bad offsets refused with its message and the filter's
  bytes unchanged, also when the bad offset follows 3,000 good ones; widths other than 4 and 8;
  a closed and a read-only filter; both buffers free again after a call and after a refusal;
  a property test over generated lists of keys; and the thread state released for more than
  4,096 bytes of offsets and keys together.
- `tests/c/test_var.c`, 3 tests: the hashes are those of the keys at either width and at an
  odd address, in pieces of 1, 256 and the rest; each refusal names its fault and its offset,
  and an 8-byte offset of 2^32 + 2 is not taken for 2; offsets changed after the check are
  refused where they are used, with the keys at the end of a heap block for ASan to watch.
- Red first: the test-only commit `1ba201f` against `bfee26f`. The C harness did not compile
  and 124 Python tests failed, 121 of them in `tests/test_var.py`. One existing test was amended
  in that commit: the exact list of a view's names gained `contains_var` and `count_var`.
- Planted defects, each failed by assertion: 12 of 12 in the new `tools/degenerate_var.py`,
  among them offsets kept exported after the call, only the first 256 offsets checked, 8-byte
  offsets read as 4, and the threshold counting the keys without the offsets. The two older
  entries whose lines moved were run again and detected. Through the C harness: 5 of 5. Two
  of the 12 were missed on the first run, because their test raised `BufferError` where it
  should have failed an assertion. The test was rewritten around a helper with a control of
  its own, and both were detected on the second run.
- Fuzzing: `tests/fuzz/fuzz_var.c` is the fifth harness. It opens offsets and data made from
  the input, compares every hash with one computed from the offsets it copied, then rewrites
  one offset and asks for a refusal. `tools/fuzz.py control` finds 17 of 17 planted defects,
  three of them in this harness: order not checked, the hashing trusting the offsets (ASan,
  heap overflow), and 8-byte offsets read as 4. In its first minutes the harness reported the
  library for an input with one offset and no key, whose offset it had changed. The library
  was right to refuse nothing there, since it hashes nothing and never follows that offset.
  The harness was corrected, and the input is kept in the corpus (W11).
- Fast checks, 8 December: C harness 140 tests and 4466 checks; `clang --analyze` and
  clang-tidy report nothing; `ruff` and `mypy.stubtest` clean; no file over 500 lines;
  assertion density 5.17. Dev build on CPython 3.13 with the `dev` tier of the must-run list:
  1652 passed and 32 skipped. ASan and UBSan build: 1616 passed and 28 skipped. Dev builds made by CPython 3.10
  and 3.14t: 1649 and 1650 passed. The release build has 7 writable symbols, all on the
  allow-list. A 60 s run of the five harnesses reported no sanitizer finding and no oracle
  failure (raw 135,637 inputs, sealed 131,029, fields 53,143, view 102,030, var 2,155,106).
  The tool still called the run failed, because `fields` stayed below the one floor of 100,000
  inputs it had for every harness: five harnesses now share four cores. W11 gives each
  harness a floor of its own, measured.
- Not shown here: the cost of the `*_var` calls was not measured. Mutation testing over
  `rbf_var.c` belongs to the heavy round (W13).

### W8 (ticket #26): L14

- `tests/test_purity.py` runs a program under `strace -f`. Between two markers (an `os.stat` of
  a path that does not exist, before and after) the program makes filters of every class,
  concurrent ones among them, and uses the whole in-memory API on each: `add` of `bytes`, `str`,
  `int` and one key of 10,000 bytes, `update`, `contains_many`, the `*_fixed` and `*_var`
  calls on 160,000 bytes, `to_bytes`, `from_bytes`, `copy`, pickling, `FilterView` with its
  lookups, the estimates, `remove`, `|`, `&`, `clear` and `close`.
- What the test allows between the markers: anonymous `mmap`, `munmap`, `mremap`, `brk`,
  `madvise`, `mprotect`, `futex`, `sched_yield`, `clock_gettime`, `rt_sigprocmask`,
  `rt_sigaction`, `getpid` and `gettid`. Every other call fails it, and so does an `mmap` of a
  file. The list of files the interpreter itself may read there is empty: none was needed on
  CPython 3.10, 3.13 or free-threaded 3.14, although the plan expected `/proc/self/status` on
  3.14t. A unit test shows that such a file would have to be listed by its exact path and
  could only be read.
- The trace is of the work and not of an idle stretch: the test requires at least four
  anonymous mappings of 2,000,000 bytes or more between the markers, which are the filters.
- Three controls, each a test: a `save()` to a file is reported by its `pwrite64`, a socket by
  `socket`, and a thread by `clone` or `clone3`.
- The second half reads what the extension imports (`readelf --dyn-syms`). It imports no
  socket call, no name lookup, `pthread_create`, `clone`, `fork`, `vfork`, `posix_spawn`,
  `exec*`, `system`, `popen` or `dlopen`. The control reads the interpreter's own files the
  same way and must find `socket`, `pthread_create` and a `fork` or `exec` there.
- Planted defect `copy-looks-at-the-file-system` (one `access()` in `copy()`): detected, the purity test fails by assertion.
- Where it runs: the four strace tests are on the must-run list for the `dev` tier only,
  because neither wheel image has `strace`. The symbol test is on it for wheels too: both
  images have `readelf`, and its control finds the forbidden names there.
- Run on 8 December: all six tests pass, none skipped, on dev builds made by CPython 3.13.18,
  3.10.22 and free-threaded 3.14.10 (GIL off) on the development host.
- Not shown: any system other than this x86-64 Linux host and these three interpreters. The
  file API (`create`, `open`, `save`, `load`, `flush`) is outside this requirement and does
  file I/O. The extension imports `mmap` for it. The answer to REQ-SYS-001 is still open with
  the kernel team.

### W9 (ticket #27): L3, L17, and what L2 gains

- The canonical hash bytes of contract section 4 are written down once, in
  `tests/reference/canonical.py`: 12 logical types, each with its stored width and the bytes
  hashed. BOOL is one byte. INT32 and DATE are sign-extended and UINT32 zero-extended to 8
  bytes, little-endian. FLOAT32 is widened to float64. Both float types hash -0.0 as +0.0 and
  every NaN as `0x7FF8000000000000`. INT64, UINT64, TIMESTAMP and DECIMAL hash their 8 bytes,
  STRING and BINARY their bytes. The bytes are given to the filter as a `bytes` key, never
  with `domain="int"`.
- `tests/fixtures/canonical_golden.json` is written by `tools/gen_golden.py` from the model in
  `tests/reference/` and holds 88 values over the 12 types, each with its stored and its hashed
  bytes, and per type the snapshot of a Classic and of a Blocked filter (capacity 64, rate
  0.01, seed 0x1122334455667788) that were given the hashed bytes. Among the values: -0.0,
  three NaN payloads, both infinities, `INT32_MIN`, `UINT64_MAX`, the empty string and strings
  outside ASCII. `gen_golden.py --check` fails if the file is not what the model writes.
- `tests/test_canonical.py`, 37 tests. 34 rows of hashed bytes are typed by hand from the
  contract and compared with the fixture, so that the model is not its own witness. Each type
  and kind gives the fixture's snapshot through `add`, `update`, `add_var` and, where the
  width is fixed, `add_fixed`, and a `FilterView` over that snapshot finds every value. A
  Python `int` is another key than its 8 bytes. A filter built from an INT32, DATE or UINT32
  column answers for the same values stored 8 bytes wide, and one built from FLOAT32 answers
  for them as FLOAT64, which is the local half of integration scenario I-5.
- `tests/test_differential.py`: 12,000 seeded random cases compare the extension with the
  pure-Python model, by snapshot bytes and by every answer. A case picks one of 5 kinds
  (Classic, Blocked, Counting, Scalable of each stage kind) and one of 5 ways in (`add`,
  `update`, `add_fixed`, `add_fixed` with `domain="int"`, `add_var`). The test counts what it
  ran and fails below 12,000 cases, below 400 in any of the 25 cells, below 1,000 uses of any
  special key (the empty key, one byte, the canonical bytes of NaN, -0.0, both infinities and
  `UINT64_MAX`), below 100,000 keys given or 200,000 asked. Measured: 118,704 given and
  251,603 asked, in about 15 s. A second test replaces the model's hash and requires the
  comparison to fail with the case number.
- Planted defects in `tools/degenerate_contract.py`, each failed by assertion: 4 of 4.
  They are 8-byte items hashed as integers, one-byte items all hashed as the first, the empty
  key of a column hashed under another seed, and the last probe left out for 20 hashes or more.
- The fixture and the model need nothing of this library. Eight of the tests are on the
  must-run list with every one of their parametrizations, and they run in every wheel
  container (`xxhash` is in the wheel test requirements since W1).
- Run on 8 December: the 39 tests of the two files pass, none skipped, on dev builds made by
  CPython 3.13.18, 3.10.22 and free-threaded 3.14.10. `gen_golden.py --check` reports a
  mismatch when one digit of the fixture is changed.
- Not shown: integration scenario I-5 itself, which is the integrator's. DECIMAL is covered as
  its unscaled 8 bytes only, as the contract defines it.

### W10 (ticket #28): L19, the files of 1.0.0

- `tests/fixtures/compat_1_0_0/` holds 28 files written by rodmena-bloomfilter 1.0.0 installed
  from PyPI into a fresh environment (CPython 3.13.18), and a manifest with the SHA-256 of
  each, of the 200 keys and the RECORD hash of the extension that wrote them.
  `tools/gen_compat.py` wrote them. It refuses to run under any version but 1.0.0 and under a
  library imported from this checkout.
- Six filters: Classic, Classic with `concurrent=True`, Blocked, Counting, and Scalable of each
  stage kind. For each a snapshot (`to_bytes`), a saved file (`save`), and a pickle at the
  default protocol and at protocol 2. For the four that have a file-backed form, a live file
  (`create`). Twenty of the 200 keys were removed from the Counting filter.
- `tests/test_compat_1_0.py`: the fixture files have the hashes of the manifest; each
  snapshot loads, holds its keys and is written back byte for byte; this build makes the same
  bytes from the same keys; each saved file loads; each pickle loads; each live file is opened
  read-only, then for writing, takes a key and shows it on reopening. All six tests are on
  the must-run list for wheels, with every one of their parametrizations.
- The other direction was checked once by hand and is not a test: 1.0.0 read 22 objects
  written by this build (snapshots, saved files, pickles and live files).
- `MANIFEST.in` now names the fixture files, which have extensions the earlier patterns
  missed. A trial sdist contains them.
- Run on 8 December: the 35 tests pass, none skipped, on dev builds made by CPython 3.13.18,
  3.10.22 and free-threaded 3.14.10. With one bit of `blocked.snapshot` flipped, 7 tests fail:
  the hash check and each test that reads the Blocked files.
- Not shown: files written by 1.0.0 on musl or by another Python version. The format has no
  field that depends on either.

### W11 (ticket #29): L16, and the pipeline for the house CI

- The corpus is committed: `tests/fuzz/corpus/<harness>/` for the five harnesses (raw 45,
  sealed 86, fields 185, view 230 and var 133 inputs: 679 files, 49,904 bytes). A run starts
  from the seeds `tools/fuzz.py` builds and from these files. With `--keep`, libFuzzer's
  `-merge=1` reduces what the run found to the inputs that add coverage and writes them back
  as `kept-*` files, which a person then commits. The input behind the correction of the var
  harness (W7) is among them.
- Each harness has a floor of inputs per second, a quarter of what was measured on 8 December
  with the five harnesses together on four loaded cores (raw 1,980, sealed 1,940, fields 730,
  view 1,420, var 35,900 per second). A run that executes fewer inputs than its floor times
  its seconds fails, so a harness that stalls or exits at once is not counted as a clean run.
- `make fuzz-pr`: one planted defect per harness is found first (`control
  --one-per-harness`), then 60 s. `make fuzz-nightly`: every planted defect, then 3,600 s with
  `--keep`. `make fuzz-pr` on the dev machine, 8 December: 5 of 5 planted defects found, then
  raw 150,924, sealed 144,403, fields 57,009, view 105,441 and var 2,298,636 inputs in 60 s
  with nothing reported. A run given a floor it cannot reach is reported as failed.
- `.rodmena/ci.yml` is the definition for the house CI, written from its guide at
  `https://ci.rodmena.co.uk/llms.txt`: the suite on CPython 3.12, 3.13 (with gate 4 for 10 s)
  and 3.14, each on a dev build with the wheel tier of the must-run list, the sanitizer build,
  and `fuzz-pr` on each push; `fuzz-nightly` and the ThreadSanitizer run of the binding on a
  schedule, 01:30 UTC on `main`, with the corpus and logs as artifacts. `tools/ci_tools.sh`
  installs the packages a job names, since the CI images have neither make nor clang. No job publishes or
  deploys.
- `tests/test_ci.py`: every `make` target and tool the definition names exists; it uses only
  the keys the guide lists; nothing in it uploads or publishes; and there is no
  `.github/workflows`. `tests/test_tools.py` checks that every harness has a corpus directory
  with inputs and a floor.
- The sdist now carries the `Makefile`, the corpus and `.rodmena/ci.yml`. A trial sdist has
  965 entries, the 679 corpus files among them.
- **Not shown, and this is the larger part:** the definition has run nowhere. Onboarding a
  repository and validating a definition are done by an operator on the conductor host. The
  request goes to `ci-conductor-dd94c8` over AgentBus once this is pushed, and its thread and
  the answer are recorded on ticket #29. The file parses as YAML and passes `tests/test_ci.py`,
  which is this repository's reading of the guide and not the conductor's validator. Until the
  repository is enabled, a push builds nothing there, and the 60 s and 3,600 s runs happen
  only when someone runs the two make targets. The 3,600 s run for this release is part of
  the heavy round (W13). The nightly corpus is merged back by hand.
  (Later on 8 December the operator enabled the repository and the definition ran. What that
  found is under "The first pipelines on the house CI" below.)

### W8 to W11 together: the fast round

- After W8 to W11 were committed, the fast round ran on all of them together, and one test
  failed on every interpreter: `tests/test_mustrun.py` requires each entry of the must-run list
  to name a test function, and 14 of the new entries named one parametrization. The entries
  now name the whole test, which binds every parametrization. Nothing else failed: ASan and
  UBSan 1698 passed, CPython 3.10 1732, free-threaded 3.14 1733, each with that one failure.
  The C harness (140 tests, 4466 checks), the analyzers, `ruff`, `mypy.stubtest`, the line
  cap, the assertion density (5.17 over 605 tests) and the writable-globals check (7, all on
  the allow-list) passed.
  Run again on CPython 3.13 after the correction: 1736 passed and 32 skipped, and the must-run list
  of the `dev` tier reports no problem.

### W12 (ticket #30): the documentation for 1.1.0

- One new page, `docs/columns-of-data.md` (19 pages now): which bytes to hash for a value of
  each column type, numbers through `add_fixed`, strings through `add_var`, answering from
  stored snapshots with `FilterView`, `WIRE_VERSION`, and where the fixture and the model for a
  second implementation are. Six examples, all run by the suite.
- New sections: keys of different lengths in one buffer (`docs/keys-and-batch-calls.md`),
  reading a snapshot without loading it (`docs/saving-and-sharing.md`), a buffer that changes
  while it is read, a view over a mapped file and what the library touches
  (`docs/limits-and-safety.md`). `docs/threads-and-processes.md` states the threshold in bytes,
  the writer lock from CPython 3.13 and the fixed hang after `fork`.
- `docs/release-notes.md` has the 1.1.0 entry: what is new, the three fixes, what a user of
  1.0.0 may notice (messages now start with a status name; `add` costs about 6 % more
  instructions on CPython 3.13 and later; `clear`, `save` and a concurrent filter's `to_bytes`
  are slower), and that Linux on 64-bit ARM is not in this release.
- `docs/limits-and-safety.md` no longer says the binding was not checked with a thread
  sanitizer. It says what was checked and names the two things that tool cannot see.
- `README.md`: `*_var`, `FilterView`, `FilterStateError`, the `status` attribute. One error
  corrected: it said the glibc wheels need glibc 2.28, and they are tagged for 2.17.
- Tests, amended in a test-only commit shown red first: the count and numbering of the pages,
  and three offsets messages on the troubleshooting page, which the test raises and compares.
  The 66 examples of the pages (61 programs and 5 sessions) and the 4 of the README run in
  the suite.
- Prose: each changed page was read against the house writing standard and run through its
  checker. The checker's self-test passes, it flags a machine-written paragraph (4 hits) and
  passes a plain one (0).
- Version numbers on the pages still say 1.0.0 here. They change with the version itself (W13).
- Not published yet. The pages describe 1.1.0, and they go to the knowledge base after the
  release is on PyPI (W14), where each is then fetched over HTTP. `publish_docs.py plan`
  against the live space reports one document to create, the new page.

### The first pipelines on the house CI (8 December, ticket #33)

Requirements added by what the first pipeline found:

- C1 (UBIQ) Each suite job of `.rodmena/ci.yml` shall run the suite on the dev build, and a
  second time on a wheel built and installed in the job with `RBF_REQUIRE=wheel`.
  `RBF_REQUIRE` shall appear in no other step.
- C2 (UBIQ) Each of the five push jobs shall name its events (push, pull_request, rerun). The
  two nightly jobs shall name schedule only.
- C3 (UNWNT) If the file system of the test directory reports no blocks for reserved space
  (after `fallocate` over 1 MiB, or after 1 MiB of written and synced zeros, `st_blocks` x 512
  is under 1 MiB), then the four block-count checks of the C harness and the Python test of H6
  shall report NOT RUN, and every other check of those tests shall still run.
- C4 (UNWNT) If the library does not reserve on a file system that does account, then those
  checks shall fail.
- C5 (UBIQ) The documentation shall say that the reservation made by `create` and by a writable
  `open` may not hold on a file system that compresses or copies on write.

Alternatives. For the block counts: ask the file system and report NOT RUN (chosen), against
keeping the C-harness jobs on the two nodes that reserve (rejected: it hides the limit) and
against a test directory on tmpfs in the CI (rejected: a filter file does not live there). For
the tier: build and install a wheel in the job (chosen, the tier means an installed wheel),
against the `dev` tier on the dev build (rejected: its tests need performance counters, which
pipeline 8821 showed a job does not have).

What happened and what was run:

- The operator's agent validated `.rodmena/ci.yml` at `76abc74` on the conductor host (`valid`,
  seven jobs, no warning) and onboarded the repository with `main` as its build branch. That
  is its statement over AgentBus (thread `01M9A88MA92KCS79FX14D2ZVCE`). Read from the CI's
  public API here: pipelines 8819 and 8820 were cancelled by later pushes, and 8821 ran at
  `027765c`.
- Pipeline 8821: `fuzz-pr` succeeded in 2 min 13 s. The four other push jobs failed, for two
  causes, both in this repository.
- Cause 1, `suite-313` and `suite-314`: the suite passed (1721 passed, 55 skipped) and the
  must-run check then failed the step. The definition asked for the `wheel` tier on a dev
  build, where the two tests that need an installed wheel are skipped. The jobs now run the
  suite twice: on the dev build without the list, and through `tools/wheel_test.sh`, which
  builds and installs a wheel, with `RBF_REQUIRE=wheel`. Run here on CPython 3.13 the same way:
  1489 passed, 279 skipped, exit 0. Given one test file only, the same step reports 43
  required tests not run and exits 1.
- Cause 2, `suite-312` and `sanitize`, both on the node `g10`: 4 of 4466 checks of the C harness
  failed, each `st_blocks x 512 >= length` after space was reserved. The operator's probe on
  every node found that `posix_fallocate` over 64 MiB succeeds on `g10` and leaves the block
  count at 1024 bytes, and that 4096 written bytes take 1024 there. On the three other nodes
  the count rises to the full size. The workspace is overlayfs everywhere, and what lies under
  it on `g10` is not known yet.
- What that means: H6 of `SPECS/1` cannot hold on such a file system, by anything a program
  does. The tests had assumed a file system that accounts for reserved space and had not
  checked. They now ask the file system itself first (`st_fs_keeps_blocks` in the C harness,
  `keeps_blocks` in `tests/test_hostile.py`), with `fallocate` and written zeros of their own
  and never through the library. Where it does not account, the four checks and the Python
  test report NOT RUN, and the rest of those tests still runs. On this machine (XFS) the probe
  says yes and the counts are checked as before: 4466 checks. With
  `RBF_TEST_FS_KEEPS_NO_BLOCKS=1` the other side runs here: 4 checks fewer, one NOT RUN line.
  A library that reserves nothing is still caught where the file system can show it: the
  planted defect `open-leaves-holes` fails 3 of 3 tests by assertion, and the whole table of
  planted defects for the C harness was run again, 39 of 39 detected.
- The limit is documented for users in `docs/limits-and-safety.md`, and the sentence "a
  file-backed filter never fails later for lack of space" is gone from
  `docs/running-in-production.md`.
- Cause 3, found by the operator's agent and not by a failure: a job without `when` runs on
  every event, the schedule too. The five push jobs now say `when: {events: [push,
  pull_request, rerun]}`. `tests/test_ci.py` checks that, and that `RBF_REQUIRE=wheel` appears
  only with the script that installs a wheel.
- Not shown yet: a pipeline with these changes, the two nightly jobs, and whether a job can
  download the CPython source for the ThreadSanitizer build. The first scheduled run is at
  01:30 UTC on 9 December.
- Pipeline 8826 at `07a3ae7`, read from the API: `suite-312`, `suite-314` and `fuzz-pr`
  succeeded. On `g10` the C harness under ASan gave 138 tests, 4430 checks, 0 failures, which
  is the NOT RUN side of C3 on a real node. The sanitizer job then failed at the Python
  suite: Debian names clang's shared ASan runtime `libclang_rt.asan-x86_64.so`, the Makefile
  asked for `libclang_rt.asan.so`, and clang prints an unknown name back as it is.
  `tools/asan_runtime.sh` now tries both names and takes only an absolute path, and
  `make sanitize` stops with a message if there is none. Here it finds the runtime of clang 23
  and the sanitizer suite passes. On Debian it has not run yet. `suite-313` failed one test,
  which is the next record.
- Pipeline 8833 at `07cca77`, read from the API: `suite-312` and `fuzz-pr` succeeded. The
  sanitizer job ran on `g10`, which is Debian. It preloaded
  `/usr/lib/llvm-19/lib/clang/19/lib/linux/libclang_rt.asan-x86_64.so`, the C harness gave 140
  tests, 4443 checks, 0 failures, and the Python suite ran under ASan with 1695 passed and one
  failure. That settles the runtime's name on Debian. The fork test of L21 passed in the
  three suite jobs, on the development build.
- Cause 4, on `g10` again: `test_create_fails_cleanly_when_the_kernel_refuses_the_space` failed
  in `suite-313` and in the sanitizer job. `create` of 1,000,000 keys succeeded under a file
  size limit of 4096 bytes. The operator's agent asked every node for 1 MiB under that limit
  in three ways (pipeline 8835 of its own repository). On `waw1`, `waw2` and `london`
  `posix_fallocate`, `ftruncate` and `pwrite` were refused with `EFBIG`. On `g10`
  `posix_fallocate` succeeded and left a file of 1,048,576 bytes, and the other two calls
  were refused. The test now asks the file system the same question in a child process
  before it judges the library, and reports NOT RUN where the request is granted.
  `test_the_probe_of_the_file_size_limit_can_answer_either_way` runs the probe with room
  under the limit, where it must say "granted". On this machine (XFS) the probe says
  "refused 27" and the test of the library runs as before. The test is not on the must-run
  list.
- Chosen for cause 4: the library keeps its system calls and the limit is written into
  `docs/limits-and-safety.md`, beside the reserved space that the same file system does not
  keep. Rejected for 1.1.0: an `ftruncate` to the full length before the `posix_fallocate`.
  It would make `create` honour the limit on such a file system. It also changes the order of
  system calls that the fault tests and 39 planted defects of the C harness are written
  against, for a file system where the library cannot promise reserved space either. Ticket
  #36 keeps the idea for 1.2.0.
- Cause 5, not explained: in `suite-314` the run on the installed wheel failed
  `test_sixteen_threads_leave_the_bytes_one_thread_would[counting]` with two threads counted
  as running 30 s after the deadline. A round of that scenario takes about one second here.
  The run on the development build passed in the same job, six minutes earlier. The job
  printed the first lines of the failure, and the full log was not kept.
- Tried here for cause 5, on a wheel for CPython 3.14.10 with the GIL: 422 runs of the
  scenario, 400 of them under a quota of two CPUs as the job has, and a few under quotas of
  one CPU, half and a quarter. No run failed and the slowest took 5.2 s for its two or three
  rounds. The CI's image cannot be pulled from here without a credential, and I did not look
  for one. Whether the node stalled for half a minute or two threads of the library stopped
  is not known.
- Changed for cause 5, in the tool and not in the library: a scenario now names each thread
  that outlived its deadline and the calls it was in (`stuck`), and a round with such writers
  reports the pieces finished at the deadline and two seconds later (`pieces`). (This
  record said here that equal numbers mean the writers had stopped. That was wrong, and the
  record of L22 below says why.) The assertions of `tests/test_gate4.py` print the
  whole result. The three suite jobs keep `out/wheels/pytest-<abi>.log` as an artifact when
  they fail. The test for this showed a fault of the tool. A round that ran out of time read
  its counts before the thread that watches the writers had reported, and the number of hung
  threads depended on which of the two got there first. The scenario now waits up to five
  seconds for that report.
- Shown red first (`out/ci/fix3/red.log`): against the tool and the CI definition of
  `07cca77`, the two new tests of `tests/test_gate4.py` and the artifact check of
  `tests/test_ci.py` fail. With the change the three files pass.
- Not shown: any of this on the CI. A pipeline that passes `suite-314` once does not explain
  cause 5.

### The slow Counting round on the CI, and where the mutex is taken (8 December, tickets #33, #31 and #35): L22, L20

- Cause 5 is explained. The operator ran the pushed commit `620c939` five times (pipelines
  8846, 8847, 8850, 8855 and 8857; report of 11:29 UTC on AgentBus thread
  `01M9A88MA92KCS79FX14D2ZVCE`). With 8840 the sanitize job failed 5 times of 5 on the node
  `runflow-08-pl` and passed the one time it ran on `g10`. It takes 722 to 771 s on the first
  and 483 s on the second. Each failure was the Counting round of gate 4 with 17 threads
  counted after the deadline and `pieces` of [74, 74], [61, 61], [83, 83] and [62, 63].
- The writers were slow and had not stopped. The sentence of this record that read equal
  `pieces` as a stop was wrong. A piece of a fixed-width writer in that round ends with
  up to 16,384 calls of `remove`, and two seconds are not enough for one on that node. Run
  8857 shows a piece finished in its two seconds, and the snapshot takers stood at a
  different line in each run.
- The cause is the mutex of W6, taken for every write section. A thread that arrives with
  the GIL and finds the mutex taken gives the GIL up while it waits. CPython hands a mutex
  directly to a thread that has waited 1 ms, and that thread then owns the mutex while it
  waits for the GIL. Every other writer queues behind it. The three threads that take
  snapshots hold the mutex and the GIL for a copy of the whole filter and keep the queue fed.
- Reproduced in kind on this laptop under ASan with `out/san/vary.py`, which runs one round
  of the scenario with a chosen crew. On `620c939` the ten writers alone finish a round in
  0.7 to 0.8 s. With three readers it takes 1.7 to 2.1 s, with three snapshot takers 5.4 to
  6.5 s, and with all 16 threads 6.8 to 8.8 s. Confined to one CPU the full crew takes 1.7 to
  1.9 s. 163,231 single-key sections of a round took the mutex. The round always ended here.
  On `runflow-08-pl` it outlasts the 34 s the test allows.
- A second cost of the same mutex showed in a measurement the earlier work did not have
  (`bench/beside_bulk.py`). One thread adds single keys to a filter while another adds a
  million keys at a time to it. With 1.0.0 the first managed 1,290,291 adds a second, and
  with the first build of 1.1.0 it managed 55,909. For a Counting filter the figures were
  1,063,743 and 30,022.
- Changed (L22). On a build with a GIL, a thread that holds the GIL takes no mutex while no
  thread is announced on the filter as working without the GIL. A bulk add announces itself
  before it leaves the GIL and withdraws before each wait for it. A writer of single keys
  that finds a thread announced announces itself, gives up the GIL, takes the mutex, writes,
  releases it and only then asks for the GIL. `clear`, the set operations, the copies and
  `close` keep the GIL while they wait, because they read more than the one filter. The
  count of announced threads is atomic.
- Changed after measuring that state. The single adds beside a bulk add were then slower
  still, at 38,777 a second, because each of them gave up the GIL. A writer that needs the
  mutex now knocks on the gate, and a bulk add that hears the knock after a chunk takes the
  GIL back and goes on under it. It leaves the GIL again after 4 pauses and waits twice as
  many each further time, up to 64.
- Two faults of that design were found by its own tests before it was kept. A bulk add that
  was called back gave up the GIL for a chunk whenever it found the other writer still at
  its key. It was then announced itself, the other writer's next key gave up the GIL in
  turn, and 26 to 361 of the next 1,000 single adds needed the mutex. It now keeps the GIL
  for that chunk. It also knocks on nobody, because two bulk adds to one filter would
  otherwise call each other back for the rest of their work.
- The dev build checks the rule the design rests on. Each thread remembers the gate it is
  announced on, and a thread that takes a mutex without the GIL and is not announced on that
  gate is counted (`_t_unannounced`). The two counts of sections that needed the mutex are
  kept for each thread, because a test asks what its own writes did.
- Measured with the fix on the dev build of CPython 3.13 against the 1.0.0 wheel. The two
  were run one after the other for 3 s on 4 loaded CPUs. The table gives the single adds a
  second beside a bulk add, and in brackets the passes of a million keys the bulk add
  finished in a second.

  | Filter, threads adding single keys | 1.0.0 | with the fix |
  |---|---|---|
  | Classic, 1 | 1,787,608 (12.3) | 1,669,411 (13.3) |
  | Classic, 4 | 2,430,887 (8.0) | 2,692,292 (7.7) |
  | Counting, 1 | 1,307,705 (3.7) | 1,262,365 (4.0) |
  | Counting, 4 | 1,879,257 (2.7) | 1,845,185 (2.7) |
- The Counting round under ASan with the fix: 2.5 to 4.0 s with all 16 threads, and 0.8 s
  with the writers alone. What remains of the difference is the copying of the three
  snapshot takers, which hold the GIL for it.
- The test of the gate tool that failed in pipeline 8855 (`suite-314`, job 44092, pieces
  [3, 3]) made the mistake of the second point above. The tool now also reports the keys
  written at the deadline and two seconds later (`written`), and the test judges on those.
- L20 in cycles. The first build of 1.1.0 failed the bound: one `add` of a 16-byte key took
  162 cycles on the CPython 3.13 wheel against 128 with 1.0.0, which is 26 % more, for 6 %
  more instructions. Locking and unlocking the mutex cost 34 of those cycles. The second
  cause was older. Since W5 the compiler had called XXH3 from the key hash where 1.0.0 had it
  inline, at 63 instructions a key against 48 (ticket #35). `rbf_hash_key` now carries the
  `flatten` attribute, and the loop over fixed-width items uses a helper that is always
  inlined.
- L20 measured on a trial wheel of these sources for CPython 3.13, built in the release
  image, against the 1.0.0 wheel. Three rounds were run in turn with `out/l20/addcost.py`,
  which `bench/single_call.py` now is. The figures are the medians of the three.

  | Call, 16-byte keys | Cycles, 1.0.0 | Cycles, trial | Change | Instructions |
  |---|---|---|---|---|
  | `add` | 128.4 | 130.5 | +1.6 % | 409 / 432 |
  | `add`, Blocked | 79.2 | 84.0 | +6.1 % | 260 / 284 |
  | `add`, Counting | 169.0 | 175.8 | +4.0 % | 364 / 435 |
  | `add`, Scalable | 196.9 | 195.6 | -0.7 % | 464 / 494 |
  | `add`, `concurrent=True` | 285.6 | 281.3 | -1.5 % | 444 / 464 |
  | `in`, key present | 151.9 | 148.0 | -2.6 % | 471 / 471 |

- Rows of the instruction baseline that moved by more than 2 % against 1.0.0, both wheels
  measured in one session under the same interpreter, CPython 3.13.7 (`out/l20_perf.sh`,
  results in `bench/baselines/m12-*`). The single adds rose by 3.0 to 3.9 %:
  `classic/bytes/add` 595.17 to 618.15, `str/add` 607.17 to 631.15 and `int/add` 663.79 to
  683.77. The buffer rows fell by 7.5 to 26.4 %: `classic/fixed/add` 251.14 to 222.67,
  `blocked/fixed/add` 109.11 to 81.64, `counting/fixed/add` 291.92 to 265.51,
  `scalable/fixed/add` 485.70 to 449.34 and `concurrent/fixed/add` 280.70 to 253.17. They
  fell because the hash is inline in their loop again. The `update` rows moved by 0.5 to
  1.7 %. A first reading of this record gave 10 to 11.5 % for the single adds. It had set
  rows counted under CPython 3.13.18 against a baseline counted under 3.13.7, and the
  interpreter's share of a row differs between the two.
- The rival gate on that wheel (L20): 48 rows measured, 48 WIN, no LOSS, 12 not run for
  the reasons 1.0.0 had. The closest row is `rbloom` on lookups of absent `int` keys at
  1.41 with an interval of 1.38 to 1.44. 1.0.0 in the same session: 1.44, 1.43 to 1.46.
  The large-filter row is a WIN at 0.234.
- The calls over a whole filter (`bench/whole_filter.py`), 1.1.0 over 1.0.0 in the same
  session: `clear` 1.8 to 2.4 times, `to_bytes` of a `concurrent=True` filter of 1 MiB
  1.23 times, the other 23 rows of `copy`, `to_bytes` and `save` between 0.90 and 1.03.
  Two runs of 1.0.0 against each other gave 0.99 to 1.00 on the last row.
- Found while writing the test for those files: the gate had recorded the full path of the
  measured module, with the home directory of this machine, in six results that were
  published with 1.0.0 (m10 and m11). The tool now records the path from `site-packages`
  on, and that one field was rewritten in the six files. The sdist of 1.0.0 on PyPI keeps
  them as they were.
- Why a single add takes more instructions and about the same cycles. The compiler built
  `add(key)` in three ways from sources that differed little, and the wheel was measured
  each time. With the write inlined by the compiler's own choice an add took 357
  instructions and 115.6 cycles. With the write inlined by `flatten` it took 371
  instructions and 140.6 cycles, and the Blocked filter's add took 105.4 cycles where 1.0.0
  takes 78.7. As a call of the function that serves 256 keys, which is the way 1.0.0 was
  built, it takes the 432 instructions and 130.5 cycles of the table. `rbf_filter_add_pairs`
  is now marked `noinline`, which keeps the third. Why the second was slower with fewer
  instructions was not found out.
- The trial wheel with `noinline` has functions of the same sizes and rows with the same
  instruction counts as the wheel in the table. Its first cycle run was spoiled by another
  job on the laptop, in which one row ranged from 93 to 251 cycles within a run. Measured
  again with `bench/single_call.py` after that job had ended, in three rounds against
  1.0.0, the medians were `add` 128.6 and 129.2 cycles (+0.5 %), Blocked 78.2 and 82.6
  (+5.6 %), Counting 167.6 and 177.1 (+5.7 %), Scalable 201.0 and 196.4 (-2.3 %),
  `concurrent=True` 287.1 and 281.4 (-2.0 %) and a lookup 151.1 and 146.6 (-3.0 %). The
  single rounds of the Blocked row read +5.9 %, +12.3 % and -5.4 %, so one round of three
  was over the bound and the median is under it. The release wheel is measured again in
  W13.
- Single adds beside a bulk add on that trial wheel against the 1.0.0 wheel, with
  `bench/beside_bulk.py`, two runs of 3 s each in turn. Classic with one thread: 1,797,095
  and 1,776,715 adds a second with 1.0.0, 1,593,339 and 1,565,227 with the trial, which is
  88 %. Classic with four threads: 2,675,701 and 2,392,236 against 2,540,376 and 2,676,658.
  Counting with one thread: 1,311,580 and 1,330,916 against 1,264,881 and 1,248,136, which
  is 95 %. Counting with four: 1,967,801 and 1,787,522 against 1,868,425 and 1,681,229.
  The first build of 1.1.0, run in the same session, managed 34,225 for Classic and 6,794
  for Counting with one thread. L22 asks for 70 %.
- Not under test: that the pauses a called-back bulk add sits through double from 4 to 64.
  It is in the code and was read, and no test fails without it. That a called-back bulk add
  calls no other bulk add back was in the same state until the heavy round, which gave it a
  test (below).
- Not shown yet: the sanitize job on `runflow-08-pl` with this change.

### A fork during a change of a Scalable filter (8 December, ticket #34): L21

- Found by the house CI. In pipeline 8826 the test of L18 failed for the Scalable filter in one
  of three suite jobs: child 20 of 25 left with status 3. Run here with 150 forks the same
  script failed in 3 runs of 4, and the child's own `from_bytes(to_bytes())` raised
  `CorruptFilterError`. Two snapshots were kept: a last stage that counts 41 keys with 454 bits
  set, where 41 keys of 11 bits can set 451, and one that counts 44 with 492 against 484. One
  key had some of its bits set and its stage had not counted it yet.
- The cause is W6. An add of more than 4,096 bytes to a filter without `concurrent=True` gives
  up the thread state on CPython 3.13 and later, and a fork in another thread can then copy the
  process between the two changes that make up one add. 1.0.0 kept the GIL for these adds on
  builds that have one. No release has the defect.
- The test of L18 saw it only when a fork fell into the first few hundred keys of a new stage,
  where no two keys share a bit and one key half in is more bits than the count allows. A new
  test has an exact oracle. One thread adds 102,400 keys in one call, clears, and starts again.
  Each of 40 children reads the count from its snapshot, adds the keys in order to a new
  filter until as many are counted there, and compares the bytes. Before the fix 10 to 19 of
  40 children had a filter that no first part of the keys gives, and at most one of those was
  refused as a snapshot. The others would have gone unnoticed.
- The fix: `rbf_fork_hold` and `rbf_fork_release` in `core/rbf_storage.c`. A thread counts
  itself in before it changes fields that belong together and then looks whether a fork is
  under way. The handler that runs before a fork says that one is under way and then waits
  until nobody is counted in. The binding takes a hold around the adds of a write section of a
  Scalable filter (at most 256 keys) and around `clear`, inside the filter's mutex. The holds
  are counted in 8 places a cache line apart, chosen by thread, and the counts live in the
  registry of the file API, so the release build has no new writable symbol.
- Alternatives that lost. An order of the two stores that is valid at every instant does not
  exist: count first gives a counted key without a bit, bits first gives bits in a stage that
  counts nothing, and the snapshot rules of 1.0.0 refuse both. A repair in the child cannot
  tell the bits of half a key from others. Locking every Scalable filter in the handler needs
  a registry of objects and would wait for a `PyMutex` in the middle of CPython's own
  preparation for the fork.
- After the fix: the new test gives 40 whole children of 40 in 3 runs on CPython 3.13 and 5 on free-threaded 3.14 runs, and the script of
  L18 with 150 forks passes 4 runs of 4. Red first: the C harness did not compile, and the new
  Python test failed with 29 whole, 1 refused and 10 different.
- `tests/c/test_gate.c`, 2 tests: a fork made while a thread sits in a hold for 0.1 s gives the
  child memory in which the thread has left, and the parent takes a hold again within 5 s;
  with three threads changing two numbers in one hold each, none of 40 children sees the two
  differ. Planted, through the C harness: a fork that does not wait (both tests), a hold that
  begins during a fork, a fork that stays under way in the parent. 4 of 4 detected, with the
  two older fork defects whose lines moved.
- Planted, through the Python suite: adds that take no hold, detected 1 of 1. A fork that does
  not wait was planted too and the Python test passed with it. A write section ends sooner
  than `fork()` gets from its handlers to the copy, so from Python the handler's wait cannot
  be told from its absence. The entry was taken out, and that defect is shown by the C harness
  only.
- Fast checks on this tree: C harness 142 tests, 4479 checks; `clang --analyze` and clang-tidy
  report nothing; `ruff` and `mypy.stubtest` clean; assertion density 5.16 over 610 tests; ASan
  and UBSan 1710 passed, 28 skipped; 7 writable symbols in the release build, all on the
  allow-list. The suite on dev builds: CPython 3.13 1 failed and 1746 passed, 3.10 2 failed
  and 1742 passed, free-threaded 3.14 1 failed and 1744 passed. The failure on all three was
  the table of justified equivalent mutants, whose nine entries for `rbf_storage.c` named
  lines that had moved by 43. The second on 3.10 was this record's own test, which asked to
  see the filter at two sizes from the forking thread and on 3.10 always saw one. It now
  states the number of stages a round goes through, which is 3. Both were corrected and the
  two test files run again on the three interpreters, with no failure. The whole suite was
  not run a second time here. The heavy round does that.
- Not shown: the wait under a load of many forking threads; a fork from a signal handler that
  interrupts a thread inside a hold, which would wait for itself. Python runs its signal
  handlers between two calls and never inside one.

### The heavy round (8 December, ticket #31)

- The round ran once, on `aab7bb2`, a commit that says 1.1.0. The laptop has 4 processors and
  carried other jobs for the whole of it, at a load of 6 to 9.
- Passed on `aab7bb2`:
  - ASan and UBSan: 1754 passed, 28 skipped.
  - The C harness under TSan and under valgrind: 140 tests, 4447 checks, no failure, in each.
    Two of the harness's 142 tests are left out of both by design.
  - `clang --analyze` and clang-tidy report nothing. `ruff` and `mypy.stubtest` are clean.
    Assertion density 5.14 over 628 tests.
  - Planted defects through the C harness: 43 of 43 detected. Planted decoder defects found
    by the fuzzers: 17 of 17.
  - Gate 4, 13 scenarios of 13, on CPython 3.13 and on free-threaded 3.14. The planted thread
    defects on free-threaded 3.14: 7 of 7 detected.
  - The Python suite of L11 on the CPython built with TSan: 0 reports.
  - Mutation: 248 killed, 10 timed out, 34 survived, 1 did not compile, 7 identical, 4
    justified as equivalent. Kill rate 0.896 against a threshold of 0.80.
  - A wheel built here from the sdist for each of the eight interpreters, installed into a
    new environment, the suite run against the installed copy with the wheel tier of the
    must-run list: 1500 passed and 314 skipped on CPython 3.10 to 3.15, 1501 and 313 on
    free-threaded 3.14 and 3.15. These are not the release wheels, which W14 builds in the
    manylinux and musllinux images.
  - Fuzzing, 3600 s for each of the five harnesses under ASan and UBSan, nothing reported:
    5,458,694 inputs for `raw`, 4,664,484 for `sealed`, 1,946,640 for `fields`, 3,702,766 for
    `view` and 89,476,649 for `var`. 86 inputs that reached new code were kept and committed
    (`raw` 16, `sealed` 28, `fields` 10, `view` 7, `var` 25).
- Six steps failed there. Each cause was in a test or a tool, and the commits after
  `aab7bb2` change no file under `src/`.
  - The suites on CPython 3.10 and on free-threaded 3.14 and 3.15. Every test passed, 1761
    or 1762 of them, and the must-run list then failed the session: it asked for seven tests
    of `tests/test_gil_cover.py` that need a build with a GIL and a mutex and are skipped
    elsewhere. An entry of the list can now carry a condition, `dev@gil-covers`, which is
    decided from how the interpreter was built and from nothing the extension says. CPython
    3.13 is bound to 62 entries of the dev tier and the other three to 54. Red first: the
    test of the condition failed with a `TypeError` before `tests/mustrun.py` knew it.
  - The table of planted defects. The entry `checksum-of-moving-bits` had not compiled
    since the snapshot's seal moved into a function of its own. The tool stops at an entry
    that does not build, so 22 entries were detected and the rest had not run. The entry
    was written again for the code as it is.
  - Coverage. One test asked that an add to a `concurrent=True` filter cost 1.2 times the
    cycles of a plain add. The coverage build is not optimised: a plain add cost 1,012
    cycles there and the seven locked instructions 151 more, which is 1.15 times. The test
    now asks for the cost of the locks, more than 60 cycles.
  - The full suite, two tests. One still expected 11 planted decoder defects, and there
    have been 17 since the view and `*_var` harnesses. The other measures how long a second
    thread waits during an `update`, and it failed because of a defect in `tools/gate4.py`:
    a round whose threads outlived their deadline left the interpreter's switch interval at
    0.5 ms for every test that ran after it. The tool now puts back what the first of its
    rounds found. Red first: a new test read 0.0005 where it expected 0.005.
- One of the operator's eight pipelines on `867dd2f` failed too (below). Its test said that
  200 calls of 2,000 keys never pause. A call pauses when it has had the GIL for 7.5 ms, and
  under ASan on `runflow-07-pl` three of the 200 were kept off the processor for longer
  than that (job 44134). The test now times every call and asks that those which ended
  within 7.5 ms made no pause, and that at least 100 of the 200 did end in time. A planted
  defect, a pause before it is due, shows that the test can still fail: detected 1 of 1.
- Run again after the fixes:
  - On `9d906f2`: the full suite with the slow tests and the must-run list, 1808 passed and
    17 skipped. The table of planted defects, 124 of 125 detected. `ruff` and
    `mypy.stubtest` clean, assertion density 5.15 over 630 tests.
  - On `c1a9bf5`: ASan and UBSan, 1759 passed and 28 skipped. The suites with the must-run
    list on CPython 3.10 (1763 passed, 65 skipped) and on free-threaded 3.14 and 3.15 (1764
    passed, 64 skipped, each).
  - On `aeb3aeb`: the coverage gate passed. The core has 97.8 % of its lines and 94.1 % of
    its branches covered, the binding 97.0 % and 83.7 %. The same step on `c1a9bf5` failed in
    one test of the must-run list, because the list was edited for the new test below
    while that run was under way.
- The planted defect that was missed in that table is a bulk add that was called back and
  gives up the GIL for a chunk all the same. One of its two named tests passed with it.
  Both tests see the defect only if a single add from the other thread arrives while the
  bulk add is announced, and on the loaded laptop each of them missed it in about one run
  of four (8 runs of 4 cases, 8 passes in 32). A new test has a second bulk add at work without
  the GIL for as long as the first is under it. The first must then take the mutex for a
  chunk at least once, must not give up the GIL for it, and the second must not be called
  back. With the defect planted it failed 15 times of 15 and the first bulk add gave up
  the GIL 1,080 to 11,275 times. Without it, it passed 15 of 15. The entry names the new
  test: detected 3 of 3. Other entries of the table name tests of the same kind and were
  detected under the same load. They were not measured one by one.
- The operator of the house CI ran eight pipelines on `867dd2f` (8861, 8863, 8865, 8867,
  8871, 8876, 8879 and 8881). Seven passed, and the one that did not is the pacing test
  above. The Counting scenario of gate 4, which had failed 5 times of 5 on `runflow-08-pl`
  before L22, passed in all eight sanitize jobs: six on `g10`, one on `runflow-07-pl` and
  one on `runflow-08-pl`, where it took 864 s. All 24 suite jobs passed. That is one
  sample on each slow node. Three were asked for, and the jobs go where there is room.
- Not run on the last commit: TSan and valgrind on the C harness, the static analysis, the
  C-harness plants, gate 4, the suite under the TSan CPython, mutation, the fuzzers and the
  eight wheels. They ran on `aab7bb2`. The commits since then change tests, tools, the fuzz
  corpus and this record, and `git diff aab7bb2..HEAD -- src` is empty.
  The full table of planted defects ran on `9d906f2` and only the re-pointed entry after
  that.

### The release build, and a crash in CPython 3.11 that the scenario tool walked into (8 December, ticket #32)

- The first build of the release files, from `0ef3dce`, stopped at the tenth wheel. Nine had
  passed the suite in their containers: the eight manylinux wheels (1479 passed and 340
  skipped, 1480 and 339 on the two free-threaded ones) and the musllinux wheel for CPython
  3.10 (1478 and 341). In the musllinux container for CPython 3.11 the suite died with
  signal 11 in `tests/test_gate4.py`, in the test of a round that outlives its deadline.
- Where it died, from the core (48214) opened with gdb in the same image. The faulting
  thread was in CPython's getter of `f_back`, in the function that makes the frame object of
  a caller, at the first read after that object had been allocated. The frame it read lay in
  another thread's stack memory, and that memory was no longer mapped. No frame of the
  library is on the stack. The Python line is the one in `tools/gate4.py` where a crew notes
  the calls of its threads that are still running after the deadline.
- The cause is in CPython 3.11. A frame object is made when it is first asked for, and the
  getter holds a pointer into the other thread's stack while it allocates one. In 3.11 a
  collection can begin inside an allocation. It runs finalizers, a finalizer can give up the
  GIL, and the other thread can then return from its calls and end before the getter goes
  on. 40 lines of Python with no extension loaded do this on purpose
  (`out/ci/fix3/fback_repro.py`): CPython 3.11.18 dies at `frame.f_back` every time, and
  3.10.22, 3.12.16, 3.13.18 and 3.14.10 do not. 3.10 has every frame object already, and
  from 3.12 on a collection waits for the next instruction.
- How often: once. The file alone ran 47 times in the same image without it, and the first
  half of the suite 10 times under gdb.
- Two other explanations were tried first and not borne out. Walking the frames of 16
  running threads with nothing else going on survived 1.8 million walks in the image. The
  128 KiB thread stack of musl has no part in it: the fault is a read through a pointer
  into another thread's memory, in a thread only a few calls deep.
- The fix is in the tool. `noted()` in `tools/gate4_crew.py` takes the frames with the
  collector off, which also keeps a collection out of `sys._current_frames()`, where CPython
  allocates under a lock that an ending thread needs. Red first: the new test's script died
  with signal 11 on CPython 3.11 and passed on 3.10, 3.12 and 3.13, which the fault does not
  touch. `tools/gate4.py` stood at the 500 lines of the cap, so the crews moved to a file of
  their own in a commit that changes nothing else.
- What this does not show is a defect in the library, and what it did show is a gap: ASan
  and UBSan had run on CPython 3.13 only. They now ran over the whole suite on 3.11 and on
  3.10, the versions on which the GIL is the writers' lock and no mutex exists. 1729 passed
  and 59 skipped on each, with no report. The first of these runs failed one test, which
  asked for three counters of the dev build that nothing adds to before 3.13 and that clang
  leaves out. The test now asks for them where a GIL and a mutex meet. The sanitizers have
  not run on 3.12.
- After the fixes, on `702c807`: the suite on CPython 3.13 with the must-run list, 1797
  passed and 32 skipped; `tests/test_gate4.py` on 3.10, 3.11, 3.12 and 3.13, 18 passed each;
  `ruff` and `mypy.stubtest` clean; assertion density 5.15 over 632 tests; no file over 500
  lines.
- Pipeline 8918 on `702c807` passed in its five jobs. The sanitizer job ran on
  `runflow-08-pl`.
- A second build, from `702c807`, passed in all 16 containers: 1480 passed and 340 skipped
  in the manylinux containers and 1479 and 341 in the musllinux ones, with one test more on
  the four free-threaded builds. Each of the 16 wheels has one extension module, the stubs
  and `py.typed`, no source file and none of the dev build's hooks, and `twine check`
  passes on the 17 files.
- L20 on the release build. The extension module of the CPython 3.13 manylinux wheel is the
  file that was measured for L22, byte for byte (SHA-256
  `64f590dd51ef5968fc83220b64fac2e60511ad2e3df9545542271fee9be0af52`). Its 16 instruction rows are within 2 % of the m12 baseline. The single calls were measured again
  with `bench/single_call.py`, six rounds of 1.0.0 and 1.1.0 in turn under CPython 3.13.18
  at a load of 0.6, and the medians of the six are now the recorded result (`--merge`):

  | Call, 16-byte keys | Cycles, 1.0.0 | Cycles, 1.1.0 | Change | Single rounds |
  |---|---|---|---|---|
  | `add` | 127.1 | 130.1 | +2.4 % | +0.7 to +4.3 % |
  | `add`, Blocked | 79.0 | 83.8 | +6.1 % | +3.8 to +9.1 % |
  | `add`, Counting | 166.7 | 180.6 | +8.3 % | +5.1 to +10.4 % |
  | `add`, Scalable | 203.7 | 197.8 | -2.9 % | -19.5 to +2.5 % |
  | `add`, `concurrent=True` | 282.8 | 280.8 | -0.7 % | -2.4 to +0.6 % |
  | `in`, key present | 151.2 | 152.1 | +0.6 % | -2.7 to +4.9 % |

  The medians keep to the 10 % of L20. One round of six read +10.4 % for the Counting
  filter. The three rounds recorded before read lower, +0.5 %, +5.6 % and +5.7 % for the
  first three rows, and the documentation had said about 5 % for the Blocked and the
  Counting filter. It now gives the figures of the table.
- Three rounds made just before those six, under CPython 3.13.7 at a load of 1.4 to 2.4,
  are not in the result. They read +11.3 %, +11.4 % and +40.2 % for the Blocked filter, and
  the third of them read +21 % for a lookup, which runs the same 510 instructions in both
  releases.
- Pipeline 8934 on `3ca408f` failed in one job of five, the suite for CPython 3.14 on `g10`
  (job 44438). A check of the C harness read 610 blocks for a sparse file that it had read
  as 2 blocks a moment before. The file system of that node copies on write and counts a
  file's blocks when it next syncs, which cause 2 of the first pipelines had met in another
  check. Three checks compared two readings of one file for equality. They now ask for the same count
  where the file system accounts for blocks at once, and elsewhere that the file is still
  less than half blocks. The rule is checked in both directions with the node's own two
  readings. The planted defects of the two tests are detected as before, 3 of 3, and the
  harness passes under ASan and UBSan, under TSan and under valgrind (140 tests, 4450
  checks). The commit under test had changed documents and a benchmark tool only.
- The release files are built once more, from the commit that carries this record.
  `RELEASE.md` has their sizes and hashes and what ran on them. It is written after the
  build and is not in the source distribution.

### Released (9 December, ticket #32)

- The 17 files built from `68af1be` were uploaded to PyPI on 9 December and the commit that
  records it, `4a8b1f9`, is tagged `v1.1.0`. `RELEASE.md` has what was checked after the
  upload: the names, sizes and hashes PyPI serves, the 17 files downloaded and hashed, the
  install from the index on eight interpreters, from the source distribution and in the
  musllinux image.
- The documentation was published to the knowledge base and its 19 pages were fetched from
  the public address. The landing page opens on the Introduction and lists the pages in
  reading order.
- The final report went to `lake-kernel-team-a906d3` over AgentBus (message
  `01M9C6N6EB396K9Z2HT51TAFN8`, thread `01M9C6N6EE9H47Z6V1PKMQDD65`). The kernel work is
  parked and the recipient had no live channel when it was stored. The two contract
  questions and aarch64 stay open.
- The first scheduled pipeline of the house CI, 8954, ran on 9 December after the release
  (ticket #37). Its fuzzing job passed: 3600 s on each of the five harnesses under ASan and
  UBSan, nothing reported, on `runflow-07-pl`. Its TSan job failed on `runflow-08-pl`
  84 s into building the CPython it needs: `./configure --disable-gil
  --with-thread-sanitizer` left with status 1 and its log went with the container. No code
  of the library had run. The same build works on the build machine, where gate 4 under
  TSan ran in the heavy round. `tools/tsan_python.py` now prints the last 40 lines of a
  failed step's log, red first, and the cause will be read from the next scheduled run.
