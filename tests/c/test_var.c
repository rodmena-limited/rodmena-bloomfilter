/* Keys of different lengths in one buffer (SPEC 17 L15): what rbf_var_open accepts and refuses,
 * that rbf_var_hash gives the hashes of the keys the offsets describe, and that offsets changed
 * after they were checked lead nowhere outside the keys. */

/* The offsets of `n` + 1 positions, `width` bytes each, written at out (any address). */
static void va_pack(uint8_t *out, unsigned width, const uint64_t *positions, size_t count) {
    for (size_t i = 0; i < count; i++) {
        if (width == 4) {
            uint32_t narrow = (uint32_t)positions[i];
            memcpy(out + 4 * i, &narrow, 4);
        } else {
            memcpy(out + 8 * i, &positions[i], 8);
        }
    }
}

TEST(the_hashes_are_those_of_the_keys_the_offsets_describe_at_either_width_and_any_address) {
    enum { KEYS = 600 };
    uint64_t positions[KEYS + 1];
    size_t total = 3; /* three bytes before the first key: the first offset need not be 0 */
    positions[0] = total;
    for (unsigned i = 0; i < KEYS; i++) {
        total += i % 7 == 0 ? 0 : (i * 13) % 41; /* some keys are empty */
        positions[i + 1] = total;
    }
    uint8_t *data = malloc(total + 5); /* and five after the last */
    uint8_t *packed = malloc(1 + 8 * (KEYS + 1));
    if (data == NULL || packed == NULL) abort();
    for (size_t i = 0; i < total + 5; i++) data[i] = (uint8_t)(test_pair(i).h1 >> 9);
    for (unsigned width = 4; width <= 8; width += 4) {
        uint8_t *offsets = packed + 1; /* an odd address */
        va_pack(offsets, width, positions, KEYS + 1);
        rbf_var v;
        CHECK_EQ(rbf_var_open(&v, offsets, (size_t)width * (KEYS + 1), width, data, total + 5), RBF_OK);
        CHECK_EQ(v.n, (size_t)KEYS);
        rbf_pair got[KEYS];
        unsigned wrong = 0;
        /* in pieces of 1, 256 and the rest, as the binding asks, and from the middle */
        CHECK_EQ(rbf_var_hash(&v, 0, 1, 77, got), RBF_OK);
        CHECK_EQ(rbf_var_hash(&v, 1, 256, 77, got + 1), RBF_OK);
        CHECK_EQ(rbf_var_hash(&v, 257, KEYS - 257, 77, got + 257), RBF_OK);
        for (unsigned i = 0; i < KEYS; i++) {
            rbf_pair want = rbf_hash_key(data + positions[i], (size_t)(positions[i + 1] - positions[i]), 77,
                                         RBF_DOMAIN_BYTES);
            wrong += got[i].h1 != want.h1 || got[i].h2 != want.h2;
        }
        CHECK_EQ(wrong, 0U);
        CHECK_EQ(rbf_var_hash(&v, KEYS, 0, 77, got), RBF_OK); /* no keys asked for: nothing to do */
        /* one offset is no key at all */
        CHECK_EQ(rbf_var_open(&v, offsets, width, width, data, total), RBF_OK);
        CHECK_EQ(v.n, (size_t)0);
    }
    free(packed);
    free(data);
}

