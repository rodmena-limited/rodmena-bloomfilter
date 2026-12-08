/* Scalable filter (G1-G8): stage parameters, growth, its limits, and the snapshot with every way
 * its inside can be wrong. Sizes come from tools/gen_sizing.py. Helpers: test_counting.c (cn_pair),
 * test_blocked.c (same_params). */

static uint8_t *sc_image(const rbf_scalable *s, size_t *size) {
    *size = RBF_HEADER_BYTES + RBF_TRAILER_BYTES; /* counted stage by stage, and then held against the header's sum */
    for (uint32_t i = 0; i < s->count; i++) *size += 8 + (size_t)rbf_snapshot_bytes(&s->stages[i].params);
    uint8_t *image = malloc(*size);
    if (image == NULL || *size != rbf_snapshot_bytes(&s->params)) abort();
    if (!rbf_scalable_write(s, image, *size)) abort();
    return image;
}

/* rbf_scalable_check as the tests call it. The static analyzer is kept out of this one call: it
 * does not know that an image's length is the sum of its stages, takes the two for unrelated and
 * then reports a read past the image inside the hash. The function itself is still analysed. */
static rbf_status sc_check(const rbf_params *outer, const uint8_t *payload) {
#ifdef __clang_analyzer__
    (void)outer, (void)payload;
    return RBF_OK;
#else
    return rbf_scalable_check(outer, payload);
#endif
}

/* Make the outer checksum right again after the payload was edited. */
static void sc_reseal(uint8_t *image, size_t size) {
    rbf_put64(image + size - 8, rbf_checksum64(image + RBF_HEADER_BYTES, size - RBF_HEADER_BYTES - 8));
}

/* The verdict on a whole image: the header and outer checksum first, then the stages. */
static rbf_status sc_verdict(const uint8_t *image, size_t size) {
    rbf_params outer;
    rbf_status status = rbf_snapshot_check(image, size, &outer);
    if (status != RBF_OK) return status;
    return outer.kind == RBF_KIND_SCALABLE ? sc_check(&outer, image + RBF_HEADER_BYTES) : RBF_E_KIND;
}

/* A filter the rest of a test depends on: without it there is nothing to test. */
static void sc_new(rbf_scalable *s, uint8_t kind, uint64_t initial, double fpr, uint64_t seed) {
    if (rbf_scalable_init(s, kind, initial, fpr, seed) != RBF_OK) abort();
}

static uint64_t sc_fill(rbf_scalable *s, uint64_t first, uint64_t n) {
    uint64_t inserted = 0;
    rbf_status why = RBF_OK;
    for (uint64_t i = first; i < first + n; i++) inserted += (uint64_t)(rbf_scalable_add(s, cn_pair(i), &why) == 1);
    return inserted;
}

