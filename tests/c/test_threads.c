/* Several writers and readers at once (SPEC T1, T3), and the batch functions the binding uses.
 * CHECK is only ever called on the main thread, after the workers have been joined. */
#include <pthread.h>
#include <sched.h>
#include <stdlib.h>

#if defined(__SANITIZE_THREAD__)
#define RBF_T_TSAN 1
#elif defined(__has_feature)
#if __has_feature(thread_sanitizer)
#define RBF_T_TSAN 1
#endif
#endif

static uint64_t mix64(uint64_t x) { /* splitmix64: test keys only */
    x += UINT64_C(0x9E3779B97F4A7C15);
    x = (x ^ (x >> 30)) * UINT64_C(0xBF58476D1CE4E5B9);
    x = (x ^ (x >> 27)) * UINT64_C(0x94D049BB133111EB);
    return x ^ (x >> 31);
}

static rbf_pair test_pair(uint64_t id) { return (rbf_pair){mix64(id), mix64(id ^ UINT64_C(0xABCDEF))}; }

TEST(add_atomic_alone_behaves_like_add) {
    uint64_t a[2] = {0, 0}, b[2] = {0, 0};
    CHECK_EQ(rbf_classic_add_atomic(a, 128, 2, (rbf_pair){1, 0}), 1); /* the hand-worked key: bits 79 and 30 */
    CHECK_EQ(a[0], UINT64_C(1) << 30);
    CHECK_EQ(a[1], UINT64_C(1) << 15);
    CHECK_EQ(rbf_classic_add_atomic(a, 128, 2, (rbf_pair){1, 0}), 0);
    uint64_t only_30[2] = {UINT64_C(1) << 30, 0};
    CHECK_EQ(rbf_classic_add_atomic(only_30, 128, 2, (rbf_pair){1, 0}), 1); /* one of two bits was new */
    a[0] = a[1] = 0;
    int same_answers = 1;
    for (uint64_t i = 0; i < 300; i++) {
        same_answers = same_answers && rbf_classic_add_atomic(a, 128, 3, test_pair(i)) == rbf_classic_add(b, 128, 3, test_pair(i));
    }
    CHECK(same_answers);
    CHECK_EQ(a[0], b[0]);
    CHECK_EQ(a[1], b[1]);
    CHECK(a[0] != 0);
}

TEST(add_pairs_counts_the_new_keys_in_both_modes) {
    rbf_pair pairs[500];
    for (unsigned i = 0; i < 500; i++) pairs[i] = test_pair(i % 400); /* the last 100 repeat earlier keys */
    for (int atomic = 0; atomic <= 1; atomic++) {
        uint64_t one_by_one[32] = {0}, batch[32] = {0};
        size_t expected = 0;
        for (unsigned i = 0; i < 500; i++) expected += (size_t)rbf_classic_add(one_by_one, 2048, 5, pairs[i]);
        CHECK_EQ(rbf_classic_add_pairs(batch, 2048, 5, pairs, 500, atomic), expected);
        CHECK_EQ(memcmp(batch, one_by_one, sizeof batch), 0);
        CHECK(expected > 300 && expected <= 400);
        CHECK_EQ(rbf_classic_add_pairs(batch, 2048, 5, pairs, 500, atomic), 0); /* nothing new the second time */
        CHECK_EQ(rbf_classic_add_pairs(batch, 2048, 5, pairs, 0, atomic), 0);
        CHECK_EQ(memcmp(batch, one_by_one, sizeof batch), 0);
        /* A batch of one: the first pair is not skipped (in the 500 above it comes round again). */
        uint64_t only_first[32] = {0}, alone[32] = {0};
        CHECK_EQ(rbf_classic_add(alone, 2048, 5, pairs[0]), 1);
        CHECK_EQ(rbf_classic_add_pairs(only_first, 2048, 5, pairs, 1, atomic), 1);
        CHECK_EQ(memcmp(only_first, alone, sizeof alone), 0);
    }
}

