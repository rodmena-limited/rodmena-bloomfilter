/* rbf_sys shim and rbf_cpu dispatch. */
#include <errno.h>
#include <stdlib.h>

TEST(sys_alloc_small_is_aligned_and_zeroed) {
    unsigned char *p = rbf_alloc_aligned(100);
    CHECK(p != NULL);
    if (!p) return;
    CHECK_EQ((uintptr_t)p % 64, 0);
    unsigned sum = 0;
    for (int i = 0; i < 100; i++) sum += p[i];
    CHECK_EQ(sum, 0);
    p[99] = 7;
    CHECK_EQ(p[99], 7);
    rbf_free_aligned(p, 100);
}

TEST(sys_alloc_large_is_aligned_and_zeroed) {
    size_t n = (size_t)8 << 20;
    unsigned char *p = rbf_alloc_aligned(n);
    CHECK(p != NULL);
    if (!p) return;
    CHECK_EQ((uintptr_t)p % 64, 0);
    CHECK_EQ(p[0], 0);
    CHECK_EQ(p[n / 2], 0);
    CHECK_EQ(p[n - 1], 0);
    p[n - 1] = 9;
    CHECK_EQ(p[n - 1], 9);
    rbf_free_aligned(p, n);
}

TEST(sys_alloc_zero_bytes_is_rejected) {
    errno = 0;
    CHECK(rbf_alloc_aligned(0) == NULL);
    CHECK_EQ(errno, EINVAL);
}

TEST(sys_stats_count_calls_and_track_largest_request) {
    rbf_sys_reset_stats();
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0);
    CHECK_EQ(rbf_sys_max_alloc(), 0);
    void *a = rbf_alloc_aligned(128);
    void *b = rbf_alloc_aligned(4096);
    void *c = rbf_alloc_aligned(64);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 3);
    CHECK_EQ(rbf_sys_max_alloc(), 4096);
    rbf_free_aligned(a, 128); rbf_free_aligned(b, 4096); rbf_free_aligned(c, 64);
    rbf_sys_reset_stats();
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0);
    CHECK_EQ(rbf_sys_max_alloc(), 0);
}

TEST(sys_fault_fails_exactly_the_nth_call) {
    rbf_fault_arm(RBF_SYS_ALLOC, 2, ENOMEM);
    void *a = rbf_alloc_aligned(64);
    CHECK(a != NULL);
    errno = 0;
    void *b = rbf_alloc_aligned(64);
    CHECK(b == NULL);
    CHECK_EQ(errno, ENOMEM);
    void *c = rbf_alloc_aligned(64);          /* one-shot: third call works */
    CHECK(c != NULL);
    if (a) rbf_free_aligned(a, 64);
    if (c) rbf_free_aligned(c, 64);
    rbf_fault_disarm();
}

TEST(sys_fault_is_per_call_id_and_can_be_disarmed) {
    rbf_fault_arm(RBF_SYS_MSYNC, 1, EIO);
    void *a = rbf_alloc_aligned(64);          /* a different id is unaffected */
    CHECK(a != NULL);
    if (a) rbf_free_aligned(a, 64);
    CHECK_EQ(rbf_fault_hit(RBF_SYS_MSYNC), 1);
    CHECK_EQ(rbf_fault_hit(RBF_SYS_MSYNC), 0);
    rbf_fault_arm(RBF_SYS_ALLOC, 1, ENOMEM);
    rbf_fault_disarm();
    void *b = rbf_alloc_aligned(64);
    CHECK(b != NULL);
    if (b) rbf_free_aligned(b, 64);
}

/* Independent oracle: the kernel's own report of CPU features. */
static int cpuinfo_has_avx2(void) {
    FILE *f = fopen("/proc/cpuinfo", "r");
    static char line[16384];
    int found = 0;
    if (!f) return -1;
    while (fgets(line, sizeof line, f))
        if (!strncmp(line, "flags", 5) && strstr(line, " avx2")) { found = 1; break; }
    fclose(f);
    return found;
}

TEST(cpu_detection_matches_proc_cpuinfo) {
    int want = cpuinfo_has_avx2();
    CHECK(want >= 0);
    rbf_cpu_force(RBF_IMPL_AUTO);
    CHECK_EQ(rbf_cpu_has_avx2(), want);
    CHECK_EQ(rbf_cpu_impl(), want ? RBF_IMPL_AVX2 : RBF_IMPL_SCALAR);
}