TEST(stage_parameters_double_the_capacity_and_tighten_the_rate) {
    rbf_scalable s;
    rbf_params stage = {0}, plain = {0};
    sc_new(&s, RBF_KIND_CLASSIC, 1000, 0.01, 7);
    CHECK_EQ(s.params.kind, RBF_KIND_SCALABLE);
    CHECK_EQ(s.params.k_or_s, RBF_KIND_CLASSIC);
    CHECK_EQ(s.params.grid, 213);
    CHECK_EQ(s.params.capacity, 1000);
    CHECK_EQ(s.params.units, 1);
    CHECK_EQ(s.count, 1);
    /* stage 0: BloomFilter(1000) at grid 213 + 88 = 301: k = 9, ceil(1000 x 13.5786) + 9 = 13588 -> 13632 bits */
    CHECK_EQ(rbf_stage_params(&s.params, 0, &stage), 1);
    CHECK_EQ(stage.kind, RBF_KIND_CLASSIC);
    CHECK_EQ(stage.grid, 301);
    CHECK_EQ(stage.capacity, 1000);
    CHECK_EQ(stage.seed, 7);
    CHECK_EQ(stage.k_or_s, 9);
    CHECK_EQ(stage.units, 13632);
    CHECK(same_params(&stage, &s.stages[0].params));
    CHECK_EQ(s.params.payload_bytes, 8 + 128 + 13632 / 8 + 8);
    for (unsigned i = 0; i < RBF_STAGES_MAX; i++) { /* every stage is the ordinary filter for its capacity and grid */
        int there = rbf_stage_params(&s.params, i, &stage);
        plain = (rbf_params){.kind = RBF_KIND_CLASSIC, .grid = (uint16_t)(301 + 8 * i), .seed = 7,
                             .capacity = UINT64_C(1000) << i};
        CHECK_EQ(there, (UINT64_C(1000) << i) <= RBF_CAPACITY_MAX);
        if (there) CHECK(rbf_params_derive(&plain) && same_params(&stage, &plain));
    }
    CHECK_EQ(rbf_stage_params(&s.params, RBF_STAGES_MAX, &stage), 0); /* there is no stage 41 */
    rbf_scalable_free(&s);
    /* the loosest rate and the tightest: stage 39 of the tightest is the last row of the table */
    sc_new(&s, RBF_KIND_CLASSIC, 1, 0x1p-30, 0);
    CHECK_EQ(rbf_stage_params(&s.params, 39, &stage), 1);
    CHECK_EQ(stage.grid, 1360);
    CHECK_EQ(stage.capacity, UINT64_C(1) << 39);
    rbf_scalable_free(&s);
    sc_new(&s, RBF_KIND_BLOCKED, 500, 0x1p-4, 3);
    CHECK_EQ(s.stages[0].params.kind, RBF_KIND_BLOCKED);
    CHECK_EQ(s.stages[0].params.grid, 128 + 88);
    rbf_scalable_free(&s);
    /* refused before anything is allocated */
    rbf_sys_reset_stats();
    CHECK_EQ(rbf_scalable_init(&s, RBF_KIND_CLASSIC, 0, 0.01, 0), RBF_E_CAPACITY);
    CHECK_EQ(rbf_scalable_init(&s, RBF_KIND_CLASSIC, RBF_CAPACITY_MAX + 1, 0.01, 0), RBF_E_CAPACITY);
    CHECK_EQ(rbf_scalable_init(&s, RBF_KIND_CLASSIC, 10, 0.6, 0), RBF_E_FPR);
    CHECK_EQ(rbf_scalable_init(&s, RBF_KIND_BLOCKED, 10, 0.1, 0), RBF_E_FPR); /* Blocked takes 2^-4 at most */
    CHECK_EQ(rbf_scalable_init(&s, RBF_KIND_COUNTING, 10, 0.01, 0), RBF_E_FPR); /* no such stages */
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0);
}

TEST(a_new_stage_opens_for_the_key_after_the_last_one_that_fits) {
    rbf_scalable s;
    rbf_status why = RBF_OK;
    sc_new(&s, RBF_KIND_CLASSIC, 16, 0.01, 0);
    CHECK_EQ(rbf_scalable_contains(&s, cn_pair(0)), 0);
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(0), &why), 1);
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(0), &why), 0); /* reported: not inserted again, not counted */
    CHECK_EQ(s.stages[0].inserted, 1);
    CHECK_EQ(sc_fill(&s, 1, 15), 15);
    CHECK_EQ(s.count, 1); /* sixteen keys: stage 0 is full, and nothing has been opened for nobody */
    CHECK_EQ(s.stages[0].inserted, 16);
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(3), &why), 0); /* a key that is in does not open a stage either */
    CHECK_EQ(s.count, 1);
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(16), &why), 1); /* the seventeenth does */
    CHECK_EQ(s.count, 2);
    CHECK_EQ(s.params.units, 2);
    CHECK_EQ(s.stages[0].inserted, 16);
    CHECK_EQ(s.stages[1].inserted, 1);
    CHECK_EQ(s.stages[1].params.capacity, 32);
    CHECK_EQ(s.stages[1].params.grid, 213 + 88 + 8);
    uint64_t before = 17, more = sc_fill(&s, 17, 5000);
    /* Nearly all: a key the filter already reports (a false positive, under 1 % of them) is not inserted. */
    CHECK(more >= 4950 && more <= 5000);
    uint64_t total = 0, present = 0;
    for (uint32_t i = 0; i < s.count; i++) {
        total += s.stages[i].inserted;
        if (i + 1 < s.count) CHECK_EQ(s.stages[i].inserted, s.stages[i].params.capacity); /* only the last has room */
    }
    CHECK_EQ(total, before + more);
    CHECK_EQ(s.count, 9); /* 16 + 32 + ... + 2048 = 4080 < 5017 <= 8176 */
    for (uint64_t i = 0; i < 5017; i++) present += (uint64_t)rbf_scalable_contains(&s, cn_pair(i));
    CHECK_EQ(present, 5017); /* G3: no key was lost on the way through nine stages */
    uint64_t strangers = 0;
    for (uint64_t i = 100000; i < 200000; i++) strangers += (uint64_t)rbf_scalable_contains(&s, cn_pair(i));
    CHECK(strangers < 1000); /* below the 1 % asked for, over 100,000 keys that were never added */
    rbf_scalable_free(&s);
}

