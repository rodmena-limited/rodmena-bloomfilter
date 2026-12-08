/* Views (SPEC 17 L4-L6): a snapshot read where it lies gives the answers of the filter that wrote
 * it, at every alignment, on the scalar and the AVX2 path, and nothing outside the image is read.
 * Helpers: test_counting.c (cn_pair), test_scalable.c (sc_new, sc_fill, sc_image, sc_reseal). */

#define VW_KEYS 3000
#define VW_PROBES 9000

/* The image of a filter of `kind` holding keys 0..VW_KEYS-1, and the filter itself in *words. */
static uint8_t *vw_image(uint8_t kind, rbf_params *p, uint64_t **words, size_t *size) {
    if (rbf_params_init(p, kind, VW_KEYS, 0x1p-6, 77) != RBF_OK) abort();
    *words = rbf_alloc_aligned((size_t)p->payload_bytes);
    *size = (size_t)rbf_snapshot_bytes(p);
    uint8_t *image = malloc(*size);
    if (*words == NULL || image == NULL) abort();
    for (uint64_t i = 0; i < VW_KEYS; i++) {
        rbf_pair h = cn_pair(i);
        (void)rbf_filter_add_pairs(p, *words, &h, 1, 0);
    }
    rbf_snapshot_write(p, *words, image);
    return image;
}

/* The image at the very end of a block that starts `shift` bytes before it: its first byte is at
 * an address that is `shift` modulo 8 (malloc aligns to 16), and one byte past its last is not
 * ours, so the sanitizer build stops a lookup that reads on. */
static uint8_t *vw_place(const uint8_t *image, size_t size, unsigned shift, uint8_t **block) {
    *block = malloc(shift + size);
    if (*block == NULL) abort();
    memset(*block, 0xA5, shift);
    memcpy(*block + shift, image, size);
    return *block + shift;
}

static rbf_status vw_open(rbf_view *v, const uint8_t *data, size_t len) {
    unsigned version = 0;
    int in_stages = 0;
    return rbf_view_open(v, data, len, &version, &in_stages);
}

/* Returns at how many of the 8 alignments the view gave the filter's answers. */
static unsigned vw_compare_fixed(uint8_t kind, int impl) {
    rbf_params p;
    uint64_t *words;
    size_t size;
    uint8_t *image = vw_image(kind, &p, &words, &size), *block;
    static rbf_pair pairs[VW_PROBES];
    static uint8_t want[VW_PROBES], got[VW_PROBES];
    unsigned agreed = 0;
    for (uint64_t i = 0; i < VW_PROBES; i++) pairs[i] = cn_pair(i);
    CHECK_EQ(rbf_cpu_force(impl), 0);
    size_t present = rbf_filter_contains_pairs(&p, words, pairs, VW_PROBES, want);
    CHECK(present >= VW_KEYS && present < VW_PROBES); /* every key, and not everything */
    for (unsigned shift = 0; shift < 8; shift++) {
        rbf_view v;
        const uint8_t *data = vw_place(image, size, shift, &block);
        CHECK_EQ((uintptr_t)data % 8, shift);
        CHECK_EQ(vw_open(&v, data, size), RBF_OK);
        CHECK(same_params(&v.params, &p));
        CHECK_EQ(v.count, 0);
        CHECK(v.payload == data + RBF_HEADER_BYTES);
        memset(got, 2, sizeof got);
        CHECK_EQ(rbf_view_contains_pairs(&v, pairs, VW_PROBES, got), present);
        CHECK_EQ(memcmp(got, want, sizeof want), 0);
        CHECK_EQ(rbf_view_contains_pairs(&v, pairs, VW_PROBES, NULL), present);
        size_t one_by_one = 0;
        for (uint64_t i = 0; i < VW_PROBES; i++) {
            int hit = rbf_view_contains(&v, pairs[i]);
            if (hit != want[i]) one_by_one = VW_PROBES + 1;
            one_by_one += (size_t)hit;
        }
        CHECK_EQ(one_by_one, present);
        agreed += one_by_one == present && memcmp(got, want, sizeof want) == 0;
        CHECK_EQ(rbf_view_capacity(&v), VW_KEYS);
        CHECK_EQ(rbf_view_positions(&v), rbf_filter_positions(&p));
        CHECK_EQ(rbf_view_bytes(&v), p.payload_bytes);
        free(block);
    }
    CHECK_EQ(rbf_cpu_force(RBF_IMPL_AUTO), 0);
    rbf_free_aligned(words, (size_t)p.payload_bytes);
    free(image);
    return agreed;
}

