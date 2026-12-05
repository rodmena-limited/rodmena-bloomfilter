/* Blocked filter, AVX2: the eight sectors of a block in two 256-bit registers. Included by
 * rbf_blocked.c. The functions carry their own target attribute, so the rest of the library
 * stays at the x86-64 baseline and these run only after rbf_cpu_impl() says AVX2. */
#if defined(__x86_64__)
#ifdef __clang_analyzer__
/* `make analyze` also analyses headers (our code lives in included files). clang's own
 * shadow-stack header then reports itself; it is nothing we use, so the analyzer skips it. */
#define __CETINTRIN_H /* NOLINT(bugprone-reserved-identifier) */
#endif
#include <immintrin.h>
#define RBF_HAVE_AVX2_CODE 1
#define RBF_AVX2 __attribute__((target("avx2")))

/* Both paths give the same bits, so no result can show which one ran. Test builds count the
 * calls that reached this file; that is how the tests know a forced path was really taken. */
#ifdef RBF_TESTING
static unsigned long rbf_blocked_avx2_calls;
#define RBF_NOTE_AVX2() ((void)__atomic_fetch_add(&rbf_blocked_avx2_calls, 1, __ATOMIC_RELAXED))
#else
#define RBF_NOTE_AVX2() ((void)0)
#endif

/* One 6-bit field of the eight products -> one bit in each of the eight sectors. */
RBF_AVX2 static inline void rbf_blocked_field_avx2(__m256i field, __m256i *low, __m256i *high) {
    const __m256i one = _mm256_set1_epi64x(1);
    *low = _mm256_or_si256(*low, _mm256_sllv_epi64(one, _mm256_cvtepu32_epi64(_mm256_castsi256_si128(field))));
    *high = _mm256_or_si256(*high, _mm256_sllv_epi64(one, _mm256_cvtepu32_epi64(_mm256_extracti128_si256(field, 1))));
}

/* The masks of sectors 0-3 (*low) and 4-7 (*high) for a key. */
RBF_AVX2 static inline void rbf_blocked_masks_avx2(uint64_t h2, unsigned s, __m256i *low, __m256i *high) {
    const __m256i c = _mm256_setr_epi32((int)RBF_BLOCKED_C0, (int)RBF_BLOCKED_C1, (int)RBF_BLOCKED_C2,
                                        (int)RBF_BLOCKED_C3, (int)RBF_BLOCKED_C4, (int)RBF_BLOCKED_C5,
                                        (int)RBF_BLOCKED_C6, (int)RBF_BLOCKED_C7);
    const __m256i six_bits = _mm256_set1_epi32(63);
    int lo = (int)(uint32_t)h2, hi = (int)(uint32_t)(h2 >> 32);
    __m256i p = _mm256_mullo_epi32(_mm256_setr_epi32(lo, lo, lo, lo, hi, hi, hi, hi), c);
    *low = _mm256_setzero_si256();
    *high = _mm256_setzero_si256();
    rbf_blocked_field_avx2(_mm256_srli_epi32(p, 26), low, high);
    if (s >= 2) rbf_blocked_field_avx2(_mm256_and_si256(_mm256_srli_epi32(p, 20), six_bits), low, high);
    if (s >= 3) rbf_blocked_field_avx2(_mm256_and_si256(_mm256_srli_epi32(p, 14), six_bits), low, high);
}

/* The only writer. The two stores are not one step, and need not be: readers see each
 * 64-bit word before or after (SPEC 2.3, bulk exceptions). */
RBF_AVX2 static size_t rbf_blocked_add_pairs_avx2(uint64_t *words, uint64_t nblocks, unsigned s, const rbf_pair *pairs,
                                                  size_t n) {
    size_t added = 0;
    RBF_NOTE_AVX2();
    for (size_t i = 0; i < n; i++) {
        __m256i *block = (__m256i *)(words + 8 * rbf_mulhi(pairs[i].h1, nblocks));
        __m256i low, high;
        rbf_blocked_masks_avx2(pairs[i].h2, s, &low, &high);
        __m256i a = _mm256_loadu_si256(block), b = _mm256_loadu_si256(block + 1);
        /* testc(word, mask) is 1 when every bit of the mask is set in the word. */
        added += (size_t)!(_mm256_testc_si256(a, low) && _mm256_testc_si256(b, high));
        _mm256_storeu_si256(block, _mm256_or_si256(a, low));
        _mm256_storeu_si256(block + 1, _mm256_or_si256(b, high));
    }
    return added;
}

RBF_AVX2 static size_t rbf_blocked_contains_pairs_avx2(const uint64_t *words, uint64_t nblocks, unsigned s,
                                                       const rbf_pair *pairs, size_t n, uint8_t *out) {
    size_t present = 0;
    RBF_NOTE_AVX2();
    for (size_t i = 0; i < n; i++) {
        const __m256i *block = (const __m256i *)(words + 8 * rbf_mulhi(pairs[i].h1, nblocks));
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
