/* What the core gives the binding for threads and forks (SPEC 17 L11, L18): the count of forks, a
 * payload copied and cleared one word at a time, and a save that lets the writer in between
 * blocks. Helpers: test_storage.c. */
#include <pthread.h>
#include <sys/wait.h>
#include <time.h>

/* The exit status of a child that reports `code` (below 256), or 0xFFF if it did not exit. */
static unsigned ga_child_status(pid_t child) {
    int status = 0;
    if (child < 0 || waitpid(child, &status, 0) != child || !WIFEXITED(status)) return 0xFFFU;
    return (unsigned)WEXITSTATUS(status);
}

TEST(the_fork_count_is_one_more_in_every_child_and_stays_in_the_parent) {
    CHECK_EQ(rbf_fork_watch(), 0);
    CHECK_EQ(rbf_fork_watch(), 0); /* the handlers are installed once: a second set would count twice */
    uint32_t here = rbf_fork_epoch();
    fflush(NULL);
    pid_t child = fork();
    if (child == 0) {
        unsigned code = rbf_fork_epoch() == here + 1 ? 0U : 1U;
        pid_t grandchild = fork();
        if (grandchild == 0) _exit(rbf_fork_epoch() == here + 2 ? 0 : 1);
        code |= ga_child_status(grandchild) == 0 ? 0U : 2U;
        code |= rbf_fork_epoch() == here + 1 ? 0U : 4U; /* its own child changed nothing for it */
        _exit((int)code);
    }
    CHECK_EQ(ga_child_status(child), 0U);
    CHECK_EQ(rbf_fork_epoch(), here);
}

TEST(words_are_copied_out_and_zeroed_exactly_and_to_any_address) {
    uint64_t words[9];
    uint8_t out[1 + 9 * 8 + 1];
    for (unsigned i = 0; i < 9; i++) words[i] = test_pair(i).h1;
    for (size_t n = 0; n <= 8; n++) {
        memset(out, 0xA5, sizeof out);
        rbf_words_copy(out + 1, words, n); /* an odd address: a snapshot's payload begins where its header ends */
        CHECK_EQ(memcmp(out + 1, words, 8 * n), 0);
        CHECK_EQ(out[0], 0xA5);
        CHECK_EQ(out[1 + 8 * n], 0xA5); /* and not a byte more than n words */
    }
    rbf_words_zero(words + 1, 7);
    CHECK_EQ(words[0], test_pair(0).h1);
    CHECK_EQ(words[8], test_pair(8).h1);
    uint64_t left = 0;
    for (unsigned i = 1; i < 8; i++) left |= words[i];
    CHECK_EQ(left, 0);
}

TEST(a_snapshot_copied_word_by_word_is_the_snapshot) {
    rbf_params p[3];
    if (rbf_params_classic(&p[0], 1000, 0.01, 5) != RBF_OK || rbf_params_blocked(&p[1], 1000, 0.01, 5) != RBF_OK ||
        rbf_params_init(&p[2], RBF_KIND_COUNTING, 1000, 0.01, 5) != RBF_OK) {
        abort();
    }
    for (unsigned k = 0; k < 3; k++) {
        size_t bytes = (size_t)rbf_snapshot_bytes(&p[k]);
        uint64_t *words = rbf_alloc_aligned((size_t)p[k].payload_bytes);
        uint8_t *plain = malloc(bytes + 1), *shared = malloc(bytes + 1);
        if (words == NULL || plain == NULL || shared == NULL) abort();
        for (uint64_t i = 0; i < 700; i++) rbf_filter_add_pairs(&p[k], words, &(rbf_pair){test_pair(i).h1, test_pair(i).h2}, 1, 0);
        plain[bytes] = shared[bytes] = 0x5A;
        rbf_snapshot_write(&p[k], words, plain);
        rbf_snapshot_write_shared(&p[k], words, shared);
        CHECK_EQ(memcmp(plain, shared, bytes + 1), 0);
        rbf_params back;
        CHECK_EQ(rbf_snapshot_check(shared, bytes, &back), RBF_OK);
        CHECK(same_params(&back, &p[k]));
        free(plain);
        free(shared);
        rbf_free_aligned(words, (size_t)p[k].payload_bytes);
    }
}

/* A guard that counts, and notes every write to the file that happens while it is held. */
static struct {
    int held, entered, left, twice;
    unsigned long writes_at_enter, writes_inside;
} ga_guard;

static void ga_enter(void *owner) {
    ga_guard.twice += ga_guard.held || owner != (void *)&ga_guard;
    ga_guard.held = 1;
    ga_guard.entered++;
    ga_guard.writes_at_enter = rbf_sys_calls(RBF_SYS_WRITE);
}

static void ga_leave(void *owner) {
    ga_guard.twice += !ga_guard.held || owner != (void *)&ga_guard;
    ga_guard.writes_inside += rbf_sys_calls(RBF_SYS_WRITE) - ga_guard.writes_at_enter;
    ga_guard.held = 0;
    ga_guard.left++;
}

