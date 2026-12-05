/* Statistics and set operations of the core (A1-A4). The expected numbers are worked by hand
 * from the formulas of SPEC 3.5; filters are a few words set bit by bit. */
#include <math.h>

static int st_close(double got, double want) { return fabs(got - want) <= 1e-12 * fabs(want) + 1e-300; }

TEST(occupied_positions_are_bits_or_counters_that_are_not_zero) {
    rbf_params classic = {.kind = RBF_KIND_CLASSIC, .k_or_s = 2, .units = 128, .payload_bytes = 16};
    rbf_params counting = {.kind = RBF_KIND_COUNTING, .k_or_s = 2, .units = 32, .payload_bytes = 16};
    rbf_params blocked = {.kind = RBF_KIND_BLOCKED, .k_or_s = 1, .units = 2, .payload_bytes = 128};
    uint64_t words[16] = {0};
    CHECK_EQ(rbf_filter_positions(&classic), 128);
    CHECK_EQ(rbf_filter_positions(&counting), 32); /* counters, not bits */
    CHECK_EQ(rbf_filter_positions(&blocked), 1024); /* two blocks of 512 */
    CHECK_EQ(rbf_filter_occupied(&classic, words), 0);
    CHECK_EQ(rbf_filter_occupied(&counting, words), 0);
    words[0] = UINT64_C(0xF000000000000001); /* five bits; two counters: 1 and 15 */
    words[1] = UINT64_C(0x0000842100000000); /* four bits; four counters: 1, 2, 4, 8 */
    CHECK_EQ(rbf_filter_occupied(&classic, words), 9);
    CHECK_EQ(rbf_filter_occupied(&counting, words), 6);
    words[1] = UINT64_MAX;
    CHECK_EQ(rbf_filter_occupied(&classic, words), 69);
    CHECK_EQ(rbf_filter_occupied(&counting, words), 18);
    words[15] = 3;
    CHECK_EQ(rbf_filter_occupied(&blocked, words), 71); /* every word of both blocks is counted */
}

