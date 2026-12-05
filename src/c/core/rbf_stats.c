/* What a filter can say about itself from its bits (SPEC 3.5), and the word-wise set operations.
 * Estimates, in floating point: unlike the sizes, they need not be the same to the last bit on
 * every C library. Reads are word loads, so all of this is safe beside writers; a number taken
 * while keys are being added describes some moment in between. */
#include <math.h>

static uint64_t rbf_popcount_words(const uint64_t *words, size_t n) {
    uint64_t bits = 0;
    for (size_t i = 0; i < n; i++) bits += (uint64_t)__builtin_popcountll(rbf_word_load(&words[i]));
    return bits;
}

/* Counters that are not zero: a nibble's four bits folded onto its lowest, then counted. */
static uint64_t rbf_nonzero_nibbles(const uint64_t *words, size_t n) {
    uint64_t count = 0;
    for (size_t i = 0; i < n; i++) {
        uint64_t w = rbf_word_load(&words[i]);
        w |= w >> 1;
        w |= w >> 2;
        count += (uint64_t)__builtin_popcountll(w & UINT64_C(0x1111111111111111));
    }
    return count;
}

RBF_INTERNAL uint64_t rbf_filter_positions(const rbf_params *p) {
    return p->kind == RBF_KIND_BLOCKED ? p->units * 512 : p->units;
}

RBF_INTERNAL uint64_t rbf_filter_occupied(const rbf_params *p, const uint64_t *words) {
    size_t n = (size_t)(p->payload_bytes / 8);
    return p->kind == RBF_KIND_COUNTING ? rbf_nonzero_nibbles(words, n) : rbf_popcount_words(words, n);
}

RBF_INTERNAL double rbf_filter_estimate_count(const rbf_params *p, uint64_t occupied) {
    double m = (double)rbf_filter_positions(p);
    /* A filter with every position taken says "at least this many": the estimate for one position short of full. */
    double x = occupied >= rbf_filter_positions(p) ? m - 1 : (double)occupied;
    double per_key = p->k_or_s; /* positions a key takes, as a share of m per unit of -ln(1 - x/m) */
    if (p->kind == RBF_KIND_BLOCKED) per_key = 512.0 * (1.0 - pow(63.0 / 64.0, p->k_or_s));
    return -(m / per_key) * log1p(-x / m);
}

RBF_INTERNAL double rbf_filter_estimated_fpr(const rbf_params *p, const uint64_t *words) {
    if (p->kind != RBF_KIND_BLOCKED) {
        return pow((double)rbf_filter_occupied(p, words) / (double)p->units, p->k_or_s);
    }
    /* Blocked: a key falls into one block and needs s bits (drawn with replacement) in each of its
     * eight sectors: the mean over the blocks of the product over the sectors. */
    double sum = 0;
    for (uint64_t block = 0; block < p->units; block++) {
        double all = 1;
        for (unsigned j = 0; j < 8; j++) {
            double share = (double)__builtin_popcountll(rbf_word_load(&words[block * 8 + j])) / 64.0;
            all *= pow(share, p->k_or_s);
        }
        sum += all;
    }
    return sum / (double)p->units;
}

/* dst = a | b (or a & b), word by word, n words. dst may be a or b. */
RBF_INTERNAL void rbf_words_or(uint64_t *dst, const uint64_t *a, const uint64_t *b, size_t n) {
    for (size_t i = 0; i < n; i++) rbf_word_store(&dst[i], rbf_word_load(&a[i]) | rbf_word_load(&b[i]));
}

RBF_INTERNAL void rbf_words_and(uint64_t *dst, const uint64_t *a, const uint64_t *b, size_t n) {
    for (size_t i = 0; i < n; i++) rbf_word_store(&dst[i], rbf_word_load(&a[i]) & rbf_word_load(&b[i]));
}

/* The same for a Scalable filter: sums over the stages in use. */
RBF_INTERNAL void rbf_scalable_fill(const rbf_scalable *s, uint64_t *occupied, uint64_t *positions) {
    uint32_t count = __atomic_load_n(&s->count, __ATOMIC_ACQUIRE);
    *occupied = *positions = 0;
    for (uint32_t i = 0; i < count; i++) {
        *occupied += rbf_filter_occupied(&s->stages[i].params, s->stages[i].words);
        *positions += rbf_filter_positions(&s->stages[i].params);
    }
}

RBF_INTERNAL double rbf_scalable_estimated_fpr(const rbf_scalable *s) {
    uint32_t count = __atomic_load_n(&s->count, __ATOMIC_ACQUIRE);
    double none = 1; /* a key is reported if any stage reports it */
    for (uint32_t i = 0; i < count; i++) none *= 1.0 - rbf_filter_estimated_fpr(&s->stages[i].params, s->stages[i].words);
    return 1.0 - none;
}
