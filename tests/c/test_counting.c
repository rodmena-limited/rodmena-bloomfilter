/* Counting filter (K1-K6): sizes, counters, removal, saturation. Expected sizes come from
 * tools/gen_sizing.py (exact arithmetic); the counters are checked against a model kept here,
 * one byte per counter, that shares nothing with the core but the probe positions of Classic. */

/* Counter `pos` as SPEC 3.2 lays it out: nibble `pos & 15` of word `pos >> 4`. */
static unsigned cn_counter(const uint64_t *words, uint64_t pos) {
    return (unsigned)((words[pos >> 4] >> ((pos & 15) * 4)) & 15);
}

static rbf_pair cn_pair(uint64_t i) {
    uint64_t low = 0, high = 0;
    rbf_xxh128(&i, sizeof i, 99, &low, &high);
    return (rbf_pair){low, high};
}

#define CN_UNITS 64 /* counters: 4 words */
#define CN_K 4

/* The model: add, remove and contains over one byte per counter. */
static int cn_model_add(uint8_t *model, rbf_pair h) {
    int absent = 0;
    for (unsigned i = 0; i < CN_K; i++) absent = absent || model[rbf_classic_position(h, i, CN_UNITS)] == 0;
    for (unsigned i = 0; i < CN_K; i++) {
        uint8_t *c = &model[rbf_classic_position(h, i, CN_UNITS)];
        if (*c < 15) (*c)++;
    }
    return absent;
}

static int cn_model_contains(const uint8_t *model, rbf_pair h) {
    for (unsigned i = 0; i < CN_K; i++) {
        if (model[rbf_classic_position(h, i, CN_UNITS)] == 0) return 0;
    }
    return 1;
}

static int cn_model_remove(uint8_t *model, rbf_pair h) {
    if (!cn_model_contains(model, h)) return 0;
    for (unsigned i = 0; i < CN_K; i++) {
        uint8_t *c = &model[rbf_classic_position(h, i, CN_UNITS)];
        if (*c >= 1 && *c <= 14) (*c)--;
    }
    return 1;
}

static int cn_same(const uint64_t *words, const uint8_t *model) {
    for (uint64_t pos = 0; pos < CN_UNITS; pos++) {
        if (cn_counter(words, pos) != model[pos]) return 0;
    }
    return 1;
}

TEST(counting_sizes_are_the_classic_formula_rounded_to_sixteen_counters) {
    CHECK_EQ(rbf_counting_units(1, 32), 16);                     /* ceil(1.44) + 1 = 3 */
    CHECK_EQ(rbf_counting_units(1000, 213), 9632);               /* 9618; Classic: 9664 */
    CHECK_EQ(rbf_counting_units(60, 160), 448);                  /* 438 */
    CHECK_EQ(rbf_counting_units(1000000, 224), 10098896);        /* 10098884 */
    CHECK_EQ(rbf_counting_units(12345, 480), 267168);            /* 267167 */
    CHECK_EQ(rbf_counting_units(RBF_CAPACITY_MAX, 960), UINT64_C(47587801432096));
    rbf_params p = {0};
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 1000, 0.01, 5), RBF_OK);
    CHECK_EQ(p.kind, RBF_KIND_COUNTING);
    CHECK_EQ(p.grid, 213);
    CHECK_EQ(p.k_or_s, 7);
    CHECK_EQ(p.units, 9632);
    CHECK_EQ(p.payload_bytes, 4816); /* four bits a counter, whole 64-bit words */
    CHECK_EQ(p.seed, 5);
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 0, 0.01, 5), RBF_E_CAPACITY);
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 10, 0.6, 5), RBF_E_FPR);
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 10, 0.5, 5), RBF_OK); /* the whole range of Classic */
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 10, 0x1p-30, 5), RBF_OK);
    int ok = 1;
    for (unsigned grid = 32; grid <= 960; grid += 29) {
        for (uint64_t capacity = 1; capacity < 300000; capacity = capacity * 3 + 1) {
            uint64_t counters = rbf_counting_units(capacity, grid), bits = rbf_classic_units(capacity, grid);
            ok = ok && counters % 16 == 0 && counters <= bits && bits - counters < 64;
        }
    }
    CHECK(ok);
}

TEST(a_counting_header_is_decoded_and_its_sizes_are_checked) {
    rbf_params p = {0}, back = {0};
    uint8_t header[RBF_HEADER_BYTES], type = 0;
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 1000, 0.01, 77), RBF_OK);
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, header);
    CHECK_EQ(header[10], 3);
    CHECK_EQ(rbf_header_decode(header, &back, &type), RBF_OK);
    CHECK(same_params(&back, &p));
    CHECK_EQ(type, RBF_FILE_SNAPSHOT);
    rbf_put64(header + 32, 9664); /* the units of Classic for the same request: not a Counting size */
    rbf_put64(header + RBF_HEADER_SUM_AT, rbf_checksum64(header, RBF_HEADER_SUM_AT));
    CHECK_EQ(rbf_header_decode(header, &back, &type), RBF_E_FIELD);
}

