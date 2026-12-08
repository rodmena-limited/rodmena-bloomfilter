/* The lookups, written once and compiled twice (SPEC 17 L4, decision 3).
 *
 * core_unity.c includes this file two times:
 *
 *   owned   the words belong to a filter object: aligned, and other threads or processes may be
 *           setting bits in them. A word is read with an atomic load (rbf_atomic.h).
 *   view    the words are bytes of a snapshot in somebody else's buffer (FilterView): read-only,
 *           at any alignment. A word is read with memcpy, which has no alignment to respect.
 *
 * The arithmetic - which word, which bits - is the text below in both, so a view cannot come to
 * answer differently from the filter that wrote the snapshot. The includer defines:
 *
 *   RBF_PROBE_NAME(base)   the name of a function: base, or base_view
 *   RBF_PROBE_WORDS        the type of the pointer to word 0
 *   RBF_PROBE_LOAD(w, i)   word i, as a uint64_t
 *   RBF_PROBE_AT(w, i)     the address of word i, as a const void * (for the unaligned AVX2 loads)
 *
 * In the view instance rbf_word_load is not usable: an atomic load from an address that is not a
 * multiple of 8 is not something the language defines, and the build stops if one is written. */

RBF_INTERNAL int RBF_PROBE_NAME(rbf_classic_contains)(RBF_PROBE_WORDS words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        if ((RBF_PROBE_LOAD(words, pos >> 6) & (UINT64_C(1) << (pos & 63))) == 0) return 0;
    }
    return 1;
}

RBF_INTERNAL size_t RBF_PROBE_NAME(rbf_classic_contains_pairs)(RBF_PROBE_WORDS words, uint64_t units, unsigned k,
                                                               const rbf_pair *pairs, size_t n, uint8_t *out) {
    size_t present = 0;
    for (size_t i = 0; i < n; i++) {
        int hit = RBF_PROBE_NAME(rbf_classic_contains)(words, units, k, pairs[i]);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}

/* Counting: counter `pos` is nibble `pos & 15` of word `pos >> 4`; a key is there if none of its
 * counters is 0. */
RBF_INTERNAL int RBF_PROBE_NAME(rbf_counting_contains)(RBF_PROBE_WORDS words, uint64_t units, unsigned k, rbf_pair h) {
    uint64_t x = h.h1, step = h.h2 | 1;
    for (unsigned i = 0; i < k; i++, x += step) {
        uint64_t pos = rbf_classic_mix(x, units);
        if (((RBF_PROBE_LOAD(words, pos >> 4) >> rbf_counter_shift(pos)) & 15) == 0) return 0;
    }
    return 1;
}

RBF_INTERNAL size_t RBF_PROBE_NAME(rbf_counting_contains_pairs)(RBF_PROBE_WORDS words, uint64_t units, unsigned k,
                                                                const rbf_pair *pairs, size_t n, uint8_t *out) {
    size_t present = 0;
    for (size_t i = 0; i < n; i++) {
        int hit = RBF_PROBE_NAME(rbf_counting_contains)(words, units, k, pairs[i]);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}

RBF_INTERNAL int RBF_PROBE_NAME(rbf_blocked_contains)(RBF_PROBE_WORDS words, uint64_t nblocks, unsigned s, rbf_pair h) {
    uint64_t first = 8 * rbf_mulhi(h.h1, nblocks);
    uint64_t missing = 0; /* no early exit: all eight words are in one cache line */
    for (unsigned j = 0; j < 8; j++) {
        missing |= rbf_blocked_mask(rbf_blocked_half(h.h2, j), j, s) & ~RBF_PROBE_LOAD(words, first + j);
    }
    return missing == 0;
}

#ifdef RBF_HAVE_AVX2_CODE
/* The eight sectors of a block in two 256-bit registers. The loads are the unaligned ones and
 * the pointer is to the unaligned type, so the same code reads a block of a filter and a block at
 * any address in a snapshot. */
RBF_AVX2 static size_t RBF_PROBE_NAME(rbf_blocked_contains_pairs_avx2)(RBF_PROBE_WORDS words, uint64_t nblocks,
                                                                       unsigned s, const rbf_pair *pairs, size_t n,
                                                                       uint8_t *out) {
    size_t present = 0;
    RBF_NOTE_AVX2();
    for (size_t i = 0; i < n; i++) {
        const __m256i_u *block = RBF_PROBE_AT(words, 8 * rbf_mulhi(pairs[i].h1, nblocks));
        __m256i low, high;
        rbf_blocked_masks_avx2(pairs[i].h2, s, &low, &high);
        int hit = _mm256_testc_si256(_mm256_loadu_si256(block), low) &&
                  _mm256_testc_si256(_mm256_loadu_si256(block + 1), high);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}
#endif

/* Batches: the AVX2 path when the CPU has it, else the scalar one. */
RBF_INTERNAL size_t RBF_PROBE_NAME(rbf_blocked_contains_pairs)(RBF_PROBE_WORDS words, uint64_t nblocks, unsigned s,
                                                               const rbf_pair *pairs, size_t n, uint8_t *out) {
    size_t present = 0;
#ifdef RBF_HAVE_AVX2_CODE
    if (rbf_cpu_impl() == RBF_IMPL_AVX2) {
        return RBF_PROBE_NAME(rbf_blocked_contains_pairs_avx2)(words, nblocks, s, pairs, n, out);
    }
#endif
    for (size_t i = 0; i < n; i++) {
        int hit = RBF_PROBE_NAME(rbf_blocked_contains)(words, nblocks, s, pairs[i]);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}

/* Any of the three kinds with one array of words. */
RBF_INTERNAL size_t RBF_PROBE_NAME(rbf_filter_contains_pairs)(const rbf_params *p, RBF_PROBE_WORDS words,
                                                              const rbf_pair *pairs, size_t n, uint8_t *out) {
    if (p->kind == RBF_KIND_BLOCKED) {
        return RBF_PROBE_NAME(rbf_blocked_contains_pairs)(words, p->units, p->k_or_s, pairs, n, out);
    }
    if (p->kind == RBF_KIND_COUNTING) {
        return RBF_PROBE_NAME(rbf_counting_contains_pairs)(words, p->units, p->k_or_s, pairs, n, out);
    }
    return RBF_PROBE_NAME(rbf_classic_contains_pairs)(words, p->units, p->k_or_s, pairs, n, out);
}
