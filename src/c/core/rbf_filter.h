/* Filter parameters, sizing (SPEC 3.4), header format (SPEC 4), Classic probes (SPEC 3.2). */
#ifndef RBF_FILTER_H
#define RBF_FILTER_H

#include <stddef.h>
#include <stdint.h>

#define RBF_HEADER_BYTES 128
#define RBF_FORMAT_VERSION 1
#define RBF_KIND_CLASSIC 1
#define RBF_KIND_BLOCKED 2
#define RBF_KIND_COUNTING 3
#define RBF_KIND_SCALABLE 4
#define RBF_FILE_SNAPSHOT 1
#define RBF_FILE_LIVE 2
#define RBF_CAPACITY_MAX (UINT64_C(1) << 40)

/* Every status of the library, with the kind of Python exception the binding raises for it
 * (ext_error.c). The enum, the names and the mapping all come from this one list: a status
 * cannot be added without a name and a class. 0 is success. The first block is what the core
 * returns; the second is raised by the binding itself. Numbers are not stable across releases:
 * callers see the name. */
#define RBF_STATUS_LIST(X)                                                                           \
    X(RBF_OK, NONE)                                                                                  \
    X(RBF_E_CAPACITY, VALUE)  /* capacity outside 1 .. 2^40 */                                       \
    X(RBF_E_FPR, VALUE)       /* fpr outside [2^-30, 0.5], or not a number */                        \
    X(RBF_E_MAGIC, CORRUPT)   /* not one of our files */                                             \
    X(RBF_E_VERSION, VALUE)   /* a format version this build does not read */                        \
    X(RBF_E_CHECKSUM, CORRUPT) /* header checksum mismatch */                                        \
    X(RBF_E_FIELD, CORRUPT)   /* checksum fine, but a field is out of range or inconsistent */       \
    X(RBF_E_SHORT, CORRUPT)   /* fewer bytes than a header */                                        \
    X(RBF_E_FILETYPE, VALUE)  /* a live file where a snapshot is expected, or the reverse */         \
    X(RBF_E_LENGTH, CORRUPT)  /* the length differs from what the header declares */                 \
    X(RBF_E_PAYLOAD, CORRUPT) /* payload checksum mismatch */                                        \
    X(RBF_E_OS, OS)           /* a system call failed: errno says which way (M5) */                  \
    X(RBF_E_LOCKED, LOCKED)   /* another writer holds the file */                                    \
    X(RBF_E_NFS, OS)          /* writers are not allowed on NFS: its locks cannot be relied on */    \
    X(RBF_E_KIND, VALUE)      /* a valid file of another filter kind */                              \
    X(RBF_E_OWNFILE, VALUE)   /* save() onto the live file the filter itself lives in */             \
    X(RBF_E_FULL, OVERFLOW)   /* a Scalable filter that cannot open another stage (M8) */            \
    X(RBF_E_NOMEM, MEMORY)    /* memory could not be had */                                          \
    X(RBF_E_OFFSETS, VALUE)   /* the offsets of *_var are not n + 1 rising positions in the keys */  \
    X(RBF_E_TYPE, TYPE)       /* an argument of a type the call does not take */                     \
    X(RBF_E_ARG, VALUE)       /* an argument value outside what the call takes */                    \
    X(RBF_E_BUFFER, BUFFER)   /* a buffer that is not C-contiguous */                                \
    X(RBF_E_CLOSED, STATE)    /* the filter was closed */                                            \
    X(RBF_E_FORKED, STATE)    /* a file-backed filter in a forked child */                           \
    X(RBF_E_READONLY, READONLY) /* a change to a filter opened read-only, or to a view */            \
    X(RBF_E_MODE, STATE)      /* an operation this filter's mode does not have */                    \
    X(RBF_E_MISMATCH, VALUE)  /* two filters that were not made with the same arguments */           \
    X(RBF_E_ENCODING, UNICODE) /* a str key that has no UTF-8 encoding */

typedef enum {
#define RBF_STATUS_MEMBER(name, cls) name,
    RBF_STATUS_LIST(RBF_STATUS_MEMBER)
#undef RBF_STATUS_MEMBER
    RBF_STATUS__COUNT
} rbf_status;

/* "RBF_E_FIELD" for RBF_E_FIELD; "RBF_E_UNKNOWN" for a number that is no status. */
RBF_INTERNAL const char *rbf_status_name(rbf_status status);