TEST(a_view_answers_as_its_filter_at_every_alignment) {
    CHECK_EQ(vw_compare_fixed(RBF_KIND_CLASSIC, RBF_IMPL_SCALAR), 8);
    CHECK_EQ(vw_compare_fixed(RBF_KIND_COUNTING, RBF_IMPL_SCALAR), 8);
    CHECK_EQ(vw_compare_fixed(RBF_KIND_BLOCKED, RBF_IMPL_SCALAR), 8);
}

TEST(a_blocked_view_takes_the_avx2_path_at_every_alignment) {
#ifdef RBF_HAVE_AVX2_CODE
    if (rbf_cpu_force(RBF_IMPL_AVX2) != 0) return; /* a CPU without it: nothing to take */
    unsigned long before = rbf_blocked_avx2_calls;
    CHECK_EQ(vw_compare_fixed(RBF_KIND_BLOCKED, RBF_IMPL_AVX2), 8);
    /* The keys go in one by one and the filter is asked once; then, per alignment, the view is
     * asked twice in one batch and once per key. */
    CHECK_EQ(rbf_blocked_avx2_calls - before, VW_KEYS + 1 + 8 * (2 + VW_PROBES));
#endif
}

static unsigned vw_compare_scalable(uint8_t stage_kind) {
    static rbf_scalable s; /* 40 stages of parameters: not for the stack of a test */
    static rbf_pair pairs[VW_PROBES];
    static uint8_t want[VW_PROBES], got[VW_PROBES];
    size_t size, present = 0;
    unsigned agreed = 0;
    uint8_t *block;
    sc_new(&s, stage_kind, 100, 0x1p-6, 5);
    CHECK(sc_fill(&s, 0, VW_KEYS) > VW_KEYS - 200);
    CHECK(s.count >= 5);
    uint8_t *image = sc_image(&s, &size);
    uint64_t capacity = 0, positions = 0, bytes = 0;
    for (uint32_t i = 0; i < s.count; i++) {
        capacity += s.stages[i].params.capacity;
        positions += rbf_filter_positions(&s.stages[i].params);
        bytes += s.stages[i].params.payload_bytes;
    }
    for (uint64_t i = 0; i < VW_PROBES; i++) {
        pairs[i] = cn_pair(i);
        want[i] = (uint8_t)rbf_scalable_contains(&s, pairs[i]);
        present += want[i];
    }
    CHECK(present >= VW_KEYS && present < VW_PROBES);
    for (unsigned shift = 0; shift < 8; shift++) {
        rbf_view v;
        const uint8_t *data = vw_place(image, size, shift, &block);
        CHECK_EQ(vw_open(&v, data, size), RBF_OK);
        CHECK(same_params(&v.params, &s.params));
        CHECK_EQ(v.count, s.count);
        CHECK(v.stages[0].bits == data + RBF_HEADER_BYTES + 8 + RBF_HEADER_BYTES);
        CHECK(same_params(&v.stages[s.count - 1].params, &s.stages[s.count - 1].params));
        /* the last stage's bits end 8 bytes (its checksum) before the outer checksum */
        CHECK(v.stages[s.count - 1].bits + v.stages[s.count - 1].params.payload_bytes == data + size - 16);
        memset(got, 2, sizeof got);
        CHECK_EQ(rbf_view_contains_pairs(&v, pairs, VW_PROBES, got), present);
        CHECK_EQ(memcmp(got, want, sizeof want), 0);
        agreed += memcmp(got, want, sizeof want) == 0;
        CHECK_EQ(rbf_view_contains_pairs(&v, pairs, VW_PROBES, NULL), present);
        CHECK_EQ(rbf_view_contains(&v, pairs[1]), 1);
        CHECK_EQ(rbf_view_capacity(&v), capacity);
        CHECK_EQ(rbf_view_positions(&v), positions);
        CHECK_EQ(rbf_view_bytes(&v), bytes);
        free(block);
    }
    free(image);
    rbf_scalable_free(&s);
    return agreed;
}

