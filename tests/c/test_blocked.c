/* Blocked filter (SPEC 3.3, 3.4): sizing, the eight sector masks, the scalar path and the
 * AVX2 path against each other, several writers, and Blocked headers. */

/* Member by member: the struct has padding, which memcmp would compare too. */
static int same_params(const rbf_params *a, const rbf_params *b) {
    return a->kind == b->kind && a->k_or_s == b->k_or_s && a->grid == b->grid && a->seed == b->seed &&
           a->capacity == b->capacity && a->units == b->units && a->payload_bytes == b->payload_bytes;
}

TEST(blocked_units_follow_the_table) {
    CHECK_EQ(rbf_blocked_units(1, 128), 1);
    CHECK_EQ(rbf_blocked_units(76, 128), 1); /* 76 x 6.664 = 506.5 bits */
    CHECK_EQ(rbf_blocked_units(77, 128), 2); /* 513.2 bits */
    CHECK_EQ(rbf_blocked_units(1000, 213), 20);
    CHECK_EQ(rbf_blocked_units(1000000, 224), 20746);
    CHECK_EQ(rbf_blocked_units(12345, 500), 669);
    CHECK_EQ(rbf_blocked_units(10000000, 960), 1594571);
    CHECK_EQ(rbf_blocked_units(UINT64_C(1) << 40, 960), UINT64_C(175324856320)); /* no overflow at the limit */
    CHECK_EQ(rbf_blocked_units(UINT64_C(1) << 40, 128), UINT64_C(14311620608));
    /* One 2^-16th of a bit past a whole number of blocks still takes the next block:
     * 26,247,747 x 1,727,083 = 1,351,000 x 2^25 + 1 (grid 480). */
    CHECK_EQ(rbf_blocked_units(26247747, 480), 1351001);
    CHECK_EQ(rbf_blocked_units(0, 128), 1); /* never asked for (capacity >= 1); the floor is one block */
}

TEST(blocked_params_are_filled_or_refused) {
    rbf_params p = {0};
    CHECK_EQ(rbf_params_blocked(&p, 1000, 0.01, 77), RBF_OK);
    CHECK_EQ(p.kind, RBF_KIND_BLOCKED);
    CHECK_EQ(p.k_or_s, 1);
    CHECK_EQ(p.grid, 213);
    CHECK_EQ(p.seed, 77);
    CHECK_EQ(p.capacity, 1000);
    CHECK_EQ(p.units, 20);
    CHECK_EQ(p.payload_bytes, 20 * 64);
    CHECK_EQ(rbf_params_blocked(&p, 12345, 0x1p-15 - 0x1p-20, 0), RBF_OK); /* rounds down to grid 482 */
    CHECK_EQ(p.grid, 482);
    CHECK_EQ(p.k_or_s, 2);
    /* s by grid point: 1 up to 397, 2 up to 818, then 3. */
    CHECK_EQ(rbf_params_blocked(&p, 5, rbf_grid_fpr(397), 0), RBF_OK);
    CHECK_EQ(p.k_or_s, 1);
    CHECK_EQ(rbf_params_blocked(&p, 5, rbf_grid_fpr(398), 0), RBF_OK);
    CHECK_EQ(p.k_or_s, 2);
    CHECK_EQ(rbf_params_blocked(&p, 5, rbf_grid_fpr(818), 0), RBF_OK);
    CHECK_EQ(p.k_or_s, 2);
    CHECK_EQ(rbf_params_blocked(&p, 5, rbf_grid_fpr(819), 0), RBF_OK);
    CHECK_EQ(p.k_or_s, 3);
    CHECK_EQ(rbf_params_blocked(&p, 5, 0x1p-30, 0), RBF_OK);
    CHECK_EQ(p.grid, 960);
    /* The loosest rate a Blocked filter takes is 2^-4. */
    CHECK_EQ(rbf_params_blocked(&p, 5, 0x1p-4, 0), RBF_OK);
    CHECK_EQ(p.grid, 128);
    rbf_params before = p;
    CHECK_EQ(rbf_params_derive(&p), 1); /* 1 and nothing else means "derived" */
    CHECK(same_params(&p, &before));
    rbf_params classic = {.kind = RBF_KIND_CLASSIC, .grid = 213, .capacity = 1000};
    CHECK_EQ(rbf_params_derive(&classic), 1);
    CHECK_EQ(classic.units, 9664);
    CHECK_EQ(rbf_params_blocked(&p, 5, 0x1.059b0d3158574p-4, 0), RBF_E_FPR); /* grid point 127 */
    CHECK_EQ(rbf_params_blocked(&p, 5, 0.5, 0), RBF_E_FPR);
    CHECK_EQ(rbf_params_blocked(&p, 5, 0.6, 0), RBF_E_FPR);
    CHECK_EQ(rbf_params_blocked(&p, 5, 0x1p-31, 0), RBF_E_FPR);
    CHECK_EQ(rbf_params_blocked(&p, 0, 0.01, 0), RBF_E_CAPACITY);
    CHECK_EQ(rbf_params_blocked(&p, (UINT64_C(1) << 40) + 1, 0.01, 0), RBF_E_CAPACITY);
    CHECK(same_params(&p, &before)); /* a refused request leaves *p alone */
}

