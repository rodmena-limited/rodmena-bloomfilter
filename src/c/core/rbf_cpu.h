/* Runtime CPU dispatch. */
#ifndef RBF_CPU_H
#define RBF_CPU_H

typedef enum { RBF_IMPL_AUTO = 0, RBF_IMPL_SCALAR = 1, RBF_IMPL_AVX2 = 2 } rbf_impl;

RBF_INTERNAL int rbf_cpu_has_avx2(void);
/* The implementation in effect: RBF_IMPL_SCALAR or RBF_IMPL_AVX2. */
RBF_INTERNAL rbf_impl rbf_cpu_impl(void);
/* Force a path (tests). Returns -1 if the CPU cannot run it. */
RBF_INTERNAL int rbf_cpu_force(int want); /* an rbf_impl value; anything else is refused */
RBF_INTERNAL const char *rbf_cpu_impl_name(void);

#ifdef RBF_TESTING
/* Override detection: 0 = no AVX2, 1 = AVX2, -1 = ask the CPU. */
RBF_INTERNAL void rbf_cpu_test_set_detected(int has_avx2);
#endif

#endif