TEST(a_view_of_a_scalable_snapshot_answers_as_its_filter) {
    CHECK_EQ(vw_compare_scalable(RBF_KIND_CLASSIC), 8);
    CHECK_EQ(vw_compare_scalable(RBF_KIND_BLOCKED), 8);
}

TEST(a_view_shows_the_bytes_it_was_given_and_holds_none) {
    rbf_params p;
    uint64_t *words;
    size_t size;
    uint8_t *image = vw_image(RBF_KIND_BLOCKED, &p, &words, &size);
    rbf_view v;
    rbf_sys_reset_stats();
    CHECK_EQ(vw_open(&v, image, size), RBF_OK);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0); /* asks for no memory */
    CHECK_EQ(rbf_view_contains(&v, cn_pair(3)), 1);
    memset(image + RBF_HEADER_BYTES, 0, (size_t)p.payload_bytes); /* the caller clears its bits */
    CHECK_EQ(rbf_view_contains(&v, cn_pair(3)), 0);
    CHECK_EQ(rbf_view_contains_pairs(&v, &(rbf_pair){1, 2}, 1, NULL), 0);
    memset(image + RBF_HEADER_BYTES, 0xFF, (size_t)p.payload_bytes);
    CHECK_EQ(rbf_view_contains(&v, cn_pair(VW_PROBES + 1)), 1);
    rbf_free_aligned(words, (size_t)p.payload_bytes);
    free(image);
}

TEST(a_view_refuses_what_a_copy_would_refuse) {
    rbf_params p, seen;
    uint64_t *words;
    size_t size;
    uint8_t *image = vw_image(RBF_KIND_CLASSIC, &p, &words, &size);
    rbf_view v;
    unsigned version = 9;
    int in_stages = 9;
    static const struct { size_t at; uint8_t flip; } damage[] = {{0, 1}, {9, 1}, {13, 1}, {24, 4}, {32, 2}, {40, 8},
                                                                 {120, 1}, {127, 0x80}, {128, 1}, {200, 0x10}};
    for (size_t i = 0; i < sizeof damage / sizeof damage[0]; i++) {
        image[damage[i].at] ^= damage[i].flip;
        rbf_status want = rbf_snapshot_check(image, size, &seen);
        CHECK(want != RBF_OK);
        memset(&v, 0xEE, sizeof v);
        CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), want);
        CHECK(v.payload == NULL && v.count == 0 && v.params.units == 0); /* describes nothing */
        CHECK_EQ(in_stages, 0);
        image[damage[i].at] ^= damage[i].flip;
    }
    image[size - 1] ^= 1; /* the payload checksum itself */
    CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), RBF_E_PAYLOAD);
    image[size - 1] ^= 1;
    CHECK_EQ(rbf_view_open(&v, image, size - 1, &version, &in_stages), RBF_E_LENGTH);
    CHECK_EQ(rbf_view_open(&v, image, RBF_HEADER_BYTES - 1, &version, &in_stages), RBF_E_SHORT);
    CHECK_EQ(rbf_view_open(&v, image, 0, &version, &in_stages), RBF_E_SHORT);
    rbf_put16(image + 8, 7); /* another format version, sealed: the version seen is reported */
    rbf_put64(image + 120, rbf_checksum64(image, 120));
    CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), RBF_E_VERSION);
    CHECK_EQ(version, 7);
    rbf_free_aligned(words, (size_t)p.payload_bytes);
    free(image);
}

TEST(a_view_refuses_damaged_stages_and_says_where) {
    static rbf_scalable s;
    size_t size;
    rbf_view v;
    unsigned version = 0;
    int in_stages = 0;
    sc_new(&s, RBF_KIND_CLASSIC, 50, 0.01, 1);
    CHECK_EQ(sc_fill(&s, 0, 120), 120);
    uint8_t *image = sc_image(&s, &size);
    CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), RBF_OK);
    CHECK_EQ(in_stages, 1);
    rbf_put64(image + RBF_HEADER_BYTES, 51); /* stage 0 holds more keys than it was made for */
    sc_reseal(image, size);
    CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), RBF_E_FIELD);
    CHECK_EQ(in_stages, 1);
    CHECK(v.payload == NULL && v.count == 0);
    rbf_put64(image + RBF_HEADER_BYTES, 50);
    image[RBF_HEADER_BYTES + 8 + RBF_HEADER_BYTES + 3] ^= 0x20; /* a bit of stage 0, outer checksum made right */
    sc_reseal(image, size);
    CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), RBF_E_PAYLOAD);
    CHECK_EQ(in_stages, 1);
    image[size - 3] ^= 1; /* the outer checksum: refused before the stages are looked at */
    CHECK_EQ(rbf_view_open(&v, image, size, &version, &in_stages), RBF_E_PAYLOAD);
    CHECK_EQ(in_stages, 0);
    free(image);
    rbf_scalable_free(&s);
}