TEST(a_filter_that_cannot_grow_says_so_and_changes_nothing) {
    rbf_scalable s;
    rbf_status why = RBF_OK;
    size_t size = 0, size_after = 0;
    /* memory for the next stage cannot be had */
    sc_new(&s, RBF_KIND_BLOCKED, 8, 0.01, 0);
    CHECK_EQ(sc_fill(&s, 0, 8), 8);
    uint8_t *before = sc_image(&s, &size);
    rbf_fault_arm(RBF_SYS_ALLOC, 1, ENOMEM);
    errno = 0;
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(8), &why), -1);
    CHECK_EQ(why, RBF_E_OS);
    CHECK_EQ(errno, ENOMEM);
    CHECK_EQ(rbf_fault_state.armed, 0);
    uint8_t *after = sc_image(&s, &size_after);
    CHECK(size == size_after && memcmp(before, after, size) == 0);
    CHECK_EQ(s.count, 1);
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(3), &why), 0); /* a key that is in is still answered */
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(8), &why), 1); /* and the next attempt opens the stage */
    CHECK_EQ(s.count, 2);
    free(before);
    free(after);
    rbf_scalable_free(&s);
    /* the next stage would hold more than 2^40 keys: the filter is made to believe it is that large */
    sc_new(&s, RBF_KIND_CLASSIC, 8, 0.01, 0);
    CHECK_EQ(sc_fill(&s, 0, 8), 8);
    s.params.capacity = RBF_CAPACITY_MAX;
    rbf_sys_reset_stats();
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(8), &why), -1);
    CHECK_EQ(why, RBF_E_FULL);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0);
    CHECK_EQ(s.count, 1);
    CHECK_EQ(s.stages[0].inserted, 8);
    CHECK_EQ(rbf_scalable_contains(&s, cn_pair(8)), 0);
    CHECK_EQ(rbf_scalable_add(&s, cn_pair(5), &why), 0);
    s.params.capacity = 8;
    rbf_scalable_free(&s);
}

TEST(clear_leaves_one_empty_stage_and_keeps_the_memory_for_the_next_growth) {
    rbf_scalable s;
    sc_new(&s, RBF_KIND_CLASSIC, 8, 0.01, 0);
    CHECK_EQ(sc_fill(&s, 0, 100), 100);
    CHECK_EQ(s.count, 4); /* 8 + 16 + 32 = 56 < 100 <= 120 */
    uint64_t bytes_before = s.params.payload_bytes;
    rbf_scalable_clear(&s);
    CHECK_EQ(s.count, 1);
    CHECK_EQ(s.params.units, 1);
    CHECK_EQ(s.stages[0].inserted, 0);
    CHECK(s.params.payload_bytes < bytes_before);
    uint64_t found = 0;
    for (uint64_t i = 0; i < 100; i++) found += (uint64_t)rbf_scalable_contains(&s, cn_pair(i));
    CHECK_EQ(found, 0);
    rbf_sys_reset_stats();
    CHECK_EQ(sc_fill(&s, 500, 100), 100);
    CHECK_EQ(s.count, 4);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0); /* the three stages it grew into were still there, and empty */
    found = 0;
    for (uint64_t i = 0; i < 100; i++) found += (uint64_t)rbf_scalable_contains(&s, cn_pair(i));
    CHECK(found <= 3); /* none of the keys from before the clear, bar a false positive */
    rbf_scalable_free(&s);
}