/* The hand-worked keys of tests/test_reference_model.py. h2 = 2^32 + 1 puts x = 1 in both
 * halves, so p = C[j]. C[0] = 0x730906C3: bits 31-26 = 28, 25-20 = 48, 19-14 = 36.
 * C[7] = 0xA3383E13: bits 31-26 = 40. */
TEST(blocked_add_sets_the_hand_worked_bits) {
    uint64_t one[8] = {0}, three[8] = {0};
    rbf_pair h = {0, (UINT64_C(1) << 32) + 1};
    CHECK_EQ(rbf_blocked_add(one, 1, 1, h), 1);
    CHECK_EQ(one[0], UINT64_C(1) << 28);
    CHECK_EQ(one[7], UINT64_C(1) << 40);
    int bits = 0;
    for (int j = 0; j < 8; j++) bits += __builtin_popcountll(one[j]);
    CHECK_EQ(bits, 8); /* s = 1: one bit in every sector */
    CHECK_EQ(rbf_blocked_add(three, 1, 3, h), 1);
    CHECK_EQ(three[0], (UINT64_C(1) << 28) | (UINT64_C(1) << 48) | (UINT64_C(1) << 36));
    CHECK_EQ(three[7] & (UINT64_C(1) << 40), UINT64_C(1) << 40);
    uint64_t two[8] = {0};
    CHECK_EQ(rbf_blocked_add(two, 1, 2, h), 1);
    CHECK_EQ(two[0], (UINT64_C(1) << 28) | (UINT64_C(1) << 48));
    /* Sectors 4-7 use the high half of h2: x = 2 there gives p = 2 x C[4] = 0x383B0C42, field 14. */
    uint64_t halves[8] = {0};
    CHECK_EQ(rbf_blocked_add(halves, 1, 1, (rbf_pair){0, (UINT64_C(2) << 32) + 1}), 1);
    CHECK_EQ(halves[0], UINT64_C(1) << 28);
    CHECK_EQ(halves[4], UINT64_C(1) << 14);
}

TEST(blocked_block_comes_from_h1) {
    uint64_t *words = calloc(8000, sizeof(uint64_t));
    if (words == NULL) abort();
    rbf_pair middle = {UINT64_C(1) << 63, (UINT64_C(1) << 32) + 1}, last = {UINT64_MAX, (UINT64_C(1) << 32) + 1};
    CHECK_EQ(rbf_blocked_add(words, 1000, 1, middle), 1);
    CHECK_EQ(words[4000], UINT64_C(1) << 28);
    CHECK_EQ(rbf_blocked_add(words, 1000, 1, last), 1);
    CHECK_EQ(words[7992], UINT64_C(1) << 28);
    CHECK_EQ(words[7999], UINT64_C(1) << 40);
    size_t set = 0;
    for (size_t i = 0; i < 8000; i++) set += (size_t)__builtin_popcountll(words[i]);
    CHECK_EQ(set, 16); /* nothing outside the two blocks */
    CHECK_EQ(rbf_blocked_contains(words, 1000, 1, middle), 1);
    CHECK_EQ(rbf_blocked_contains(words, 1000, 1, (rbf_pair){0, (UINT64_C(1) << 32) + 1}), 0); /* same bits, block 0 */
    free(words);
}

