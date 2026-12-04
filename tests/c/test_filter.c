/* Sizing (SPEC 3.4), header format (SPEC 4), Classic probes (SPEC 3.2).
 * Expected sizes come from tools/gen_sizing.py (exact arithmetic), probe positions
 * from the hand-worked cases also used for the Python reference model. */
#include <math.h>

TEST(grid_index_rounds_a_request_down_to_the_grid) {
    CHECK_EQ(rbf_grid_index(0.5), 32);
    CHECK_EQ(rbf_grid_index(0.25), 64);
    CHECK_EQ(rbf_grid_index(0.0078125), 224);    /* 2^-7 exactly */
    CHECK_EQ(rbf_grid_index(0.01), 213);         /* 2^(-213/32) = 0.009914... is the largest grid value <= 0.01 */
    CHECK_EQ(rbf_grid_index(0.001), 319);        /* 2^(-319/32) = 0.000997... */
    CHECK_EQ(rbf_grid_index(0x1p-30), 960);
    CHECK_EQ(rbf_grid_index(0.4999), 33);
    double g224 = 0x1p-7;
    CHECK_EQ(rbf_grid_index(nextafter(g224, 1.0)), 224); /* a hair above: still 224 */
    CHECK_EQ(rbf_grid_index(nextafter(g224, 0.0)), 225); /* a hair below: the next, tighter point */
}

TEST(grid_index_rejects_everything_outside_the_user_range) {
    CHECK_EQ(rbf_grid_index(nextafter(0.5, 1.0)), -1);
    CHECK_EQ(rbf_grid_index(0.51), -1);
    CHECK_EQ(rbf_grid_index(1.0), -1);
    CHECK_EQ(rbf_grid_index(nextafter(0x1p-30, 0.0)), -1);
    CHECK_EQ(rbf_grid_index(1e-12), -1);
    CHECK_EQ(rbf_grid_index(0.0), -1);
    CHECK_EQ(rbf_grid_index(-0.01), -1);
    CHECK_EQ(rbf_grid_index(NAN), -1);
    CHECK_EQ(rbf_grid_index(INFINITY), -1);
    CHECK_EQ(rbf_grid_index(-INFINITY), -1);
}

TEST(grid_fpr_is_two_to_the_minus_j_over_32) {
    CHECK(rbf_grid_fpr(32) == 0.5);
    CHECK(rbf_grid_fpr(224) == 0x1p-7);
    CHECK(rbf_grid_fpr(960) == 0x1p-30);
    CHECK(rbf_grid_fpr(213) == 0x1.44e086061892dp-7); /* 0.00991446..., the double nearest 2^(-213/32) */
    CHECK(rbf_grid_fpr(1360) == 0x1.6a09e667f3bcdp-43);
    int ok = 1;
    for (unsigned j = 32; j <= 960; j++) {
        ok = ok && rbf_grid_index(rbf_grid_fpr(j)) == (int)j; /* every grid value maps to itself */
        if (j > 32) ok = ok && rbf_grid_fpr(j) < rbf_grid_fpr(j - 1);
    }
    CHECK(ok);
}

TEST(classic_units_match_the_exact_generator) {
    CHECK_EQ(rbf_classic_units(1, 32), 64);
    CHECK_EQ(rbf_classic_units(1, 960), 128);
    CHECK_EQ(rbf_classic_units(1000, 213), 9664);
    CHECK_EQ(rbf_classic_units(100000, 213), 961088);
    CHECK_EQ(rbf_classic_units(1000000, 224), 10098944);
    CHECK_EQ(rbf_classic_units(1000000, 320), 14427008);
    CHECK_EQ(rbf_classic_units(1000000, 640), 28853952);
    CHECK_EQ(rbf_classic_units(12345, 500), 278400);
    CHECK_EQ(rbf_classic_units(1000, 640), 28928);
    CHECK_EQ(rbf_classic_units(UINT64_C(1) << 40, 960), UINT64_C(47587801432128)); /* no overflow at the top */
    CHECK_EQ(rbf_classic_units(UINT64_C(1) << 40, 32), UINT64_C(1586268995648));
}

