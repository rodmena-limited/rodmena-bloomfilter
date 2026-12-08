/* Blocked filter (SPEC 3.3): one cache line per key.
 *
 *   block  = high 64 bits of (h1 * nblocks);  a block is 8 sectors of 64 bits
 *   x      = low 32 bits of h2 for sectors 0-3, high 32 bits for sectors 4-7
 *   p      = (uint32)(x * C[sector])
 *   bits   = p >> 26, and for s >= 2 (p >> 20) & 63, and for s = 3 (p >> 14) & 63
 *
 * The scalar code is the definition; the AVX2 code must give the same bits. This file and
 * rbf_blocked_avx2.c hold the writers; the lookups are in rbf_probe.c, shared with the views. */

static const uint32_t rbf_blocked_c[8] = {RBF_BLOCKED_C0, RBF_BLOCKED_C1, RBF_BLOCKED_C2, RBF_BLOCKED_C3,
                                          RBF_BLOCKED_C4, RBF_BLOCKED_C5, RBF_BLOCKED_C6, RBF_BLOCKED_C7};

RBF_INTERNAL uint64_t rbf_blocked_units(uint64_t capacity, unsigned grid) {
    uint64_t bpk_q16 = rbf_blocked_bpk_q16_table[grid - RBF_BLOCKED_GRID_MIN];
    /* ceil(capacity * bits-per-key / 512). capacity <= 2^40 and bpk_q16 < 2^24: no overflow. */
    uint64_t blocks = (capacity * bpk_q16 + ((UINT64_C(1) << 25) - 1)) >> 25;
    return blocks > 0 ? blocks : 1;
}

RBF_INTERNAL rbf_status rbf_params_blocked(rbf_params *p, uint64_t capacity, double fpr, uint64_t seed) {
    return rbf_params_init(p, RBF_KIND_BLOCKED, capacity, fpr, seed);
}

/* The bits of sector j for a key whose half of h2 is x. */
static inline uint64_t rbf_blocked_mask(uint32_t x, unsigned j, unsigned s) {
    uint32_t p = x * rbf_blocked_c[j];
    uint64_t mask = UINT64_C(1) << (p >> 26);
    if (s >= 2) mask |= UINT64_C(1) << ((p >> 20) & 63);
    if (s >= 3) mask |= UINT64_C(1) << ((p >> 14) & 63);
    return mask;
}

static inline uint32_t rbf_blocked_half(uint64_t h2, unsigned j) { return (uint32_t)(j < 4 ? h2 : h2 >> 32); }

/* The only writer: a load and a store per sector (see rbf_classic_add). */
RBF_INTERNAL int rbf_blocked_add(uint64_t *words, uint64_t nblocks, unsigned s, rbf_pair h) {
    uint64_t *block = words + 8 * rbf_mulhi(h.h1, nblocks), missing = 0;
    for (unsigned j = 0; j < 8; j++) {
        uint64_t mask = rbf_blocked_mask(rbf_blocked_half(h.h2, j), j, s);
        uint64_t old = rbf_word_load(&block[j]);
        missing |= mask & ~old;
        rbf_word_store(&block[j], old | mask);
    }
    return missing != 0;
}

/* Any number of writers: one atomic OR per sector that still lacks a bit. */
RBF_INTERNAL int rbf_blocked_add_atomic(uint64_t *words, uint64_t nblocks, unsigned s, rbf_pair h) {
    uint64_t *block = words + 8 * rbf_mulhi(h.h1, nblocks), missing = 0;
    for (unsigned j = 0; j < 8; j++) {
        uint64_t mask = rbf_blocked_mask(rbf_blocked_half(h.h2, j), j, s);
        uint64_t old = rbf_word_load(&block[j]);
        if ((old & mask) != mask) old = rbf_word_fetch_or(&block[j], mask);
        missing |= mask & ~old;
    }
    return missing != 0;
}

#include "core/rbf_blocked_avx2.c"

