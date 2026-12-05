/* Blocked filter, one block at a time, with NEON (aarch64).
 *
 * NOT PART OF ANY BUILD. Release 1 ships x86-64 only and nothing includes this file; a build
 * from source on aarch64 uses the portable code in rbf_blocked.c. It is kept compiling for
 * aarch64 (tests/test_neon.py: clang --target=aarch64-linux-gnu -ffreestanding) and has never
 * been executed. Wiring it in belongs to the aarch64 release, on a machine that can run it.
 *
 * So that the check needs no aarch64 C library, only freestanding headers are included. */
#if defined(__aarch64__)
#include <arm_neon.h>
#include <stddef.h>
#include <stdint.h>

#include "core/rbf_const.h"

/* OR into m[0..3] (sectors 01, 23, 45, 67) the bit each sector's 6-bit field selects. */
static inline void rbf_blocked_field_neon(uint32x4_t low, uint32x4_t high, uint64x2_t m[4]) {
    const uint64x2_t one = vdupq_n_u64(1);
    m[0] = vorrq_u64(m[0], vshlq_u64(one, vreinterpretq_s64_u64(vmovl_u32(vget_low_u32(low)))));
    m[1] = vorrq_u64(m[1], vshlq_u64(one, vreinterpretq_s64_u64(vmovl_u32(vget_high_u32(low)))));
    m[2] = vorrq_u64(m[2], vshlq_u64(one, vreinterpretq_s64_u64(vmovl_u32(vget_low_u32(high)))));
    m[3] = vorrq_u64(m[3], vshlq_u64(one, vreinterpretq_s64_u64(vmovl_u32(vget_high_u32(high)))));
}

/* The masks of the eight sectors for a key: the same bits as rbf_blocked_mask. */
static inline void rbf_blocked_masks_neon(uint64_t h2, unsigned s, uint64x2_t m[4]) {
    static const uint32_t c[8] = {RBF_BLOCKED_C0, RBF_BLOCKED_C1, RBF_BLOCKED_C2, RBF_BLOCKED_C3,
                                  RBF_BLOCKED_C4, RBF_BLOCKED_C5, RBF_BLOCKED_C6, RBF_BLOCKED_C7};
    const uint32x4_t six_bits = vdupq_n_u32(63);
    uint32x4_t low = vmulq_u32(vdupq_n_u32((uint32_t)h2), vld1q_u32(c));
    uint32x4_t high = vmulq_u32(vdupq_n_u32((uint32_t)(h2 >> 32)), vld1q_u32(c + 4));
    for (int i = 0; i < 4; i++) m[i] = vdupq_n_u64(0);
    rbf_blocked_field_neon(vshrq_n_u32(low, 26), vshrq_n_u32(high, 26), m);
    if (s >= 2) {
        rbf_blocked_field_neon(vandq_u32(vshrq_n_u32(low, 20), six_bits), vandq_u32(vshrq_n_u32(high, 20), six_bits), m);
    }
    if (s >= 3) {
        rbf_blocked_field_neon(vandq_u32(vshrq_n_u32(low, 14), six_bits), vandq_u32(vshrq_n_u32(high, 14), six_bits), m);
    }
}

/* The only writer (plain loads and stores). 1 if some bit of the key was not yet set. */
static inline int rbf_blocked_add_block_neon(uint64_t *block, uint64_t h2, unsigned s) {
    uint64x2_t m[4], missing = vdupq_n_u64(0);
    rbf_blocked_masks_neon(h2, s, m);
    for (int i = 0; i < 4; i++) {
        uint64x2_t old = vld1q_u64(block + 2 * i);
        missing = vorrq_u64(missing, vbicq_u64(m[i], old)); /* mask & ~old */
        vst1q_u64(block + 2 * i, vorrq_u64(old, m[i]));
    }
    return (vgetq_lane_u64(missing, 0) | vgetq_lane_u64(missing, 1)) != 0;
}

/* 1 if every bit of the key is set. */
static inline int rbf_blocked_contains_block_neon(const uint64_t *block, uint64_t h2, unsigned s) {
    uint64x2_t m[4], missing = vdupq_n_u64(0);
    rbf_blocked_masks_neon(h2, s, m);
    for (int i = 0; i < 4; i++) missing = vorrq_u64(missing, vbicq_u64(m[i], vld1q_u64(block + 2 * i)));
    return (vgetq_lane_u64(missing, 0) | vgetq_lane_u64(missing, 1)) == 0;
}

#endif /* __aarch64__ */
