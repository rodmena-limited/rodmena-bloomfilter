/* Key hashing (SPEC 3.1). The only file that includes the vendored xxHash.
 *
 * XXH_INLINE_ALL makes every xxHash function static, so nothing from it is
 * exported. With the pinned -march=x86-64 baseline XXH3 uses its SSE2 path;
 * only inputs over 240 bytes would gain from a wider one, and keys are short. */
#define XXH_INLINE_ALL
#include "xxhash.h"

static const uint64_t rbf_tag1[] = {RBF_TAG1_BYTES, RBF_TAG1_INT, RBF_TAG1_BIGINT};
static const uint64_t rbf_tag2[] = {RBF_TAG2_BYTES, RBF_TAG2_INT, RBF_TAG2_BIGINT};

RBF_INTERNAL void rbf_xxh128(const void *data, size_t len, uint64_t seed, uint64_t *low, uint64_t *high) {
    XXH128_hash_t h = XXH3_128bits_withSeed(len ? data : "", len, seed);
    *low = h.low64;
    *high = h.high64;
}

/* Where the hash is wanted in a loop of the caller's: the batch calls, which know the item size. */
static inline __attribute__((always_inline)) rbf_pair rbf_hash_key_here(const void *data, size_t len, uint64_t seed,
                                                                        rbf_domain domain) {
    XXH128_hash_t h = XXH3_128bits_withSeed(len ? data : "", len, seed);
    return (rbf_pair){h.low64 ^ rbf_tag1[domain], h.high64 ^ rbf_tag2[domain]};
}

/* The hash of one key is the larger part of what add(key) costs. `flatten` puts XXH3's code for
 * short keys into this function, as the compiler did by itself until the views and the offset
 * calls gave XXH3 more callers; as a call of its own it costs 13 instructions a key more. */
__attribute__((flatten)) RBF_INTERNAL rbf_pair rbf_hash_key(const void *data, size_t len, uint64_t seed,
                                                            rbf_domain domain) {
    return rbf_hash_key_here(data, len, seed, domain);
}

RBF_INTERNAL rbf_pair rbf_hash_int64(int64_t value, uint64_t seed) {
    /* Little-endian hosts only (rbf_core.h refuses the rest): the object bytes are the canonical bytes. */
    XXH128_hash_t h = XXH3_128bits_withSeed(&value, sizeof value, seed);
    return (rbf_pair){h.low64 ^ RBF_TAG1_INT, h.high64 ^ RBF_TAG2_INT};
}

RBF_INTERNAL uint64_t rbf_checksum64(const void *data, size_t len) {
    return XXH3_64bits(len ? data : "", len);
}

_Static_assert(sizeof(XXH3_state_t) <= sizeof(rbf_checksum_state) && _Alignof(XXH3_state_t) <= 64,
               "rbf_checksum_state is too small for an XXH3 state");

RBF_INTERNAL void rbf_checksum_begin(rbf_checksum_state *state) {
    (void)XXH3_64bits_reset((XXH3_state_t *)(void *)state); /* cannot fail without a custom secret */
}

RBF_INTERNAL void rbf_checksum_update(rbf_checksum_state *state, const void *data, size_t len) {
    if (len != 0) (void)XXH3_64bits_update((XXH3_state_t *)(void *)state, data, len);
}

RBF_INTERNAL uint64_t rbf_checksum_end(const rbf_checksum_state *state) {
    return XXH3_64bits_digest((const XXH3_state_t *)(const void *)state);
}

RBF_INTERNAL void rbf_hash_fixed(const uint8_t *data, size_t itemsize, size_t n, uint64_t seed, rbf_domain domain,
                                 rbf_pair *out) {
    for (size_t i = 0; i < n; i++) out[i] = rbf_hash_key_here(data + i * itemsize, itemsize, seed, domain);
}
