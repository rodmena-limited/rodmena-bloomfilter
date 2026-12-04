# SPEC 1 — rodmena-bloomfilter v1

Ticket: issuedb #1 (epic). Milestone tickets #2-#13 (M0-M11) are blocked in sequence.
Status: living document. Any change is recorded as a comment on #1 and made here in the
same commit.

`rodmena-bloomfilter` (import `rodmena_bloomfilter`) is a C-core Bloom filter family for
CPython 3.9-3.15 on Linux x86_64 with zero runtime dependencies.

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
  (2,17), (2,25), (3,12), (3,16)} over >= 40,000 trials each.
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
- **C12** (UNWNT) If a key is of unsupported type or a non-contiguous or multi-byte buffer,
  then the library shall raise `TypeError`; if a `str` holds a lone surrogate,
  `UnicodeEncodeError`.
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
  shall succeed, including while a forked child of that writer is alive.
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
  serialised by the GIL or, on free-threaded builds, by a per-object mutex.
- **T3** (UBIQ) A key whose `add` has returned shall never be reported absent by a concurrent
  reader (`in`, `contains_many`, `contains_fixed`, `count_fixed`), in either mode.
- **T4** (EVENT) When `close()` is called, it shall return only after every write in flight
  has finished; afterwards every method shall raise `ValueError("filter is closed")`, `closed`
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
- **T7** (UNWNT) If `clear()` is called on a `concurrent=True` filter, then the library shall
  raise `ValueError`.
- **T8** (UBIQ) On free-threaded builds, importing the library shall not enable the GIL.
- **Controls:** a build whose atomic OR is a plain load and store shall fail T1; a
  free-threaded build without the mutex shall fail T2; the C harness's own race control (plain
  `|=` from 4 threads) shall lose bits.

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
| Thread safety | Relaxed atomic word access; writers under GIL / PyMutex; opt-in lock-free | Always atomic: every insert pays, Blocked loses SIMD stores. Single-writer only: unsafe on free-threaded builds. Critical sections: suspended across GIL release, not exclusive. |
| Lock scope | Hash outside the lock, bit-setting inside | Lock around the whole call: deadlocks when a user iterable re-enters the filter. |
| Quiescence for `close()` (M3) | An in-flight counter only where no lock covers the writer: GIL-released `add_fixed`, and every writer of a concurrent filter on free-threaded builds. Writer: count in, then read `closed`; `close()`: set `closed`, then wait for the count (both sequentially consistent) | Counting every `add` on every build: two locked instructions per key where the GIL or the mutex already gives the guarantee. A reader count: readers only read memory that stays valid until dealloc. |
| GIL release (M3) | `*_fixed` calls of >= 4096 items: tests always, adds only on a concurrent filter | Releasing for every call: after a release the GIL can take a full switch interval (5 ms) to come back, far longer than a short call. Releasing for adds to a non-concurrent filter: its writers are serialised by the GIL itself. |
| Pauses in long calls (M3) | Every 65,536 keys (256 chunks, a few ms): run signal handlers, give up the GIL once | Never: a C iterable or a large buffer blocks every other thread and Ctrl-C for the whole call (shown by the `never-pauses` degenerate build). Every chunk: a waiting thread is handed the GIL after each 256 keys, so the call would get a small share of the time (reasoned from the GIL's hand-over rule, not measured). |
| Lifetime | Free and unmap only in `tp_dealloc`; `close()` disables the handle | Overlaying the mapping at `close()`: 272 wrong answers in 7.28 M racing reads (measured). Unmap at `close()`: use-after-unmap from GIL-released batch calls. |
| Process lock | `flock` + explicit unlock + fd registry closed in the fork child + `MADV_DONTFORK` | `flock` alone: a forked child pins the lock (measured). POSIX `fcntl` locks: dropped when any fd for the file is closed; no same-process exclusion. |
| File creation | `posix_fallocate` + link into place | Sparse `ftruncate`: ENOSPC arrives as SIGBUS at write time. |
| Build | One translation unit, `-march=x86-64` everywhere | LTO: slower builds, toolchain variance. Per-file flags: setuptools applies one flag set per extension. Local default `-march`: newer than the release image. |
| Wheels | Per-version, x86_64, cibuildwheel 4.3.5 | abi3: drops 3.9/3.10 and the fastest call conventions. aarch64: cannot be verified here. |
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

### 3.4 Sizing

Grid `g_j = 2^(-j/32)`. Effective fpr = largest `g_j <= requested`. User range j = 32..960;
table range j = 32..1360. Table row: Classic `(k, bpk_q16)`, Blocked `(s, bpk_q16)`,
Blocked sigma for C5.

- Classic units (bits): `ceil(n * bpk_q16 / 65536) + k`, rounded up to a multiple of 64.
- Counting units (4-bit counters): the same formula, rounded up to a multiple of 16, so the
  payload is whole 64-bit words.
- Blocked: `nblocks = max(1, ceil(n * bpk_q16 / 65536 / 512))`.
- Scalable: stage i capacity `initial << i`, grid index `j0 + 88 + 8*i`, at most 40 stages.

Measured at M2 with the exact occupancy recurrence (`tools/gen_sizing.py`): over 233 grid
points and n in {1, 2, 5, 20}, the formula without `+ k` exceeds the target at 232 points;
with it at none (worst ratio 0.985). The table and a golden list of 117 `(capacity, fpr) ->
size` answers (`tests/fixtures/sizing_golden.json`) are generated with 60-digit decimal
arithmetic and committed; the tests compare both with the generator and every build with the
golden list.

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

- C3 and C5 and C8 are verified for Classic only; Blocked and Counting follow in M4 and M7.
- C9 (byte-identical snapshot) is verified for Classic on gcc builds of glibc and musl wheels.
  There is no clang-built wheel, and no AVX2 path exists yet.
- The golden snapshot's bits come from the pure-Python model and its checksums from PyPI
  `xxhash`; the sizes in it come from our own generator, which has no external reference
  beyond the hand-worked rows in `tests/test_sizing.py`.
- P2 is covered only as far as M2 needs: truncation, extension, every single-bit flip of a
  144-byte snapshot, sampled flips of a larger one, 21 forged-but-sealed headers. Fuzzing and
  the allocation bound under arbitrary input are M6.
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
- The per-key cost of the new closed check and write section in `add` and `in` has not been
  measured; the rival table is re-taken at the next full tier (M5).
- A second `__init__` call is not rejected: it does nothing (tested), because the type has no
  `tp_init` of its own.

