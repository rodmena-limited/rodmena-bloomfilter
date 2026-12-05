/* Key hashing (SPEC 3.1): XXH3-128 with the filter seed, then the domain tags. */
#ifndef RBF_HASH_H
#define RBF_HASH_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint64_t h1, h2;
} rbf_pair;

typedef enum { RBF_DOMAIN_BYTES = 0, RBF_DOMAIN_INT = 1, RBF_DOMAIN_BIGINT = 2 } rbf_domain;

/* Raw XXH3_128bits_withSeed: low and high 64 bits. data may be NULL when len is 0. */
RBF_INTERNAL void rbf_xxh128(const void *data, size_t len, uint64_t seed, uint64_t *low, uint64_t *high);

/* (h1, h2) of a key's canonical bytes: h1 = low ^ T1[domain], h2 = high ^ T2[domain]. */
RBF_INTERNAL rbf_pair rbf_hash_key(const void *data, size_t len, uint64_t seed, rbf_domain domain);

/* An int in [-2^63, 2^63): its eight little-endian two's-complement bytes, INT domain. */
RBF_INTERNAL rbf_pair rbf_hash_int64(int64_t value, uint64_t seed);

/* XXH3-64, seed 0: header and payload checksums (integrity only, not a MAC). */
RBF_INTERNAL uint64_t rbf_checksum64(const void *data, size_t len);
/* The same checksum over data that arrives in pieces: begin, any number of updates, end. */
typedef struct {
    _Alignas(64) uint8_t opaque[768]; /* room for the hash's own state; checked in rbf_hash.c */
} rbf_checksum_state;
RBF_INTERNAL void rbf_checksum_begin(rbf_checksum_state *state);
RBF_INTERNAL void rbf_checksum_update(rbf_checksum_state *state, const void *data, size_t len);
RBF_INTERNAL uint64_t rbf_checksum_end(const rbf_checksum_state *state);

/* Hash n items of `itemsize` bytes laid end to end: out[i] is what rbf_hash_key gives for item i. */
RBF_INTERNAL void rbf_hash_fixed(const uint8_t *data, size_t itemsize, size_t n, uint64_t seed, rbf_domain domain,
                                 rbf_pair *out);

#endif