TEST(estimates_are_the_formulas_of_the_specification) {
    rbf_params classic = {.kind = RBF_KIND_CLASSIC, .k_or_s = 1, .units = 64, .payload_bytes = 8};
    rbf_params seven = {.kind = RBF_KIND_CLASSIC, .k_or_s = 7, .units = 9664, .payload_bytes = 1208};
    rbf_params counting = {.kind = RBF_KIND_COUNTING, .k_or_s = 2, .units = 16, .payload_bytes = 8};
    rbf_params blocked = {.kind = RBF_KIND_BLOCKED, .k_or_s = 1, .units = 1, .payload_bytes = 64};
    /* -(m/k) ln(1 - X/m): m = 64, k = 1, half full: 64 ln 2 */
    CHECK(st_close(rbf_filter_estimate_count(&classic, 32), 44.361419555836500));
    CHECK(rbf_filter_estimate_count(&classic, 0) == 0.0);
    /* full: as for 63 of 64, 64 ln 64 - "at least" */
    CHECK(st_close(rbf_filter_estimate_count(&classic, 64), 266.16851733501898));
    CHECK(st_close(rbf_filter_estimate_count(&classic, 64), rbf_filter_estimate_count(&classic, 63)));
    /* BloomFilter(1000, 0.01) half full: -(9664/7) ln(1/2) = 956.93... keys */
    CHECK(st_close(rbf_filter_estimate_count(&seven, 4832), 9664.0 / 7.0 * 0.69314718055994531));
    /* Counting: the same with counters; 8 of 16, k = 2: 8 ln 2 */
    CHECK(st_close(rbf_filter_estimate_count(&counting, 8), 5.5451774444795625));
    /* Blocked, s = 1: a key sets 8 bits with replacement within sectors: 512 (1 - 63/64) = 8 per key;
     * one block half full: -(512/8) ln(1/2) = 64 ln 2 */
    CHECK(st_close(rbf_filter_estimate_count(&blocked, 256), 44.361419555836500));
    blocked.k_or_s = 3; /* 512 (1 - (63/64)^3) = 23.626953125 positions per key */
    CHECK(st_close(rbf_filter_estimate_count(&blocked, 256), 512.0 / 23.626953125 * 0.69314718055994531));

    uint64_t words[8] = {0};
    CHECK(rbf_filter_estimated_fpr(&classic, words) == 0.0);
    words[0] = UINT64_C(0xFFFF); /* 16 of 64 bits */
    CHECK(st_close(rbf_filter_estimated_fpr(&classic, words), 0.25));
    classic.k_or_s = 3;
    CHECK(st_close(rbf_filter_estimated_fpr(&classic, words), 0.015625)); /* (1/4)^3 */
    CHECK(st_close(rbf_filter_estimated_fpr(&counting, words), 0.0625));  /* 4 of 16 counters, k = 2 */
    /* Blocked: the product over the eight sectors of (bits of the sector / 64)^s */
    blocked.k_or_s = 1;
    CHECK(rbf_filter_estimated_fpr(&blocked, words) == 0.0); /* seven sectors are empty */
    for (int j = 0; j < 8; j++) words[j] = UINT64_C(0xFFFFFFFF); /* every sector half full */
    CHECK(st_close(rbf_filter_estimated_fpr(&blocked, words), 0.00390625)); /* (1/2)^8 */
    blocked.k_or_s = 2;
    CHECK(st_close(rbf_filter_estimated_fpr(&blocked, words), 0.0000152587890625)); /* (1/4)^8 */
    words[3] = UINT64_MAX; /* one sector full: one factor of 1 instead of 1/4 */
    CHECK(st_close(rbf_filter_estimated_fpr(&blocked, words), 0.00006103515625));
    uint64_t two[16] = {0}; /* two blocks, the second empty: the mean over the blocks */
    rbf_params pair = {.kind = RBF_KIND_BLOCKED, .k_or_s = 1, .units = 2, .payload_bytes = 128};
    for (int j = 0; j < 8; j++) two[j] = UINT64_C(0xFFFFFFFF);
    CHECK(st_close(rbf_filter_estimated_fpr(&pair, two), 0.001953125));
}

TEST(words_are_combined_also_into_one_of_the_operands) {
    uint64_t a[3] = {UINT64_C(0xF0F0), 0, UINT64_MAX}, b[3] = {UINT64_C(0x0FF0), 5, 1}, out[3] = {9, 9, 9};
    rbf_words_or(out, a, b, 3);
    CHECK_EQ(out[0], 0xFFF0);
    CHECK_EQ(out[1], 5);
    CHECK_EQ(out[2], UINT64_MAX);
    rbf_words_and(out, a, b, 3);
    CHECK_EQ(out[0], 0x00F0);
    CHECK_EQ(out[1], 0);
    CHECK_EQ(out[2], 1);
    rbf_words_or(out, a, b, 2); /* the count is kept: the third word stays */
    CHECK_EQ(out[2], 1);
    rbf_words_or(a, a, b, 3); /* into the left operand */
    CHECK_EQ(a[0], 0xFFF0);
    CHECK_EQ(a[1], 5);
    rbf_words_and(b, a, b, 3); /* into the right one: (a | b) & b is b */
    CHECK_EQ(b[0], 0x0FF0);
    CHECK_EQ(b[1], 5);
    CHECK_EQ(b[2], 1);
}