/* L5: the count of a stage is read from the image once. What rbf_scalable_check saw is what
 * rbf_scalable_load uses, whatever the image says by then. */
TEST(a_stage_count_changed_after_the_check_is_not_read_again) {
    static rbf_scalable s, back;
    size_t size;
    uint64_t seen[RBF_STAGES_MAX] = {0};
    sc_new(&s, RBF_KIND_BLOCKED, 50, 0.01, 1);
    CHECK_EQ(sc_fill(&s, 0, 120), 120);
    CHECK_EQ(s.count, 2);
    uint8_t *image = sc_image(&s, &size);
    const uint8_t *payload = image + RBF_HEADER_BYTES;
    CHECK_EQ(rbf_scalable_check_seen(&s.params, payload, seen), RBF_OK);
    CHECK_EQ(seen[0], 50);
    CHECK_EQ(seen[1], 70);
    CHECK_EQ(seen[2], 0);
    rbf_put64(image + RBF_HEADER_BYTES, UINT64_MAX); /* after the check: both counts rewritten */
    rbf_put64(image + RBF_HEADER_BYTES + 8 + rbf_snapshot_bytes(&s.stages[0].params), 3);
    CHECK_EQ(rbf_scalable_load_seen(&back, &s.params, payload, seen), RBF_OK);
    CHECK_EQ(back.stages[0].inserted, 50);
    CHECK_EQ(back.stages[1].inserted, 70);
    CHECK_EQ(sc_check(&s.params, payload), RBF_E_FIELD); /* control: the rewrite is there to be read */
    free(image);
    rbf_scalable_free(&back);
    rbf_scalable_free(&s);
}

#ifdef RBF_TESTING
static void vw_scribble(const uint8_t *data) { memset((uint8_t *)(uintptr_t)data + 8, 0xFF, 112); }

/* L5: the header is read from the image once. The hook rewrites the caller's header the moment
 * the decoder has its copy; the view must describe the header as it was. */
TEST(a_header_rewritten_after_its_copy_was_taken_decides_nothing) {
    rbf_params p;
    uint64_t *words;
    size_t size;
    uint8_t *image = vw_image(RBF_KIND_BLOCKED, &p, &words, &size);
    rbf_view v;
    rbf_test_after_header_copy = vw_scribble;
    rbf_status status = vw_open(&v, image, size);
    rbf_test_after_header_copy = NULL;
    CHECK_EQ(status, RBF_OK);
    CHECK_EQ(image[8], 0xFF); /* the hook ran */
    CHECK_EQ(image[119], 0xFF);
    CHECK(same_params(&v.params, &p));
    CHECK_EQ(rbf_view_contains(&v, cn_pair(5)), 1);
    CHECK_EQ(vw_open(&v, image, size), RBF_E_CHECKSUM); /* control: read now, the header is refused */
    rbf_free_aligned(words, (size_t)p.payload_bytes);
    free(image);
}
#endif

static void run_view_tests(void) {
    RUN(a_view_answers_as_its_filter_at_every_alignment);
    RUN(a_blocked_view_takes_the_avx2_path_at_every_alignment);
    RUN(a_view_of_a_scalable_snapshot_answers_as_its_filter);
    RUN(a_view_shows_the_bytes_it_was_given_and_holds_none);
    RUN(a_view_refuses_what_a_copy_would_refuse);
    RUN(a_view_refuses_damaged_stages_and_says_where);
    RUN(a_stage_count_changed_after_the_check_is_not_read_again);
#ifdef RBF_TESTING
    RUN(a_header_rewritten_after_its_copy_was_taken_decides_nothing);
#endif
}
