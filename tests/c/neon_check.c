/* Compile-only check of the NEON kernels (B7). Not part of the test harness: tests/test_neon.py
 * compiles this file for aarch64 with clang. The two functions give the inline kernels a caller,
 * so that code is generated for them and not only parsed. */
#include "core/rbf_blocked_neon.c"

int rbf_neon_check_add(uint64_t *block, uint64_t h2, unsigned s) { return rbf_blocked_add_block_neon(block, h2, s); }

int rbf_neon_check_contains(const uint64_t *block, uint64_t h2, unsigned s) {
    return rbf_blocked_contains_block_neon(block, h2, s);
}

#ifdef RBF_NEON_CHECK_PLANTED /* the check's own control: a vector of the wrong type must not compile */
uint64x2_t rbf_neon_check_planted(uint32x4_t v) { return vorrq_u64(v, v); }
#endif