TEST(contains_pairs_fills_one_flag_per_key_and_counts) {
    uint64_t words[32] = {0};
    rbf_pair pairs[6] = {test_pair(1), test_pair(2), test_pair(3), test_pair(4), test_pair(5), test_pair(1)};
    uint8_t flags[7];
    rbf_classic_add(words, 2048, 5, test_pair(1));
    rbf_classic_add(words, 2048, 5, test_pair(4));
    memset(flags, 0xEE, sizeof flags);
    CHECK_EQ(rbf_classic_contains_pairs(words, 2048, 5, pairs, 6, flags), 3);
    CHECK_EQ(flags[0], 1);
    CHECK_EQ(flags[1], 0);
    CHECK_EQ(flags[2], 0);
    CHECK_EQ(flags[3], 1);
    CHECK_EQ(flags[4], 0);
    CHECK_EQ(flags[5], 1);
    CHECK_EQ(flags[6], 0xEE); /* nothing written past n */
    CHECK_EQ(rbf_classic_contains_pairs(words, 2048, 5, pairs, 6, NULL), 3); /* counting only */
    CHECK_EQ(rbf_classic_contains_pairs(words, 2048, 5, pairs, 0, flags), 0);
    CHECK_EQ(flags[0], 1);
}

TEST(hash_fixed_equals_hashing_each_item) {
    uint8_t data[5 * 40];
    rbf_pair out[41];
    for (unsigned i = 0; i < sizeof data; i++) data[i] = (uint8_t)(i * 37 + 11);
    memset(out, 0xEE, sizeof out);
    rbf_hash_fixed(data, 5, 40, 99, RBF_DOMAIN_BYTES, out);
    int same = 1;
    for (unsigned i = 0; i < 40; i++) {
        rbf_pair want = rbf_hash_key(data + (size_t)5 * i, 5, 99, RBF_DOMAIN_BYTES);
        same = same && out[i].h1 == want.h1 && out[i].h2 == want.h2;
    }
    CHECK(same);
    CHECK_EQ(out[40].h1, UINT64_C(0xEEEEEEEEEEEEEEEE)); /* nothing written past n */
    int64_t ints[3] = {0, -1, INT64_C(0x0102030405060708)};
    rbf_hash_fixed((const uint8_t *)ints, 8, 3, 7, RBF_DOMAIN_INT, out);
    for (unsigned i = 0; i < 3; i++) {
        CHECK_EQ(out[i].h1, rbf_hash_int64(ints[i], 7).h1);
        CHECK_EQ(out[i].h2, rbf_hash_int64(ints[i], 7).h2);
    }
    CHECK(out[0].h1 != rbf_hash_key(ints, 8, 7, RBF_DOMAIN_BYTES).h1); /* the domain is honoured */
}

/* --- Four threads hammering the same cache line, kept in step region by region. ------------- */

#define RACE_THREADS 4
#define RACE_REGIONS 4000
#define RACE_WORDS 8 /* one cache line per region */
#define RACE_OPS 128
#define RACE_BITS (UINT64_C(64) * RACE_WORDS)

typedef void (*race_op)(uint64_t *region, unsigned thread, unsigned r, unsigned i);

static struct {
    uint64_t *words;
    race_op op;
    uint32_t finished; /* region completions, all threads together */
} race;

static void *race_worker(void *arg) {
    unsigned t = (unsigned)(uintptr_t)arg;
    for (unsigned r = 0; r < RACE_REGIONS; r++) {
        for (unsigned i = 0; i < RACE_OPS; i++) race.op(race.words + (size_t)r * RACE_WORDS, t, r, i);
        __atomic_fetch_add(&race.finished, 1, __ATOMIC_SEQ_CST);
        /* Wait for the others, so all four start the next region together. */
        for (unsigned spins = 0; __atomic_load_n(&race.finished, __ATOMIC_SEQ_CST) < (r + 1) * RACE_THREADS; spins++) {
            if (spins > 200) sched_yield();
        }
    }
    return NULL;
}

/* Runs `op` from four threads, then `serial` (the same work, one thread) into a second array.
 * Returns how many regions differ: bits that a writer set and another writer lost. */