TEST(classic_units_where_nothing_needs_rounding) {
    /* 3 * 65536 keys at 94549/65536 bits each is exactly 283647 bits; + k = 283648 = 64 * 4432. */
    CHECK_EQ(rbf_classic_units(196608, 32), 283648);
    /* 43 keys: ceil(62.04) = 63 bits, + k = 64: exactly one word, and k = 1 is what gets it there. */
    CHECK_EQ(rbf_classic_units(43, 32), 64);
    CHECK_EQ(rbf_classic_units(44, 32), 128);
}

TEST(params_classic_fills_every_field) {
    rbf_params p;
    memset(&p, 0xEE, sizeof p);
    CHECK_EQ(rbf_params_classic(&p, 1000, 0.01, 77), RBF_OK);
    CHECK_EQ(p.kind, RBF_KIND_CLASSIC);
    CHECK_EQ(p.k_or_s, 7);
    CHECK_EQ(p.grid, 213);
    CHECK_EQ(p.seed, 77);
    CHECK_EQ(p.capacity, 1000);
    CHECK_EQ(p.units, 9664);
    CHECK_EQ(p.payload_bytes, 1208);
    CHECK_EQ(rbf_params_classic(&p, 1, 0x1p-30, UINT64_MAX), RBF_OK);
    CHECK_EQ(p.k_or_s, 30);
    CHECK_EQ(p.seed, UINT64_MAX);
    CHECK_EQ(p.payload_bytes, 16);
}

TEST(params_classic_rejects_bad_arguments_and_leaves_the_struct_alone) {
    rbf_params p;
    memset(&p, 0xEE, sizeof p);
    CHECK_EQ(rbf_params_classic(&p, 0, 0.01, 0), RBF_E_CAPACITY);
    CHECK_EQ(rbf_params_classic(&p, (UINT64_C(1) << 40) + 1, 0.01, 0), RBF_E_CAPACITY);
    CHECK_EQ(rbf_params_classic(&p, UINT64_MAX, 0.01, 0), RBF_E_CAPACITY);
    CHECK_EQ(rbf_params_classic(&p, 1000, 0.6, 0), RBF_E_FPR);
    CHECK_EQ(rbf_params_classic(&p, 1000, 1e-10, 0), RBF_E_FPR);
    CHECK_EQ(rbf_params_classic(&p, 1000, NAN, 0), RBF_E_FPR);
    CHECK_EQ(rbf_params_classic(&p, 0, NAN, 0), RBF_E_CAPACITY); /* capacity is checked first */
    CHECK_EQ(p.kind, 0xEE);
    CHECK_EQ(p.units, UINT64_C(0xEEEEEEEEEEEEEEEE));
    CHECK_EQ(rbf_params_classic(&p, UINT64_C(1) << 40, 0.5, 0), RBF_OK); /* the limits themselves are fine */
}

static uint64_t le64(const uint8_t *b) {
    uint64_t v = 0;
    for (unsigned i = 8; i-- > 0;) v = (v << 8) | (uint64_t)b[i];
    return v;
}

static void reseal(uint8_t *h) { /* recompute the header checksum after editing a field */
    uint64_t sum = rbf_checksum64(h, 120);
    for (unsigned i = 0; i < 8; i++) h[120 + i] = (uint8_t)(sum >> (8 * i));
}

static void sample_header(uint8_t *h) {
    rbf_params p = {0};
    rbf_params_classic(&p, 1000, 0.01, UINT64_C(0x1122334455667788));
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, h);
}