typedef struct {
    uint8_t kind;   /* RBF_KIND_* */
    uint8_t k_or_s; /* probes per key (Classic, Counting) or bits per sector (Blocked) */
    uint16_t grid;  /* fpr grid index j: fpr = 2^(-j/32) */
    uint64_t seed;
    uint64_t capacity;
    uint64_t units;         /* bits (Classic), counters (Counting), blocks (Blocked) */
    uint64_t payload_bytes; /* always a multiple of 8 */
} rbf_params;

/* Grid index of the largest grid fpr <= `fpr`; -1 unless 2^-30 <= fpr <= 0.5. */
RBF_INTERNAL int rbf_grid_index(double fpr);
/* The fpr of a grid index in RBF_GRID_MIN .. RBF_GRID_MAX. */
RBF_INTERNAL double rbf_grid_fpr(unsigned grid);
/* Size in bits of a Classic filter: ceil(capacity * bpk_q16 / 65536) + k, rounded up to 64. */
RBF_INTERNAL uint64_t rbf_classic_units(uint64_t capacity, unsigned grid);
/* Fill in every field for a Classic filter. RBF_E_CAPACITY / RBF_E_FPR leave *p untouched. */
RBF_INTERNAL rbf_status rbf_params_classic(rbf_params *p, uint64_t capacity, double fpr, uint64_t seed);

RBF_INTERNAL void rbf_header_encode(const rbf_params *p, uint8_t file_type, uint8_t out[RBF_HEADER_BYTES]);
/* Decode and fully validate a header. On RBF_OK every field of *p is consistent with the
 * sizing table, so payload_bytes can be trusted before anything is allocated. */
RBF_INTERNAL rbf_status rbf_header_decode(const uint8_t in[RBF_HEADER_BYTES], rbf_params *p, uint8_t *file_type);

/* The format version a header claims (meaningful once magic and checksum are known good). */
RBF_INTERNAL unsigned rbf_header_version(const uint8_t in[RBF_HEADER_BYTES]);

/* A snapshot is header + payload + XXH3-64 of the payload (integrity, not authentication). */
#define RBF_TRAILER_BYTES 8
RBF_INTERNAL uint64_t rbf_snapshot_bytes(const rbf_params *p);
/* Write a snapshot of `payload` into `out` (rbf_snapshot_bytes(p) bytes). The checksum is taken
 * over the copy, so a writer racing with this cannot produce a snapshot that fails to load. */
RBF_INTERNAL void rbf_snapshot_write(const rbf_params *p, const void *payload, uint8_t *out);
/* The same for a payload that writers may be changing meanwhile: copied a word at a time, each
 * word with one load (rbf_atomic.h). */
RBF_INTERNAL void rbf_snapshot_write_shared(const rbf_params *p, const uint64_t *words, uint8_t *out);
/* Validate a complete snapshot image without allocating anything. On RBF_OK *p is filled and
 * the payload is the p->payload_bytes bytes at data + RBF_HEADER_BYTES; otherwise *p is untouched. */
RBF_INTERNAL rbf_status rbf_snapshot_check(const uint8_t *data, size_t len, rbf_params *p);
/* The same, and *version is the format version the header declares (0 if there is no header):
 * what to say when the status is RBF_E_VERSION. Every header field is read from `data` once. */
RBF_INTERNAL rbf_status rbf_snapshot_check_seen(const uint8_t *data, size_t len, rbf_params *p, unsigned *version);

/* Probe i of a key in a Classic filter of `units` bits. */
/* Fills k_or_s, units and payload_bytes from kind, capacity and grid (capacity and grid
 * already in range). Returns 0 if this release does not build the kind, or the kind does not
 * take that grid point. This is the one place sizes come from: constructors and the header
 * check both use it. Kind 4 (Scalable) is the exception: its k_or_s (the kind of its stages) and
 * units (how many) are given, and only the payload length follows from them. */
RBF_INTERNAL int rbf_params_derive(rbf_params *p);
RBF_INTERNAL rbf_status rbf_params_init(rbf_params *p, uint8_t kind, uint64_t capacity, double fpr, uint64_t seed);

/* --- Blocked (SPEC 3.3): blocks of 512 bits = 8 sectors of 64; a key sets s bits in every
 * sector of one block. `nblocks` blocks start at `words`. --- */
