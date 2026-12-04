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

RBF_INTERNAL int rbf_classic_add(uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1, missing = 0;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        uint64_t bit = UINT64_C(1) << (pos & 63);
        uint64_t old = words[pos >> 6];
        missing |= ~old & bit;
        words[pos >> 6] = old | bit;
    }
    return missing != 0;
}

RBF_INTERNAL int rbf_classic_contains(const uint64_t *words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        if ((words[pos >> 6] & (UINT64_C(1) << (pos & 63))) == 0) return 0;
    }
    return 1;
}