TEST(a_scalable_filter_sums_its_stages_and_combines_their_rates) {
    rbf_scalable s;
    uint64_t occupied = 9, positions = 9, set = 0, bits = 0;
    sc_new(&s, RBF_KIND_CLASSIC, 16, 0.01, 0);
    rbf_scalable_fill(&s, &occupied, &positions);
    CHECK_EQ(occupied, 0);
    CHECK_EQ(positions, s.stages[0].params.units);
    CHECK(rbf_scalable_estimated_fpr(&s) == 0.0);
    CHECK_EQ(sc_fill(&s, 0, 100), 100);
    CHECK_EQ(s.count, 3);
    double none = 1;
    for (uint32_t i = 0; i < s.count; i++) {
        const rbf_stage *stage = &s.stages[i];
        uint64_t x = 0;
        for (uint64_t w = 0; w < stage->params.units / 64; w++) x += (uint64_t)__builtin_popcountll(stage->words[w]);
        set += x;
        bits += stage->params.units;
        none *= 1.0 - pow((double)x / (double)stage->params.units, stage->params.k_or_s);
    }
    rbf_scalable_fill(&s, &occupied, &positions);
    CHECK_EQ(occupied, set);
    CHECK_EQ(positions, bits);
    CHECK(set > 500 && set < bits);
    CHECK(st_close(rbf_scalable_estimated_fpr(&s), 1.0 - none));
    CHECK(rbf_scalable_estimated_fpr(&s) > 0 && rbf_scalable_estimated_fpr(&s) < 0.01);
    rbf_scalable_free(&s);
}

/* Filters of a megabyte and more take the batch path that prefetches for writing (M10): it must
 * leave exactly the bits, and return exactly the count, of one call per key. */
TEST(batch_adds_to_a_filter_larger_than_the_cache_equal_single_adds) {
    enum { KEYS = 1003 }; /* not a whole number of prefetch batches */
    static rbf_pair pairs[KEYS];
    for (uint64_t i = 0; i < KEYS; i++) pairs[i] = cn_pair(i % 900); /* the last 103 repeat earlier keys */
    for (int kind = RBF_KIND_CLASSIC; kind <= RBF_KIND_BLOCKED; kind++) {
        rbf_params p = {0};
        CHECK_EQ(rbf_params_init(&p, (uint8_t)kind, 1000000, 0.01, 0), RBF_OK);
        CHECK(p.payload_bytes >= RBF_PREFETCH_MIN_BYTES);
        size_t bytes = (size_t)p.payload_bytes;
        uint64_t *batch = rbf_alloc_aligned(bytes), *single = rbf_alloc_aligned(bytes), *atomic = rbf_alloc_aligned(bytes);
        if (batch == NULL || single == NULL || atomic == NULL) abort();
        size_t fresh = 0;
        for (int i = 0; i < KEYS; i++) {
            fresh += (size_t)(kind == RBF_KIND_BLOCKED ? rbf_blocked_add(single, p.units, p.k_or_s, pairs[i])
                                                        : rbf_classic_add(single, p.units, p.k_or_s, pairs[i]));
        }
        CHECK_EQ(fresh, 900);
        CHECK_EQ(rbf_filter_add_pairs(&p, batch, pairs, KEYS, 0), 900);
        CHECK(memcmp(batch, single, bytes) == 0);
        CHECK_EQ(rbf_filter_add_pairs(&p, atomic, pairs, KEYS, 1), 900);
        CHECK(memcmp(atomic, single, bytes) == 0);
        CHECK_EQ(rbf_filter_add_pairs(&p, batch, pairs, 7, 0), 0); /* fewer keys than one batch, all there already */
        CHECK_EQ(rbf_filter_contains_pairs(&p, batch, pairs, KEYS, NULL), KEYS);
        CHECK(rbf_filter_occupied(&p, batch) >= 900 && rbf_filter_occupied(&p, batch) <= UINT64_C(21600)); /* 24 bits a key at most */
        rbf_free_aligned(batch, bytes);
        rbf_free_aligned(single, bytes);
        rbf_free_aligned(atomic, bytes);
    }
}

static void run_stats_tests(void) {
    RUN(batch_adds_to_a_filter_larger_than_the_cache_equal_single_adds);
    RUN(occupied_positions_are_bits_or_counters_that_are_not_zero);
    RUN(estimates_are_the_formulas_of_the_specification);
    RUN(words_are_combined_also_into_one_of_the_operands);
    RUN(a_scalable_filter_sums_its_stages_and_combines_their_rates);
}