TEST(header_encode_writes_the_documented_layout) {
    uint8_t h[RBF_HEADER_BYTES];
    memset(h, 0xEE, sizeof h);
    sample_header(h);
    CHECK_EQ(memcmp(h, "RDMNBLM\0", 8), 0);
    CHECK_EQ(h[8], 1);  /* format version, u16 little-endian */
    CHECK_EQ(h[9], 0);
    CHECK_EQ(h[10], 1); /* kind: Classic */
    CHECK_EQ(h[11], 1); /* scheme */
    CHECK_EQ(h[12], 1); /* file type: snapshot */
    CHECK_EQ(h[13], 7); /* k */
    CHECK_EQ(h[14], 213); /* grid index, u16 little-endian */
    CHECK_EQ(h[15], 0);
    CHECK_EQ(le64(h + 16), UINT64_C(0x1122334455667788));
    CHECK_EQ(h[16], 0x88); /* little-endian: low byte first */
    CHECK_EQ(le64(h + 24), 1000);
    CHECK_EQ(le64(h + 32), 9664);
    CHECK_EQ(le64(h + 40), 1208);
    int reserved_zero = 1;
    for (int i = 48; i < 120; i++) reserved_zero = reserved_zero && h[i] == 0;
    CHECK(reserved_zero);
    CHECK_EQ(le64(h + 120), rbf_checksum64(h, 120));
    CHECK(le64(h + 120) != 0);
}

TEST(header_decode_round_trips) {
    uint8_t h[RBF_HEADER_BYTES];
    rbf_params in = {0}, out;
    uint8_t file_type = 0;
    rbf_params_classic(&in, 123456, 0x1p-20, 42);
    rbf_header_encode(&in, RBF_FILE_LIVE, h);
    memset(&out, 0xEE, sizeof out);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_OK);
    CHECK_EQ(file_type, RBF_FILE_LIVE);
    CHECK_EQ(out.kind, RBF_KIND_CLASSIC);
    CHECK_EQ(out.k_or_s, 20);
    CHECK_EQ(out.grid, 640);
    CHECK_EQ(out.seed, 42);
    CHECK_EQ(out.capacity, 123456);
    CHECK_EQ(out.units, in.units);
    CHECK_EQ(out.payload_bytes, in.units / 8);
}

TEST(header_round_trips_at_the_limits_of_every_range) {
    static const struct { uint64_t capacity; double fpr; unsigned grid; } edge[] = {
        {1, 0.5, 32}, {1, 0x1p-30, 960}, {UINT64_C(1) << 40, 0.5, 32}, {UINT64_C(1) << 40, 0x1p-30, 960}};
    for (size_t i = 0; i < sizeof edge / sizeof edge[0]; i++) {
        uint8_t h[RBF_HEADER_BYTES];
        rbf_params in = {0}, out;
        uint8_t file_type = 0;
        memset(&out, 0xEE, sizeof out);
        CHECK_EQ(rbf_params_classic(&in, edge[i].capacity, edge[i].fpr, 0), RBF_OK);
        rbf_header_encode(&in, RBF_FILE_SNAPSHOT, h);
        CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_OK);
        CHECK_EQ(out.capacity, edge[i].capacity);
        CHECK_EQ(out.grid, edge[i].grid);
        CHECK_EQ(out.units, in.units);
    }
}

TEST(header_decode_rejects_an_out_of_range_capacity_even_when_the_sizes_agree) {
    /* A forger can make units and payload bytes consistent with any capacity. The range still holds. */
    uint8_t h[RBF_HEADER_BYTES];
    rbf_params out;
    uint8_t file_type;
    rbf_params p = {.kind = RBF_KIND_CLASSIC, .k_or_s = 1, .grid = 32, .capacity = 0, .units = 64, .payload_bytes = 8};
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_FIELD);
    p.capacity = (UINT64_C(1) << 40) + 1;
    p.units = UINT64_C(1586268995648); /* what the size formula gives for that capacity */
    p.payload_bytes = p.units / 8;
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_FIELD);
    p.capacity = 1; /* control: the same forgery with a legal capacity is a valid header */
    p.units = 64;
    p.payload_bytes = 8;
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_OK);
}