TEST(a_guarded_save_holds_the_guard_for_the_copy_of_each_block_and_for_no_write) {
    st_begin();
    const char *path = st_path("guarded.rbf");
    rbf_params p;
    if (rbf_params_classic(&p, 2000000, 0.01, 3) != RBF_OK) abort(); /* 2.4 MiB of payload: three blocks of at most 1 MiB */
    size_t payload = (size_t)p.payload_bytes, bytes = (size_t)rbf_snapshot_bytes(&p);
    CHECK(payload > 2 * ((size_t)1 << 20) && payload < 3 * ((size_t)1 << 20));
    uint64_t *words = rbf_alloc_aligned(payload);
    uint8_t *want = malloc(bytes), *got = malloc(bytes);
    if (words == NULL || want == NULL || got == NULL) abort();
    for (uint64_t i = 0; i < 50000; i++) rbf_classic_add(words, p.units, p.k_or_s, test_pair(i));
    rbf_snapshot_write(&p, words, want);
    memset(&ga_guard, 0, sizeof ga_guard);
    const rbf_guard guard = {ga_enter, ga_leave, &ga_guard};
    unsigned long writes = rbf_sys_calls(RBF_SYS_WRITE);
    CHECK_EQ(rbf_snapshot_save_guarded(path, &p, words, NULL, &guard), RBF_OK);
    CHECK(rbf_sys_calls(RBF_SYS_WRITE) - writes >= 5); /* header, three blocks, checksum: the counter does count */
    CHECK_EQ(ga_guard.entered, 3);
    CHECK_EQ(ga_guard.left, 3);
    CHECK_EQ(ga_guard.held, 0);
    CHECK_EQ(ga_guard.twice, 0);
    CHECK_EQ(ga_guard.writes_inside, 0);
    CHECK_EQ(st_read(path, got, bytes), bytes);
    CHECK_EQ(memcmp(got, want, bytes), 0);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK); /* without a guard: the same file */
    CHECK_EQ(st_read(path, got, bytes), bytes);
    CHECK_EQ(memcmp(got, want, bytes), 0);
    CHECK_EQ(ga_guard.entered, 3);
    free(want);
    free(got);
    rbf_free_aligned(words, payload);
}

TEST(a_stage_taken_into_use_again_after_a_clear_is_the_stage_it_was) {
    rbf_scalable s;
    rbf_status why = RBF_OK;
    CHECK_EQ(rbf_scalable_init(&s, RBF_KIND_CLASSIC, 100, 0.01, 9), RBF_OK);
    for (uint64_t i = 0; s.count < 3; i++) CHECK(rbf_scalable_add(&s, test_pair(i), &why) >= 0);
    const uint64_t *words = s.stages[2].words;
    rbf_params before = s.stages[2].params;
    rbf_scalable_clear(&s);
    CHECK_EQ(s.count, 1);
    uint64_t left = 0;
    for (unsigned k = 0; k < 3; k++) {
        for (size_t i = 0; i < s.stages[k].params.payload_bytes / 8; i++) left |= s.stages[k].words[i];
    }
    CHECK_EQ(left, 0); /* every word of every stage that was in use */
    for (uint64_t i = 0; s.count < 3; i++) CHECK(rbf_scalable_add(&s, test_pair(i), &why) >= 0);
    CHECK(s.stages[2].words == words);
    CHECK(same_params(&s.stages[2].params, &before));
    CHECK_EQ(s.stages[2].inserted, 1);
    CHECK_EQ(rbf_scalable_contains(&s, test_pair(0)), 1);
    rbf_scalable_free(&s);
}

/* A hold (SPEC 17 L21): a stretch in which a thread changes several fields that belong together.
 * fork() waits until no thread is inside one, so the child never gets the fields half-changed. */
enum { GA_HOLDERS = 3, GA_FORKS = 40 };

static struct {
    uint32_t started, done, stop;
    struct {
        uint64_t first, second; /* changed one after the other inside a hold: equal outside of it */
    } pair[GA_HOLDERS];
} ga_hold;

static void *ga_hold_once(void *unused) {
    (void)unused;
    uint32_t *hold = rbf_fork_hold();
    __atomic_store_n(&ga_hold.started, 1, __ATOMIC_SEQ_CST);
    nanosleep(&(struct timespec){0, 100000000L}, NULL);
    __atomic_store_n(&ga_hold.done, 1, __ATOMIC_SEQ_CST);
    rbf_fork_release(hold);
    return NULL;
}

static void *ga_hold_again(void *unused) {
    (void)unused;
    rbf_fork_release(rbf_fork_hold());
    __atomic_store_n(&ga_hold.stop, 1, __ATOMIC_SEQ_CST);
    return NULL;
}

