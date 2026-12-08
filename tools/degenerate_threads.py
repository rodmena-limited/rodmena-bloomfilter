"""Planted defects for threads, forks and the thread state (SPEC 17 L10, L11, L18; SPEC T2-T4), in
the form of tools/degenerate.py, which runs them.

Which of them can show depends on the interpreter the tool is run with. Without a GIL nothing but
the filter's own lock keeps two writers apart. With one, the lock matters from CPython 3.13 on,
where adds of more than 4096 bytes run with the thread state released.
"""
import sys
import sysconfig

FORKED = "test_fork.py::test_a_child_forked_while_other_threads_write_can_add_snapshot_and_close"
WHOLE = "test_fork.py::test_a_child_forked_while_a_scalable_filter_is_changed_gets_a_filter_that_its_keys_give"
SAME_BYTES = "test_gate4.py::test_sixteen_threads_leave_the_bytes_one_thread_would"
LOOKUPS = "test_detach.py::test_lookups_over_more_than_4096_bytes_of_keys_release_the_thread_state"
ADDS = ("test_detach.py::test_adds_of_more_than_4096_bytes_release_it_where_a_lock_of_the_filters_own_keeps_"
        "writers_apart")
LONG_KEY = "test_detach.py::test_one_key_longer_than_4096_bytes_is_hashed_with_the_thread_state_released"
FROM_BYTES = "test_detach.py::test_from_bytes_checks_and_copies_a_long_snapshot_with_the_thread_state_released"
NO_MUTEX = ("#include <sched.h>\n#undef PyMutex_Lock\n#undef PyMutex_Unlock\n"
            "#define PyMutex_Lock(m) ((void)(m))\n#define PyMutex_Unlock(m) ((void)(m))\n")

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    # L18: the child keeps the writers its parent's other threads were, and waits for them for ever
    "fork-not-counted": ("core/rbf_storage.c", "    __atomic_fetch_add(&rbf_registry.epoch, 1, __ATOMIC_SEQ_CST);\n",
                         "", 1, [f"{FORKED}[BloomFilter-concurrent]", f"{FORKED}[BlockedBloomFilter-concurrent]"]),
    "close-trusts-an-inherited-count": ("ext/ext_object.c", "    ext_gate_check(&self->gate);\n"
                                        "    if (!self->concurrent) ext_gate_lock(&self->gate);",
                                        "    if (!self->concurrent) ext_gate_lock(&self->gate);", 1,
                                        [f"{FORKED}[BloomFilter-concurrent]"]),
    # L10: the threshold counts items again, or is never reached
    "threshold-in-items": ("ext/ext_fixed.c", "ext_fixed_bytes(fx) > EXT_DETACH_BYTES", "fx->n > EXT_DETACH_BYTES", 1,
                           [f"{LOOKUPS}[classic]", f"{LOOKUPS}[counting]"]),
    "never-detaches": ("ext/ext_gate.c", "#define EXT_DETACH_BYTES 4096", "#define EXT_DETACH_BYTES 0x7fffffff", 1,
                       [f"{LOOKUPS}[blocked]", f"{LOOKUPS}[scalable]", f"{ADDS}[classic-concurrent]",
                        f"{LONG_KEY}[classic-bytes]", f"{FROM_BYTES}[scalable]",
                        "test_detach.py::test_a_view_releases_it_for_long_lookups_only"]),
    "long-key-hashed-attached": ("ext/ext_key.c", "    if (__builtin_expect(k.len > EXT_DETACH_BYTES, 0)) {",
                                 "    if (0 && k.len > EXT_DETACH_BYTES) {", 1,
                                 [f"{LONG_KEY}[classic-ascii str]", f"{LONG_KEY}[scalable-bytearray]"]),
    "from-bytes-attached": ("ext/ext_snapshot.c", "    int detached = (size_t)view.len > EXT_DETACH_BYTES;",
                            "    int detached = 0;", 1, [f"{FROM_BYTES}[classic]", f"{FROM_BYTES}[counting]"]),
    "scalable-lookups-attached": ("ext/ext_scalable.c", "ext_fixed_bytes(fx) > EXT_DETACH_BYTES && (!writing || "
                                  "EXT_HAVE_MUTEX)", "writing && EXT_HAVE_MUTEX && fx->n > 512", 1,
                                  [f"{LOOKUPS}[scalable]"]),
}

# From CPython 3.13 on, with or without a GIL: adds of more than 4096 bytes run detached. (A Scalable
# filter whose writers are not kept apart does not get as far as an assertion: two of them open the
# same stage and the process dies, which this tool does not count as detected.)
WITH_A_MUTEX = {
    "plain-adds-keep-the-thread-state": ("ext/ext_fixed.c", "(!writing || self->concurrent || EXT_HAVE_MUTEX)",
                                         "(!writing || self->concurrent)", 1,
                                         [f"{ADDS}[classic]", f"{ADDS}[counting]"]),
    "writers-not-kept-apart": ("ext/ext_gate.c", "#include <sched.h>\n", NO_MUTEX, 1,
                               [f"{SAME_BYTES}[classic]", f"{SAME_BYTES}[blocked]", f"{SAME_BYTES}[counting]"]),
    "fork-leaves-the-mutex-taken": ("ext/ext_gate.c", "            g->mutex = (PyMutex){0};\n", "", 1,
                                    [f"{FORKED}[BloomFilter-plain]", f"{FORKED}[CountingBloomFilter-plain]",
                                     f"{FORKED}[ScalableBloomFilter-plain]"]),
    # L21: a fork lands between the bits of a key and the count of its stage. (That fork() waits
    # for a hold is shown through the C harness, tools/degenerate_c.py. From Python a fork that
    # does not wait is not caught: a write section ends sooner than fork() gets from its
    # handlers to the copy.)
    "scalable-adds-take-no-hold": (
        "ext/ext_scalable.c", "    uint32_t *hold = rbf_fork_hold();\n    if (ext_scalable_is_closed(self)) rc = -1;",
        "    uint32_t nothing = 1, *hold = &nothing;\n    if (ext_scalable_is_closed(self)) rc = -1;", 1, [WHOLE]),
}

# Only on a free-threaded interpreter (run the tool with one): there the GIL keeps nobody apart.
FREE_THREADED_ONLY = {
    "no-mutex": ("ext/ext_gate.c", "#include <sched.h>\n", NO_MUTEX, 1,
                 ["test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[update-plain]",
                  "test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[add_fixed-plain]"]),
    "no-mutex-scalable": ("ext/ext_gate.c", "#include <sched.h>\n", NO_MUTEX, 1,
                          ["test_scalable.py::test_four_threads_adding_disjoint_keys_lose_none_and_count_them_all"]),
    "no-mutex-counting": ("ext/ext_gate.c", "#include <sched.h>\n", NO_MUTEX, 1,
                          ["test_counting.py::test_four_threads_adding_disjoint_keys_leave_what_one_thread_leaves",
                           "test_counting.py::test_four_threads_adding_and_removing_their_own_keys_leave_an_empty_"
                           "filter"]),
}

if sys.version_info >= (3, 13):
    DEGENERATES.update(WITH_A_MUTEX)
if sysconfig.get_config_var("Py_GIL_DISABLED"):
    DEGENERATES.update(FREE_THREADED_ONLY)