TEST(header_decode_rejects_every_single_bit_flip) {
    uint8_t h[RBF_HEADER_BYTES];
    rbf_params out;
    uint8_t file_type;
    int accepted = 0, magic = 0, version = 0, checksum = 0, touched = 0;
    sample_header(h);
    for (unsigned bit = 0; bit < RBF_HEADER_BYTES * 8; bit++) {
        h[bit / 8] ^= (uint8_t)(1u << (bit % 8));
        memset(&out, 0xEE, sizeof out);
        file_type = 0xEE;
        rbf_status s = rbf_header_decode(h, &out, &file_type);
        accepted += s == RBF_OK;
        magic += s == RBF_E_MAGIC;
        version += s == RBF_E_VERSION;
        checksum += s == RBF_E_CHECKSUM;
        touched += out.kind != 0xEE || out.units != UINT64_C(0xEEEEEEEEEEEEEEEE) || file_type != 0xEE;
        h[bit / 8] ^= (uint8_t)(1u << (bit % 8));
    }
    CHECK_EQ(accepted, 0);
    CHECK_EQ(magic, 64);           /* the 8 magic bytes */
    CHECK_EQ(version, 0);          /* P2: a damaged version field is corruption, not "a newer format" */
    CHECK_EQ(checksum, 1024 - 64); /* everything else, including the version and the checksum itself */
    CHECK_EQ(touched, 0);          /* a rejected header leaves the outputs alone */
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_OK); /* restored: valid again */
}

TEST(header_decode_rejects_bad_fields_under_a_valid_checksum) {
    static const struct { int offset; uint8_t value; } bad[] = {
        {10, 0},  {10, 9},  /* kind */
        {11, 0},  {11, 2},  /* scheme */
        {12, 0},  {12, 3},  /* file type */
        {13, 6},  {13, 8},  /* k does not match the grid index */
        {14, 31}, {14, 230}, /* grid index below the table / units no longer match (j = 230 needs 10432) */
        {25, 0x07},          /* capacity 2024: units no longer match (it needs 19520) */
        {32, 0x00},          /* units */
        {40, 0xB9},          /* payload bytes */
        {48, 1},  {119, 1},  /* reserved bytes must be zero */
    };
    uint8_t h[RBF_HEADER_BYTES];
    rbf_params out;
    uint8_t file_type;
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        sample_header(h);
        h[bad[i].offset] = bad[i].value;
        reseal(h);
        CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_FIELD);
    }
    sample_header(h); /* capacity 0 and capacity above 2^40 */
    memset(h + 24, 0, 8);
    reseal(h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_FIELD);
    sample_header(h);
    memset(h + 24, 0xFF, 8);
    reseal(h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_FIELD);
    sample_header(h); /* grid index above the user range: 961 = 0x03C1 */
    h[14] = 0xC1;
    h[15] = 0x03;
    reseal(h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_FIELD);
    sample_header(h); /* a future format version, correctly sealed */
    h[8] = 2;
    reseal(h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_E_VERSION);
    sample_header(h); /* the controls above really do reseal: an untouched header still decodes */
    reseal(h);
    CHECK_EQ(rbf_header_decode(h, &out, &file_type), RBF_OK);
}

TEST(classic_position_follows_the_hand_worked_probe) {
    /* h1 = 1, h2 = 0: probe 0 is x = 1 -> x * 9E3779B97F4A7C15; probe 1 is x = 1 + (0 | 1) = 2. */
    CHECK_EQ(rbf_classic_position((rbf_pair){1, 0}, 0, UINT64_C(1) << 32), 0x9E3779B9);
    CHECK_EQ(rbf_classic_position((rbf_pair){1, 0}, 1, UINT64_C(1) << 32), 0x3C6EF372);
    /* x ^= x >> 32 before the multiply: 2^32 becomes 2^32 + 1. */
    CHECK_EQ(rbf_classic_position((rbf_pair){UINT64_C(1) << 32, 0}, 0, UINT64_C(1) << 32), 0x1D81F5CE);
    /* h2 | 1: an even h2 steps like the next odd number. */
    CHECK_EQ(rbf_classic_position((rbf_pair){1, 2}, 1, UINT64_C(1) << 32),
             rbf_classic_position((rbf_pair){1, 3}, 1, UINT64_C(1) << 32));
    CHECK_EQ(rbf_classic_position((rbf_pair){1, 0}, 0, 128), 79); /* top 7 bits of 9E... = 1001111 */
    CHECK_EQ(rbf_classic_position((rbf_pair){1, 0}, 1, 128), 30); /* top 7 bits of 3C... = 0011110 */
    CHECK_EQ(rbf_classic_position((rbf_pair){UINT64_MAX, UINT64_MAX}, 29, 64) < 64, 1);
}