static unsigned race_lost_regions(race_op op, race_op serial) {
    size_t bytes = (size_t)RACE_REGIONS * RACE_WORDS * sizeof(uint64_t);
    uint64_t *parallel = calloc(1, bytes), *expected = calloc(1, bytes);
    pthread_t ids[RACE_THREADS];
    unsigned lost = 0, started = 0;
    if (parallel == NULL || expected == NULL) abort();
    race.words = parallel;
    race.op = op;
    race.finished = 0;
    for (unsigned t = 0; t < RACE_THREADS; t++) started += pthread_create(&ids[t], NULL, race_worker, (void *)(uintptr_t)t) == 0;
    if (started != RACE_THREADS) abort();
    for (unsigned t = 0; t < RACE_THREADS; t++) pthread_join(ids[t], NULL);
    for (unsigned r = 0; r < RACE_REGIONS; r++) {
        for (unsigned t = 0; t < RACE_THREADS; t++) {
            for (unsigned i = 0; i < RACE_OPS; i++) serial(expected + (size_t)r * RACE_WORDS, t, r, i);
        }
        lost += memcmp(parallel + (size_t)r * RACE_WORDS, expected + (size_t)r * RACE_WORDS, RACE_WORDS * sizeof(uint64_t)) != 0;
    }
    free(parallel);
    free(expected);
    return lost;
}

/* Thread t owns the bits whose index is t modulo 4: every op sets a bit nobody else sets. */
static unsigned race_bit(unsigned thread, unsigned i) { return i * RACE_THREADS + thread; }

static void race_set_atomic(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    (void)r;
    unsigned bit = race_bit(thread, i);
    rbf_word_fetch_or(&region[bit >> 6], UINT64_C(1) << (bit & 63));
}

static void race_set_serial(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    (void)r;
    unsigned bit = race_bit(thread, i);
    region[bit >> 6] |= UINT64_C(1) << (bit & 63);
}

static rbf_pair race_key(unsigned thread, unsigned r, unsigned i) {
    return test_pair(((uint64_t)r << 20) | ((uint64_t)thread << 10) | i);
}

static void race_add_atomic(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    rbf_classic_add_atomic(region, RACE_BITS, 2, race_key(thread, r, i));
}

static void race_add_serial(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    rbf_classic_add(region, RACE_BITS, 2, race_key(thread, r, i));
}

TEST(four_threads_setting_bits_atomically_lose_none) {
    CHECK_EQ(race_lost_regions(race_set_atomic, race_set_serial), 0);
}

TEST(four_threads_adding_keys_atomically_equal_one_thread) {
    CHECK_EQ(race_lost_regions(race_add_atomic, race_add_serial), 0);
}

#ifndef RBF_T_TSAN
static void race_set_plain(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    (void)r;
    unsigned bit = race_bit(thread, i);
    volatile uint64_t *word = &region[bit >> 6]; /* volatile: a real read and a real write every time */
    *word = *word | (UINT64_C(1) << (bit & 63));
}

/* The control for the two tests above: the same harness with an ordinary |= must lose bits.
 * If it does not, the harness cannot tell a safe primitive from an unsafe one. */
TEST(control_four_threads_with_a_plain_or_lose_bits) {
    unsigned lost = race_lost_regions(race_set_plain, race_set_serial);
    printf("     race control: %u of %d regions lost bits with a plain |=\n", lost, RACE_REGIONS);
    CHECK(lost > 0);
}
#endif

/* --- One writer, three readers: a key that has been added is never reported absent. ---------- */

#define RW_KEYS 200000
#define RW_BITS (UINT64_C(1) << 21)

static struct {
    uint64_t *words;
    int atomic;
    uint64_t added;  /* keys 0 .. added-1 are in the filter */
    uint64_t misses; /* how often a reader did not find one of them */
    uint64_t reads;
    uint64_t seen;   /* reads so far, as the readers go: the writer keeps step with it */
    int first_key_present;
} rw;

