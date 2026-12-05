/* Counting filter (SPEC 3.2): the probes of Classic over 4-bit counters, so a key can be taken
 * out again. Counter `pos` is nibble `pos & 15` of word `pos >> 4`.
 *
 * A counter that reaches 15 stays there for good: it no longer knows how many keys share it, so
 * lowering it could lose one of them. Such a counter costs a permanently occupied position and
 * never a missed key.
 *
 * One writer at a time, always (the binding sees to it). A word is read, changed and written
 * back in separate steps; readers may run meanwhile and see each word before or after. */

RBF_INTERNAL uint64_t rbf_counting_units(uint64_t capacity, unsigned grid) {
    uint64_t bpk_q16 = rbf_classic_bpk_q16_table[grid - RBF_GRID_MIN];
    /* As rbf_classic_units, rounded to 16 counters (one word) instead of 64 bits. */
    uint64_t counters = (capacity * bpk_q16 + 65535) / 65536 + rbf_classic_k_table[grid - RBF_GRID_MIN];
    return (counters + 15) & ~UINT64_C(15);
}

static inline unsigned rbf_counter_shift(uint64_t pos) { return (unsigned)(pos & 15) * 4; }

static inline uint64_t rbf_counter_load(const uint64_t *words, uint64_t pos) {
    return (rbf_word_load(&words[pos >> 4]) >> rbf_counter_shift(pos)) & 15;
}

RBF_INTERNAL int rbf_counting_add(uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1;
    bool missing = false;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        uint64_t word = rbf_word_load(&words[pos >> 4]);
        uint64_t count = (word >> rbf_counter_shift(pos)) & 15;
        missing = missing || count == 0;
        /* below 15 the nibble cannot carry into its neighbour */
        if (count < 15) rbf_word_store(&words[pos >> 4], word + (UINT64_C(1) << rbf_counter_shift(pos)));
    }
    return missing;
}

RBF_INTERNAL int rbf_counting_contains(const uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1;
    for (unsigned i = 0; i < k; i++, x += step) {
        if (rbf_counter_load(words, rbf_classic_mix(x, units)) == 0) return 0;
    }
    return 1;
}

RBF_INTERNAL int rbf_counting_remove(uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    /* All of the key's counters or none: look first, lower afterwards. */
    if (!rbf_counting_contains(words, units, k, h)) return 0;
    uint64_t x = h.h1, step = h.h2 | 1;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        uint64_t word = rbf_word_load(&words[pos >> 4]);
        uint64_t count = (word >> rbf_counter_shift(pos)) & 15;
        /* 0: two probes of this key share a counter that held one count (the key was never added).
         * 15: saturated, stays. */
        if (count >= 1 && count <= 14) rbf_word_store(&words[pos >> 4], word - (UINT64_C(1) << rbf_counter_shift(pos)));
    }
    return 1;
}

RBF_INTERNAL size_t rbf_counting_add_pairs(uint64_t *words, uint64_t units, unsigned k, const rbf_pair *pairs, size_t n) {
    size_t added = 0;
    for (size_t i = 0; i < n; i++) added += (size_t)rbf_counting_add(words, units, k, pairs[i]);
    return added;
}

RBF_INTERNAL size_t rbf_counting_contains_pairs(const uint64_t *words, uint64_t units, unsigned k,
                                                const rbf_pair *pairs, size_t n, uint8_t *out) {
    size_t present = 0;
    for (size_t i = 0; i < n; i++) {
        int hit = rbf_counting_contains(words, units, k, pairs[i]);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}