TEST(a_scalable_snapshot_is_read_back_and_goes_on_growing_as_the_original) {
    for (int kind = RBF_KIND_CLASSIC; kind <= RBF_KIND_BLOCKED; kind++) {
        rbf_scalable s, back;
        rbf_params outer = {0};
        size_t size = 0, size_back = 0;
        sc_new(&s, (uint8_t)kind, 20, 0.01, 99);
        CHECK_EQ(sc_fill(&s, 0, 200), 200);
        CHECK_EQ(s.count, 4); /* 20 + 40 + 80 = 140 < 200 */
        uint8_t *image = sc_image(&s, &size);
        CHECK_EQ(size, RBF_HEADER_BYTES + s.params.payload_bytes + 8);
        CHECK_EQ(image[10], RBF_KIND_SCALABLE);
        CHECK_EQ(image[13], kind);
        CHECK_EQ(rbf_get64(image + 32), 4);          /* units: the stage count */
        CHECK_EQ(rbf_get64(image + RBF_HEADER_BYTES), 20); /* stage 0: its inserted count comes first */
        rbf_status sealed = rbf_snapshot_check(image, size, &outer);
        CHECK_EQ(sealed, RBF_OK);
        CHECK(same_params(&outer, &s.params));
        if (sealed != RBF_OK || !same_params(&outer, &s.params)) { /* nothing below means anything then */
            free(image);
            rbf_scalable_free(&s);
            continue;
        }
        rbf_sys_reset_stats();
        CHECK_EQ(sc_check(&outer, image + RBF_HEADER_BYTES), RBF_OK);
        CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC) + rbf_sys_calls(RBF_SYS_SCRATCH), 0);
        CHECK_EQ(rbf_scalable_load(&back, &outer, image + RBF_HEADER_BYTES), RBF_OK);
        CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 4);
        CHECK_EQ(back.count, 4);
        uint8_t *again = sc_image(&back, &size_back);
        CHECK(size_back == size && memcmp(again, image, size) == 0);
        free(again);
        CHECK_EQ(sc_fill(&s, 200, 300), sc_fill(&back, 200, 300)); /* the same keys from here on ... */
        free(image);
        image = sc_image(&s, &size);
        again = sc_image(&back, &size_back);
        CHECK(size_back == size && memcmp(again, image, size) == 0); /* ... leave the same filter */
        CHECK_EQ(back.count, 5);
        free(again);
        free(image);
        rbf_fault_arm(RBF_SYS_ALLOC, 3, ENOMEM); /* no memory for the third stage: nothing is kept */
        image = sc_image(&s, &size);
        rbf_scalable other;
        if (rbf_snapshot_check(image, size, &outer) == RBF_OK && same_params(&outer, &s.params)) {
            CHECK_EQ(rbf_scalable_load(&other, &outer, image + RBF_HEADER_BYTES), RBF_E_OS);
            CHECK(other.stages[0].words == NULL && other.stages[1].words == NULL);
        }
        CHECK_EQ(rbf_fault_state.armed, 0); /* the load above was made, and its third stage got no memory */
        rbf_fault_disarm();
        free(image);
        rbf_scalable_free(&back);
        rbf_scalable_free(&s);
    }
}

/* Where stage i begins in an image (its inserted count), for a filter of Classic or Blocked stages. */
static size_t sc_stage_at(const rbf_scalable *s, unsigned i) {
    size_t at = RBF_HEADER_BYTES;
    for (unsigned j = 0; j < i; j++) at += 8 + (size_t)rbf_snapshot_bytes(&s->stages[j].params);
    return at;
}

/* The stage's own checksum made right again after its bits were edited. */
static void sc_reseal_stage(uint8_t *image, const rbf_scalable *s, unsigned i) {
    uint8_t *bits = image + sc_stage_at(s, i) + 8 + RBF_HEADER_BYTES;
    size_t bytes = (size_t)s->stages[i].params.payload_bytes;
    rbf_put64(bits + bytes, rbf_checksum64(bits, bytes));
}

/* As for sc_check, the static analyzer is kept out of this test's body: it does not know where the
 * stages lie in an image, and since a stage's description is written only together with its
 * memory (SPEC 17 L11) it follows a stage that has one without the other and reports the edits
 * below as outside the image. What the test calls is analysed on its own. */