TEST(a_fork_waits_for_the_thread_that_is_inside_a_hold) {
    CHECK_EQ(rbf_fork_watch(), 0);
    memset(&ga_hold, 0, sizeof ga_hold);
    pthread_t thread;
    if (pthread_create(&thread, NULL, ga_hold_once, NULL) != 0) abort();
    while (!__atomic_load_n(&ga_hold.started, __ATOMIC_SEQ_CST)) sched_yield();
    fflush(NULL);
    pid_t child = fork(); /* the thread is inside, for a tenth of a second */
    if (child == 0) {
        /* The child's memory is that of the instant of the fork: by then the thread had left. */
        unsigned code = __atomic_load_n(&ga_hold.done, __ATOMIC_SEQ_CST) == 1 ? 0U : 1U;
        alarm(10); /* a hold the child could not take would hang it */
        rbf_fork_release(rbf_fork_hold());
        _exit((int)code);
    }
    CHECK_EQ(ga_child_status(child), 0U);
    pthread_join(thread, NULL);
    CHECK_EQ(__atomic_load_n(&ga_hold.done, __ATOMIC_SEQ_CST), 1U);
    /* The parent's threads take holds again after the fork. Asked of a thread that is given five
     * seconds: a hold that never begins must fail this test and not stop the harness. */
    if (pthread_create(&thread, NULL, ga_hold_again, NULL) != 0) abort();
    for (unsigned ms = 0; ms < 5000 && !__atomic_load_n(&ga_hold.stop, __ATOMIC_SEQ_CST); ms++) {
        nanosleep(&(struct timespec){0, 1000000L}, NULL);
    }
    CHECK_EQ(__atomic_load_n(&ga_hold.stop, __ATOMIC_SEQ_CST), 1U);
    if (__atomic_load_n(&ga_hold.stop, __ATOMIC_SEQ_CST)) {
        pthread_join(thread, NULL);
    } else {
        pthread_detach(thread);
    }
}

static void *ga_hold_worker(void *arg) {
    size_t mine = (size_t)(uintptr_t)arg;
    while (!__atomic_load_n(&ga_hold.stop, __ATOMIC_SEQ_CST)) {
        uint32_t *hold = rbf_fork_hold();
        __atomic_fetch_add(&ga_hold.pair[mine].first, 1, __ATOMIC_SEQ_CST);
        for (volatile unsigned spin = 0; spin < 200; spin++) { /* most of the time is spent between the two */
        }
        __atomic_fetch_add(&ga_hold.pair[mine].second, 1, __ATOMIC_SEQ_CST);
        rbf_fork_release(hold);
    }
    return NULL;
}

TEST(no_fork_lands_between_two_changes_made_inside_one_hold) {
    CHECK_EQ(rbf_fork_watch(), 0);
    memset(&ga_hold, 0, sizeof ga_hold);
    pthread_t threads[GA_HOLDERS];
    for (size_t t = 0; t < GA_HOLDERS; t++) {
        if (pthread_create(&threads[t], NULL, ga_hold_worker, (void *)(uintptr_t)t) != 0) abort();
    }
    while (__atomic_load_n(&ga_hold.pair[GA_HOLDERS - 1].second, __ATOMIC_SEQ_CST) == 0) sched_yield();
    fflush(NULL);
    unsigned torn = 0, clean = 0;
    for (unsigned i = 0; i < GA_FORKS; i++) {
        pid_t child = fork();
        if (child == 0) {
            unsigned code = 0;
            for (size_t t = 0; t < GA_HOLDERS; t++) code += ga_hold.pair[t].first != ga_hold.pair[t].second ? 1U : 0U;
            if (code > 1) code = 1;
            alarm(10);
            rbf_fork_release(rbf_fork_hold());
            _exit((int)code);
        }
        unsigned status = ga_child_status(child);
        torn += status == 1;
        clean += status == 0;
        nanosleep(&(struct timespec){0, 500000L}, NULL);
    }
    __atomic_store_n(&ga_hold.stop, 1, __ATOMIC_SEQ_CST);
    for (size_t t = 0; t < GA_HOLDERS; t++) pthread_join(threads[t], NULL);
    CHECK_EQ(torn, 0U);
    CHECK_EQ(clean, (unsigned)GA_FORKS);
    for (size_t t = 0; t < GA_HOLDERS; t++) { /* the workers did work, between the forks too */
        CHECK(ga_hold.pair[t].first > GA_FORKS);
        CHECK_EQ(ga_hold.pair[t].first, ga_hold.pair[t].second);
    }
}

static void run_gate_tests(void) {
    RUN(the_fork_count_is_one_more_in_every_child_and_stays_in_the_parent);
    RUN(a_fork_waits_for_the_thread_that_is_inside_a_hold);
    RUN(no_fork_lands_between_two_changes_made_inside_one_hold);
    RUN(words_are_copied_out_and_zeroed_exactly_and_to_any_address);
    RUN(a_snapshot_copied_word_by_word_is_the_snapshot);
    RUN(a_guarded_save_holds_the_guard_for_the_copy_of_each_block_and_for_no_write);
    RUN(a_stage_taken_into_use_again_after_a_clear_is_the_stage_it_was);
}
