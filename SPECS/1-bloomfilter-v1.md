# SPEC 1 — rodmena-bloomfilter v1

Ticket: issuedb #1 (epic). Milestone tickets #2-#13 (M0-M11) are blocked in sequence.
Status: living document. Any change is recorded as a comment on #1 and made here in the
same commit.

`rodmena-bloomfilter` (import `rodmena_bloomfilter`) is a C-core Bloom filter family for
CPython 3.10-3.15 on Linux x86_64 with zero runtime dependencies. (Python 3.9, end of life,
was supported until 2026-12-05 and dropped before the first release by the owner's decision.)

## 1. EARS requirements

Each requirement has an ID. Tests name the ID they verify.

### Correctness

- **C1** (UBIQ) The library shall import with only the Python standard library installed; the
  wheel shall contain no `.c` or `.h` file and its `DT_NEEDED` entries shall be within the
  allowed list (§4, "Linked libraries").
- **C2** (UBIQ) A filter shall report present every key whose `add` has returned, provided no
  `clear`, `&` or `remove` has run since; for Counting, provided `remove` was called only for
  keys with an outstanding `add`.
- **C3** (UBIQ, sampling) At capacity 10^6 filled to capacity, over N = 2512/fpr absent keys
  the false positives shall be <= 2754, for fpr in {2^-7, 2^-10, 2^-13}, on Classic, Blocked
  and Counting.
- **C4** (UBIQ, small filter) At capacity 1000 and fpr 2^-20, over 10^8 absent keys spread
  across >= 200 seeds, false positives shall be <= 150 (Classic, Counting). A correct filter
  expects 92; one without the probe mix expects 586.
- **C5** (UBIQ, sizing check) At capacity 10^6, the false-positive rate computed from the bits
  shall be <= 1.02 x fpr for Classic and Counting at fpr = 2^-1 ... 2^-30 (30 points), and for
  Blocked <= (1 + 5 sigma) x fpr with sigma from the generated table.
- **C6** (UBIQ, space) `num_bits` shall equal the committed golden `(capacity, fpr) -> size`
  table.
- **C7** (UBIQ) The Blocked constants shall pass the vetting rule (§3.3), and half-block
  coverage shall be within [0.985, 1.015] of the model at (s, load) in {(1,30), (1,53),
  (2,17), (2,25), (3,12), (3,16)} over >= 40,000 trials each. (M4: a trial is one block
  holding `load` keys; coverage is counted over real probe keys, with XXH3 output and the
  library's constants, for the low and the high half separately, with >= 100,000 covered
  probes per half.)
- **C8** (UBIQ) A key and its cross-domain twin shall collide within +-5 % of the rate of
  unrelated keys, for Classic k in {1, 7, 30} and Blocked s in {1, 2, 3}.
- **C9** (UBIQ) For a fixed key set, the snapshot shall be byte-identical to the committed
  golden on gcc and clang builds, glibc and musl wheels, and scalar and AVX2 paths.
- **C10** (EVENT) When a Scalable filter (initial capacity >= 10^5, Classic stages) receives
  16 x its initial capacity, the compound rate computed from its stages shall be <= 1.02 x the
  value predicted from the actual stage sizes and counts, for fpr in {2^-7, 2^-10, 2^-20}; and
  at 2^-7, 1.4 x 10^7 sampled queries shall agree.
- **C11** (EVENT) When any sequence of adds and legal removes runs on a Counting filter, no
  key with an outstanding add shall be reported absent; when a key is added n <= 7 times and
  removed n times with no counter at 15, the payload shall be byte-identical to its prior
  state.
- **C12** (UNWNT) If a key is of unsupported type or a non-contiguous buffer, then the library
  shall raise `TypeError`; if a `str` holds a lone surrogate, `UnicodeEncodeError`.
  *Amended in 1.1.0 (SPEC 17 L8, L9):* a buffer of items wider than a byte is a key, hashed as
  its raw bytes; 1.0.0 refused it. A non-contiguous buffer raises `BufferContractError`, which
  is a `TypeError`.
- **C13** (UNWNT) If constructor arguments are out of range, then the library shall raise
  `ValueError` or `TypeError` before allocating.

### Persistence and processes

- **P1** (EVENT) When `to_bytes()` output is decoded by the independent test-side decoder,
  every header field and the payload popcount shall match; `from_bytes` shall restore equal
  bits.
- **P2** (UNWNT) If a snapshot is truncated, extended, has any single bit flipped, or carries
  a valid checksum over out-of-range fields, then the library shall raise
  `CorruptFilterError`, having requested no allocation larger than the header (asserted
  through the allocator shim).
- **P3** (UNWNT) If `create` hits a full disk, then it shall raise `OSError` and leave no file.
- **P4** (UNWNT) If a second non-concurrent writer opens an mmap filter, then the library
  shall raise `LockedError`; when the first writer closes, exits or is killed, a new open
  shall succeed, including while a forked child of that writer is alive (S6 says when: at
  once if the child has run, within 1 s otherwise).
- **P5** (UNWNT) If a file-backed handle is used in a forked child, or any handle after
  `close()`, then the library shall raise `ValueError`.
- **P6** (STATE) While `concurrent=True`, a Classic or Blocked filter written by 4 processes
  shall be byte-equal to the OR of the same keys written to separate filters.
- **P7** (UNWNT) If `save()` runs while another thread adds keys, then the saved snapshot
  shall load.

### Threads (added at M3, ticket #5)

- **T1** (STATE) While `concurrent=True`, when 4 threads add disjoint key sets through `add`,
  `update` or `add_fixed`, the payload shall be byte-equal to that of one thread adding all
  the keys.
- **T2** (STATE) While `concurrent=False`, the same shall hold on every build: writers are
  serialised by the GIL or, on free-threaded builds, by a per-object mutex. (From 1.1.0, SPEC 17
  L10 and L11: by the per-object mutex on every build of CPython 3.13 and later, so that these
  writers can run with the thread state released; by the GIL on 3.10 to 3.12, where CPython has
  no public mutex and they keep it.)
- **T3** (UBIQ) A key whose `add` has returned shall never be reported absent by a concurrent
  reader (`in`, `contains_many`, `contains_fixed`, `count_fixed`), in either mode.
- **T4** (EVENT) When `close()` is called, it shall return only after every write in flight
  has finished; afterwards every method shall raise `ValueError("filter is closed")` (from 1.1.0:
  `FilterStateError("RBF_E_CLOSED: filter is closed")`, a `ValueError` and a `RuntimeError`), `closed`
  shall be `True`, and another `close()` shall do nothing. Parameters (`capacity`, `fpr`, ...)
  stay readable. An `update` or `add_fixed` that is under way when the filter is closed
  raises the same error; the chunks of 256 keys it had applied stay.
- **T5** (UBIQ) `add_fixed(data, itemsize, *, domain)` shall leave the same bits and return
  the same count as `update` over the same keys; `contains_fixed` shall equal
  `contains_many` (as bytes of 0/1) and `count_fixed` its sum. `domain="bytes"` reads each
  item as a bytes key; `domain="int"` needs `itemsize == 8` and reads little-endian int64.
- **T6** (EVENT) When `update` runs over >= 10^6 keys from an iterable implemented in C, other
  Python threads shall make progress during it, and a pending signal shall interrupt it, with
  the keys before the interruption added. A signal shall likewise interrupt a long `add_fixed`.
- **T6a** (STATE, added at M11, ticket #15) While a call works through keys for longer than
  1.5 x the interpreter's switch interval (`sys.getswitchinterval()`, read after the call's
  first chunk of 256 keys), it shall pause - look at pending signals and release the GIL -
  no earlier than 1.5 x that interval after it last obtained the GIL and no later than that
  plus one chunk; the period is kept within [0.5 ms, 100 ms]. This holds for `update`,
  `contains_many`, `add_fixed`, `contains_fixed` and `count_fixed` of every class. (Before
  M11 the pause came every 65,536 keys, about 4.8 ms: just under the default interval of
  5 ms, so that the waiting thread's request for the GIL was never made; and `contains_many`
  did not pause at all.)
- **T6b** (UBIQ, measured, ticket #15) On a build with a GIL, another thread's longest wait
  during `update(range(3 * 10^6))` shall be at most 2.5 x its longest wait during a
  pure-Python loop of the same duration (medians over 40 paired runs).
- **T6c** (EVENT, ticket #15) When `update` runs over 3 x 10^6 keys from a C iterable in 10
  successive calls on a build with a GIL, another thread shall run in every eighth of every
  call; and with a thread waiting, at least three pauses in four shall hand the GIL over.
- **T7** (UNWNT) If `clear()` is called on a `concurrent=True` filter, then the library shall
  raise `ValueError`.
- **T8** (UBIQ) On free-threaded builds, importing the library shall not enable the GIL.
- **Controls:** a build whose atomic OR is a plain load and store shall fail T1; a
  free-threaded build without the mutex shall fail T2; the C harness's own race control (plain
  `|=` from 4 threads) shall lose bits.

### Blocked (added at M4, ticket #6)

- **B1** (UBIQ) `BlockedBloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)` shall
  offer every method and property of `BloomFilter` with the same meaning; `num_bits` = 512 x
  blocks, `num_hashes` = 8 x s.
- **B2** (UNWNT) If `fpr` is above 2^-4 or below 2^-30, then `BlockedBloomFilter` shall raise
  `ValueError` before allocating.
- **B3** (UBIQ) After any sequence of adds the payload shall equal the reference model's
  (`tests/reference/model.py`, `BlockedModel`) bit for bit, on the scalar path and on the
  AVX2 path.
- **B4** (UBIQ) With the path forced to scalar and to AVX2, `add`, `update`, `add_fixed`,
  `in`, `contains_many`, `contains_fixed` and `count_fixed` shall give identical bits and
  identical answers for the same keys (>= 10^5 keys, s in {1, 2, 3}).
- **B5** (UBIQ) Sizing shall follow §3.4. Memory relative to Classic shall be within 1 point
  of +5 % (1e-2), +9 % (1e-3), +19 % (1e-4), +36 % (1e-6), +88 % (1e-9).
- **B6** (UNWNT) If `from_bytes` is given an intact snapshot of the other class, then it
  shall raise `ValueError` naming the class to use; if a Blocked header's s, blocks or payload
  size do not follow from (capacity, grid), then `CorruptFilterError`.
- **B7** (UBIQ) The NEON source shall compile for aarch64 with clang (syntax, types and code
  generation; it is in no build and is not run).
- T1-T4 shall hold for `BlockedBloomFilter` (`concurrent=True` uses one atomic OR per sector).
- **Controls:** builds with all eight constants equal, with one sector skipped in the scalar
  test, with one AVX2 lane using another sector's constant, with 2.5 % fewer blocks, with a
  plain store in the atomic add, and with the class check in `from_bytes` removed shall each
  fail named tests; filters with 3.65 % / 3.27 % / 2.19 % of their blocks removed at
  2^-7 / 2^-10 / 2^-13 shall fail C3 and C5.

### File-backed filters (added at M5, ticket #7)

Refines P3-P6. Applies to `BloomFilter` and `BlockedBloomFilter`.

- S1 (EVENT) When Cls.create(path, capacity, fpr=0.01, *, seed=0, concurrent=False) returns, the file shall be exactly 128 + payload bytes long, mode 0600, hold a header of file type 2 (live) that the independent decoder reads with the same fields as the object, and an all-zero payload. If the path exists, then create shall raise FileExistsError and leave that file byte for byte as it was.
- S2 (EVENT) When flush() or close() of a writable file-backed filter has returned, the payload bytes in the file shall equal the payload of a heap filter given the same keys, and Cls.open(path) in the same or another process shall report every key.
- S3 (UNWNT) If open is given a missing path, then FileNotFoundError; a snapshot file, then ValueError naming load(); a live file of the other class, then ValueError naming that class; a file whose header is damaged, forged, or whose length is not 128 + payload bytes, then CorruptFilterError - in every case with nothing mapped and no lock left behind. (A flipped payload bit in a live file is NOT detectable: live files carry no payload checksum.)
- S4 (UNWNT, = P3) If the space for a new file cannot be reserved (ENOSPC injected; a real EFBIG from RLIMIT_FSIZE), then create shall raise OSError with that errno and leave no file at the path and no temporary file in the directory.
- S5 (UNWNT) If any system call of create or open fails (each call the shim knows, each occurrence), then the call shall raise OSError (MemoryError for ENOMEM from mmap), leave no file descriptor open, no lock held, and - for create - no file.
- S6 (UNWNT, = P4) If a writer opens a file that another handle holds as non-concurrent writer, or opens it non-concurrently while concurrent writers hold it, then LockedError (an OSError). Concurrent writers shall coexist. When the holder calls close(), is destroyed, exits or is killed (SIGKILL), the next open shall succeed at once - also while a forked child of the holder is still alive, once that child has run. (Corrected at M6: between fork() and the child's first instruction the child holds the file exactly as its parent does, and no fork handler can run earlier. A writer killed in that moment leaves the lock to the child until the child runs: the next open shall then succeed within 1 s. Measured: the lock outlived such a writer in 5 of 150 forced attempts, by 14 ms at most; in 0 of 150 once the child had run.)
- S7 (STATE) While a file is open read-only, reading shall work without any lock and never keep a writer out; add, update, add_fixed and clear shall raise ReadOnlyError (a ValueError) and change nothing. A reader in another process shall see a key as soon as the writer's add has returned (no flush needed).
- S8 (UNWNT, = P5) If a file-backed handle is used in a forked child, then every method shall raise ValueError and neither the child's use, exit nor garbage collection shall change the file, the parent's handle or the parent's lock. Heap filters shall keep working in the child. (From 1.1.0, SPEC 17 L18: also a filter that another thread of the parent was writing or saving at the moment of the fork. The child finds its lock free and nobody in flight; of the up to 256 keys that writer had in hand, some are in the child's copy and some are not.)
- S9 (STATE, = P6) While concurrent=True, 4 processes adding disjoint keys to one file shall leave a payload equal to that of one filter given all the keys.
- S10 (EVENT) When a writer process is killed (SIGKILL) after N adds have returned and without flush, a new open shall report all N keys (process-crash safety; power loss is not covered).
- S11 (EVENT) When flush() is called, the library shall issue msync(MS_SYNC) over the whole mapping (asserted through the shim's counter and with strace) and raise OSError if it fails; on a heap filter flush() shall do nothing; on a read-only handle it shall do nothing.
- S12 (EVENT) When close() returns on a file-backed handle, its lock shall be released and its descriptor closed (the number of open descriptors of the process is back to what it was before create/open); destroying a handle without close() shall do the same. The mapping is released only when the object is destroyed.
- S13 (UNWNT) If a writer is opened on NFS (file system type faked through a test hook), then OSError; read-only shall be allowed.
- S14 (EVENT) When save(path) returns, the path shall hold a complete snapshot written through a temporary file, fsync and rename (an existing file is replaced atomically; a failure leaves the old file intact and no temporary file); Cls.load(path) shall return an equal heap filter and shall reject everything from_bytes rejects, plus live files (ValueError naming open()). save onto the handle's own live file shall raise ValueError.
- S15 (= P7) If save() runs while another thread adds keys (concurrent filter), then the saved file shall load and hold every key whose add returned before save was called.
- S16 (UNWNT, added at the M5 gate) If the kernel interrupts open, read, write, fallocate, flock or fsync (EINTR), then the call shall be made again; if a read or write moves fewer bytes than asked, then the rest shall be moved; if a temporary name is taken (EEXIST), then another shall be tried, 16 names at most, after which the call shall fail with OSError(EEXIST) and leave nothing behind. Verified in the C harness through glitches (a test seam that stands in for the kernel call inside the wrapper's retry loop): 3 interruptions of each call, one-byte transfers for every read and write of save, load, create (written-out space) and open, 15 taken names (success) and 16 (failure).
- S17 (UBIQ, added at the M5 gate) The library shall treat descriptor 0 as it treats any other (a process started with standard input closed): create, open, flush, close, save and load shall work when the file is given descriptor 0, and shall close it again.
- S18 (UBIQ, added at the M5 gate) Every descriptor a file-backed handle keeps shall be close-on-exec, however the file was created or opened.
- S19 (UNWNT, added at the M5 gate) If create or save is given a path longer than 65,535 bytes, then it shall fail with OSError(ENAMETOOLONG) before asking for any memory; open and load pass such a path to the kernel, which answers the same.
- T1-T4 shall hold for file-backed filters.
Controls (planted defects that must fail named tests): no flock; flock not released on close; fd not closed in the fork child; no MADV_DONTFORK; msync skipped in flush; header written with file type 1; temporary file left behind on failure; save without rename (writes in place).

Synthesis for M5:

TECHNICAL PROBLEMS (build order): (1) create a file that either exists complete or not at all; (2) validate an untrusted file before mapping it; (3) mutual exclusion between processes that survives crashes and fork; (4) a mapping whose lifetime is the object's, with handles that die in a forked child; (5) durability points (flush/close); (6) atomic replacement for snapshots; (7) failure injection for every system call.

SOLUTION DOMAINS: POSIX file API (open(2) O_TMPFILE + linkat(2) via /proc/self/fd, posix_fallocate(3), fsync(2) of file and directory, rename(2)); flock(2) (open-file-description locks: released on last close, shared across fork - hence the registry); mmap(2)/madvise(2) MADV_DONTFORK; pthread_atfork(3). Existing code: rbf_sys shim (fault ids declared at M0), header validation of M2/M4, object lifetime of M3.

ALTERNATIVES: decided in SPEC 2.3 (rows Process lock, Storage) and plan section 'Storage, locks, fork'. New at M5: live file = header + payload with NO payload checksum [CHOSEN] vs a checksum updated on flush [REJECTED: a crash between writes and flush would make every crashed file unreadable, defeating S10]. Registry = intrusive doubly linked list under one pthread mutex taken in the atfork prepare handler [CHOSEN] vs a Python-level weak set with os.register_at_fork [REJECTED: runs only for os.fork, not for a fork() made by another C extension]. Stale-path check after locking = error ESTALE [CHOSEN] vs retry loop [REJECTED: unbounded under a replacing writer; the caller can retry].

### Hostile input (added at M6, ticket #8)

Refines P2. "Input" is whatever `from_bytes`, `load` and `open` are handed: bytes or a regular
file whose content the caller does not control. Applies to `BloomFilter` and `BlockedBloomFilter`.

- H1 (UNWNT) If from_bytes is given any bytes at all, then it shall return a filter or raise CorruptFilterError (damage), or ValueError (another format version; a live-file image; an intact snapshot of the other class) - nothing else, and no crash.
- H2 (UNWNT) If load or open is given a regular file with any content, then the same shall hold (for open: ValueError for a snapshot image and for the other class), and after a refusal the process shall hold no descriptor, lock or mapping it did not hold before.
- H3 (UBIQ) Every image from_bytes or load accepts shall be byte-identical to to_bytes() of the filter returned (there is one encoding of a filter); every file open accepts shall begin with exactly the 128 bytes create writes for those parameters.
- H4 (UBIQ) load(path) and from_bytes(content of the file) shall give the same verdict for every content: equal filters, or the same exception type - and for CorruptFilterError the same message (the two ValueError texts name different methods).
- H5 (UNWNT, = the allocation bound of P2) If an input is refused, then no payload memory shall have been requested (allocator shim: largest request 0): from_bytes requests nothing at all, load only its fixed 1 MiB verification buffer whatever the header declares, open maps nothing. If an input is accepted, the largest request shall equal the payload length, which is the input length minus 136 (snapshot) - an input cannot make the library ask for more memory than its own length.
- H6 (EVENT) When a writable open returns, every block of the file shall be allocated (st_blocks x 512 >= file length), so that a full disk is an OSError at open and not a SIGBUS at a later add: a live file that was copied or restored may be sparse. If the reservation fails (ENOSPC injected), then OSError with nothing left open, locked or mapped; if the file system cannot reserve (EOPNOTSUPP), open shall proceed. The reservation shall never rewrite a byte of the file (fallocate(2) mode 0, not the libc emulation: other writers may be using the file). A read-only open shall reserve nothing and leave st_blocks as it was.
- H7 (UBIQ) Three libFuzzer harnesses over the core's decoders - the in-memory snapshot check, the snapshot file reader, and live-file open read-only and writable - built with clang ASan + UBSan, shall report nothing in >= 120 s each at milestone tier and >= 900 s each at full tier. "raw" hands the input over as it is; "sealed" first repairs the magic and both checksums, so that mutated bytes reach the code behind the checksums; "fields" reads the input as a recipe - kind, rate, capacity, up to three header fields set to a literal or to a value next to a range limit, the payload - and seals the result, so that boundary values and valid filters of every rate, capacity and kind are reached. A finding is a sanitizer report, a crash, one input taking over 5 s, or a failure of H3-H5 and of the descriptor and registry balance of H2 as restated in C inside the harness; every accepted filter is also queried, added to and queried again, on the heap and through the mapping, with the same result required. A run counts only if it executed >= 100,000 inputs and accepted at least one snapshot and one live image (printed by the harness).
- H8 (UBIQ, control) Each planted decoder defect shall be found by its named harness within 60 s, with the kind of report named: the snapshot length comparison removed (raw: read outside the image); the grid upper bound removed (sealed: table overrun); the grid lower bound off by one (fields: table overrun at one value of 65,536); the units field not compared (sealed: H3); reserved bytes not checked (sealed: H3); the Blocked rate bound removed (fields: table overrun); Classic probes reaching up to 64 bits past the filter (fields: heap overflow); descriptor kept on a refused snapshot file (raw: H2).
Controls through the Python suite (planted defects that must fail named tests): reserved bytes not checked; k-or-s field not compared; a wrong magic reported as a checksum mismatch; sparse file not reserved on open. Through the C harness: a reader asks to reserve; a file system without fallocate fails the open; an interrupted reservation is not asked again; the snapshot file's length is not compared.

Synthesis for M6:

TECHNICAL PROBLEMS: (1) a decoder whose every accepted input is one the encoder could have produced (canonical form) - then "accepts garbage" has a testable meaning; (2) reaching the code behind two checksums with random mutation; (3) showing the fuzzing can find something; (4) a sparse live file defeats the reservation made at create.
SOLUTION DOMAINS: coverage-guided fuzzing (libFuzzer, LLVM docs: fuzz target rules, -max_total_time, seed corpus); sanitizers as the crash oracle; differential and round-trip oracles (McKeeman 1998; property-based testing - Hypothesis already in the dev set); fallocate(2).
ALTERNATIVES: Fuzz target = the C core with files on memfd through /proc/self/fd [CHOSEN: 2,000-6,000 inputs per second per harness as measured, exact-size heap copies so ASan sees one byte too many] vs the Python extension under Atheris [REJECTED: a dependency built from source per interpreter, and two orders slower; the binding's own part of the path is covered by the Hypothesis tests]. Checksum handling = a second harness that reseals [CHOSEN, plan] plus a third whose input is a recipe for a header [ADDED during M6: the sealed harness found a planted off-by-one at a range limit in 2 of 11 one-minute runs, the recipe harness in 7 of 7 within 9 s] vs a libFuzzer custom mutator [REJECTED: the same idea with a second entry point to keep right] vs compiling the checksums out with a fuzzing macro [REJECTED: the fuzzed code would not be the shipped code]. Sparse files = fallocate(2) mode 0 on writable open [CHOSEN] vs refusing sparse files (st_blocks check) [REJECTED: st_blocks is not exact on every file system, and a copied file is a legitimate file] vs documenting SIGBUS [REJECTED: create already promises an error instead]. posix_fallocate on open [REJECTED: where the file system lacks fallocate glibc emulates it by reading and rewriting a byte per block, which can undo a bit another writer sets in between].

### Counting (added at M7, ticket #9)

Refines C2-C5 and C11. `CountingBloomFilter(capacity, fpr=0.01, *, seed=0)`: the probes of
Classic over 4-bit counters, so a key can be taken out again.

- K1 (UBIQ) num_bits (the number of counters) shall be ceil(capacity x bpk_q16 / 65536) + k rounded up to a multiple of 16, with the k and bpk_q16 of Classic at the same rate; size_in_bytes shall be num_bits / 2. It shall equal the committed golden sizes, never exceed the Classic size for the same arguments and fall short of it by less than 64.
- K2 (UBIQ) After any sequence of add and remove, the payload shall be byte-identical to the reference model's (4-bit counters, counter `pos` = nibble `pos & 15` of little-endian word `pos >> 4`), and every add, remove and membership answer shall equal the model's.
- K3 (EVENT, = C11) When any sequence of adds and legal removes has run (a remove is legal for a key with more adds than removes so far), every key with an outstanding add shall be reported present. Checked against a multiset kept by the test, not against the reference model.
- K4 (EVENT, = C11) When a key is added n <= 7 times and then removed n times, and no counter of the filter stood at 15 meanwhile, the payload shall be byte-identical to what it was before.
- K5 (UNWNT) If remove is called for a key one of whose counters is 0, then it shall return False and change no byte; otherwise it shall return True, having lowered each of the key's counters that stood at 1..14 once per probe.
- K6 (STATE) While a counter stands at 15 it shall stay at 15 under every add and every remove (it no longer knows how many keys share it): a key added 20 times and removed 20 times is still reported present. add shall return True exactly if one of the key's counters was 0 before.
- K7 (UBIQ, = C3-C5 for Counting) With X = the share of non-zero counters, the rate X^k computed from a filter of capacity 10^6 filled to capacity shall be <= 1.02 x fpr at fpr = 2^-1 .. 2^-30 (tested at 10 of these rates: 1, 2, 4, 7, 10, 13, 16, 20, 25, 30; the sizing is the table of Classic, verified there at all 30); sampled false positives over 2512/fpr absent keys shall be <= 2754 at 2^-7, 2^-10, 2^-13; the small-filter bound of C4 shall hold. After every key has been removed again from a filter that never saturated, the filter shall be empty (all bytes zero) and report no key.
- K8 (UNWNT) CountingBloomFilter shall take no `concurrent` argument anywhere (constructor, create, open, from_bytes, load: TypeError), report concurrent False, and on a free-threaded build do adds and removes one at a time: 4 threads adding disjoint keys shall leave the payload of one thread adding them all, and 4 threads each adding and removing their own keys shall leave an empty filter.
- K9 (UBIQ) Everything P1-P7, S1-S19 and H1-H6 require of a filter class shall hold for kind 3: snapshot golden, from_bytes/load/save, create/open (one writer, or readers), the refusals with their messages (another class's snapshot or file names that class), remove on a read-only handle -> ReadOnlyError, on a closed one -> ValueError, add_fixed / contains_fixed / count_fixed, clear.
- K10 (UBIQ) The three fuzz harnesses shall cover kind 3 (H7), and a planted defect of the Counting probes shall be found by one of them.
Controls (planted defects that must fail named tests): remove without the zero check; a counter that goes on past 15 (and carries into its neighbour); a saturated counter that is lowered; nibbles in the other order; size rounded as Classic rounds it; mutex not taken on a free-threaded build; through the fuzzers, a counter read from the wrong word.

Synthesis for M7:

TECHNICAL PROBLEMS: (1) deletion without false negatives when counters are shared and finite; (2) a remove that either happens for all of a key's counters or for none; (3) the same sizing and probe sequence as Classic so that C3-C5 carry over.
SOLUTION DOMAINS: Fan, Cao, Almeida, Broder 2000 (counting Bloom filter, 4-bit counters: overflow probability per counter about 1.37e-15 x m at the optimal k); sticky saturation (a counter that reaches the maximum is never decremented) as in the summary-cache implementation; existing code: Classic probes (rbf_classic_mix), sizing table, filter object and its write sections.
ALTERNATIVES: decided in SPEC 2.3 (row Counting). New at M7: `concurrent` = not a parameter of the class at all [CHOSEN: the signature says what the class can do] vs accepted and refused with ValueError when True [REJECTED: a parameter with one legal value]. remove = two passes, check then decrement [CHOSEN] vs decrement and undo on a zero [REJECTED: a reader would see the key vanish and come back]. Counter width 4 bits fixed [CHOSEN, plan] vs configurable [REJECTED: another format field for a case nobody asked for]. num_bits reports counters, not bits of memory [CHOSEN: it is the m of every formula; size_in_bytes gives the memory].

### Scalable (added at M8, ticket #10)

Refines C10. `ScalableBloomFilter(initial_capacity, fpr=0.01, *, seed=0, kind="classic")`: a row of
ordinary filters ("stages"), each twice the capacity of the one before and a little tighter, so
that the whole keeps to `fpr` however many keys arrive.

- G1 (UBIQ) Stage i shall be a Classic (kind="classic") or Blocked (kind="blocked") filter of capacity initial_capacity x 2^i at grid index j0 + 88 + 8i, where j0 is the grid index of `fpr`, with the filter's seed and the size the sizing table gives for those arguments. A new filter has one stage. initial_capacity: int, 1 .. 2^40; fpr: float in [2^-30, 0.5], for kind="blocked" at most 2^-4; kind: one of the two strings; anything else shall raise TypeError or ValueError before memory is asked for.
- G2 (EVENT) When add(key) is called: if any stage reports the key, it shall return False and change nothing; otherwise the key shall be inserted into the last stage and True returned. A stage is full when the number of keys inserted into it (adds that returned True) equals its capacity; the next key to be inserted then opens the next stage first. One hash of the key (the filter's seed) serves every stage.
- G3 (UBIQ) Every key whose add has returned shall be reported present, through any number of new stages. Checked against a set kept by the test.
- G4 (UBIQ) After any sequence of adds the stages - count, sizes, inserted counts and every bit - shall equal the reference model's (ordinary Classic models sized by the independent sizing generator).
- G5 (EVENT, = C10) When a filter with Classic stages and initial capacity >= 10^5 has received 16 x its initial capacity of distinct keys (5 stages), the compound rate computed from the stages' bits, 1 - prod(1 - X_i^k_i), shall be <= 1.02 x the rate predicted from the stage sizes and inserted counts and <= fpr, for fpr in {2^-7, 2^-10, 2^-20}; at 2^-7, false positives sampled over 1.4 x 10^7 absent keys shall lie within 4.8 sigma of the computed rate. With Blocked stages at 2^-7 the sampled count shall be <= fpr x queries.
- G6 (UNWNT) If a key has to be inserted while the last stage is full and it is stage 40, or the next stage's capacity would exceed 2^40, then add shall raise OverflowError; if the memory for the next stage cannot be had, MemoryError. In both cases nothing shall have changed: the key is not inserted, the stage count is what it was, keys already present are still reported (and adding one of them still returns False), and after a MemoryError the next add shall try again and succeed.
- G7 (UBIQ) to_bytes() shall be: the 128-byte header with kind 4, k-or-s = the stage kind (1 or 2), grid = j0, the seed, capacity = initial capacity, units = stage count, payload bytes = the length of what follows less the checksum; then for each stage its inserted count (u64) and its complete snapshot (header, bits, checksum); then XXH3-64 of everything after the header. The independent decoder shall read every field. from_bytes, save and load shall restore an equal filter that goes on growing as the original would.
- G8 (UNWNT, = H1-H5 for kind 4) If the bytes given to from_bytes or load cannot be what to_bytes() writes for a filter, as far as the checks listed here can tell, then CorruptFilterError - for: any flipped bit, truncation, extension; a stage count of 0 or above 40; a stage whose header is not the one G1 gives for its place (kind, seed, capacity, grid, sizes, file type); an inserted count above the stage's capacity, below it in a stage that is not the last, or 0 in a stage after the first; a stage with fewer bits set than keys inserted or more than its keys can have set; a kind-4 header marked as a live file. (Whether the bits are those of some actual set of keys cannot be checked.) A snapshot of another class shall raise ValueError naming that class, and the other classes shall name ScalableBloomFilter. Refusing shall not ask for memory beyond one buffer of the input's own length (load).
- G9 (UNWNT) ScalableBloomFilter shall take no `concurrent` argument (TypeError) and have no create, open or set operations. clear() shall leave one empty stage (memory of the others is kept for reuse and released with the object). After close() every method shall raise ValueError.
- G10 (STATE) While one thread adds, any number may read without waiting, also while a stage is being opened: a stage becomes visible only once it is complete (stage count published after the stage). On a free-threaded build 4 threads adding disjoint keys shall leave every key present and the stages' inserted counts summing to the number of adds that returned True.
- G11 (UBIQ) Properties: initial_capacity, capacity (sum over the stages in use), fpr (the grid value of j0), seed, kind, num_stages, num_bits and size_in_bytes (sums over the stages in use), closed. Methods: add, `in`, update, contains_many, add_fixed, contains_fixed, count_fixed, clear, to_bytes, from_bytes, save, load, close.
- G12 (UBIQ) The fuzz harnesses shall cover kind 4 (H7), and a planted defect of the stage validation shall be found by one of them.
Controls (planted defects that must fail named tests): only the last stage is asked; growth one key late; stage rate not tightened; stage capacity not doubled; a key the filter reports inserted again; inserted counts taken on trust on load; a failed growth not reported; mutex not taken on a free-threaded build. Through the fuzzers: counts not checked; a stage's own checksum not checked.

Synthesis for M8:

TECHNICAL PROBLEMS: (1) a bound on the compound rate over an unbounded number of stages; (2) growth that is all-or-nothing when memory runs out; (3) readers that never wait while the set of stages changes; (4) a snapshot whose every size is implied by a few header fields, so that nothing in it can be forged.
SOLUTION DOMAINS: Almeida, Baquero, Preguica, Hutchison 2007 (scalable Bloom filters: geometric growth s, tightening ratio r, compound bound P0/(1-r)); existing code: Classic and Blocked stages, sizing table to j = 1360 (made for this at M2), snapshot format, write sections of the filter object; publication by a single atomic store (the stage count) for readers.
ALTERNATIVES: decided in SPEC 2.3 (row Scalable: growth 2, tightening 2^(-1/4), first stage at j0 + 88, compound 0.934 x fpr). New at M8: one hash per key for all stages [CHOSEN: stages hold disjoint key sets, so their false positives are independent although a key's probes are related; measured in G5] vs a seed per stage [REJECTED: one more XXH3 per stage and per query]. Stages in a fixed array of 40 [CHOSEN, plan] vs a growing vector [REJECTED: readers would need the vector kept alive]. Snapshot = the generic snapshot (header, payload, checksum) whose payload is the stages [CHOSEN: from_bytes, save and load reuse the verified code path, and the header check derives the payload length from kind, stage kind, grid, capacity and stage count] vs a format of its own [REJECTED: a second decoder to fuzz]. Order of lookup = newest stage first [CHOSEN: it holds half of all keys].

### Statistics, set operations, copy and pickle, documentation (added at M9, ticket #11)

- A1 (UBIQ) fill_ratio shall be X / m, where m is the number of positions (bits; counters for Counting; summed over the stages in use for Scalable) and X the number of them that are set (non-zero), equal to what the test counts in the snapshot.
- A2 (UBIQ) estimate_count() shall return, as a float: Classic and Counting -(m/k) ln(1 - X/m); Blocked -m / (512 (1 - (63/64)^s)) ln(1 - X/m); with X = m taken as X = m - 1 (a full filter says "at least"); Scalable the number of keys inserted (the sum of its stages' counts: exact, and less than the number of distinct keys added by the false positives among them). Within 1e-9 relative of the same formula worked in Python from the snapshot; and within 3 % of the true number of distinct keys for filters of 10^5 keys filled to 10 %, 50 % and 100 % of capacity.
- A3 (UBIQ) estimated_fpr() shall return: Classic and Counting (X/m)^k; Blocked the mean over the blocks of the product over the eight sectors of (set bits of the sector / 64)^s; Scalable 1 - prod(1 - rate of stage i). Within 1e-9 relative of the same worked in Python from the snapshot; 0.0 for an empty filter.
- A4 (EVENT) When two filters of one class (BloomFilter or BlockedBloomFilter) with equal size, hash count and seed are combined, a | b and a & b shall return a new filter in memory, not concurrent, with the left operand's arguments, whose bits are the OR (AND) of theirs - so a | b equals the filter that was given the keys of both, bit for bit - whatever the operands live in (memory, file, read-only, concurrent). a |= b and a &= b shall change a and return a.
- A5 (UNWNT) If the operands differ in size, hash count or seed, then ValueError; if they are of different classes, or one is not a filter, or the class is Counting or Scalable, then TypeError (Python's, from NotImplemented); if either is closed, ValueError; if the target of |= or &= is read-only, ReadOnlyError, or concurrent, ValueError - in each case with no bit changed.
- A6 (EVENT) When copy() is called (also through copy.copy and copy.deepcopy), every class shall return a new filter in memory with the same arguments, mode and bits, independent of the original: a file-backed original gives a filter that is not file-backed.
- A7 (EVENT) When a filter in memory is pickled and unpickled (protocols 2 to 5), the result shall be of the same class with the same arguments, mode (concurrent) and bits. If a file-backed filter is pickled, then TypeError; a closed one, ValueError. If the pickled snapshot is damaged, then CorruptFilterError on unpickling; the function a pickle names shall accept this library's four classes and nothing else (TypeError).
- A8 (UBIQ) The type stubs shall describe every public name, argument and return type as the built module has it (stubtest, zero findings).
- A9 (UBIQ) README.md shall state, with the numbers of this specification: what each class is for and costs; the guarantees (no false negatives and their conditions, the rate at capacity, what the grid does to a requested rate); thread, process and fork rules; the file format's compatibility promise; durability as designed and as tested; what the checksums are not (a signature) and the cautions for untrusted files; the limits. Every code example in it shall run (extracted and executed by a test).
Controls (planted defects that must fail named tests): fill counted over the wrong unit for Blocked, and over bits for Counting; estimate without the clamp; | implemented as &; an in-place operation that returns another object; operands' seeds not compared; in-place allowed on a concurrent filter; pickle and copy that drop the mode; a Scalable rate taken from the last stage alone.

Synthesis for M9:

TECHNICAL PROBLEMS: (1) estimators that match each variant's way of setting bits; (2) set operations that are only offered where the bits of two filters mean the same; (3) object copying that never duplicates a lock or a mapping.
SOLUTION DOMAINS: Swamidass & Baldi 2007 (cardinality from fill: n = -(m/k) ln(1 - X/m)); the block model of SPEC 3.3 for Blocked; Python data model (number protocol for | &, __copy__/__deepcopy__/__reduce__); the snapshot format as the one serialisation.
ALTERNATIVES: decided in SPEC 4 (rows Set operations, Pickle / copy, Stats). New at M9: pickle through a module function `_unpickle(cls, snapshot, concurrent)` that accepts only our classes [CHOSEN] vs `cls.from_bytes` as the reduce callable [REJECTED: cannot carry the mode] vs functools.partial [REJECTED: an import at pickling time for the same effect]. Scalable estimate_count = its exact inserted count [CHOSEN: it has one] vs the fill formula per stage [REJECTED: less accurate than a number already kept]. Statistics use libm (log1p, pow) [CHOSEN: they are estimates; libm is on the allowed list] vs fixed-point [REJECTED: no requirement for bit-identical estimates].

### Release artifacts (added at M11, ticket #13)

- R1 (UBIQ) One heavy gate round shall have run on the tree the artifacts are built from, with every step recorded: Q1 coverage, ASan+UBSan, TSan, valgrind, static analysis, Q2 mutation, the slow tests, every planted defect (Python, C, fuzz, free-threaded), fuzzing for 900 s per harness, the dev suites on 3.9, 3.14t and 3.15t, and the installed-wheel suite on nine interpreters.
- R2 (UBIQ) The source distribution shall be built once, and every wheel from that source distribution, by cibuildwheel 4.3.5 under podman: CPython 3.10 to 3.15 and the free-threaded 3.14 and 3.15, x86_64, for manylinux_2_28 and musllinux_1_2 - 16 wheels. Each wheel's whole test suite shall pass inside its build container, against the installed wheel, from outside the source tree.
- R3 (UBIQ) Every wheel shall contain no `.c` or `.h` file and no test hook, need no shared library outside the allowed list (U1), and carry the type stubs and `py.typed`.
- R4 (UBIQ) The artifacts shall carry version 1.0.0, the name `rodmena-bloomfilter`, `Requires-Python >=3.10`, no dependency, the Apache-2.0 licence with LICENSE and NOTICE, and the README as their description; `twine check` shall pass on all 17 files.
- R5 (UBIQ) F1-F3 shall be measured once more with the manylinux-built cp313 wheel, as the requirement words it.
- R7 (UBIQ, added 2026-12-05) The library shall support CPython 3.10 and later only: `requires-python = ">=3.10"`, no cp39 wheel, no 3.9 interpreter in the dev or installed-wheel runs, and no code or test branch that exists only for 3.9. The heavy round of R1 ran before this decision and so includes 3.9 (dev suite and installed wheel); its 3.9 results are recorded but no longer gate the release. After the change the fast checks and the dev and installed-wheel suites on 3.10 shall be run again, 3.10 now being the oldest interpreter.
- R6 (UBIQ) RELEASE.md shall list the artifacts with their SHA-256, the commit they were built from, the gate results, what was not verified, and the steps that remain for a person: reviewing, uploading. Nothing shall be uploaded.

### Performance

Measured on CPython 3.13 (GIL build), the manylinux-built wheel, one pinned CPU, counters via
`perf_event_open`, contaminated repetitions discarded, best of N clean ones.

- **F1** (UBIQ) No must-win row shall be a LOSS (upper 95 % bound of the paired
  cycles-per-key ratio, rival / ours, below 1.0) against rbloom, fastbloom-rs, simplebloom,
  pybloomfiltermmap3 or pybloom-live. Rows whose interval straddles 1.0 are reported
  INCONCLUSIVE by name.
- **F2** (UBIQ) On a pre-faulted >= 256 MiB filter, Blocked `contains_fixed` hits shall cost
  <= 0.75 x the cycles per key of Classic (same three-outcome rule).
- **F3** (UBIQ) Instructions per key shall stay within 2 % of the baseline recorded when each
  row first went green, pinned to the compiler and CPython patch version.

Scenario table (frozen at M0, before any filter code exists):

- **Must-win:** `BloomFilter` versus each rival at equal `(capacity, fpr)`, capacity 10^5;
  keys 16-byte `bytes`, 16-char `str`, `int`; operations add, hit, miss, `update`; key objects
  created fresh for each pass. Each row reports bits per key and measured fpr for both sides.
- **Report-only:** repeated key objects against rbloom (it reads CPython's cached `hash()`
  and does no hashing); keys over 64 bytes; `|`, `&`, `copy`; save/load against unchecksummed
  formats; rival rows on >= 256 MiB filters (kernel time is not countable here).
- **No rival:** Counting, Scalable, `*_fixed`, mmap, concurrent - instruction baselines only.

### Quality

- **Q1** (UBIQ) Core line coverage >= 95 %, branch >= 85 %; binding line >= 90 % (gcc `-O0`,
  x86 files, CPython 3.13 and 3.14t merged; `_neon.c` excluded by name).
- **Q2** (UBIQ) Seeded random mutation over the compiled core shall be killed at >= 0.80,
  with equivalent mutants justified individually and capped at 10 %.
- **Q3** (UBIQ) Test functions shall average >= 0.5 value assertions each.
- **Q4** (UBIQ) clang ASan, UBSan, TSan (C harness), `clang --analyze`, clang-tidy and
  valgrind shall report zero findings.
- **Q5** (UBIQ) No hand-written source file shall exceed 500 lines (vendored, generated and
  fixture files exempt).
- **Q6** (UBIQ, added at M11, ticket #14) The C test harness and the runners that start it
  (mutation, planted defects) shall keep their files under the project's `out/` directory,
  never the system's temporary directory. When a run under the mutation or planted-defect
  runner ends in any way - pass, failed check, sanitizer report, timeout - its directory shall
  be removed before the next run starts; and a harness that grows a file past 1 GiB shall be
  stopped by the kernel (`RLIMIT_FSIZE`), which counts as killed.

## 2. Synthesis record

### 2.1 Technical problems (priority order = build order)

1. Deterministic, platform-independent mapping from a key to bit positions (hash, domains,
   probe sequence).
2. Parameter sizing that meets a stated false-positive rate without floating-point
   divergence across libc and compilers.
3. Approximate set membership with one cache miss per lookup (Blocked).
4. Safe concurrent mutation: threads (GIL and free-threaded) and processes (shared mapping).
5. Durable, verifiable storage: snapshot integrity, live files, locking, fork.
6. Deletion support (Counting) and unbounded growth (Scalable) without false negatives.
7. Evidence: tests able to fail, measured performance on a noisy machine.

### 2.2 Solution domains and extracted concepts

- Hashing -> XXH3-128 (xxHash, upstream spec and test vectors).
- Bloom filters -> Bloom 1970; Kirsch & Mitzenmacher 2006 (double hashing); Dillinger &
  Manolios 2004 (its failure modes); Lemire 2019 (multiply-shift range reduction).
- Blocked filters -> Putze, Sanders & Singler 2007; Lang et al. VLDB 2019 (cache-sectorised);
  Apache Parquet split-block filter (position derivation by odd multipliers).
- Counting -> Fan et al. 2000 (4-bit counters, sticky saturation).
- Scalable -> Almeida et al. 2007.
- Concurrency -> C11 atomics; CPython free-threading (PEP 703), `PyMutex`.
- Storage -> POSIX `mmap`, `flock(2)`, `posix_fallocate`, `pthread_atfork`, `madvise(2)`.
- Packaging -> setuptools `Extension`, cibuildwheel 4.x, manylinux_2_28 / musllinux_1_2.
- No Rodmena house tool covers any of these concepts, so none is being reinvented.

### 2.3 Alternatives (chosen and rejected)

| Concept | Chosen | Rejected, and why |
|---|---|---|
| Hash | Vendored XXH3-128 | rapidhash: no SIMD, 2-3x slower over 1 KiB. In-house hash: we would own proving its quality. Python `hash()`: randomised per process, so filters could not be saved. |
| Classic probes | Double hashing + per-probe multiply mix + `mulhi` | Plain double hashing: 6.58x target at n=1000, fpr 1e-6 (measured). Enhanced double hashing: still 2.2x. Modulo reduction: 10x worse and slower. |
| Blocked layout | 512-bit block, 8 x 64-bit sectors, s in {1,2,3} | Parquet 256-bit block with k=8: more load variance, worse fpr per bit. Unsectorised 512-bit block: positions need a scatter, not SIMD-friendly. |
| Blocked positions | 32-bit lanes, three 6-bit fields per product | 64-bit multiplies: AVX2 has no 64-bit low multiply (needs AVX-512DQ). |
| Sizing | Integer tables on a 2^(-j/32) grid | libm at runtime: last-bit differences between glibc, musl and FMA contraction give different sizes for the same arguments. 2^(-j/8) grid: up to 13 % extra memory near 0.5. |
| Domain separation | Two random 64-bit constants XORed into (h1, h2) per domain | Small tags: twin collisions up to 236x. Seed folding: for 4-8 byte inputs the XXH3 seed is only an offset, giving each int64 an exact bytes twin. |
| Counting | 4-bit sticky counters, guarded decrement, serialised writers | Unconditional decrement: false negatives (measured 2.4 per illegal remove). Lock-free remove: cannot be made all-or-nothing across words. |
| Scalable | Growth 2, tightening 2^(-1/4), stage index j0+88+8i | Tightening 0.5: 37 bits/key at 20 stages. First-stage fpr = P: compound 1.86 P (fails). |
| Blocked sizing (M4) | Per grid point, the smallest bits-per-key whose rate under the exact block-load model meets the target, and the s in {1,2,3} that needs the fewest bits | The Classic formula applied to a block: ignores that blocks hold different numbers of keys, and undersizes. One s for every rate: at 2^-30, s = 1 needs 189.5 bits per key against 81.6 for s = 3; at 2^-7, s = 3 needs 15.7 against 10.6 for s = 1. A correction term for filters of few blocks: not needed, the worst exact rate over 168 small cases is 0.982 of target. |
| Filter classes in the binding (M4) | One object layout and one method table for every class; the kind in the parameters selects the algorithm in the core; one static type per class (from 1.1.0 a type made with the module and kept in its state, SPEC 17 L13) | A C file per class: the same 600 lines twice, and every later fix made twice. Subclasses of one base type: the types are final so that the lifetime rules cannot be bypassed. |
| Header validation (M4) | Recompute s (or k), units and payload size from (kind, capacity, grid) and require the header to match | Range checks per field: a forged header with a valid checksum and in-range but inconsistent sizes would load. |
| NEON (M4) | Kernels kept compiling for aarch64, included by no build | Wiring them in now: a source build on ARM would run code that has never been executed. |
| Thread safety | Relaxed atomic word access; writers under GIL / PyMutex; opt-in lock-free | Always atomic: every insert pays, Blocked loses SIMD stores. Single-writer only: unsafe on free-threaded builds. Critical sections: suspended across GIL release, not exclusive. |
| Thread safety, from 1.1.0 (SPEC 17) | The mutex is taken by the writers of a non-concurrent filter on every build of CPython 3.13 and later, a GIL build included, per chunk of 256 keys. Whoever waits for it gives up the thread state while waiting. A payload that other threads may touch is copied and cleared one word at a time, each word with one atomic load or store; `memcpy` is used only where the lock keeps the one writer out | The mutex for the whole of each method (REQ-SYS-009 read literally): readers would queue behind writers and `concurrent=True` would mean nothing. A lock of our own for 3.10 to 3.12: a second lock implementation to prove, for interpreters the kernel does not use. The mutex across a whole bulk call: `close()` would wait for the call instead of a chunk (T4). `memcpy` and `memset` beside lock-free readers and writers, as 1.0.0 had them: a data race by the C standard, and ThreadSanitizer reports it. |
| Fork, from 1.1.0 (SPEC 17 L18) | The core counts forks in its `pthread_atfork` child handler; a filter remembers the count it was last used under and, when that is behind, frees its mutex and zeroes its in-flight count before the next use | Resetting every filter from the fork handler: needs a registry of every filter object and a lock around each creation. `os.register_at_fork`: runs Python code in the child before ours, and not for forks made from C. Doing nothing: the child's `close()` waits for a writer that does not exist (1.0.0, ticket #18). |
| Lock scope | Hash outside the lock, bit-setting inside | Lock around the whole call: deadlocks when a user iterable re-enters the filter. |
| Quiescence for `close()` (M3) | An in-flight counter only where no lock covers the writer: GIL-released `add_fixed`, and every writer of a concurrent filter on free-threaded builds. Writer: count in, then read `closed`; `close()`: set `closed`, then wait for the count (both sequentially consistent) | Counting every `add` on every build: two locked instructions per key where the GIL or the mutex already gives the guarantee. A reader count: readers only read memory that stays valid until dealloc. |
| GIL release (M3) | `*_fixed` calls of >= 4096 items: tests always, adds only on a concurrent filter | Releasing for every call: after a release the GIL can take a full switch interval (5 ms) to come back, far longer than a short call. Releasing for adds to a non-concurrent filter: its writers are serialised by the GIL itself. |
| Thread state release, from 1.1.0 (SPEC 17 L10) | More than 4096 bytes of pinned input: `*_fixed` and `*_var` by the length of their buffer, one key by its own length, `from_bytes` and `FilterView` by the length of the snapshot. Adds to a non-concurrent filter from CPython 3.13 on | Counting items, as 1.0.0 did: 4096 items of 1 KiB are 4 MiB hashed with the GIL held, and the kernel's rule is in bytes. A lower threshold: after a release the GIL can take a switch interval to come back, which is the reason for a threshold at all. |
| Pauses in long calls (M3) | Every 65,536 keys (256 chunks, a few ms): run signal handlers, give up the GIL once | Never: a C iterable or a large buffer blocks every other thread and Ctrl-C for the whole call (shown by the `never-pauses` degenerate build). Every chunk: a waiting thread is handed the GIL after each 256 keys, so the call would get a small share of the time (reasoned from the GIL's hand-over rule, not measured). |
| Lifetime | Free and unmap only in `tp_dealloc`; `close()` disables the handle | Overlaying the mapping at `close()`: 272 wrong answers in 7.28 M racing reads (measured). Unmap at `close()`: use-after-unmap from GIL-released batch calls. |
| Process lock | `flock` + explicit unlock + fd registry closed in the fork child + `MADV_DONTFORK` | `flock` alone: a forked child pins the lock (measured). POSIX `fcntl` locks: dropped when any fd for the file is closed; no same-process exclusion. |
| File creation | `posix_fallocate` + link into place | Sparse `ftruncate`: ENOSPC arrives as SIGBUS at write time. |
| Build | One translation unit, `-march=x86-64` everywhere | LTO: slower builds, toolchain variance. Per-file flags: setuptools applies one flag set per extension. Local default `-march`: newer than the release image. |
| Wheels | Per-version, x86_64, cibuildwheel 4.3.5 | abi3: drops 3.10 (3.9 too, while it was supported) and the fastest call conventions. aarch64: cannot be verified here. |
| Perf evidence | Instruction counts + paired cycle ratios, three outcomes | Wall-clock medians: spread 33-85 % on this machine. |
| Mutation | Seeded random operator mutation, seed committed first | Hand-picked mutant list: self-serving. |

## 3. Algorithms (scheme id 1)

### 3.1 Hash and domains

`(h1, h2) = XXH3_128bits_withSeed(key_bytes, len, seed)`, low64 = h1, high64 = h2, then
`h1 ^= T1[domain]`, `h2 ^= T2[domain]`.

| Domain | Key | Bytes hashed |
|---|---|---|
| 0 BYTES | bytes-like, `str` | the raw bytes / the UTF-8 encoding |
| 1 INT | `int` in [-2^63, 2^63) | 8 bytes, little-endian two's complement |
| 2 BIGINT | any other `int` | minimal signed little-endian, length (bitlen(x if x>=0 else ~x) // 8) + 1 (always >= 9) |

Tag constants `T1`, `T2` (6 values) are frozen at M0 in §5.

### 3.2 Classic and Counting probes

For i in 0..k-1: `x = h1 + i*(h2|1)` (mod 2^64); `x ^= x >> 32`;
`x *= 0x9E3779B97F4A7C15`; `pos = (x * units) >> 64`. Classic: bit `pos`. Counting: 4-bit
counter `pos` (nibble `pos & 15` of word `pos >> 4`).

### 3.3 Blocked

`block = (h1 * nblocks) >> 64`. Sector j in 0..7 is word j of the block.
`x = (uint32)h2` for j in 0..3, `x = (uint32)(h2 >> 32)` for j in 4..7.
`p = (uint32)(x * C[j])`. Bits set in sector j: `p >> 26`, and if s >= 2 `(p >> 20) & 63`,
and if s = 3 `(p >> 14) & 63`.

Vetting rule for `C[0..7]` (all odd): for each half (j in 0..3, j in 4..7) and each
w in {32, 26, 20}, enumerate x over [0, 2^w), `t_j = ((x * C[j]) mod 2^w) >> (w - 6)`, and
with `V = cells x sum(p^2) - 1`: over sector pairs V <= 0.001 (w = 32, 26) and <= 0.06
(w = 20); over sector triples V <= 0.05 (w = 32, 26) and <= 4 (w = 20).

Model (M4). A key sets s bits, with replacement, in each of the 8 sectors of one block. A
block holding L keys covers another key with probability `B(s, L) = E[(D/64)^s]^8`, D being
the number of distinct bits set in one sector after `s x L` uniform throws (exact, by
inclusion-exclusion; cross-checked against the one-throw-at-a-time recurrence to 1e-11). The
rate of a filter is the mean of B over its blocks: a Poisson mixture with mean `512 / bpk` for
the tables, a binomial one for a given (blocks, keys).

Measured at M4 with XXH3 output and the constants of §5 (`tests/c/test_halfblock.c`), covered
probes / model, low half and high half: (1,30) 0.9978 0.9992; (1,53) 0.9996 0.9990; (2,17)
0.9992 0.9944; (2,25) 1.0002 1.0005; (3,12) 0.9977 1.0001; (3,16) 0.9987 1.0012. With all
eight constants equal the same measurement gives 5.5 to 194 times the model; with `C[1] = 3 x
C[0]` it gives 1.18 to 1.90 on the low half and leaves the high half unchanged.

Code paths. Scalar: one load and one store per sector. AVX2 (chosen at run time, x86-64): the
eight products in one `vpmulld`, the masks by `vpsllvq`, two 256-bit loads and stores per key.
Both give the same bits and the same answers (B4). `concurrent=True` always uses the scalar
atomic add. Test builds count the batch calls that enter the AVX2 code, so that a test of a
forced path can tell that the path was taken. NEON: see B7.

### 3.4 Sizing

Grid `g_j = 2^(-j/32)`. Effective fpr = largest `g_j <= requested`. User range j = 32..960;
table range j = 32..1360. Table row: Classic `(k, bpk_q16)`, Blocked `(s, bpk_q16)`,
Blocked sigma for C5.

- Classic units (bits): `ceil(n * bpk_q16 / 65536) + k`, rounded up to a multiple of 64.
- Counting units (4-bit counters): the same formula, rounded up to a multiple of 16, so the
  payload is whole 64-bit words.
- Blocked: `nblocks = max(1, ceil(n * bpk_q16 / 65536 / 512))`, computed as
  `(n * bpk_q16 + 2^25 - 1) >> 25` (bpk_q16 < 2^24 and n <= 2^40, so it fits 64 bits). The
  row for grid point j (128..1360) is the `(s, bpk_q16)` with the smallest bpk_q16 whose
  Poisson-mixture rate (§3.3; the Poisson tail beyond the last term is counted as false
  positives) is <= g_j. s is 1 up to j = 397, 2 up to j = 818, 3 above. Largest row: 196.4
  bits per key at j = 1360.
- Scalable: stage i capacity `initial << i`, grid index `j0 + 88 + 8*i`, at most 40 stages.

Measured at M2 with the exact occupancy recurrence (`tools/gen_sizing.py`): over 233 grid
points and n in {1, 2, 5, 20}, the formula without `+ k` exceeds the target at 232 points;
with it at none (worst ratio 0.985). The table and a golden list of 117 `(capacity, fpr) ->
size` answers (`tests/fixtures/sizing_golden.json`) are generated with 60-digit decimal
arithmetic and committed; the tests compare both with the generator and every build with the
golden list.

Measured at M4 for Blocked: memory over Classic +5.4 % (1e-2), +9.4 % (1e-3), +19.4 % (1e-4),
+35.7 % (1e-6), +88.0 % (1e-9). Exact (binomial) rate of small filters, 28 grid points x 6
capacities: at most 0.982 of target. Rate computed from the bits of 10^6-key filters at
2^-4 .. 2^-30: within 1.3 sigma of the model at the nine points measured, and centred on it over
12 seeds (mean deviation +0.12, +0.21, -0.06 sigma at 2^-7, 2^-10, 2^-20). Sigma, the spread
of that rate from one filter to the next, grows from 0.4 % at 2^-4 to 19 % at 2^-30.

### 3.5 Estimators

- Classic `estimate_count = -(m/k) ln(1 - X/m)`; `estimated_fpr = (X/m)^k`.
- Blocked `estimate_count = -m / (512 (1 - (63/64)^s)) ln(1 - X/m)`; `estimated_fpr` = mean
  over blocks of the product over sectors of the with-replacement sector probability.
- Counting: as Classic with X = non-zero counters.
- X = m is clamped. Intersection estimates use inclusion-exclusion.

## 4. Frozen decisions

| Item | Decision |
|---|---|
| Header | 128 bytes little-endian. 0: magic `RDMNBLM\0` (8). 8: format version u16 = 1. 10: kind u8 (1 Classic, 2 Blocked, 3 Counting, 4 Scalable). 11: scheme u8 = 1. 12: file type u8 (1 snapshot, 2 live). 13: k-or-s u8. 14: grid index u16. 16: seed u64. 24: capacity u64. 32: units u64. 40: payload bytes u64. 48-119: zero. 120: XXH3-64 (seed 0) of bytes 0-119 |
| Snapshot | header + payload + XXH3-64 (seed 0) of payload. Integrity only, not a MAC. `load`/`from_bytes` accept snapshots only; `open` accepts live files only |
| Scalable snapshot | kind 4 header (units = stage count, k-or-s = stage kind), then per stage: inserted count u64 + a complete stage snapshot; trailing XXH3-64 over everything after the header |
| Version policy | every 1.x reads format 1; scheme 1 constants never change; unknown version raises `ValueError` |
| Format envelope (added at M2) | every later format version keeps the magic at 0, the version field at 8 and the XXH3-64 of bytes 0-119 at 120. A reader checks in the order magic, header checksum, version, fields, so a damaged version field is reported as corruption (P2) and only an intact header with another version number is reported as "version not supported" |
| Header validation (added at M2) | the checksum only proves the bytes are the ones written. `units`, `payload bytes` and `k-or-s` are recomputed from `(kind, capacity, grid index)` and must match, and capacity and grid index must be in range, before the length of the data is compared with the declared size and before anything is allocated |
| `update` / `contains_many` (added at M2) | take any iterable of keys except one `str`, `bytes`, `bytearray` or `memoryview` (`TypeError`). If a key or the iterable raises, `update` has added the keys before it |
| Exceptions | `CorruptFilterError(ValueError)`, `ReadOnlyError(ValueError)`, `LockedError(OSError)`; kind or version mismatch -> `ValueError`; closed or dead handle -> `ValueError` |
| Exceptions from 1.1.0 (SPEC 17 L7, L8) | The row above holds for every `except` clause. Added: `FilterStateError(ValueError, RuntimeError)` for a closed or dead handle and for `clear()`, `\|=`, `&=` on a concurrent filter; `ReadOnlyError(FilterStateError)`; `BufferContractError(BufferError, TypeError)`. Every exception has `status`, and every message but those of `OSError` and `UnicodeEncodeError` starts with it |
| Arguments | `capacity`: `int`, 1..2^40 (a float raises `TypeError`); `fpr`: `float` in [2^-30, 0.5] (Blocked: <= 2^-4); `seed`: `int` in [0, 2^64), default 0; `concurrent` is per handle, not stored |
| Returns | `add` -> `bool` (key was definitely absent); `update`, `add_fixed` -> `int` (count of those); `contains_many` -> `list[bool]`; `contains_fixed` -> `bytes` of 0/1; `count_fixed` -> `int` |
| mmap API | `Cls.create(path, capacity, fpr=0.01, *, seed=0, concurrent=False)` (existing path -> `FileExistsError`); `Cls.open(path, *, readonly=False, concurrent=False)`; the constructor is always heap |
| `clear()` | heap and exclusive writers only; read-only -> `ReadOnlyError`; concurrent -> `ValueError` |
| `close()` / `closed` (M3) | `close()` -> `None`, idempotent; `closed` -> `bool`; `repr` of a closed filter is `<closed BloomFilter(...)>`; a concurrent one shows `, concurrent=True` |
| `from_bytes` (M3) | `from_bytes(data, *, concurrent=False)`: the mode belongs to the new object, not to the snapshot; `concurrent` must be a `bool` everywhere it is accepted |
| `*_fixed` input (M3) | `data` is any C-contiguous buffer, read as raw bytes whatever its own item type (`array('q')`, a NumPy array); `itemsize >= 1` and a divisor of the byte length, else `ValueError`; `domain` in {`"bytes"`, `"int"`}, `"int"` needs `itemsize == 8`; not a buffer -> `TypeError` |
| Set operations | Classic and Blocked with identical kind, units, k-or-s, seed, scheme. `a | b`, `a & b` return heap, non-concurrent filters; `|=`, `&=` need a writable non-concurrent target. Other type -> `NotImplemented`; parameter mismatch -> `ValueError` |
| `save(path)` | temp file + `fsync` + rename; refuses the handle's own live file |
| `update(str | bytes)` | `TypeError` |
| Pickle / copy | heap filters pickle through snapshot bytes; mmap handles raise `TypeError`; `copy()` returns a heap filter |
| Stats | `num_bits`, `num_hashes`, `size_in_bytes`, `fill_ratio`, `estimate_count()`, `estimated_fpr()`; no `__len__`, no exact count |
| Counting | no `concurrent=True`; `remove(key) -> bool` |
| Scalable | `ScalableBloomFilter(initial_capacity, fpr=0.01, *, seed=0, kind="classic"|"blocked")`; no `concurrent`, no mmap, no set operations; full at 40 stages -> `OverflowError` |
| Linked libraries | manylinux: `libc.so.6`, `libm.so.6`, `libpthread.so.0` only; musllinux: the musl libc only |
| Live file (M5) | header (file type 2) + payload, exactly `128 + payload bytes` long, mode 0600, mapped shared from byte 0 (the payload starts 64-byte aligned) with one inaccessible page after it. No payload checksum: a flipped payload bit in a live file is not detectable |
| Locks (M5) | `flock` on the handle's one descriptor: exclusive for a writer, shared for `concurrent=True` writers, none for `readonly=True`. Taken before a new file gets its name. `close()` unlocks explicitly (the mapping outlives `close()` and would keep the lock). Advisory: a program that does not use the library is not kept out |
| `flush()` (M5) | file-backed and writable: `msync(MS_SYNC)` over the whole file; heap or read-only: nothing; closed: `ValueError` |
| `readonly` property (M5) | `True` only for a handle opened with `readonly=True`; every change raises `ReadOnlyError("filter is read-only")` |
| Forked child (M5) | every file-backed handle is closed for good there: methods raise `ValueError` ("a file-backed filter cannot be used in a forked child; open the file again"), `close()` and destruction touch nothing |
| `save` / `load` (M5) | `save(path)`: temporary file in the same directory, mode 0600, checksum over what is written, `fsync`, `rename`, directory `fsync`; refuses the handle's own live file under any of its names. `load(path, *, concurrent=False)`: verifies header, length and payload checksum through a 1 MiB block before asking for the filter's memory, then reads the payload and checks the checksum again |
| Errors of the file API (M5) | `OSError` subclass by errno, with the path as `filename`; `ENOMEM` -> `MemoryError`; held by another writer -> `LockedError` (errno `EWOULDBLOCK`); writer on NFS -> `OSError` (errno `ENOTSUP`); snapshot given to `open` or live file given to `load`, other class, other format version -> `ValueError`; anything else wrong with the bytes -> `CorruptFilterError` |
| Durability claim | process-crash safe; `flush()` = `msync(MS_SYNC)` over the whole mapping; power-loss durability designed, not tested; Counting mmap not power-loss consistent; external truncation is fatal |

## 5. Constants (frozen at M0)

Frozen by ticket #2 on 2026-12-04. Changing any value requires a new scheme id. The values
live in `src/c/core/rbf_const.h`; `tests/test_constants.py` holds a second written copy and
checks the header, the derivation and the vetting rule.

**Derivation (nothing hand-picked).** `stream(label)` is `SHA-256(label + ":0") ||
SHA-256(label + ":1") || ...` cut into big-endian words (`tools/derive_constants.py`).

- Domain tags: the first six 64-bit words of
  `"rodmena-bloomfilter scheme 1 domain tags"`.
- Blocked constants: the first eight 32-bit words of
  `"rodmena-bloomfilter scheme 1 blocked sector constants #N"`, each OR 1, for the smallest
  N that passes the vetting rule of §3.3. N = 0 is rejected (C[4..7]: triples V = 14.91 at
  w = 20 and 1.00 at w = 26). N = 1 passes.

| Constant | Value |
|---|---|
| Probe mix (§3.2) | `0x9E3779B97F4A7C15` |
| `C[0..3]` | `0x730906C3`, `0x34295163`, `0x099F2713`, `0xABFAA581` |
| `C[4..7]` | `0x1C1D8621`, `0x6FAF7D23`, `0x4F6F1DC1`, `0xA3383E13` |
| `T1[BYTES]`, `T2[BYTES]` | `0xE4C6620D617E5ED2`, `0x10B43F819D034B02` |
| `T1[INT]`, `T2[INT]` | `0xD0BBFD3DE305DFC0`, `0xF2114CBCE335062B` |
| `T1[BIGINT]`, `T2[BIGINT]` | `0x50C1A8C3B447FAB3`, `0x81B0E410A8381C76` |

Measured vetting statistic V (limit in brackets), exhaustive over all x in [0, 2^w):

| Half | w | pairs | triples |
|---|---|---|---|
| C[0..3] | 20 | 0.000416 (0.06) | 0.307892 (4) |
| C[0..3] | 26 | < 0.0000005 (0.001) | 0.000700 (0.05) |
| C[0..3] | 32 | < 0.0000005 (0.001) | 0.000031 (0.05) |
| C[4..7] | 20 | 0.000187 (0.06) | 0.252594 (4) |
| C[4..7] | 26 | < 0.0000005 (0.001) | 0.000600 (0.05) |
| C[4..7] | 32 | < 0.0000005 (0.001) | 0.000002 (0.05) |

Controls showing the statistic can fail: four equal constants give pairs 63, triples 4095;
`1, 3, 5, 7` gives pairs 20.33, triples 672.6 at w = 20, 26 and 32.

## 6. Benchmark scenarios (frozen at M0)

The table lives in `bench/scenarios.py`; `tests/test_bench.py` pins it.

| Item | Value |
|---|---|
| Capacity, fpr | 100,000 keys, 0.01, equal on both sides |
| Key kinds | 16-byte `bytes`, 16-character `str`, 63-bit `int` (2^40 and above, so not cached small ints) |
| Operations | `add` (one call per key into an empty filter), `hit` and `miss` (one membership test per key on a full filter), `update` (bulk call) |
| Key objects | created fresh for every pass, so a hash cached on the object cannot be reused |
| Rivals | rbloom, fastbloom-rs, simplebloom (`str` only), pybloomfiltermmap3, pybloom-live |
| Measurement | user-space cycles and instructions (`perf_event_open`), one pinned CPU, GC off, CPython 3.13 GIL build |
| Chunking | each pass is measured in 2,000-key chunks; a chunk during which the thread was preempted is dropped; a pass counts only if at least half its keys survive. `update` is therefore one bulk call per 2,000 keys |
| Repetitions | 15 passes per row |
| Outcome | paired ratios rival / ours per pass; 95 % t-interval on the log scale; WIN if the whole interval is above 1, LOSS if below, otherwise INCONCLUSIVE; fewer than 8 usable pairs is INCONCLUSIVE |

Rows a rival does not support (simplebloom with `bytes` or `int`; `update` for simplebloom and
pybloom-live) are reported as not run, never as wins.

Chunking was added at M0 after the first measurement: on this laptop almost no whole
100,000-key pass ran without the thread being preempted (0 to 1 clean passes in 3).

## 7. Not verified (kept current)

- aarch64: no wheels; NEON path compile-checked only.
- Power-loss durability; NFS behaviour (refused, exercised only through the shim).
- Binding-level thread sanitizing (needs a TSan-built CPython).
- Classic at fpr near 1e-9 by direct sampling (needs about 10^12 queries).
- Rival numbers on any interpreter other than CPython 3.13.

Added at M0 (ticket #2):

- Coverage has been measured on CPython 3.13 only; the 3.14t merge named in Q1 is not set up.
- Inside the manylinux and musllinux containers only the product tests and the constant
  vetting run. Not run there (no tool in the image): the sanitizer, analyzer, valgrind and
  stubtest controls, the mutation self-tests, the perf-counter tests, and the reference-model
  tests (the PyPI `xxhash` package is not installed there).
- The "import pulls in only the standard library" test is not run on Python 3.9
  (`sys.stdlib_module_names` needs 3.10).
- The sanitizer run of the binding checks that the extension is instrumented (ASan symbols
  present) but there is no planted defect inside the extension itself yet.
- The reference model covers key canonicalisation, hashing, Classic, Blocked and Counting with
  explicit parameters. Sizing and Scalable are not modelled yet.
- Rival baselines (`bench/baselines/rivals-cp313.json`) were taken on a loaded laptop (load
  average 4 to 6). Between 54 % and 99 % of keys per row came from undisturbed chunks. They
  are reference numbers, not gate results; the gate re-measures rivals paired with our code.
- (Superseded at M2: the surviving mutants are now justified one by one in
  `tools/mutation_equivalents.json`.)

Added at M1 (ticket #3):

- XXH3 known answers: 152 vectors of our own (38 lengths x 4 seeds) with expected values from
  the PyPI `xxhash` build (xxHash 0.8.4). Upstream's own vector table lives in a GPL-2 file
  and is deliberately not copied into this Apache-2.0 project.
- `BufferError` -> `TypeError` for an exporter that refuses a buffer is not run on Python
  below 3.12 (the test needs `__buffer__`).
- Binding branch coverage has no threshold (Q1 sets one for lines only); it is reported.

Added at M2 (ticket #4):

- C3, C5 and C8 are verified for Classic and (since M4) Blocked; C3-C5 for Counting since M7
  (K7; C5 at 10 of the 30 rates).
- C9 (byte-identical snapshot) is verified for Classic on gcc builds of glibc and musl wheels,
  and since M4 for Classic and Blocked on the scalar and AVX2 paths of dev builds. There is no
  clang-built wheel.
- The golden snapshot's bits come from the pure-Python model and its checksums from PyPI
  `xxhash`; the sizes in it come from our own generator, which has no external reference
  beyond the hand-worked rows in `tests/test_sizing.py`.
- P2 was covered at M2 as far as M2 needed: truncation, extension, every single-bit flip of a
  144-byte snapshot, sampled flips of a larger one, 21 forged-but-sealed headers. Fuzzing and
  the allocation bound under arbitrary input were added at M6 (H1-H8).
- `to_bytes()` of a filter too large for memory, and construction near the 2^40 capacity
  limit, are not exercised (the machine cannot allocate them); the size arithmetic at 2^40 is
  tested in the C harness.
- Thread safety: nothing was claimed at M2; see M3 below.
- Perf-counter finding (test amendment 7): the instruction count of a Python-level loop moves
  about 1.7 % with allocator state, while a C loop repeats within 0.0005 %. F3's 2 % band is
  therefore at risk for rows whose cost includes Python-level allocation; to be settled when
  baselines are recorded (M10).
- The degenerate-build tool (`make degenerate`) has no automated self-test; its "a test that
  was not collected is not a pass" rule was checked by hand once.

Added at M3 (ticket #5):

- The binding has not been run under ThreadSanitizer (that needs a TSan-built CPython). The
  evidence for free-threaded builds is the stress tests on 3.14t and 3.15t, on 4 CPUs under
  load, together with builds that have the mutex, the atomic OR or the wait in `close()`
  removed and must fail those tests (they do). The C core is TSan-checked.
- T3 (a reader never misses an added key) has no planted-defect control at the Python level:
  no natural single defect breaks it. It is exercised with real parallelism on every build.
- Signal checks in `contains_fixed` / `count_fixed` use the same pause as the writers but have
  no test of their own (an interrupted read leaves nothing behind to assert on).
- The pause cadence (65,536 keys) and the GIL-release threshold (4,096 items) are reasoned,
  not tuned; the test only requires that no other thread waits longer than a third of a long
  `update`. Tuning is M10.
- `to_bytes()` racing a writer is tested for a concurrent filter (GIL builds and free-threaded);
  for a non-concurrent filter on a free-threaded build the snapshot is taken under the
  filter's mutex and that path has no dedicated test.
- The memory-ordering argument for `close()` (sequentially consistent count-in / flag) is
  exercised on x86-64 only.
- (Settled at M5: the per-key cost of the closed check and write section is measured, see
  the rival table note under M5.)
- A second `__init__` call is not rejected: it does nothing (tested), because the type has no
  `tp_init` of its own.

Added at M4 (ticket #6):

- C5 for Blocked has little power at tight rates. Its band is 5 sigma, and sigma is 19 % at
  2^-30, so there the check would only notice a rate about twice the target. What holds the
  sizes at tight rates is the golden size list (C6) and the model behind it, which C7 checks
  against real hash output at s = 3.
- C3 samples Blocked at 2^-7, 2^-10 (s = 1) and 2^-13 (s = 2). No s = 3 rate can be sampled
  (it needs about 10^11 queries). The evidence for s = 3 is C7 at loads 12 and 16, the
  bit-for-bit match with the reference model, and the twin test at six times capacity.
- The rate tests run on the path the CPU selects (AVX2 on this machine). The scalar path has
  no sampling run of its own; it is tied to AVX2 by B4 (same bits, same answers).
- C7 runs at native speed only (`make test-c`), not under the sanitizers or valgrind.
- The AVX2 path has run on one x86-64 machine. A CPU without AVX2 has not been tried; there
  the forced-path tests report NOT RUN and everything else runs on the scalar path.
- In a release wheel the scalar Blocked batch code has never run: this machine has AVX2 and a
  release build has no way to force a path. It is the same source as in the dev builds, where
  it is forced and tested on 3.9, 3.13, 3.14t and 3.15t. The installed-wheel runs (3.9, 3.13,
  3.15t) exercise the AVX2 path, and the scalar single-key and atomic code.
- The valgrind gate runs with `--fair-sched=yes`. Without it valgrind let the writer thread of
  the reader/writer tests finish before any reader ran in 2 of 18 runs, which fails those
  tests' own non-vacuity check (0 of 45 runs with it). Nothing was missed in any run.
- The planted-defect tool is run in full (`make degenerate`) at every milestone from M4 on. At
  M3 only the new entries were run, and three M2 entries had gone stale (their target lines
  were rewritten); a commit-tier test now compares every entry with the source.
- NEON: the kernels are in no build, compile for aarch64 with clang 23, and have never been
  executed. A source build on aarch64 uses the portable C code, which has not been run on
  aarch64 either.
- `concurrent=True` adds on a Blocked filter are scalar. Their speed has not been measured.
- F2 (Blocked at most 0.75 x the cycles of Classic on a filter of 256 MiB or more) has a
  first reading below, not a gate result.
- T3 for Blocked is exercised by the same Python stress test as Classic (readers outside the
  GIL against one writer, both modes, every build) and by the C harness. Like Classic it has
  no planted-defect control: no single natural defect makes a reader miss a finished add.
- Both code paths give the same bits, so no result shows which one ran. Test builds count the
  calls that enter the AVX2 code and the C harness asserts on that count; a release build has
  no such counter, and which path a release wheel takes is reported only by
  `build_info()["simd"]`.
- The planted-defect tool matched tests by name without the file until M4. No earlier verdict
  was affected (no two files shared a test name before `tests/test_blocked.py`), but the
  first full M4 run stopped on it; tests are now matched by file and name.
- Test amendment 9 (M4): `test_instruction_count_doubles_when_the_work_doubles`, a self-test of
  the perf-counter harness from M0, measured a Python loop and read 1.948 against its 1.95
  limit once, late in a full run. That is the effect amendment 7 describes; the test now uses
  the C-loop workload of its neighbour. Shown able to fail: the corrected check passes for
  doubled work (ratio 1.9990) and fails for 1.0, 1.5 and 2.2 times the work.
- F2, first reading only (dev build, 263 MiB Classic and 277 MiB Blocked at fpr 0.01, random
  keys, one pinned CPU on a loaded machine, unpaired): `count_fixed` hits 287.6 against 74.3
  cycles per key (Blocked / Classic 0.26, limit 0.75); misses 188.2 against 68.1 (0.36). The
  gate, with paired runs on the release wheel, is M10.

Added at M5 (ticket #7):

- Power loss has not been tested. What is asserted is that the calls are made (file `fsync`
  before the name appears, directory `fsync` after), through injected failures of each call.
- NFS: writers are refused, tested by faking the file system type. No NFS mount was used, and
  no other network or FUSE file system (CIFS, sshfs, 9p) has been tried; `flock` there may
  not exclude anyone.
- A kernel or file system without `O_TMPFILE`, without `fallocate`, or a system without
  `/proc`: reached by injected errors and a test switch, not by running on one.
- A full disk: injected `ENOSPC`, and a real `EFBIG` from a file size limit. No disk was
  filled.
- H6 on a file system that accepts `fallocate` and reserves nothing (added 8 December 2026,
  from the first pipeline on the house CI; `SPECS/17-lake-kernel-contract.md` section 5). One
  that compresses or copies on write can do that, and then no program can make H6 hold. The
  tests ask the file system first and report the block counts as NOT RUN there. The
  reservation is shown on XFS only.
- Another program truncating a mapped file ends the process (SIGBUS). Documented, not tested.
- The check that the locked file is still the one at the path is reached only through a test
  hook that swaps the file at the right moment.
- The largest file created by the tests is a few megabytes; no file of 256 MiB or more.
- A reader in another process: tested to see keys once the writer's `add` has returned, with
  no flush. It has not been stressed continuously against a running writer.
- `save()` on a free-threaded build, while another thread closes the same file-backed filter,
  may compare against a descriptor that has just been closed; the worst outcome is that it
  replaces the file of a handle that is already closed. Not tested.
- `test_closing_a_file_backed_filter_under_writers_stops_them_cleanly` has no planted defect
  that fails it; it is there for the sanitizer and free-threaded runs.
- The process tests (`tests/test_files_procs.py`) were written after the code. Their evidence
  of being able to fail is the planted defects, all detected: 16 through Python tests
  (`tools/degenerate.py`) and 11 through the C harness (`tools/degenerate_c.py`).
- Interrupted calls, short reads and writes, and taken temporary names (S16) are produced by a
  test seam in the C harness (a glitch stands in for the kernel call). No real signal was
  delivered during a call, and the Python tests cannot arm a glitch.
- Special files: a directory and a FIFO at the path are tested (the FIFO test hangs, and so
  fails, without `O_NONBLOCK`). Device nodes and sockets are not.
- Mutation verdicts in the final M5 run (300 mutants, 780 sites): 267 killed by a failed
  check, 17 killed by making the harness hang, 11 survivors (all 11 justified one by one as
  equivalent, 3.7 % against the 10 % cap), 5 identical after compiling. The 17 hanging mutants
  were read one by one: 12 change a loop or retry condition in the system-call wrappers, the
  zero-fill loop or the allocator's size loop (the loop never ends), 2 make a test glitch
  never run out, one drops `O_NONBLOCK` (the FIFO test waits for a writer, which is its red
  state), one makes the file size wrap, and one makes Blocked `add` always answer "was
  absent" (which test then never ends was not looked up). Before the tests of S16
  were written the same run left 51 survivors without a justification (rate 0.825).
- Coverage reports the fork child handler (`rbf_registry_in_child`, 13 lines) as never run:
  gcc's `fork` wrapper zeroes the child's counters after the handlers have run. Its evidence
  is the fork tests (C and Python) and the planted defects `handle-usable-after-fork` and
  `fork-child-keeps-descriptor`, both detected; `rbf_storage.c` therefore shows
  93.2 % lines while the core total is 97.5 % lines, 95.0 % branches.
- Rival table re-taken at M5 (`bench/baselines/m5-classic-cp313.json`: the manylinux wheel
  built from this tree, CPython 3.13.7, 15 passes per row, load average 1.4 to 2.0, at least
  98.9 % of keys from undisturbed chunks). Against M2, instructions per key rose by 13 to 18
  on `add` and miss (+3.3 % to +4.0 %), by 10 on hit (+1.5 %), and fell 0.8 % on `update`:
  the cost of the closed check and write section of M3. On best-of-15 cycles per key all
  twelve Classic rows are ahead of the best rival in the row, by 1.43x (int miss, rbloom) to
  3.37x (bytes add, rbloom). `update` of ints uses 2 % more instructions than fastbloom-rs
  and 1.62x fewer cycles. These are single-run best-of figures: the paired-ratio gate with
  its three outcomes (F1) is M10 and has not been run. No Blocked, file-backed or
  `*_fixed` row is in the table.
- One manylinux_2_28 and one musllinux_1_2 wheel (cp313) were built from the sdist and tested
  in their containers: 673 and 672 passed. Inside them the tests that need test hooks,
  `strace`, PyPI `xxhash`, clang or `perf_event_open` did not run (244 and 245 skipped); the
  file tests that need none of those did. On musl `posix_fallocate` worked on the container's
  file system, so the write-zeros fallback ran only through the test switch of a dev build.
- Test amendments made at the M5 gate, each after the test had been green (10 to 13):
  - 10: `filekit.open_fds()` collects garbage before counting. On the 3.9 dev run one test
    read 13 descriptors where it had read 16 before the call under test: handles left in
    reference cycles by earlier tests (a traceback holds its frame) were closed by the
    collector in between. Shown able to fail: planted defect `close-keeps-descriptor`.
  - 11: `test_create_fails_cleanly_when_the_kernel_refuses_the_space` set a 4096-byte file
    size limit for the whole child process. Under the coverage build the child could not
    write its counters on exit, which put text on stderr and failed the test (and cut the
    counter file short). The limit now covers `create` alone and the child reports that it
    was restored. Shown able to fail: new planted defect `create-ignores-refused-space`.
  - 12: `test_a_snapshot_saved_while_keys_are_added_...` failed its own "some saves really
    overlapped the writer" check on 3 of 9 installed-wheel runs (0 overlapping saves: the
    writer was done before the second save began; 5 of 8 repeats failed the same way). The
    writer is now held to 25 blocks per save begun, so at least 14 saves run beside it
    whatever the speeds. 18 of 18 repeats pass on three wheels; planted defect
    `save-sums-the-live-bits` detected 4 times of 4.
  - 13: the C test `a_killed_writer_frees_the_lock_even_while_its_child_lives` kept the
    pipe's write end open in the parent, so a writer that could not start was waited for for
    ever; it also would have sent SIGKILL to process group 0 in that case. Both repaired;
    under a hand-made mutant the harness now exits with 396 failed checks instead of hanging.
- Mutation tool: a justification for an equivalent mutant now records its source line and
  stops counting when that line changes. Two M0-M2 entries had gone stale without notice
  when `rbf_sys.c` grew; a commit-tier test now checks every entry.
- Finding kept for the record: closing the descriptor does not release the lock while the
  mapping exists (the mapping keeps the kernel's open file description alive). `close()` must
  unlock explicitly, and a forked child must not inherit the mapping; each was confirmed by a
  planted defect that removes it.

Added at M6 (ticket #8):

- What is fuzzed is the C core. The binding's part of from_bytes, load and open is covered by
  the property tests of `tests/test_hostile.py` (300 to 500 examples per property and class),
  not by a fuzzer.
- Fuzzing ran 120 s per harness (milestone tier): 0.80 M, 0.70 M and 0.24 M inputs, nothing
  reported. The 900 s runs are due at the next full tier (M9). No corpus is kept between runs:
  every run starts from the generated seeds (and `tests/fuzz/regressions/`, which is empty
  because nothing was found).
- Fuzzed inputs are at most 4096 bytes (raw, sealed) or 64 KiB of payload (fields). A payload
  of more than one 1 MiB copy block reaches the readers only in the unit tests of M5 and in
  one M6 test (60 MB of holes).
- The fuzzed files live in a memfd (tmpfs). The file readers were not fuzzed on a disk file
  system, and nothing changes a file while a fuzzed reader is on it.
- A VALID file can be large. `load` reads a snapshot twice and asks for as much memory as the
  file is long; a sparse file with the right checksum for its zeros costs its maker nothing to
  store and the reader time and memory in proportion (the format allows 5.5 TB). There is no
  size limit argument in v1; a caller who does not trust a file must look at its size first.
  To be said in the security notes (M9). Tested up to 60 MB.
- H6 was exercised on the development machine's XFS. A file system without `fallocate` is
  reached by an injected EOPNOTSUPP, a full disk by an injected ENOSPC. "No byte is rewritten"
  is asserted with nobody else writing; that `fallocate(2)` mode 0 leaves other writers' bits
  alone is the kernel's contract, not something tested here.
- The property tests that edit header fields need PyPI `xxhash` to seal them again, so on an
  installed wheel only the unsealed edits and the sparse-file test run.
- Mutation testing was not re-run for the lines M6 added to the core (15 lines); it is part
  of the full tier. Their evidence is 4 planted defects through Python tests and 5 through
  the C harness, all detected.
- Paths: a hostile local user who can rename files in the filter's directory while it is being
  opened is covered only by the stale-path check of M5. Symbolic links are followed.
- Finding (test amendment 14, S6 corrected): a writer killed between its own fork() and the
  child's first instruction leaves the lock to the child until the child runs. Found when the
  killed-writer test failed once on an unbroken build, in the control run of the planted-defect
  tool; measured afterwards (5 of 150 forced attempts, 14 ms at most). The old test let the
  writer report before its child had run; it now waits for the child, and a new test kills
  the writer at once, 8 times per class, and requires the lock within 1 s. The C test had the
  same flaw and the same repair. Both are shown able to fail by the planted defects
  `fork-child-keeps-descriptor` and `mapping-inherited-by-child`. Whether a reader of
  `/proc/<pid>/maps` (a monitoring agent) can also delay the release by holding the dead
  writer's address space was tried (2 threads reading it in a loop, 300 rounds) and not seen.
- Two defects of the new tests themselves were found by planted defects before the tests were
  first committed: the junk-bytes property never drew 128 bytes or more, so it never reached
  the magic check; and a failing assertion left a file handle open, which turned the next
  example's failure into a lock error.
- Fuzzer finding about the method: the sealed harness (random bytes, checksums repaired) found
  a planted off-by-one at a range limit in 2 of 11 one-minute runs. The fields harness was
  added for that reason and found it in 7 of 7 runs within 9 s.

Added at M7 (ticket #9):

- Counting has no rival and no performance requirement yet: no number was measured for it.
  Its loops are the plain ones (no batching, no prefetch); tuning is M10.
- The computed rate (K7) is checked at 10 of the 30 rates of C5, the sampled rate at three,
  both at capacity 10^6 only.
- Saturation is reached in the tests by adding few keys many times to small filters. A filter
  of realistic size never saturated in any test (the chance per counter at capacity is about
  1e-15), so "a saturated counter in a large filter" is the same code, not a separate test.
- `remove` of a key that was never added but is reported present (a false positive) takes
  counts from other keys, which can then be reported absent. That is the nature of the
  structure and is said in the method's text; nothing detects it. Tested only in the sense
  that the tests never do it.
- Threads: one writer at a time is checked on the free-threaded 3.14 build by two tests that a
  planted "no mutex" fails. A reader racing a `remove` may see the key absent, present, and -
  between the two halves of the removal - present although half removed; no test pins down
  what a racing reader sees, only that nothing is lost afterwards.
- A file-backed Counting filter: created, written, read by a second handle, reopened; the lock
  refusals of M5 are exercised once for kind 3, not the whole process matrix of
  `tests/test_files_procs.py` (kill, fork, crash), which runs for Classic and Blocked only.
  The code is the same and does not look at the kind.
- A crash in the middle of `remove` or `add` on a file-backed Counting filter leaves some of
  the key's counters changed and some not (documented in the plan as "not power-loss
  consistent"; the same holds for a killed process). Not tested.
- The planted defect "remove allowed on a read-only handle" crashes (a write to a read-only
  mapping) instead of failing an assertion, so it is not in the table of controls; the
  refusal is asserted by one test.
- A defect of a new test, found by a planted defect before first commit: the model property
  never took a counter to 15 (no example added one key sixteen times), so a counter that
  wraps passed it. Steps are now repeated 1 to 20 times. Another: a thread test compared two
  empty payloads against the stub and passed; it now requires counts to be there.

Added at M8 (ticket #10) - closed on the fast checks only; the heavy gates run once before
the release (decision on ticket #1):

- Not run for M8: coverage thresholds, valgrind, TSan, mutation, the full planted-defect
  tables, 120 s / 900 s fuzzing (30 s per harness was run), other interpreters than 3.13 and
  the free-threaded 3.14 control, installed wheels.
- The Python tests of the class were written after the code; the C tests were red first (75
  failed checks against a stub). What shows the Python tests can fail is 7 planted defects,
  all detected, and 2 fuzz controls.
- OverflowError: no filter can really reach stage 40 or 2^40 keys on a machine. The path is
  entered through a test hook (Python) and by overwriting a field (C) that make a small filter
  believe it is at the limit. `rbf_stage_params` is tested directly for stage 40 and for the
  capacity bound.
- The compound rate is measured at 5 stages (16 x the initial capacity) for three rates with
  Classic stages and one with Blocked. The bound for many stages (0.934 x fpr) is arithmetic,
  not measured; a filter of 11 stages was sampled once (0.2 M queries, below fpr).
- One hash serves every stage. That the stages' false positives are independent enough is
  what the sampled test at 2^-7 shows (within 4.8 sigma of the rate computed stage by stage);
  it was not examined at other rates or with adversarial keys.
- A reader during growth: the stage count is published after the stage (release/acquire). No
  test can fail on the opposite order here - a reader would have to load the count between
  two stores of the writer - so the ordering is by construction and by review. The thread
  test (4 writers, each also reading) passes on the free-threaded 3.14 build and fails with
  the mutex removed.
- `save` copies the stages before writing (the filter's size in memory once more); `load`
  holds the file's payload and the stages at once (twice the size). Not measured.
- A stage's bits are checked only for a possible number of set bits. A snapshot whose bits
  were replaced by other bits of a plausible count, with every checksum made right, is
  accepted: the checksums are not a signature.
- The hostile-input property tests of M6 (`tests/test_hostile.py`) were not extended to the
  Scalable class; its own tests flip every 211th bit, truncate, extend and forge counts and a
  stage header, and the fuzzers cover kind 4 (two of the three through valid seeds, the
  third through a recipe that overwrites payload bytes).
- No pickle, copy, set operations or statistics yet (M9). No performance number.

Added at M9 (ticket #11) - closed on the fast checks only (heavy gates pending, ticket #1):

- The estimates are checked against the same formulas worked in Python from the snapshot (to
  1e-9) and against the true number of keys at three loads of one size (within 3 %). How good
  the estimators are for other sizes, rates and beyond capacity was not studied.
- `estimate_count()` of a Scalable filter is its count of inserted keys, not an estimate from
  its bits: it is short of the distinct keys added by the false positives among them (under
  1 % at the rates tested).
- "Intersection estimates use inclusion-exclusion" (SPEC 3.5) has no API in v1 and nothing
  implements it; `(a & b).estimate_count()` is the plain formula applied to the ANDed bits,
  which overestimates the keys two filters share.
- Set operations and copy read their operands word by word without stopping writers. With a
  writer adding at the same moment the result holds each racing key entirely or in part; only
  the quiet case is tested.
- Statistics use `log1p` and `pow` from the C library: the last bits of an estimate may differ
  between glibc and musl. Compared with a relative tolerance, not for equality across builds.
- Pickle: protocols 2 to 5 on one interpreter. A pickle made by one Python version and read by
  another was not tried (the content is a snapshot and three names).
- Planted defects that crash instead of failing a test are not in the table: "unpickle accepts
  any class" (the refusal is asserted by one test), a copy that shares memory.
- The README's numbers are held against the library by `tests/test_readme.py`, and its four
  examples are run. Its sentences about power loss, NFS and other programs are statements of
  what was not tested, taken from this section.
- The C tests of the statistics were red first (37 failed checks against a stub), as were the
  Python statistics and set-operation tests (41 by assertion). Copy and pickle had no stub
  stage: their evidence is two planted defects.
- Test amendment 15 (found by the M9 fast checks): the C tests `readers_never_miss_a_key_...`
  (M3) failed their own "the readers really read" check once on a busy machine (reads <= 1000):
  the writer had added all 200,000 keys before the readers got a turn. The writer now waits
  for one read per hundred keys. Shown able to fail: a planted writer that shows a cleared
  word for about a microsecond gives some 5,500 misses, 3 runs of 3. A window of two
  instructions (the same defect without the delay) gave 0 misses: the test sees a writer that
  exposes a wrong word for hundreds of nanoseconds, not any transient whatever.

Added at M10 (ticket #12) - closed on the fast checks only (heavy gates pending, ticket #1):

- F1 as measured (`bench/baselines/m10-gate-rivals-cp313.json`, `bench/gate.py rivals`): 48 of
  48 must-win rows WIN, 0 INCONCLUSIVE, 0 LOSS, each from 15 of 15 clean pairs; 12 rows not
  run because the rival has no such operation. The closest row is rbloom, int keys, miss:
  ratio 1.45, interval from 1.31. In an earlier run on the same day two rows had no clean pair
  at all and were INCONCLUSIVE; they were WIN when measured again.
- F2 as measured (`m10-gate-large-cp313.json`): Blocked / Classic = 0.353, interval 0.319 to
  0.392, against the limit 0.75, on filters of 256.3 and 269.8 MiB, hits through
  `count_fixed`, 15 of 15 pairs.
- F3: baselines for 16 of our own rows are recorded (`m10-instructions-cp313.json`) with the
  compiler that built the extension and the Python version; a second and a third run were
  within 2 % on all 16. The 1.7 % movement of Python-level loops seen at M2 did not exceed
  the band in these runs; it leaves little room.
- All of this was measured with a wheel built on this machine (GCC 11.5.0), not with the
  manylinux-built wheel the requirement names, and on a machine that another project kept
  busy (load average 3 to 6). Preempted chunks are dropped, pairs alternate who goes first,
  and the verdicts held across runs; the absolute cycles moved by tens of percent between
  runs. The manylinux numbers belong to the final gate round.
- Tuning that was kept: batch adds (`update`, `add_fixed`) to a filter of 1 MiB or more
  prefetch, for writing, the words of the next 8 keys (32 blocks for Blocked). Measured on
  256 MiB filters, alternating builds: Classic add 448 -> 311 cycles per key, Blocked add
  109 -> 65; lookups unchanged. Tuning that was tried and dropped: the same for lookups -
  misses became about twice as slow and hits did not improve (the CPU overlaps independent
  loads by itself). Batch sizes 4, 8 and 16 were tried; 8 and 16 were alike.
- Not done: huge pages. The plan named them; this machine has transparent huge pages set to
  "always", so their effect cannot be measured here and nothing was added for systems where
  they are opt-in.
- The 1 MiB threshold for prefetching is a round number above the L2 cache of the test CPU
  (256 KiB), not a measured optimum; filters between cache size and 1 MiB were not measured.
- No rival was measured on a filter larger than the cache (report-only in the scenario
  table), and Counting, Scalable, file-backed and concurrent rows have instruction baselines
  only - no claim about their speed relative to anything.
- Single-key `add` and `in` on large filters cannot prefetch (one key per call) and were not
  tuned.
- Test amendment 16 (found by the M10 fast checks): `test_other_threads_run_during_a_long_update_`
  `over_a_c_iterable` required that the other thread never wait longer than a third of the call.
  With batch adds now faster the call takes a quarter of a second, and on the busy machine the
  other thread was once kept off the CPU for 0.119 s of 0.234 s. T6 asks for progress during
  the call, not for a bound on the wait: the test now requires the other thread to have run in
  at least three of the call's four quarters. Shown able to fail: planted defect
  `never-pauses` (the thread then runs in none).

Added at M11 (tickets #13, #14, #15) - the heavy gate round, what it found, and the release:

- The heavy round (R1) ran once, on commit `7d1fcb9`, on a machine that another project kept
  busy (load average 3 to 6), in 3 h 25 min. Results:

  | Step | Result |
  |---|---|
  | Coverage (Q1) | core 97.9 % lines, 94.3 % branches; binding 98.9 % lines, 85.0 % branches |
  | ASan + UBSan, Python suite | 1186 passed, 26 skipped, nothing reported |
  | TSan, C harness | 121 tests, 2938 checks, nothing reported |
  | valgrind, C harness | 121 tests, 2938 checks, nothing reported |
  | clang --analyze, clang-tidy | nothing reported (core and binding) |
  | Assertion density (Q3) | 5.22 over 471 tests |
  | Suite with the slow tests | 1233 passed, 16 skipped |
  | Planted defects, Python-visible | 61 of 61 detected |
  | Planted defects, C harness | 19 of 19 detected |
  | Planted decoder bugs under fuzzing | **10 of 11** - see below |
  | Fuzzing, 900 s per harness | nothing reported |
  | Mutation (Q2) | killed 258, timeout 9, survived 28, equivalent 2: rate 0.911 |
  | Dev suites | 3.9: 1214 passed; 3.14t: 1219; 3.15t: 1219 |
  | Planted defects on 3.14t without the GIL | 8 of 8 detected |
  | Installed wheel, nine interpreters | 3.10 to 3.15, 3.14t, 3.15t passed (1052 or 1054 each); **3.9: 1 failed** - see below |

- Finding 1 (ticket #15, a defect of the library): a long call starved other threads on
  builds with a GIL. It paused every 65,536 keys - about 4.8 ms for ints - and the
  interpreter's switch interval is 5 ms. CPython hands the GIL over for certain only to a
  thread whose timed wait has run out and which has then asked for it; every release wakes
  the waiting threads and their wait starts again, so with pauses faster than the interval the
  request was never made and the other thread got the GIL only when it won the race against
  the call taking it back. Measured before the fix (3.10.22, 120 paired runs): the other
  thread's longest wait during `update(range(3 * 10^6))` had a median of 57 ms (worst 159);
  during a pure-Python loop of the same length 13 ms (worst 66); it missed a whole quarter of
  the call in 22 of 120 updates and in none of the Python loops. `contains_many` did not pause
  at all: no other thread ran and no signal was seen until it returned. Fixed by T6a: pauses
  are paced by the clock, 1.5 switch intervals after the call last got the GIL. After the fix
  (3.13.7, 40 paired runs): median 11 ms (worst 45) against 5 ms (worst 27) for Python.
  The round saw it as one failure of
  `test_other_threads_run_during_a_long_update_over_a_c_iterable` on the installed 3.9 wheel.
- Test amendment 16 was a mistake, and is undone (amendment 17, in the same commit as the
  fix). The first failure of that test, at M10, was put down to the busy machine and the test
  was loosened from "never waits a third of the call" to "runs in three quarters of four".
  It was this defect. The bound is back next to the loosened one; both hold with the fix. The
  lesson is recorded on the ticket: a timing test that fails once on a loaded machine is
  measured against a control (here, Python code doing the same) before it is touched.
- Finding 2 (ticket #14, test tooling): the mutation runner started the C harness from a
  directory without `out/`, so the harness fell back to the system's temporary directory; a
  mutant that got a size wrong made a file of 6.6 to 9.0 GiB (holes are filled since H6), was
  stopped by the runner's timeout, and nothing removed the file. Three mutation runs left
  22.6 GiB in `/tmp` and filled the owner's disk. Q6 is the answer; the harness no longer has
  a fallback to `/tmp`.
- Finding 3 (test tooling): the planted off-by-one at the lower bound of the rate
  (`grid-lower-bound-off-by-one`) was missed by the fuzzer in one 60 s run and found in
  another, within the same round. The recipe harness was seeded with the 136-byte images of
  the other harnesses and allowed inputs of 4096 bytes: most mutations fell on bytes it reads
  as payload. It now has seeds that are recipes (16 bytes) and inputs of at most 64 bytes.
  Time to find that defect, 12 runs after the change: 2 to 20 s, median 5; its budget
  stays 60 s. With short seeds alone, and 4096-byte inputs, it was 9 of 10 within 60 s.
- Python 3.9 was dropped by the owner's decision during the round (R7): the 3.9 rows above are
  history. The oldest interpreter is 3.10.
- After the round the binding changed (the pacing of T6a), and tests and tools; nothing under
  `src/c/core` did. Run again on the changed tree: the C harness, the analyzers, lint, density,
  the suite with its slow tests, ASan + UBSan, coverage, both planted-defect tables (12 new
  entries for the pacing code), the planted decoder bugs (11 of 11), fuzzing for 120 s per
  harness, the dev suites on 3.10, 3.14t and 3.15t, and the whole suite inside every wheel's
  build container (R2). The results of these, the artifacts and their hashes are in
  `RELEASE.md` at the top of the repository, written after the wheels were built - this file is
  inside the source distribution and cannot describe it.
- Not run again after the fix: the full mutation run (a sample of 24 mutants went through the
  changed runner: 20 killed, 1 timeout, 2 survived, 1 identical, nothing left behind), valgrind
  and TSan (they see the core and the C harness only, which did not change but for where the
  harness puts its files), and fuzzing for 900 s.
- T6a rests on how CPython's GIL is handed over (a waiting thread asks after one interval; a
  release then waits for it). That was read in the 3.10 source and confirmed by measurement on
  3.10, 3.12 and 3.13; on 3.11, 3.14 and 3.15 with a GIL only the tests of T6c speak for it.
- The switch interval is read once per call: a call does not notice it being changed meanwhile.
- A signal interrupting a long call is tested for `update` and `add_fixed`. `contains_many`,
  `contains_fixed` and `count_fixed` are tested to pause at the same pace, not to be interrupted.
- On free-threaded builds T6b and T6c do not apply (no GIL) and are not run; the pauses are
  counted there as everywhere.
- The classifier is "Development Status :: 4 - Beta": the format is frozen from 1.0.0, but
  nothing has run this library in production.
- Added after the artifacts were built (this paragraph is in the repository, not in the source
  distribution): R2-R5 as measured are in `RELEASE.md`. In short: 16 wheels, each with the whole
  suite passing in its build container (939 to 941 passed, about 276 skipped); the eight
  manylinux wheels again on the build machine with the independent hash oracle installed (1056
  or 1057 passed each); `twine check` on all 17 files; F1 with the manylinux cp313 wheel 48 WIN
  of 48 measured rows (closest: fastbloom-rs int update 1.44 [1.26, 1.65]); F2 0.254
  [0.226, 0.286] against 0.75; F3 baseline recorded for GCC 14.2.1; T6b with the release wheels
  10 ms against 6 (3.10), 10 against 5 (3.12), 25 against 16 (3.13), medians of 40 paired runs.
  Results files: `bench/baselines/m11-*-cp313-manylinux.json`.
