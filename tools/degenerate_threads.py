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
WAITS = ("test_gil_cover.py::test_while_a_bulk_add_works_without_the_gil_a_single_add_takes_the_mutex_and_"
         "afterwards_does_not")
SAID_SO = "test_gil_cover.py::test_every_thread_that_takes_the_mutex_without_the_thread_state_has_said_so"
COVERED_CHILD = "test_gil_cover.py::test_a_child_forked_while_a_bulk_add_works_is_covered_by_its_gil"
STEPS_OUT = "test_gil_cover.py::test_a_writer_of_one_key_that_needs_the_mutex_waits_for_it_without_the_gil"
STAYS = "test_gil_cover.py::test_a_call_that_reads_more_than_the_filter_waits_for_the_mutex_with_the_gil"
PAUSED = ("test_gil_cover.py::test_a_bulk_add_that_waits_for_the_gil_at_a_pause_keeps_no_writer_waiting_for_"
          "the_mutex")
SHARES = "test_gil_cover.py::test_a_bulk_add_goes_on_under_the_gil_once_another_thread_writes_to_the_filter"
BESIDE = "test_gil_cover.py::test_a_bulk_add_that_was_called_back_keeps_the_gil_beside_a_second_bulk_add"
LEAVES_AGAIN = ("test_gil_cover.py::test_a_bulk_add_that_was_called_back_leaves_the_gil_again_when_it_is_left_"
                "alone")
NO_MUTEX = ("#include <sched.h>\n#undef PyMutex_Lock\n#undef PyMutex_Unlock\n"
            "#define PyMutex_Lock(m) ((void)(m))\n#define PyMutex_Unlock(m) ((void)(m))\n")

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    # L18: the child keeps the writers its parent's other threads were, and waits for them for ever
    "fork-not-counted": ("core/rbf_storage.c", "    __atomic_fetch_add(&rbf_registry.epoch, 1, __ATOMIC_SEQ_CST);\n",
                         "", 1, [f"{FORKED}[BloomFilter-concurrent]", f"{FORKED}[BlockedBloomFilter-concurrent]"]),
    "close-trusts-an-inherited-count": ("ext/ext_object.c", "    ext_gate_check(&self->gate);\n"
                                        "    return self->concurrent ?", "    return self->concurrent ?", 1,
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
        "ext/ext_scalable.c", "    uint32_t *hold = turn.took ? rbf_fork_hold() : NULL;", "    uint32_t *hold = NULL;",
        1, [WHOLE]),
}

