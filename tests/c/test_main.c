/* C unit tests for the pure-C core. One translation unit: the core is
 * included directly so tests can reach internal functions. */
#define _GNU_SOURCE 1
#ifndef RBF_TESTING
#define RBF_TESTING 1
#endif
#include "core/core_unity.c"
#include "rbf_test.h"
#include "test_sys.c"
#include "test_hash.c"
#include "test_filter.c"
#include "test_snapshot.c"
#include "test_threads.c"
#include "test_blocked.c"
#include "test_halfblock.c"
#include "test_storage.c"
#include "test_storage_fork.c"
#include "test_snapfile.c"
#include "test_sysfile.c"
#include "test_hostile.c"
#include "test_counting.c"
#include "test_scalable.c"
#include "test_stats.c"
#include "test_view.c"
#include "test_gate.c"
#include "test_var.c"

int main(int argc, char **argv) {
    rbf_t_filter = argc > 1 ? argv[1] : NULL;
    run_sys_tests();
    run_hash_tests();
    run_filter_tests();
    run_snapshot_tests();
    run_thread_tests();
    run_blocked_tests();
    run_halfblock_tests();
    run_storage_tests();
    run_storage_fork_tests();
    run_snapfile_tests();
    run_sysfile_tests();
    run_hostile_tests();
    run_counting_tests();
    run_scalable_tests();
    run_stats_tests();
    run_view_tests();
    run_gate_tests();
    run_var_tests();
    printf("%d tests, %d checks, %d failures\n", rbf_t_tests, rbf_t_checks, rbf_t_fail);
    return rbf_t_fail ? 1 : 0;
}