TEST(offsets_that_do_not_describe_keys_inside_the_data_are_refused_with_the_place) {
    uint8_t offsets[8 * 4];
    rbf_var v;
    for (unsigned width = 4; width <= 8; width += 4) {
        const uint64_t fine[4] = {0, 2, 2, 6}, turned[4] = {0, 3, 2, 6}, beyond[4] = {0, 3, 6, 7}, start[4] = {7, 7, 7, 7};
        va_pack(offsets, width, fine, 4);
        CHECK_EQ(rbf_var_open(&v, offsets, 4 * (size_t)width, width, (const uint8_t *)"abcdef", 6), RBF_OK);
        CHECK_EQ(rbf_var_open(&v, offsets, 4 * (size_t)width - 1, width, (const uint8_t *)"abcdef", 6), RBF_E_OFFSETS);
        CHECK_EQ(v.fault, RBF_VAR_LENGTH);
        CHECK_EQ(rbf_var_open(&v, offsets, 0, width, (const uint8_t *)"abcdef", 6), RBF_E_OFFSETS);
        CHECK_EQ(v.fault, RBF_VAR_EMPTY);
        va_pack(offsets, width, turned, 4);
        CHECK_EQ(rbf_var_open(&v, offsets, 4 * (size_t)width, width, (const uint8_t *)"abcdef", 6), RBF_E_OFFSETS);
        CHECK_EQ(v.fault, RBF_VAR_ORDER);
        CHECK_EQ(v.at, (size_t)2);
        va_pack(offsets, width, beyond, 4);
        CHECK_EQ(rbf_var_open(&v, offsets, 4 * (size_t)width, width, (const uint8_t *)"abcdef", 6), RBF_E_OFFSETS);
        CHECK_EQ(v.fault, RBF_VAR_RANGE);
        CHECK_EQ(v.at, (size_t)3);
        va_pack(offsets, width, start, 4);
        CHECK_EQ(rbf_var_open(&v, offsets, 4 * (size_t)width, width, (const uint8_t *)"abcdef", 6), RBF_E_OFFSETS);
        CHECK_EQ(v.fault, RBF_VAR_RANGE);
        CHECK_EQ(v.at, (size_t)0);
        CHECK_EQ(v.width, 0U); /* a refused set describes nothing */
        CHECK_EQ(v.n, (size_t)0);
    }
    for (unsigned width = 0; width <= 16; width++) {
        if (width == 4 || width == 8) continue;
        CHECK_EQ(rbf_var_open(&v, offsets, 16, width, (const uint8_t *)"abcdef", 6), RBF_E_ARG);
    }
    /* an offset of 2^32 + 2 is past six bytes of data, and is not the 2 its low half says */
    const uint64_t wide[2] = {0, (1ULL << 32) + 2};
    va_pack(offsets, 8, wide, 2);
    CHECK_EQ(rbf_var_open(&v, offsets, 16, 8, (const uint8_t *)"abcdef", 6), RBF_E_OFFSETS);
    CHECK_EQ(v.fault, RBF_VAR_RANGE);
    CHECK_EQ(v.at, (size_t)1);
}

/* The caller's buffer may be rewritten by another thread after the check. Whatever an offset has
 * become, the hashing refuses it instead of reading outside the keys: the keys end where their
 * heap block ends, so a build under ASan sees a read past them. */
TEST(offsets_changed_after_the_check_are_refused_where_they_are_used) {
    enum { KEYS = 300, EACH = 5 };
    uint64_t positions[KEYS + 1];
    for (unsigned i = 0; i <= KEYS; i++) positions[i] = (uint64_t)i * EACH;
    const size_t data_len = (size_t)KEYS * EACH;
    uint8_t *data = malloc(data_len);
    if (data == NULL) abort();
    memset(data, 'k', data_len);
    rbf_pair got[KEYS];
    for (unsigned width = 4; width <= 8; width += 4) {
        uint8_t offsets[8 * (KEYS + 1)];
        const uint64_t bad[4] = {(uint64_t)KEYS * EACH + 1, width == 4 ? 0xFFFFFFFFULL : ~0ULL, 0, 1ULL << 31};
        for (unsigned which = 0; which < 4; which++) {
            for (unsigned at = 0; at <= KEYS; at += 150) { /* the first offset, one in the middle, the last */
                if (bad[which] == 0 && at == 0) continue;  /* a first offset of 0 is a good one */
                va_pack(offsets, width, positions, KEYS + 1);
                rbf_var v;
                CHECK_EQ(rbf_var_open(&v, offsets, (size_t)width * (KEYS + 1), width, data, data_len), RBF_OK);
                va_pack(offsets + (size_t)width * at, width, &bad[which], 1);
                CHECK_EQ(rbf_var_hash(&v, 0, KEYS, 1, got), RBF_E_OFFSETS);
                /* and a piece that does not reach the changed offset is still hashed */
                if (at == KEYS) CHECK_EQ(rbf_var_hash(&v, 0, KEYS - 1, 1, got), RBF_OK);
                if (at == 150) CHECK_EQ(rbf_var_hash(&v, 151, KEYS - 151, 1, got), RBF_OK);
            }
        }
    }
    free(data);
}

static void run_var_tests(void) {
    RUN(the_hashes_are_those_of_the_keys_the_offsets_describe_at_either_width_and_any_address);
    RUN(offsets_that_do_not_describe_keys_inside_the_data_are_refused_with_the_place);
    RUN(offsets_changed_after_the_check_are_refused_where_they_are_used);
}