static void *rw_writer(void *arg) {
    (void)arg;
    for (uint64_t i = 0; i < RW_KEYS; i++) {
        if (rw.atomic) {
            rbf_classic_add_atomic(rw.words, RW_BITS, 7, test_pair(i));
        } else {
            rbf_classic_add(rw.words, RW_BITS, 7, test_pair(i));
        }
        __atomic_store_n(&rw.added, i + 1, __ATOMIC_SEQ_CST);
        /* The writer does not run ahead of the readers: on a busy machine it could add every key
         * before any reader got a turn, and the test would have compared nothing. One read at
         * least for every hundred keys, so 2,000 reads happen beside the writing whatever the speeds. */
        while (i % 100 == 99 && __atomic_load_n(&rw.seen, __ATOMIC_SEQ_CST) < (i + 1) / 100) sched_yield();
    }
    return NULL;
}

static void *rw_reader(void *arg) {
    uint64_t state = (uint64_t)(uintptr_t)arg, misses = 0, reads = 0;
    for (;;) {
        uint64_t added = __atomic_load_n(&rw.added, __ATOMIC_SEQ_CST);
        if (added > 0) {
            state = mix64(state);
            misses += !rbf_classic_contains(rw.words, RW_BITS, 7, test_pair(state % added));
            reads++;
            __atomic_fetch_add(&rw.seen, 1, __ATOMIC_SEQ_CST);
        }
        if (added == RW_KEYS) break;
    }
    __atomic_fetch_add(&rw.misses, misses, __ATOMIC_SEQ_CST);
    __atomic_fetch_add(&rw.reads, reads, __ATOMIC_SEQ_CST);
    return NULL;
}

static void readers_against_one_writer(int atomic) {
    pthread_t writer, readers[3];
    unsigned started = 0;
    rw.words = calloc(RW_BITS / 64, sizeof(uint64_t));
    if (rw.words == NULL) abort();
    rw.atomic = atomic;
    rw.added = rw.misses = rw.reads = rw.seen = 0;
    for (unsigned t = 0; t < 3; t++) started += pthread_create(&readers[t], NULL, rw_reader, (void *)(uintptr_t)(t + 1)) == 0;
    started += pthread_create(&writer, NULL, rw_writer, NULL) == 0;
    if (started != 4) abort();
    pthread_join(writer, NULL);
    for (unsigned t = 0; t < 3; t++) pthread_join(readers[t], NULL);
    rw.first_key_present = rbf_classic_contains(rw.words, RW_BITS, 7, test_pair(0));
    free(rw.words);
}

TEST(readers_never_miss_a_key_added_by_a_single_writer) {
    readers_against_one_writer(0);
    CHECK_EQ(rw.misses, 0);
    CHECK(rw.reads > 1000); /* the readers really did read while the writer wrote */
    CHECK_EQ(rw.first_key_present, 1);
}

TEST(readers_never_miss_a_key_added_by_an_atomic_writer) {
    readers_against_one_writer(1);
    CHECK_EQ(rw.misses, 0);
    CHECK(rw.reads > 1000);
    CHECK_EQ(rw.first_key_present, 1);
}

static void run_thread_tests(void) {
    RUN(add_atomic_alone_behaves_like_add);
    RUN(add_pairs_counts_the_new_keys_in_both_modes);
    RUN(contains_pairs_fills_one_flag_per_key_and_counts);
    RUN(hash_fixed_equals_hashing_each_item);
    RUN(four_threads_setting_bits_atomically_lose_none);
    RUN(four_threads_adding_keys_atomically_equal_one_thread);
#ifndef RBF_T_TSAN
    if (getenv("RBF_RACE_CONTROL") != NULL) {
        RUN(control_four_threads_with_a_plain_or_lose_bits);
    } else {
        printf("skip control_four_threads_with_a_plain_or_lose_bits (set RBF_RACE_CONTROL=1; needs real parallelism)\n");
    }
#endif
    RUN(readers_never_miss_a_key_added_by_a_single_writer);
    RUN(readers_never_miss_a_key_added_by_an_atomic_writer);
}
