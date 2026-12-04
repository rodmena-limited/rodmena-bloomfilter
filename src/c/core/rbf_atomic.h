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

static inline uint64_t rbf_word_load(const uint64_t *w) { return __atomic_load_n(w, __ATOMIC_RELAXED); }
static inline void rbf_word_store(uint64_t *w, uint64_t v) { __atomic_store_n(w, v, __ATOMIC_RELAXED); }
/* Sets bits, returns the word as it was. The only primitive that is safe with several writers. */
static inline uint64_t rbf_word_fetch_or(uint64_t *w, uint64_t bits) {
    return __atomic_fetch_or(w, bits, __ATOMIC_RELAXED);
}

#endif
