/* Runtime CPU dispatch. See rbf_cpu.h. */
#include "core/rbf_core.h"

#ifdef RBF_TESTING
/* Tests force a path or pretend the CPU lacks one. A release build has neither switch: its
 * path follows from the CPU alone, and it keeps no state of its own. */
static int rbf_cpu_forced = RBF_IMPL_AUTO;
static int rbf_cpu_detect_override = -1;

RBF_INTERNAL void rbf_cpu_test_set_detected(int has_avx2) {
    __atomic_store_n(&rbf_cpu_detect_override, has_avx2, __ATOMIC_RELAXED);
}
#endif

RBF_INTERNAL int rbf_cpu_has_avx2(void) {
#ifdef RBF_TESTING
    int forced = __atomic_load_n(&rbf_cpu_detect_override, __ATOMIC_RELAXED);
    if (forced >= 0) return forced;
#endif
#if defined(__x86_64__)
    /* gcc returns the feature bit (1024 for avx2), clang returns 1:
     * normalise, or an "== 1" test silently disables AVX2 under gcc. */
    return __builtin_cpu_supports("avx2") != 0;
#else
    return 0;
#endif
}

RBF_INTERNAL rbf_impl rbf_cpu_impl(void) {
#ifdef RBF_TESTING
    int forced = __atomic_load_n(&rbf_cpu_forced, __ATOMIC_RELAXED);
    if (forced != RBF_IMPL_AUTO) return (rbf_impl)forced;
#endif
    return rbf_cpu_has_avx2() ? RBF_IMPL_AVX2 : RBF_IMPL_SCALAR;
}

#ifdef RBF_TESTING
RBF_INTERNAL int rbf_cpu_force(int want) {
    if (want != RBF_IMPL_AUTO && want != RBF_IMPL_SCALAR && want != RBF_IMPL_AVX2) return -1;
    if (want == RBF_IMPL_AVX2 && !rbf_cpu_has_avx2()) return -1;
    __atomic_store_n(&rbf_cpu_forced, want, __ATOMIC_RELAXED);
    return 0;
}
#endif

RBF_INTERNAL const char *rbf_cpu_impl_name(void) {
    return rbf_cpu_impl() == RBF_IMPL_AVX2 ? "avx2" : "scalar";
}
