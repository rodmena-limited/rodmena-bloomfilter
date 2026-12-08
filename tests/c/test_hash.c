/* Hashing (SPEC 3.1): XXH3 known answers, domain tags, checksum, scratch memory. */
#include "xxh_vectors.h"

#define N_VECTORS (sizeof XXH_VECTORS / sizeof XXH_VECTORS[0])

static uint8_t kat_buf[XXH_VECTOR_MAX_LEN + 8];

static const uint8_t *kat_input(size_t offset) {
    uint64_t state = UINT64_C(0x0123456789ABCDEF);
    for (size_t i = 0; i < XXH_VECTOR_MAX_LEN; i++) {
        kat_buf[offset + i] = (uint8_t)(state >> 56);
        state = state * UINT64_C(6364136223846793005) + UINT64_C(1442695040888963407);
    }
    return kat_buf + offset;
}

TEST(hash_xxh128_matches_every_known_answer) {
    const uint8_t *in = kat_input(0);
    CHECK_EQ(N_VECTORS, 152);
    for (size_t i = 0; i < N_VECTORS; i++) {
        uint64_t low = 1, high = 1;
        rbf_xxh128(in, XXH_VECTORS[i].len, XXH_VECTORS[i].seed, &low, &high);
        CHECK_EQ(low, XXH_VECTORS[i].low);
        CHECK_EQ(high, XXH_VECTORS[i].high);
    }
}

TEST(hash_xxh128_does_not_depend_on_input_alignment) {
    for (size_t offset = 1; offset < 8; offset++) {
        const uint8_t *in = kat_input(offset);
        for (size_t i = 0; i < N_VECTORS; i += 7) {
            uint64_t low = 1, high = 1;
            rbf_xxh128(in, XXH_VECTORS[i].len, XXH_VECTORS[i].seed, &low, &high);
            CHECK_EQ(low, XXH_VECTORS[i].low);
            CHECK_EQ(high, XXH_VECTORS[i].high);
        }
    }
}

TEST(hash_empty_input_is_the_published_xxh3_128_value) {
    uint64_t low = 1, high = 1;
    rbf_xxh128("", 0, 0, &low, &high);
    CHECK_EQ(low, UINT64_C(0x6001C324468D497F));
    CHECK_EQ(high, UINT64_C(0x99AA06D3014798D8));
    low = high = 1;
    rbf_xxh128(NULL, 0, 0, &low, &high); /* NULL with length 0 is the empty input */
    CHECK_EQ(low, UINT64_C(0x6001C324468D497F));
    CHECK_EQ(high, UINT64_C(0x99AA06D3014798D8));
}

TEST(hash_key_xors_the_domain_tags_into_low_and_high) {
    /* Empty input, seed 0: low 6001C324468D497F, high 99AA06D3014798D8, XOR the tags of SPEC 5. */
    rbf_pair b = rbf_hash_key("", 0, 0, RBF_DOMAIN_BYTES);
    CHECK_EQ(b.h1, UINT64_C(0x84C7A12927F317AD));
    CHECK_EQ(b.h2, UINT64_C(0x891E39529C44D3DA));
    rbf_pair i = rbf_hash_key("", 0, 0, RBF_DOMAIN_INT);
    CHECK_EQ(i.h1, UINT64_C(0xB0BA3E19A58896BF));
    CHECK_EQ(i.h2, UINT64_C(0x6BBB4A6FE2729EF3));
    rbf_pair g = rbf_hash_key("", 0, 0, RBF_DOMAIN_BIGINT);
    CHECK_EQ(g.h1, UINT64_C(0x30C06BE7F2CAB3CC));
    CHECK_EQ(g.h2, UINT64_C(0x181AE2C3A97F84AE));
}

TEST(hash_key_uses_the_seed_and_the_whole_input) {
    const uint8_t *in = kat_input(0);
    for (size_t i = 0; i < N_VECTORS; i++) {
        rbf_pair p = rbf_hash_key(in, XXH_VECTORS[i].len, XXH_VECTORS[i].seed, RBF_DOMAIN_BYTES);
        CHECK_EQ(p.h1, XXH_VECTORS[i].low ^ UINT64_C(0xE4C6620D617E5ED2));
        CHECK_EQ(p.h2, XXH_VECTORS[i].high ^ UINT64_C(0x10B43F819D034B02));
    }
}