# From CPython 3.13 on, with a GIL (SPEC 17 L22): a writer that keeps the thread state enters
# without the mutex while nobody works on the filter without the GIL, and one that needs the
# mutex waits for it without the GIL.
WITH_BOTH = {
    "a-writer-under-the-gil-never-takes-the-mutex": (
        "ext/ext_gate.c",
        "        if (__builtin_expect(__atomic_load_n(&g->away, __ATOMIC_ACQUIRE) == 0, 1)) "
        "return (ext_turn){NULL, 0};",
        "        return (ext_turn){NULL, 0};", 1,
        [f"{SAME_BYTES}[classic]", f"{SAME_BYTES}[blocked]", f"{SAME_BYTES}[counting]", f"{WAITS}[classic]"]),
    "a-writer-of-one-key-waits-for-the-mutex-with-the-gil": (
        "ext/ext_gate.c", "        if (standing == EXT_MAY_GO) return ext_gate_step_out(g);",
        "        if (0 && standing == EXT_MAY_GO) return ext_gate_step_out(g);", 1,
        [f"{STEPS_OUT}[classic-add]", f"{STEPS_OUT}[blocked-update]", f"{STEPS_OUT}[counting-remove]",
         f"{STEPS_OUT}[scalable-add]", f"{WAITS}[classic]"]),
    "clear-gives-up-the-gil-for-the-mutex": (
        "ext/ext_filter.c", "    ext_entry entry = ext_write_enter(self, EXT_STAYS);",
        "    ext_entry entry = ext_write_enter(self, EXT_MAY_GO);", 1, [f"{STAYS}[counting]"]),
    "a-set-operation-gives-up-the-gil-for-the-mutex": (
        "ext/ext_stats.c", "    ext_entry entry = ext_write_enter(self, EXT_STAYS);",
        "    ext_entry entry = ext_write_enter(self, EXT_MAY_GO);", 1, [f"{STAYS}[classic]"]),
    "a-paused-bulk-add-stays-announced": (
        "ext/ext_object.c", "    if (away && b->gate != NULL) ext_gate_withdraw(b->gate);\n", "", 1,
        [f"{PAUSED}[classic]", f"{PAUSED}[blocked]", f"{PAUSED}[counting]"]),
    "a-bulk-add-is-not-announced-again-after-a-pause": (
        "ext/ext_object.c", "        ext_bulk_leave(b, again && !away);", "        b->ts = PyEval_SaveThread();", 1,
        [f"{PAUSED}[classic]", f"{PAUSED}[blocked]", f"{PAUSED}[counting]"]),
    "a-step-out-is-not-announced": (
        "ext/ext_gate.c", "    (void)ext_gate_announce(g);\n    EXT_COUNT(ext_stepped_out);",
        "    EXT_COUNT(ext_stepped_out);", 1, [f"{STEPS_OUT}[classic-add]"]),
    # the slow way stays rare: the first write through the mutex calls the bulk add back under the GIL
    "a-writer-that-needs-the-mutex-does-not-knock": (
        "ext/ext_gate.c", "        if (standing != EXT_STAYS_QUIETLY) ext_gate_knock(g);\n", "", 1,
        [f"{SHARES}[classic]", f"{SHARES}[blocked]"]),
    "a-bulk-add-called-back-gives-up-the-gil-for-the-mutex": (
        "ext/ext_object.c", "b->patience != 0 ? EXT_STAYS_QUIETLY : EXT_MAY_GO;", "EXT_MAY_GO;", 1,
        [f"{BESIDE}[classic]", f"{BESIDE}[blocked]", f"{BESIDE}[counting]"]),
    "a-bulk-add-does-not-hear-a-knock": (
        "ext/ext_object.c", "!= b->heard) {", "!= b->heard && 0) {", 1,
        [f"{SHARES}[classic]", f"{SHARES}[counting]", f"{SHARES}[scalable]"]),
    "a-bulk-add-called-back-never-leaves-the-gil-again": (
        "ext/ext_object.c", "++b->calm >= b->patience;", "++b->calm < 0;", 1,
        [f"{LEAVES_AGAIN}[classic]", f"{LEAVES_AGAIN}[counting]"]),
    "bulk-adds-are-not-announced": (
        "ext/ext_fixed.c", "    int announced = detached && writing && !self->concurrent;", "    int announced = 0;", 1,
        [f"{SAME_BYTES}[classic]", f"{SAME_BYTES}[counting]", f"{SAID_SO}[classic]", f"{SAID_SO}[blocked]",
         f"{SAID_SO}[counting]", f"{WAITS}[blocked]"]),
    "scalable-bulk-adds-are-not-announced": (
        "ext/ext_scalable.c", "    int announced = detached && writing;", "    int announced = 0;", 1,
        [f"{SAID_SO}[scalable]"]),
    "save-is-not-announced": (
        "ext/ext_file.c", "    if (guarded) (void)ext_gate_announce(&self->gate);", "    (void)0;", 1,
        [f"{SAID_SO}[classic]", f"{SAID_SO}[counting]"]),
    "a-child-inherits-the-mutex-of-a-bulk-add": (
        "ext/ext_gate.c", "            g->mutex = (PyMutex){0};\n", "", 1,
        [f"{COVERED_CHILD}[classic]", f"{COVERED_CHILD}[counting]"]),
    "fork-keeps-who-was-away": (
        "ext/ext_gate.c", "            __atomic_store_n(&g->away, 0, __ATOMIC_RELAXED);", "", 1,
        [f"{COVERED_CHILD}[classic]", f"{COVERED_CHILD}[counting]"]),
    "the-mutex-of-a-write-section-is-kept": (
        "ext/ext_gate.c", "    if (turn.took) ext_gate_unlock(g);", "", 1, [f"{WAITS}[counting]"]),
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
elif sys.version_info >= (3, 13):
    DEGENERATES.update(WITH_BOTH)