TEST(blocked_add_reports_new_keys_and_contains_needs_every_bit) {
    for (unsigned s = 1; s <= 3; s++) {
        uint64_t words[16] = {0};
        rbf_pair h = test_pair(1000 + s);
        CHECK_EQ(rbf_blocked_contains(words, 2, s, h), 0);
        CHECK_EQ(rbf_blocked_add(words, 2, s, h), 1);
        CHECK_EQ(rbf_blocked_add(words, 2, s, h), 0);
        CHECK_EQ(rbf_blocked_contains(words, 2, s, h), 1);
        /* Clear any one of the key's bits, in any sector: the key is gone, and adding it is new again. */
        int every_bit_counts = 1;
        for (unsigned w = 0; w < 16; w++) {
            for (unsigned b = 0; b < 64; b++) {
                uint64_t bit = UINT64_C(1) << b;
                if ((words[w] & bit) == 0) continue;
                words[w] ^= bit;
                every_bit_counts = every_bit_counts && rbf_blocked_contains(words, 2, s, h) == 0;
                every_bit_counts = every_bit_counts && rbf_blocked_add_atomic(words, 2, s, h) == 1;
                every_bit_counts = every_bit_counts && (words[w] & bit) != 0;
            }
        }
        CHECK(every_bit_counts);
        CHECK_EQ(rbf_blocked_add_atomic(words, 2, s, h), 0);
    }
}

TEST(blocked_atomic_add_alone_behaves_like_add) {
    for (unsigned s = 1; s <= 3; s++) {
        uint64_t a[64] = {0}, b[64] = {0};
        int same_answers = 1;
        for (uint64_t i = 0; i < 400; i++) {
            same_answers = same_answers && rbf_blocked_add_atomic(a, 8, s, test_pair(i)) == rbf_blocked_add(b, 8, s, test_pair(i));
        }
        CHECK(same_answers);
        CHECK_EQ(memcmp(a, b, sizeof a), 0);
        CHECK(a[0] != 0);
    }
}

/* The batch functions on one path: counts, flags, and the bits of adding one by one. */
static void blocked_pairs_on_this_path(void) {
    rbf_pair pairs[700];
    for (unsigned i = 0; i < 700; i++) pairs[i] = test_pair(i % 600); /* the last 100 repeat earlier keys */
    for (unsigned s = 1; s <= 3; s++) {
        for (int atomic = 0; atomic <= 1; atomic++) {
            uint64_t one_by_one[40 * 8] = {0}, batch[40 * 8] = {0}, only_first[40 * 8] = {0}, alone[40 * 8] = {0};
            uint8_t flags[701];
            size_t expected = 0;
            for (unsigned i = 0; i < 700; i++) expected += (size_t)rbf_blocked_add(one_by_one, 40, s, pairs[i]);
            CHECK_EQ(rbf_blocked_add_pairs(batch, 40, s, pairs, 700, atomic), expected);
            CHECK_EQ(memcmp(batch, one_by_one, sizeof batch), 0);
            CHECK(expected > 400 && expected <= 600);
            CHECK_EQ(rbf_blocked_add_pairs(batch, 40, s, pairs, 700, atomic), 0);
            CHECK_EQ(rbf_blocked_add_pairs(batch, 40, s, pairs, 0, atomic), 0);
            CHECK_EQ(rbf_blocked_add(alone, 40, s, pairs[0]), 1);
            CHECK_EQ(rbf_blocked_add_pairs(only_first, 40, s, pairs, 1, atomic), 1);
            CHECK_EQ(memcmp(only_first, alone, sizeof alone), 0);
            /* Tests: half the keys present, in a filter that holds only those. */
            uint64_t half[40 * 8] = {0};
            rbf_pair probe[6] = {test_pair(1), test_pair(900001), test_pair(3), test_pair(900002), test_pair(5), test_pair(1)};
            rbf_blocked_add(half, 40, s, test_pair(1));
            rbf_blocked_add(half, 40, s, test_pair(3));
            rbf_blocked_add(half, 40, s, test_pair(5));
            memset(flags, 0xEE, sizeof flags);
            CHECK_EQ(rbf_blocked_contains_pairs(half, 40, s, probe, 6, flags), 4);
            CHECK_EQ(memcmp(flags, "\1\0\1\0\1\1\xEE", 7), 0); /* and nothing written past n */
            CHECK_EQ(rbf_blocked_contains_pairs(half, 40, s, probe, 6, NULL), 4);
            CHECK_EQ(rbf_blocked_contains_pairs(half, 40, s, probe, 0, flags), 0);
            CHECK_EQ(rbf_blocked_contains_pairs(batch, 40, s, pairs, 700, flags), 700);
        }
    }
}

