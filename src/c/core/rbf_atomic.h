/* Word access for memory that other threads or processes may be changing (SPEC 2.3).
 *
 * Every single-word read and write of a payload goes through these. They compile to
 * plain loads and stores (and one locked OR), but they tell the compiler the memory is
 * shared, so it may not invent reads or writes around them. Relaxed order is enough:
 * a filter's bits only ever go from 0 to 1 between clears, and no reader needs to see
 * two words change together. */
#ifndef RBF_ATOMIC_H
#define RBF_ATOMIC_H

#include <stdint.h>
#include <string.h>

static inline uint64_t rbf_word_load(const uint64_t *w) { return __atomic_load_n(w, __ATOMIC_RELAXED); }
static inline void rbf_word_store(uint64_t *w, uint64_t v) { __atomic_store_n(w, v, __ATOMIC_RELAXED); }
/* Sets bits, returns the word as it was. The only primitive that is safe with several writers. */
static inline uint64_t rbf_word_fetch_or(uint64_t *w, uint64_t bits) {
    return __atomic_fetch_or(w, bits, __ATOMIC_RELAXED);
}

/* n words out of a payload into bytes that are the caller's alone: one load per word, so the copy
 * holds each word as it was before or after any write that raced with it. */
static inline void rbf_words_copy(uint8_t *dst, const uint64_t *src, size_t n) {
    for (size_t i = 0; i < n; i++) {
        uint64_t word = rbf_word_load(&src[i]);
        memcpy(dst + 8 * i, &word, sizeof word);
    }
}

/* Zero n words that readers may be loading meanwhile. */
static inline void rbf_words_zero(uint64_t *words, size_t n) {
    for (size_t i = 0; i < n; i++) rbf_word_store(&words[i], 0);
}

#endif