TEST(hash_int64_is_the_int_domain_hash_of_eight_little_endian_bytes) {
    static const struct { int64_t value; uint8_t bytes[8]; } cases[] = {
        {0, {0, 0, 0, 0, 0, 0, 0, 0}},
        {1, {1, 0, 0, 0, 0, 0, 0, 0}},
        {-1, {255, 255, 255, 255, 255, 255, 255, 255}},
        {258, {2, 1, 0, 0, 0, 0, 0, 0}},
        {INT64_MAX, {255, 255, 255, 255, 255, 255, 255, 127}},
        {INT64_MIN, {0, 0, 0, 0, 0, 0, 0, 128}},
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        for (uint64_t seed = 0; seed < 3; seed++) {
            rbf_pair want = rbf_hash_key(cases[i].bytes, 8, seed, RBF_DOMAIN_INT);
            rbf_pair got = rbf_hash_int64(cases[i].value, seed);
            CHECK_EQ(got.h1, want.h1);
            CHECK_EQ(got.h2, want.h2);
        }
    }
    /* and it is not the BYTES-domain hash of the same bytes */
    rbf_pair as_bytes = rbf_hash_key(cases[1].bytes, 8, 0, RBF_DOMAIN_BYTES);
    rbf_pair as_int = rbf_hash_int64(1, 0);
    CHECK_EQ(as_bytes.h1 ^ as_int.h1, UINT64_C(0xE4C6620D617E5ED2) ^ UINT64_C(0xD0BBFD3DE305DFC0));
    CHECK_EQ(as_bytes.h2 ^ as_int.h2, UINT64_C(0x10B43F819D034B02) ^ UINT64_C(0xF2114CBCE335062B));
}

TEST(hash_checksum64_is_xxh3_64_with_seed_zero) {
    const uint8_t *in = kat_input(0);
    int checked = 0;
    for (size_t i = 0; i < N_VECTORS; i++) {
        if (XXH_VECTORS[i].seed != 0) continue;
        CHECK_EQ(rbf_checksum64(in, XXH_VECTORS[i].len), XXH_VECTORS[i].xxh3_64);
        checked++;
    }
    CHECK_EQ(checked, 38);
    CHECK_EQ(rbf_checksum64(NULL, 0), UINT64_C(0x2D06800538D394C2));
}

TEST(sys_scratch_alloc_gives_writable_memory_and_fails_on_demand) {
    uint8_t *p = rbf_scratch_alloc(1000);
    CHECK(p != NULL);
    if (p) {
        memset(p, 0xAB, 1000);
        CHECK_EQ(p[999], 0xAB);
    }
    rbf_scratch_free(p);
    void *empty = rbf_scratch_alloc(0);
    CHECK(empty != NULL);
    rbf_scratch_free(empty);
    rbf_scratch_free(NULL);
    rbf_fault_arm(RBF_SYS_SCRATCH, 1, ENOMEM);
    errno = 0;
    CHECK(rbf_scratch_alloc(16) == NULL);
    CHECK_EQ(errno, ENOMEM);
    void *after = rbf_scratch_alloc(16); /* only the first call was armed */
    CHECK(after != NULL);
    rbf_scratch_free(after);
    rbf_fault_disarm();
}

TEST(hash_matches_the_xxh3_vectors_of_the_lake_kernel_contract) {
    /* COMMON-CONTRACT.md v1.0, section 3 (L2). A 128-bit digest there is written high half first. */
    uint64_t low = 1, high = 1;
    rbf_xxh128("abc", 3, 0, &low, &high);
    CHECK_EQ(high, UINT64_C(0x06B05AB6733A6185));
    CHECK_EQ(low, UINT64_C(0x78AF5F94892F3950));
    rbf_xxh128("", 0, 0, &low, &high);
    CHECK_EQ(high, UINT64_C(0x99AA06D3014798D8));
    CHECK_EQ(low, UINT64_C(0x6001C324468D497F));
    CHECK_EQ(rbf_checksum64("", 0), UINT64_C(0x2D06800538D394C2));
    CHECK_EQ(rbf_checksum64("abc", 3), UINT64_C(0x78AF5F94892F3950));
    CHECK(rbf_checksum64("abd", 3) != UINT64_C(0x78AF5F94892F3950)); /* the check can fail */
}

static void run_hash_tests(void) {
    RUN(hash_matches_the_xxh3_vectors_of_the_lake_kernel_contract);
    RUN(hash_xxh128_matches_every_known_answer);
    RUN(hash_xxh128_does_not_depend_on_input_alignment);
    RUN(hash_empty_input_is_the_published_xxh3_128_value);
    RUN(hash_key_xors_the_domain_tags_into_low_and_high);
    RUN(hash_key_uses_the_seed_and_the_whole_input);
    RUN(hash_int64_is_the_int_domain_hash_of_eight_little_endian_bytes);
    RUN(hash_checksum64_is_xxh3_64_with_seed_zero);
    RUN(sys_scratch_alloc_gives_writable_memory_and_fails_on_demand);
}