/* How many batch calls reached the AVX2 code since `since` (0 where it is not built). */
static unsigned long avx2_calls_since(unsigned long since) {
#ifdef RBF_HAVE_AVX2_CODE
    return __atomic_load_n(&rbf_blocked_avx2_calls, __ATOMIC_RELAXED) - since;
#else
    return 0 - since;
#endif
}

TEST(blocked_pairs_on_the_scalar_path) {
    unsigned long before = avx2_calls_since(0);
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_SCALAR), 0);
    blocked_pairs_on_this_path();
    CHECK_EQ(avx2_calls_since(before), 0); /* forced scalar: the AVX2 code is never entered */
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
}

TEST(blocked_pairs_on_the_avx2_path) {
    uint64_t words[16] = {0};
    rbf_pair one = test_pair(1);
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AVX2), 0);
    CHECK_EQ(rbf_cpu_impl(), RBF_IMPL_AVX2);
    unsigned long before = avx2_calls_since(0);
    CHECK_EQ(rbf_blocked_add_pairs(words, 2, 2, &one, 1, 0), 1);
    CHECK_EQ(avx2_calls_since(before), 1); /* a plain batch add goes to the AVX2 code */
    CHECK_EQ(rbf_blocked_contains_pairs(words, 2, 2, &one, 1, NULL), 1);
    CHECK_EQ(avx2_calls_since(before), 2); /* and so does a batch test */
    CHECK_EQ(rbf_blocked_add_pairs(words, 2, 2, &one, 1, 1), 0);
    CHECK_EQ(avx2_calls_since(before), 2); /* an atomic add never does */
    blocked_pairs_on_this_path();
    CHECK(avx2_calls_since(before) > 2);
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
}

#define PATH_KEYS ((size_t)100000)
#define PATH_BLOCKS ((size_t)3000)

