/* Classic filter (SPEC 3.2): k probes per key over one array of bits.
 *
 *   x_i = h1 + i * (h2 | 1);  x_i ^= x_i >> 32;  x_i *= RBF_PROBE_MIX;
 *   position_i = high 64 bits of (x_i * units)
 *
 * Plain double hashing (without the two mixing steps) leaves the probes of one key
 * too regular: a 1,000-key filter at fpr 1e-6 measured 6.58x its target without them. */

static inline uint64_t rbf_mulhi(uint64_t a, uint64_t b) { return (uint64_t)(((unsigned __int128)a * b) >> 64); }

static inline uint64_t rbf_classic_mix(uint64_t x, uint64_t units) {
    x ^= x >> 32;
    x *= RBF_PROBE_MIX;
    return rbf_mulhi(x, units);
}

RBF_INTERNAL uint64_t rbf_classic_position(rbf_pair h, unsigned i, uint64_t units) {
    return rbf_classic_mix(h.h1 + (uint64_t)i * (h.h2 | 1), units);
}

/* The only writer (the caller holds the GIL or the filter's mutex): a load and a store per
 * probe. Readers may run at the same time; they see each word either before or after. */
RBF_INTERNAL int rbf_classic_add(uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1, missing = 0;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        uint64_t bit = UINT64_C(1) << (pos & 63);
        uint64_t old = rbf_word_load(&words[pos >> 6]);
        missing |= ~old & bit;
        rbf_word_store(&words[pos >> 6], old | bit);
    }
    return missing != 0;
}

/* Any number of writers: the OR is one atomic step, so a bit set by one writer cannot be
 * overwritten by another. A bit that is already set is left alone (no locked instruction,
 * and the cache line is not taken from the other writers). */
RBF_INTERNAL int rbf_classic_add_atomic(uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1, missing = 0;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        uint64_t bit = UINT64_C(1) << (pos & 63);
        uint64_t old = rbf_word_load(&words[pos >> 6]);
        if ((old & bit) == 0) old = rbf_word_fetch_or(&words[pos >> 6], bit);
        missing |= ~old & bit;
    }
    return missing != 0;
}

RBF_INTERNAL int rbf_classic_contains(const uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        if ((rbf_word_load(&words[pos >> 6]) & (UINT64_C(1) << (pos & 63))) == 0) return 0;
    }
    return 1;
}

/* Adding to a filter that does not fit the cache: every probe is a store to a line that has to
 * be fetched first, and the CPU fetches the lines of stores one after the other. The batch call
 * asks for the lines of the next few keys before it works on them, so that the fetches overlap.
 * Measured at M10 on a 256 MiB filter: about 620 -> 350 cycles per key. Lookups are left alone:
 * their loads are independent and the CPU overlaps them by itself (prefetching made misses
 * twice as slow and did nothing for hits). Below RBF_PREFETCH_MIN_BYTES it would be all cost. */
static void rbf_classic_prefetch_for_write(const uint64_t *words, uint64_t units, unsigned k, const rbf_pair *pairs,
                                           size_t n) {
    for (size_t i = 0; i < n; i++) {
        uint64_t x = pairs[i].h1, step = pairs[i].h2 | 1;
        for (unsigned j = 0; j < k; j++, x += step) __builtin_prefetch(&words[rbf_classic_mix(x, units) >> 6], 1);
    }
}

RBF_INTERNAL size_t rbf_classic_add_pairs(uint64_t *words, uint64_t units, unsigned k, const rbf_pair *pairs, size_t n,
                                          int atomic) {
    size_t added = 0, ahead = units / 8 >= RBF_PREFETCH_MIN_BYTES ? (size_t)RBF_PREFETCH_KEYS : n;
    for (size_t done = 0; done < n; done += ahead) {
        size_t end = n - done < ahead ? n : done + ahead;
        if (ahead < n) rbf_classic_prefetch_for_write(words, units, k, pairs + done, end - done);
        if (atomic) {
            for (size_t i = done; i < end; i++) added += (size_t)rbf_classic_add_atomic(words, units, k, pairs[i]);
        } else {
            for (size_t i = done; i < end; i++) added += (size_t)rbf_classic_add(words, units, k, pairs[i]);
        }
    }
    return added;
}

RBF_INTERNAL size_t rbf_classic_contains_pairs(const uint64_t *words, uint64_t units, unsigned k,
                                               const rbf_pair *pairs, size_t n, uint8_t *out) {
    size_t present = 0;
    for (size_t i = 0; i < n; i++) {
        int hit = rbf_classic_contains(words, units, k, pairs[i]);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}