TEST(classic_add_sets_exactly_the_probed_bits) {
    uint64_t words[2] = {0, 0};
    CHECK_EQ(rbf_classic_contains(words, 128, 2, (rbf_pair){1, 0}), 0);
    CHECK_EQ(rbf_classic_add(words, 128, 2, (rbf_pair){1, 0}), 1); /* new */
    CHECK_EQ(words[0], UINT64_C(1) << 30);                         /* bit 30 */
    CHECK_EQ(words[1], UINT64_C(1) << 15);                         /* bit 79 = word 1, bit 15 */
    CHECK_EQ(rbf_classic_contains(words, 128, 2, (rbf_pair){1, 0}), 1);
    CHECK_EQ(rbf_classic_add(words, 128, 2, (rbf_pair){1, 0}), 0); /* nothing new the second time */
    CHECK_EQ(words[0], UINT64_C(1) << 30);
    CHECK_EQ(words[1], UINT64_C(1) << 15);
}

TEST(classic_contains_needs_every_probed_bit) {
    uint64_t only_79[2] = {0, UINT64_C(1) << 15};
    CHECK_EQ(rbf_classic_contains(only_79, 128, 1, (rbf_pair){1, 0}), 1); /* k = 1: bit 79 is enough */
    CHECK_EQ(rbf_classic_contains(only_79, 128, 2, (rbf_pair){1, 0}), 0); /* k = 2: bit 30 is missing */
    uint64_t only_30[2] = {UINT64_C(1) << 30, 0};
    CHECK_EQ(rbf_classic_contains(only_30, 128, 2, (rbf_pair){1, 0}), 0);
    CHECK_EQ(rbf_classic_add(only_30, 128, 2, (rbf_pair){1, 0}), 1); /* one of two bits was new */
    uint64_t full[2] = {UINT64_MAX, UINT64_MAX};
    CHECK_EQ(rbf_classic_contains(full, 128, 30, (rbf_pair){12345, 6789}), 1);
    CHECK_EQ(rbf_classic_add(full, 128, 30, (rbf_pair){12345, 6789}), 0);
}

static void run_filter_tests(void) {
    RUN(grid_index_rounds_a_request_down_to_the_grid);
    RUN(grid_index_rejects_everything_outside_the_user_range);
    RUN(grid_fpr_is_two_to_the_minus_j_over_32);
    RUN(classic_units_match_the_exact_generator);
    RUN(classic_units_where_nothing_needs_rounding);
    RUN(params_classic_fills_every_field);
    RUN(params_classic_rejects_bad_arguments_and_leaves_the_struct_alone);
    RUN(header_encode_writes_the_documented_layout);
    RUN(header_decode_round_trips);
    RUN(header_round_trips_at_the_limits_of_every_range);
    RUN(header_decode_rejects_an_out_of_range_capacity_even_when_the_sizes_agree);
    RUN(header_decode_rejects_every_single_bit_flip);
    RUN(header_decode_rejects_bad_fields_under_a_valid_checksum);
    RUN(classic_position_follows_the_hand_worked_probe);
    RUN(classic_add_sets_exactly_the_probed_bits);
    RUN(classic_contains_needs_every_probed_bit);
}