RBF_INTERNAL uint64_t rbf_blocked_units(uint64_t capacity, unsigned grid); /* grid >= RBF_BLOCKED_GRID_MIN */
/* As rbf_params_classic; RBF_E_FPR also for a rate above 2^-4. */
RBF_INTERNAL rbf_status rbf_params_blocked(rbf_params *p, uint64_t capacity, double fpr, uint64_t seed);
RBF_INTERNAL int rbf_blocked_add(uint64_t *words, uint64_t nblocks, unsigned s, rbf_pair h);
RBF_INTERNAL int rbf_blocked_add_atomic(uint64_t *words, uint64_t nblocks, unsigned s, rbf_pair h);
RBF_INTERNAL int rbf_blocked_contains(const uint64_t *words, uint64_t nblocks, unsigned s, rbf_pair h);
/* Batches: the AVX2 path when the CPU has it (never for atomic adds), else the scalar one. */
RBF_INTERNAL size_t rbf_blocked_add_pairs(uint64_t *words, uint64_t nblocks, unsigned s, const rbf_pair *pairs, size_t n,
                                          int atomic);
RBF_INTERNAL size_t rbf_blocked_contains_pairs(const uint64_t *words, uint64_t nblocks, unsigned s,
                                               const rbf_pair *pairs, size_t n, uint8_t *out);

/* Batch adds to a filter of at least this many bytes prefetch the words of RBF_PREFETCH_KEYS keys
 * at a time before working on them (rbf_classic.c). Smaller filters sit in the cache. */
#ifndef RBF_PREFETCH_MIN_BYTES
#define RBF_PREFETCH_MIN_BYTES ((uint64_t)1 << 20)
#endif
#ifndef RBF_PREFETCH_KEYS
#define RBF_PREFETCH_KEYS 8
#endif

/* --- Counting (SPEC 3.2): the probes of Classic over 4-bit counters; counter `pos` is nibble
 * `pos & 15` of word `pos >> 4`. One writer at a time, always. --- */
/* Number of counters: the Classic formula, rounded up to a multiple of 16 (whole words). */
RBF_INTERNAL uint64_t rbf_counting_units(uint64_t capacity, unsigned grid);
/* Raise each of the key's counters once per probe; one that reaches 15 stays there for good.
 * Returns 1 if one of them was 0 before (the key was definitely new). */
RBF_INTERNAL int rbf_counting_add(uint64_t *words, uint64_t units, unsigned k, rbf_pair h);
/* Take a key out: returns 0 and changes nothing if one of its counters is 0; otherwise lowers
 * each counter that stands at 1..14 once per probe and returns 1. */
RBF_INTERNAL int rbf_counting_remove(uint64_t *words, uint64_t units, unsigned k, rbf_pair h);
/* 1 if none of the key's counters is 0. Safe while the one writer writes. */
RBF_INTERNAL int rbf_counting_contains(const uint64_t *words, uint64_t units, unsigned k, rbf_pair h);
RBF_INTERNAL size_t rbf_counting_add_pairs(uint64_t *words, uint64_t units, unsigned k, const rbf_pair *pairs, size_t n);
RBF_INTERNAL size_t rbf_counting_contains_pairs(const uint64_t *words, uint64_t units, unsigned k,
                                                const rbf_pair *pairs, size_t n, uint8_t *out);

/* --- Any kind: what the binding calls. --- */
RBF_INTERNAL size_t rbf_filter_add_pairs(const rbf_params *p, uint64_t *words, const rbf_pair *pairs, size_t n,
                                         int atomic);
RBF_INTERNAL size_t rbf_filter_contains_pairs(const rbf_params *p, const uint64_t *words, const rbf_pair *pairs,
                                              size_t n, uint8_t *out);

RBF_INTERNAL uint64_t rbf_classic_position(rbf_pair h, unsigned i, uint64_t units);
/* Set the key's k bits. Returns 1 if at least one was not set before (the key was definitely new). */
RBF_INTERNAL int rbf_classic_add(uint64_t *words, uint64_t units, unsigned k, rbf_pair h);
/* 1 if all of the key's k bits are set. Safe while others write. */
RBF_INTERNAL int rbf_classic_contains(const uint64_t *words, uint64_t units, unsigned k, rbf_pair h);
/* rbf_classic_add for several writers at once: no bit is ever lost. Returns 1 if this call
 * set at least one bit that was clear. (rbf_classic_add itself assumes it is the only writer.) */
RBF_INTERNAL int rbf_classic_add_atomic(uint64_t *words, uint64_t units, unsigned k, rbf_pair h);
/* Add n hashed keys; `atomic` selects the several-writers primitive. Returns how many were new. */
RBF_INTERNAL size_t rbf_classic_add_pairs(uint64_t *words, uint64_t units, unsigned k, const rbf_pair *pairs, size_t n,
                                          int atomic);
/* Test n hashed keys. Returns how many are present; if `out` is not NULL, out[i] is 1 or 0. */
RBF_INTERNAL size_t rbf_classic_contains_pairs(const uint64_t *words, uint64_t units, unsigned k,
                                               const rbf_pair *pairs, size_t n, uint8_t *out);

#endif