TEST(a_snapshot_whose_stages_are_not_those_of_a_filter_is_refused) {
#ifndef __clang_analyzer__
    rbf_scalable s;
    size_t size = 0;
    sc_new(&s, RBF_KIND_CLASSIC, 20, 0.01, 99);
    CHECK_EQ(sc_fill(&s, 0, 100), 100); /* stages of 20, 40 and 80: the last holds 40 */
    CHECK_EQ(s.count, 3);
    uint8_t *good = sc_image(&s, &size), *bad = malloc(size);
    if (bad == NULL) abort();
    size_t at1 = sc_stage_at(&s, 1), at2 = sc_stage_at(&s, 2);
    CHECK_EQ(sc_verdict(good, size), RBF_OK);
#define SC_FORGED(want, edit)                 \
    do {                                      \
        memcpy(bad, good, size);              \
        edit;                                 \
        sc_reseal(bad, size);                 \
        CHECK_EQ(sc_verdict(bad, size), want); \
    } while (0)
    /* inserted counts */
    SC_FORGED(RBF_E_FIELD, rbf_put64(bad + at1, 39));          /* a stage before the last that is not full */
    SC_FORGED(RBF_E_FIELD, rbf_put64(bad + at1, 41));          /* more keys than the stage holds */
    SC_FORGED(RBF_E_FIELD, rbf_put64(bad + at2, 81));
    SC_FORGED(RBF_E_FIELD, rbf_put64(bad + at2, 0));           /* a later stage that was opened for no key */
    SC_FORGED(RBF_E_FIELD, rbf_put64(bad + at2, UINT64_MAX));
    SC_FORGED(RBF_OK, rbf_put64(bad + at2, 41));               /* control: 41 keys can have set these bits */
    /* a stage's header is the one its place calls for, byte for byte */
    SC_FORGED(RBF_E_FIELD, bad[at1 + 8 + 16] ^= 1);            /* seed */
    SC_FORGED(RBF_E_FIELD, bad[at1 + 8 + 24] ^= 1);            /* capacity */
    SC_FORGED(RBF_E_FIELD, bad[at1 + 8 + 14] ^= 8);            /* grid */
    SC_FORGED(RBF_E_FIELD, bad[at1 + 8 + 10] = RBF_KIND_BLOCKED);
    SC_FORGED(RBF_E_FIELD, bad[at1 + 8 + 12] = RBF_FILE_LIVE);
    SC_FORGED(RBF_E_FIELD, bad[at1 + 8 + 120] ^= 1);           /* its header checksum */
    /* a stage's bits and its own checksum */
    SC_FORGED(RBF_E_PAYLOAD, bad[at2 + 8 + RBF_HEADER_BYTES + 5] ^= 4);
    SC_FORGED(RBF_E_PAYLOAD, bad[at2 - 1] ^= 1);               /* the last byte of stage 1: its checksum */
    /* bits that the count cannot have set: an empty stage with a count, a full one with too few keys */
    SC_FORGED(RBF_E_FIELD, (memset(bad + at2 + 8 + RBF_HEADER_BYTES, 0, (size_t)s.stages[2].params.payload_bytes),
                            sc_reseal_stage(bad, &s, 2)));
    SC_FORGED(RBF_E_FIELD, (memset(bad + at2 + 8 + RBF_HEADER_BYTES, 0xFF, (size_t)s.stages[2].params.payload_bytes),
                            sc_reseal_stage(bad, &s, 2)));
#undef SC_FORGED
    /* the outer header: stage count, stage kind, file type - each sealed, so only its meaning is wrong */
    static const struct {
        size_t at;
        uint8_t value;
    } outer[] = {{32, 0}, {32, 41}, {32, 2}, {32, 4}, {13, 0}, {13, 3}, {13, RBF_KIND_BLOCKED}, {12, RBF_FILE_LIVE}};
    uint8_t type = 0;
    rbf_params p;
    for (size_t i = 0; i < sizeof outer / sizeof outer[0]; i++) {
        memcpy(bad, good, size);
        bad[outer[i].at] = outer[i].value;
        rbf_put64(bad + RBF_HEADER_SUM_AT, rbf_checksum64(bad, RBF_HEADER_SUM_AT));
        CHECK_EQ(rbf_header_decode(bad, &p, &type), RBF_E_FIELD); /* the payload length no longer follows */
        CHECK_EQ(sc_verdict(bad, size), RBF_E_FIELD);
    }
    /* A header for two stages, payload length and all, in front of three: valid, and of another length. */
    memcpy(bad, good, size);
    rbf_put64(bad + 32, 2);
    rbf_put64(bad + 40, at2 - RBF_HEADER_BYTES);
    rbf_put64(bad + RBF_HEADER_SUM_AT, rbf_checksum64(bad, RBF_HEADER_SUM_AT));
    CHECK_EQ(rbf_header_decode(bad, &p, &type), RBF_OK);
    CHECK_EQ(p.units, 2);
    CHECK_EQ(sc_verdict(bad, size), RBF_E_LENGTH);
    /* and cut to the two stages it declares, with the checksum of those: a filter of 60 keys */
    rbf_put64(bad + at2, rbf_checksum64(bad + RBF_HEADER_BYTES, at2 - RBF_HEADER_BYTES));
    CHECK_EQ(sc_verdict(bad, at2 + 8), RBF_OK);
    free(bad);
    free(good);
    rbf_scalable_free(&s);
#endif
}

static void run_scalable_tests(void) {
    RUN(stage_parameters_double_the_capacity_and_tighten_the_rate);
    RUN(a_new_stage_opens_for_the_key_after_the_last_one_that_fits);
    RUN(a_filter_that_cannot_grow_says_so_and_changes_nothing);
    RUN(clear_leaves_one_empty_stage_and_keeps_the_memory_for_the_next_growth);
    RUN(a_scalable_snapshot_is_read_back_and_goes_on_growing_as_the_original);
    RUN(a_snapshot_whose_stages_are_not_those_of_a_filter_is_refused);
}