/* B4: the two paths, key for key. */
TEST(blocked_scalar_and_avx2_paths_agree_bit_for_bit) {
    rbf_pair *pairs = malloc(2 * PATH_KEYS * sizeof *pairs);
    uint64_t *scalar = malloc(PATH_BLOCKS * 64), *vector = malloc(PATH_BLOCKS * 64);
    uint8_t *flags_scalar = malloc(2 * PATH_KEYS), *flags_vector = malloc(2 * PATH_KEYS);
    if (pairs == NULL || scalar == NULL || vector == NULL || flags_scalar == NULL || flags_vector == NULL) abort();
    for (uint64_t i = 0; i < 2 * PATH_KEYS; i++) pairs[i] = test_pair(i * 7 + 13);
    for (unsigned s = 1; s <= 3; s++) {
        memset(scalar, 0, PATH_BLOCKS * 64);
        memset(vector, 0, PATH_BLOCKS * 64);
        CHECK_EQ(rbf_cpu_force(RBF_IMPL_SCALAR), 0);
        size_t added_scalar = rbf_blocked_add_pairs(scalar, PATH_BLOCKS, s, pairs, PATH_KEYS, 0);
        size_t found_scalar = rbf_blocked_contains_pairs(scalar, PATH_BLOCKS, s, pairs, 2 * PATH_KEYS, flags_scalar);
        CHECK_EQ(rbf_cpu_force(RBF_IMPL_AVX2), 0);
        size_t added_vector = rbf_blocked_add_pairs(vector, PATH_BLOCKS, s, pairs, PATH_KEYS, 0);
        size_t found_vector = rbf_blocked_contains_pairs(vector, PATH_BLOCKS, s, pairs, 2 * PATH_KEYS, flags_vector);
        CHECK_EQ(added_vector, added_scalar);
        CHECK_EQ(memcmp(vector, scalar, PATH_BLOCKS * 64), 0);
        CHECK_EQ(found_vector, found_scalar);
        CHECK_EQ(memcmp(flags_vector, flags_scalar, 2 * PATH_KEYS), 0);
        CHECK(added_scalar > PATH_KEYS / 2 && added_scalar <= PATH_KEYS);
        CHECK(found_scalar >= PATH_KEYS && found_scalar < 2 * PATH_KEYS); /* the second half is absent keys */
        CHECK_EQ(rbf_blocked_contains_pairs(vector, PATH_BLOCKS, s, pairs, PATH_KEYS, NULL), PATH_KEYS);
    }
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
    free(pairs);
    free(scalar);
    free(vector);
    free(flags_scalar);
    free(flags_vector);
}

/* Kind-generic entry points used by the binding. */
TEST(filter_functions_dispatch_on_the_kind) {
    rbf_params classic = {0}, blocked = {0};
    rbf_pair pairs[50];
    for (unsigned i = 0; i < 50; i++) pairs[i] = test_pair(i + 5000);
    CHECK_EQ(rbf_params_classic(&classic, 100, 0.01, 0), RBF_OK);
    CHECK_EQ(rbf_params_blocked(&blocked, 100, 0.01, 0), RBF_OK);
    uint64_t a[16] = {0}, a_direct[16] = {0}, b[16] = {0}, b_direct[16] = {0};
    CHECK_EQ(classic.units, 1024);
    CHECK_EQ(blocked.units, 2);
    CHECK_EQ(rbf_filter_add_pairs(&classic, a, pairs, 50, 0), rbf_classic_add_pairs(a_direct, 1024, 7, pairs, 50, 0));
    CHECK_EQ(memcmp(a, a_direct, sizeof a), 0);
    CHECK_EQ(rbf_filter_add_pairs(&blocked, b, pairs, 50, 1), rbf_blocked_add_pairs(b_direct, 2, 1, pairs, 50, 1));
    CHECK_EQ(memcmp(b, b_direct, sizeof b), 0);
    CHECK(memcmp(a, b, sizeof a) != 0);
    CHECK_EQ(rbf_filter_contains_pairs(&classic, a, pairs, 50, NULL), 50);
    CHECK_EQ(rbf_filter_contains_pairs(&blocked, b, pairs, 50, NULL), 50);
    uint64_t empty[16] = {0};
    CHECK_EQ(rbf_filter_contains_pairs(&classic, empty, pairs, 50, NULL), 0);
    CHECK_EQ(rbf_filter_contains_pairs(&blocked, empty, pairs, 50, NULL), 0);
}

static void race_blocked_atomic(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    rbf_blocked_add_atomic(region, 1, 1 + r % 3, race_key(thread, r, i % 6)); /* 6 keys a thread: the block stays sparse */
}

static void race_blocked_serial(uint64_t *region, unsigned thread, unsigned r, unsigned i) {
    rbf_blocked_add(region, 1, 1 + r % 3, race_key(thread, r, i % 6));
}

TEST(four_threads_adding_blocked_keys_atomically_equal_one_thread) {
    uint64_t one_key[8] = {0};
    race_blocked_serial(one_key, 0, 2, 0); /* r = 2: s = 3 */
    CHECK(one_key[0] != 0 && one_key[7] != 0); /* the comparison below is not between two empty arrays */
    CHECK_EQ(race_lost_regions(race_blocked_atomic, race_blocked_serial), 0);
}