TEST(counters_go_up_with_add_and_down_with_remove) {
    uint64_t words[CN_UNITS / 16] = {0}, zeros[CN_UNITS / 16] = {0};
    uint8_t times[CN_UNITS] = {0}; /* how many of the key's probes land on each counter */
    rbf_pair h = cn_pair(1);
    for (unsigned i = 0; i < CN_K; i++) times[rbf_classic_position(h, i, CN_UNITS)]++;
    CHECK_EQ(rbf_counting_contains(words, CN_UNITS, CN_K, h), 0);
    CHECK_EQ(rbf_counting_add(words, CN_UNITS, CN_K, h), 1); /* new */
    int once = 1, twice = 1;
    for (uint64_t pos = 0; pos < CN_UNITS; pos++) once = once && cn_counter(words, pos) == times[pos];
    CHECK(once);
    CHECK_EQ(rbf_counting_contains(words, CN_UNITS, CN_K, h), 1);
    CHECK_EQ(rbf_counting_add(words, CN_UNITS, CN_K, h), 0); /* it was there */
    for (uint64_t pos = 0; pos < CN_UNITS; pos++) twice = twice && cn_counter(words, pos) == 2U * times[pos];
    CHECK(twice);
    CHECK_EQ(rbf_counting_remove(words, CN_UNITS, CN_K, h), 1);
    once = 1;
    for (uint64_t pos = 0; pos < CN_UNITS; pos++) once = once && cn_counter(words, pos) == times[pos];
    CHECK(once);
    CHECK_EQ(rbf_counting_contains(words, CN_UNITS, CN_K, h), 1);
    CHECK_EQ(rbf_counting_remove(words, CN_UNITS, CN_K, h), 1);
    CHECK(memcmp(words, zeros, sizeof words) == 0); /* K4: as it was before the key came */
    CHECK_EQ(rbf_counting_contains(words, CN_UNITS, CN_K, h), 0);
    CHECK_EQ(rbf_counting_remove(words, CN_UNITS, CN_K, h), 0); /* nothing to take out */
    CHECK(memcmp(words, zeros, sizeof words) == 0);
}

TEST(remove_of_a_key_with_a_zero_counter_changes_nothing) {
    uint64_t words[CN_UNITS / 16] = {0}, before[CN_UNITS / 16];
    rbf_pair present = cn_pair(1);
    int refused = 0;
    rbf_counting_add(words, CN_UNITS, CN_K, present);
    memcpy(before, words, sizeof words);
    for (uint64_t i = 2; i < 400; i++) { /* keys that share some counters with the one present, not all */
        rbf_pair h = cn_pair(i);
        unsigned shared = 0;
        for (unsigned j = 0; j < CN_K; j++) shared += cn_counter(words, rbf_classic_position(h, j, CN_UNITS)) != 0;
        if (shared == 0 || shared == CN_K) continue;
        refused++;
        if (rbf_counting_remove(words, CN_UNITS, CN_K, h) != 0 || memcmp(words, before, sizeof words) != 0) {
            CHECK(!"a key with a zero counter was removed, or its other counters were lowered");
            break;
        }
    }
    CHECK(refused >= 20);
    CHECK_EQ(rbf_counting_contains(words, CN_UNITS, CN_K, present), 1);
}

TEST(a_counter_at_fifteen_stays_at_fifteen) {
    uint64_t words[CN_UNITS / 16] = {0};
    uint8_t model[CN_UNITS] = {0};
    rbf_pair h = cn_pair(7), other = cn_pair(8);
    for (int i = 0; i < 20; i++) {
        CHECK_EQ(rbf_counting_add(words, CN_UNITS, CN_K, h), i == 0);
        cn_model_add(model, h);
    }
    int at_fifteen = 1, rest = 1;
    for (uint64_t pos = 0; pos < CN_UNITS; pos++) {
        if (model[pos] != 0) at_fifteen = at_fifteen && cn_counter(words, pos) == 15;
        if (model[pos] == 0) rest = rest && cn_counter(words, pos) == 0; /* no carry into a neighbour */
    }
    CHECK(at_fifteen);
    CHECK(rest);
    for (int i = 0; i < 20; i++) CHECK_EQ(rbf_counting_remove(words, CN_UNITS, CN_K, h), 1);
    CHECK(cn_same(words, model)); /* the model's counters are still at 15: nothing came down */
    CHECK_EQ(rbf_counting_contains(words, CN_UNITS, CN_K, h), 1);
    /* fourteen is not fifteen: a key added 14 times comes out completely */
    uint64_t fresh[CN_UNITS / 16] = {0}, zeros[CN_UNITS / 16] = {0};
    int single = 1;
    for (unsigned i = 0; i < CN_K; i++) {
        for (unsigned j = 0; j < i; j++) {
            single = single && rbf_classic_position(other, i, CN_UNITS) != rbf_classic_position(other, j, CN_UNITS);
        }
    }
    CHECK(single); /* this key's probes are four different counters */
    for (int i = 0; i < 14; i++) rbf_counting_add(fresh, CN_UNITS, CN_K, other);
    CHECK_EQ(cn_counter(fresh, rbf_classic_position(other, 0, CN_UNITS)), 14);
    for (int i = 0; i < 14; i++) CHECK_EQ(rbf_counting_remove(fresh, CN_UNITS, CN_K, other), 1);
    CHECK(memcmp(fresh, zeros, sizeof fresh) == 0);
}

