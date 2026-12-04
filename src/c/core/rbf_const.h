/* Scheme 1 constants (SPEC 5).
 *
 * FROZEN. Every stored filter depends on these values: changing one needs a
 * new scheme id. They are not hand-picked; tools/derive_constants.py derives
 * them from SHA-256 of fixed labels and tests/test_constants.py checks both
 * the derivation and the vetting rule for the Blocked constants. */
#ifndef RBF_CONST_H
#define RBF_CONST_H

#include <stdint.h>

/* Classic and Counting probe mix (SPEC 3.2): 2^64 / golden ratio, odd. */
#define RBF_PROBE_MIX UINT64_C(0x9E3779B97F4A7C15)

/* Blocked sector multipliers (SPEC 3.3): sectors 0-3 mix low32(h2), 4-7 high32(h2). */
#define RBF_BLOCKED_C0 UINT32_C(0x730906C3)
#define RBF_BLOCKED_C1 UINT32_C(0x34295163)
#define RBF_BLOCKED_C2 UINT32_C(0x099F2713)
#define RBF_BLOCKED_C3 UINT32_C(0xABFAA581)
#define RBF_BLOCKED_C4 UINT32_C(0x1C1D8621)
#define RBF_BLOCKED_C5 UINT32_C(0x6FAF7D23)
#define RBF_BLOCKED_C6 UINT32_C(0x4F6F1DC1)
#define RBF_BLOCKED_C7 UINT32_C(0xA3383E13)

/* Domain tags (SPEC 3.1): h1 ^= TAG1, h2 ^= TAG2 for the key's domain. */
#define RBF_TAG1_BYTES UINT64_C(0xE4C6620D617E5ED2)
#define RBF_TAG2_BYTES UINT64_C(0x10B43F819D034B02)
#define RBF_TAG1_INT UINT64_C(0xD0BBFD3DE305DFC0)
#define RBF_TAG2_INT UINT64_C(0xF2114CBCE335062B)
#define RBF_TAG1_BIGINT UINT64_C(0x50C1A8C3B447FAB3)
#define RBF_TAG2_BIGINT UINT64_C(0x81B0E410A8381C76)

#endif