TEST(blocked_headers_round_trip_and_forged_ones_are_refused) {
    rbf_params p = {0}, back = {0};
    uint8_t header[RBF_HEADER_BYTES], type = 0;
    CHECK_EQ(rbf_params_blocked(&p, 12345, 0x1p-15, 99), RBF_OK);
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, header);
    CHECK_EQ(header[10], RBF_KIND_BLOCKED);
    CHECK_EQ(header[13], 2);
    CHECK_EQ(rbf_header_decode(header, &back, &type), RBF_OK);
    CHECK(same_params(&back, &p));
    CHECK_EQ(back.units, 636);
    CHECK_EQ(back.payload_bytes, 40704); /* 636 x 64 */
    CHECK_EQ(rbf_snapshot_bytes(&p), 40840); /* 128 + 40704 + 8 */
    /* Sealed headers whose fields do not follow from (kind, capacity, grid). */
    static const struct { uint64_t value; int at; int wide; } forged[] = {
        {1, 13, 0},  {3, 13, 0}, {16, 13, 0},     /* s */
        {635, 32, 1}, {637, 32, 1}, {325632, 32, 1}, /* blocks (the last: 636 x 512 bits, as Classic counts) */
        {5088, 40, 1}, {40768, 40, 1}, /* payload bytes: 636 x 8, and one block too many */
        {127, 14, 2}, {32, 14, 2},                /* a grid point Blocked does not take */
        {3, 10, 0}, {4, 10, 0}, {0, 10, 0},       /* kinds this release does not build */
    };
    for (size_t i = 0; i < sizeof forged / sizeof forged[0]; i++) {
        uint8_t bad[RBF_HEADER_BYTES];
        rbf_params untouched = {0};
        memcpy(bad, header, sizeof bad);
        if (forged[i].wide == 1) {
            memcpy(bad + forged[i].at, &forged[i].value, 8);
        } else if (forged[i].wide == 2) {
            uint16_t v = (uint16_t)forged[i].value;
            memcpy(bad + forged[i].at, &v, 2);
        } else {
            bad[forged[i].at] = (uint8_t)forged[i].value;
        }
        uint64_t sum = rbf_checksum64(bad, 120);
        memcpy(bad + 120, &sum, 8);
        CHECK_EQ(rbf_header_decode(bad, &untouched, &type), RBF_E_FIELD);
        CHECK_EQ(untouched.capacity, 0);
    }
    /* Kind 1 with this capacity and grid is a different, valid filter only if its own sizes are there. */
    uint8_t as_classic[RBF_HEADER_BYTES];
    memcpy(as_classic, header, sizeof as_classic);
    as_classic[10] = RBF_KIND_CLASSIC;
    uint64_t sum = rbf_checksum64(as_classic, 120);
    memcpy(as_classic + 120, &sum, 8);
    CHECK_EQ(rbf_header_decode(as_classic, &back, &type), RBF_E_FIELD);
}

static void run_blocked_tests(void) {
    RUN(blocked_units_follow_the_table);
    RUN(blocked_params_are_filled_or_refused);
    RUN(blocked_add_sets_the_hand_worked_bits);
    RUN(blocked_block_comes_from_h1);
    RUN(blocked_add_reports_new_keys_and_contains_needs_every_bit);
    RUN(blocked_atomic_add_alone_behaves_like_add);
    RUN(blocked_pairs_on_the_scalar_path);
    RUN(filter_functions_dispatch_on_the_kind);
    RUN(four_threads_adding_blocked_keys_atomically_equal_one_thread);
    RUN(blocked_headers_round_trip_and_forged_ones_are_refused);
    if (rbf_cpu_has_avx2()) {
        RUN(blocked_pairs_on_the_avx2_path);
        RUN(blocked_scalar_and_avx2_paths_agree_bit_for_bit);
    } else {
        printf("skip blocked_*_avx2_path tests: NOT RUN, this CPU has no AVX2\n");
    }
}
