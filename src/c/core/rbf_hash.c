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

RBF_INTERNAL rbf_pair rbf_hash_key(const void *data, size_t len, uint64_t seed, rbf_domain domain) {
    XXH128_hash_t h = XXH3_128bits_withSeed(len ? data : "", len, seed);
    return (rbf_pair){h.low64 ^ rbf_tag1[domain], h.high64 ^ rbf_tag2[domain]};
}

RBF_INTERNAL rbf_pair rbf_hash_int64(int64_t value, uint64_t seed) {
    /* Little-endian hosts only (rbf_core.h refuses the rest): the object bytes are the canonical bytes. */
    XXH128_hash_t h = XXH3_128bits_withSeed(&value, sizeof value, seed);
    return (rbf_pair){h.low64 ^ RBF_TAG1_INT, h.high64 ^ RBF_TAG2_INT};
}

RBF_INTERNAL uint64_t rbf_checksum64(const void *data, size_t len) {
    return XXH3_64bits(len ? data : "", len);
}

RBF_INTERNAL void rbf_hash_fixed(const uint8_t *data, size_t itemsize, size_t n, uint64_t seed, rbf_domain domain,
                                 rbf_pair *out) {
    for (size_t i = 0; i < n; i++) out[i] = rbf_hash_key(data + i * itemsize, itemsize, seed, domain);
}