TEST(any_sequence_of_adds_and_removes_matches_the_model_counter_for_counter) {
    uint64_t words[CN_UNITS / 16] = {0}, x = 0x243F6A8885A308D3ULL;
    uint8_t model[CN_UNITS] = {0};
    int answers = 1, counters = 1, saturated = 0, refused = 0;
    for (int step = 0; step < 6000 && answers && counters; step++) {
        x ^= x << 13U;
        x ^= x >> 7U;
        x ^= x << 17U;
        rbf_pair h = cn_pair(x % 40);
        switch ((x >> 20U) % 5) { /* adds outnumber removes: counters reach 15 */
        case 0:
        case 1:
        case 2:
            answers = rbf_counting_add(words, CN_UNITS, CN_K, h) == cn_model_add(model, h);
            break;
        case 3: {
            int removed = cn_model_remove(model, h);
            refused += !removed;
            answers = rbf_counting_remove(words, CN_UNITS, CN_K, h) == removed;
            break;
        }
        default:
            answers = rbf_counting_contains(words, CN_UNITS, CN_K, h) == cn_model_contains(model, h);
        }
        counters = cn_same(words, model);
    }
    for (uint64_t pos = 0; pos < CN_UNITS; pos++) saturated += model[pos] == 15;
    CHECK(answers);
    CHECK(counters);
    CHECK(saturated >= 8); /* the run really went through saturation ... */
    CHECK(refused >= 1);   /* ... and through refused removes */
}

TEST(counting_batches_and_the_kind_dispatch_agree_with_single_calls) {
    rbf_params p = {0};
    CHECK_EQ(rbf_params_init(&p, RBF_KIND_COUNTING, 60, 0.03, 0), RBF_OK);
    CHECK_EQ(p.units, 448);
    uint64_t batch[448 / 16] = {0}, single[448 / 16] = {0};
    rbf_pair pairs[90];
    uint8_t found[90];
    size_t fresh = 0, present = 0;
    for (uint64_t i = 0; i < 90; i++) pairs[i] = cn_pair(i % 60); /* the last 30 repeat the first 30 */
    for (int i = 0; i < 90; i++) fresh += (size_t)rbf_counting_add(single, p.units, p.k_or_s, pairs[i]);
    CHECK_EQ(rbf_filter_add_pairs(&p, batch, pairs, 90, 0), fresh);
    CHECK(fresh >= 40 && fresh <= 60);
    CHECK(memcmp(batch, single, sizeof batch) == 0);
    CHECK_EQ(rbf_filter_contains_pairs(&p, batch, pairs, 90, found), 90);
    for (uint64_t i = 0; i < 90; i++) pairs[i] = cn_pair(1000 + i); /* keys that were not added */
    for (int i = 0; i < 90; i++) present += (size_t)rbf_counting_contains(single, p.units, p.k_or_s, pairs[i]);
    CHECK_EQ(rbf_filter_contains_pairs(&p, batch, pairs, 90, found), present);
    CHECK(present < 30);
    int flags = 1;
    for (int i = 0; i < 90; i++) flags = flags && found[i] == rbf_counting_contains(single, p.units, p.k_or_s, pairs[i]);
    CHECK(flags);
}

static void run_counting_tests(void) {
    RUN(counting_sizes_are_the_classic_formula_rounded_to_sixteen_counters);
    RUN(a_counting_header_is_decoded_and_its_sizes_are_checked);
    RUN(counters_go_up_with_add_and_down_with_remove);
    RUN(remove_of_a_key_with_a_zero_counter_changes_nothing);
    RUN(a_counter_at_fifteen_stays_at_fifteen);
    RUN(any_sequence_of_adds_and_removes_matches_the_model_counter_for_counter);
    RUN(counting_batches_and_the_kind_dispatch_agree_with_single_calls);
}