TEST(cpu_force_selects_path_and_auto_restores) {
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_SCALAR), 0);
    CHECK_EQ(rbf_cpu_impl(), RBF_IMPL_SCALAR);
    if (rbf_cpu_has_avx2()) {
        CHECK_EQ(rbf_cpu_force(RBF_IMPL_AVX2), 0);
        CHECK_EQ(rbf_cpu_impl(), RBF_IMPL_AVX2);
    } else {
        CHECK_EQ(rbf_cpu_force(RBF_IMPL_AVX2), -1);   /* refused, not silently scalar */
    }
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
    CHECK_EQ(rbf_cpu_impl(), rbf_cpu_has_avx2() ? RBF_IMPL_AVX2 : RBF_IMPL_SCALAR);
    CHECK_EQ(rbf_cpu_force((rbf_impl)99), -1);
}

TEST(sys_round_up_to_cacheline_values) {
    CHECK_EQ(rbf_round_up_cacheline(0), 0);
    CHECK_EQ(rbf_round_up_cacheline(1), 64);
    CHECK_EQ(rbf_round_up_cacheline(63), 64);
    CHECK_EQ(rbf_round_up_cacheline(64), 64);
    CHECK_EQ(rbf_round_up_cacheline(65), 128);
    CHECK_EQ(rbf_round_up_cacheline(4096), 4096);
}

TEST(sys_alloc_switches_to_mmap_exactly_at_the_threshold) {
    CHECK_EQ(rbf_alloc_uses_mmap(((size_t)1 << 20) - 1), 0);
    CHECK_EQ(rbf_alloc_uses_mmap((size_t)1 << 20), 1);
    CHECK_EQ(rbf_alloc_uses_mmap(1), 0);
}

TEST(sys_alloc_size_limits) {
    errno = 0;
    CHECK(rbf_alloc_aligned(SIZE_MAX - 63) == NULL);      /* would overflow rounding */
    CHECK_EQ(errno, EINVAL);
    errno = 0;
    CHECK(rbf_alloc_aligned(SIZE_MAX - 64) == NULL);      /* accepted, then the kernel refuses */
    CHECK_EQ(errno, ENOMEM);
    errno = 0;
    CHECK(rbf_alloc_aligned((size_t)1 << 60) == NULL);
    CHECK_EQ(errno, ENOMEM);
}

TEST(sys_fault_applies_to_the_mmap_path_too) {
    rbf_fault_arm(RBF_SYS_ALLOC, 1, ENOMEM);
    errno = 0;
    CHECK(rbf_alloc_aligned((size_t)4 << 20) == NULL);
    CHECK_EQ(errno, ENOMEM);
    rbf_fault_disarm();
}

TEST(cpu_impl_name_follows_the_forced_path) {
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_SCALAR), 0);
    CHECK_EQ(strcmp(rbf_cpu_impl_name(), "scalar"), 0);
    if (rbf_cpu_has_avx2()) {
        CHECK_EQ(rbf_cpu_force(RBF_IMPL_AVX2), 0);
        CHECK_EQ(strcmp(rbf_cpu_impl_name(), "avx2"), 0);
    }
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
}

TEST(cpu_without_avx2_runs_scalar_and_refuses_the_avx2_path) {
    rbf_cpu_test_set_detected(0);                 /* simulate an older CPU */
    CHECK_EQ(rbf_cpu_has_avx2(), 0);
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
    CHECK_EQ(rbf_cpu_impl(), RBF_IMPL_SCALAR);
    CHECK_EQ(strcmp(rbf_cpu_impl_name(), "scalar"), 0);
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AVX2), -1);
    CHECK_EQ(rbf_cpu_impl(), RBF_IMPL_SCALAR);    /* a refused force changes nothing */
    rbf_cpu_test_set_detected(1);                 /* simulate a newer CPU */
    CHECK_EQ(rbf_cpu_has_avx2(), 1);
    CHECK_EQ(rbf_cpu_impl(), RBF_IMPL_AVX2);
    rbf_cpu_test_set_detected(-1);                /* back to real detection */
    CHECK_EQ(rbf_cpu_has_avx2(), cpuinfo_has_avx2());
}

static void run_sys_tests(void) {
    RUN(sys_alloc_small_is_aligned_and_zeroed);
    RUN(sys_alloc_large_is_aligned_and_zeroed);
    RUN(sys_alloc_zero_bytes_is_rejected);
    RUN(sys_stats_count_calls_and_track_largest_request);
    RUN(sys_fault_fails_exactly_the_nth_call);
    RUN(sys_fault_is_per_call_id_and_can_be_disarmed);
    RUN(cpu_detection_matches_proc_cpuinfo);
    RUN(cpu_force_selects_path_and_auto_restores);
    RUN(sys_round_up_to_cacheline_values);
    RUN(sys_alloc_switches_to_mmap_exactly_at_the_threshold);
    RUN(sys_alloc_size_limits);
    RUN(sys_fault_applies_to_the_mmap_path_too);
    RUN(cpu_impl_name_follows_the_forced_path);
    RUN(cpu_without_avx2_runs_scalar_and_refuses_the_avx2_path);
}