static size_t rbf_blocked_add_run(uint64_t *words, uint64_t nblocks, unsigned s, const rbf_pair *pairs, size_t n,
                                  int atomic) {
    size_t added = 0;
    if (atomic) {
        for (size_t i = 0; i < n; i++) added += (size_t)rbf_blocked_add_atomic(words, nblocks, s, pairs[i]);
        return added;
    }
#ifdef RBF_HAVE_AVX2_CODE
    if (rbf_cpu_impl() == RBF_IMPL_AVX2) return rbf_blocked_add_pairs_avx2(words, nblocks, s, pairs, n);
#endif
    for (size_t i = 0; i < n; i++) added += (size_t)rbf_blocked_add(words, nblocks, s, pairs[i]);
    return added;
}

/* As for Classic (rbf_classic.c): adding to a filter larger than the cache asks for the blocks of
 * the next keys before it works on them. One block is one cache line, so more keys go ahead. */
#define RBF_BLOCKED_PREFETCH_KEYS ((size_t)4 * RBF_PREFETCH_KEYS)

static void rbf_blocked_prefetch_for_write(const uint64_t *words, uint64_t nblocks, const rbf_pair *pairs, size_t n) {
    for (size_t i = 0; i < n; i++) __builtin_prefetch(words + 8 * rbf_mulhi(pairs[i].h1, nblocks), 1);
}

RBF_INTERNAL size_t rbf_blocked_add_pairs(uint64_t *words, uint64_t nblocks, unsigned s, const rbf_pair *pairs, size_t n,
                                          int atomic) {
    if (nblocks * 64 < RBF_PREFETCH_MIN_BYTES) return rbf_blocked_add_run(words, nblocks, s, pairs, n, atomic);
    size_t added = 0;
    for (size_t done = 0; done < n; done += RBF_BLOCKED_PREFETCH_KEYS) {
        size_t m = n - done < RBF_BLOCKED_PREFETCH_KEYS ? n - done : RBF_BLOCKED_PREFETCH_KEYS;
        rbf_blocked_prefetch_for_write(words, nblocks, pairs + done, m);
        added += rbf_blocked_add_run(words, nblocks, s, pairs + done, m, atomic);
    }
    return added;
}

/* Kept a function of its own, as 1.0.0 had it. The compiler has built add(key) three ways on
 * the 3.13 wheel, and fewer instructions were not fewer cycles. Called like this, an add of 16
 * bytes takes 432 instructions and 130 cycles (1.0.0: 409 and 128). With the write of all three
 * kinds inline and the count known to be 1 it took 371 instructions and 141 cycles, and the
 * Blocked filter's add 105 cycles where 1.0.0 takes 79 (SPEC 17 L20). */
__attribute__((noinline)) RBF_INTERNAL size_t rbf_filter_add_pairs(const rbf_params *p, uint64_t *words,
                                                                   const rbf_pair *pairs, size_t n, int atomic) {
    if (p->kind == RBF_KIND_BLOCKED) return rbf_blocked_add_pairs(words, p->units, p->k_or_s, pairs, n, atomic);
    if (p->kind == RBF_KIND_COUNTING) return rbf_counting_add_pairs(words, p->units, p->k_or_s, pairs, n);
    return rbf_classic_add_pairs(words, p->units, p->k_or_s, pairs, n, atomic);
}

/* The lookups of all three kinds over a filter's own words: aligned, and read with an atomic
 * load because writers may be at work (rbf_probe.c; rbf_view.c holds the other instance). */
#define RBF_PROBE_NAME(base) base
#define RBF_PROBE_WORDS const uint64_t *
#define RBF_PROBE_LOAD(words, index) rbf_word_load(&(words)[index])
#define RBF_PROBE_AT(words, index) ((const void *)&(words)[index])
#include "core/rbf_probe.c"
#undef RBF_PROBE_NAME
#undef RBF_PROBE_WORDS
#undef RBF_PROBE_LOAD
#undef RBF_PROBE_AT
