/* Snapshot images (SPEC 4): header + payload + XXH3-64 of the payload. */
#define SNAP_PAYLOAD 1208 /* BloomFilter(1000, 0.01): 9664 bits */
#define SNAP_TOTAL (RBF_HEADER_BYTES + SNAP_PAYLOAD + RBF_TRAILER_BYTES)

static void snap_params(rbf_params *p) {
    memset(p, 0, sizeof *p);
    rbf_params_classic(p, 1000, 0.01, 5);
}

static void snap_make(uint8_t *out) { /* a filter with a few keys in it, as a snapshot */
    rbf_params p;
    uint64_t words[SNAP_PAYLOAD / 8] = {0};
    snap_params(&p);
    for (uint64_t i = 1; i <= 20; i++) rbf_classic_add(words, p.units, p.k_or_s, (rbf_pair){i * 77, i * 1001});
    memset(out, 0xEE, SNAP_TOTAL);
    rbf_snapshot_write(&p, words, out);
}

TEST(snapshot_bytes_counts_header_payload_and_trailer) {
    rbf_params p;
    snap_params(&p);
    CHECK_EQ(rbf_snapshot_bytes(&p), 1344);
    rbf_params_classic(&p, 1, 0.5, 0);
    CHECK_EQ(rbf_snapshot_bytes(&p), 144);
}

TEST(snapshot_write_lays_out_header_payload_and_checksum) {
    static uint8_t snap[SNAP_TOTAL];
    uint8_t header[RBF_HEADER_BYTES];
    rbf_params p;
    uint64_t words[SNAP_PAYLOAD / 8] = {0};
    snap_params(&p);
    words[0] = UINT64_C(0x0807060504030201);
    words[150] = UINT64_C(0xFFEEDDCCBBAA9988);
    memset(snap, 0xEE, sizeof snap);
    rbf_snapshot_write(&p, words, snap);
    rbf_header_encode(&p, RBF_FILE_SNAPSHOT, header);
    CHECK_EQ(memcmp(snap, header, RBF_HEADER_BYTES), 0);
    CHECK_EQ(snap[12], RBF_FILE_SNAPSHOT);
    CHECK_EQ(memcmp(snap + RBF_HEADER_BYTES, words, SNAP_PAYLOAD), 0);
    CHECK_EQ(snap[RBF_HEADER_BYTES], 0x01); /* little-endian words: low byte first */
    CHECK_EQ(snap[RBF_HEADER_BYTES + SNAP_PAYLOAD - 1], 0xFF);
    CHECK_EQ(le64(snap + RBF_HEADER_BYTES + SNAP_PAYLOAD), rbf_checksum64(words, SNAP_PAYLOAD));
    CHECK_EQ(rbf_header_version(snap), 1);
}

TEST(snapshot_check_accepts_what_write_produced) {
    static uint8_t snap[SNAP_TOTAL];
    rbf_params p;
    memset(&p, 0xEE, sizeof p);
    snap_make(snap);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &p), RBF_OK);
    CHECK_EQ(p.kind, RBF_KIND_CLASSIC);
    CHECK_EQ(p.k_or_s, 7);
    CHECK_EQ(p.grid, 213);
    CHECK_EQ(p.seed, 5);
    CHECK_EQ(p.capacity, 1000);
    CHECK_EQ(p.units, 9664);
    CHECK_EQ(p.payload_bytes, SNAP_PAYLOAD);
}

TEST(snapshot_check_rejects_wrong_lengths) {
    static uint8_t snap[SNAP_TOTAL + 8];
    rbf_params p;
    memset(&p, 0xEE, sizeof p);
    snap_make(snap);
    CHECK_EQ(rbf_snapshot_check(snap, 0, &p), RBF_E_SHORT);
    CHECK_EQ(rbf_snapshot_check(snap, 127, &p), RBF_E_SHORT);
    CHECK_EQ(rbf_snapshot_check(snap, 128, &p), RBF_E_LENGTH);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL - 8, &p), RBF_E_LENGTH);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL - 1, &p), RBF_E_LENGTH);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL + 1, &p), RBF_E_LENGTH);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL + 8, &p), RBF_E_LENGTH);
    CHECK_EQ(p.kind, 0xEE); /* nothing above touched the output */
    CHECK_EQ(p.payload_bytes, UINT64_C(0xEEEEEEEEEEEEEEEE));
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &p), RBF_OK);
}

TEST(snapshot_check_rejects_every_bit_flip_after_the_header) {
    static uint8_t snap[SNAP_TOTAL];
    rbf_params p;
    unsigned flips = 0, rejected = 0;
    snap_make(snap);
    for (unsigned bit = RBF_HEADER_BYTES * 8; bit < SNAP_TOTAL * 8; bit++) {
        snap[bit / 8] ^= (uint8_t)(1u << (bit % 8));
        flips++;
        rejected += rbf_snapshot_check(snap, SNAP_TOTAL, &p) == RBF_E_PAYLOAD;
        snap[bit / 8] ^= (uint8_t)(1u << (bit % 8));
    }
    CHECK_EQ(flips, (SNAP_PAYLOAD + 8) * 8);
    CHECK_EQ(rejected, flips);
}

TEST(snapshot_check_reports_header_problems_before_anything_else) {
    static uint8_t snap[SNAP_TOTAL];
    rbf_params p;
    snap_make(snap);
    snap[0] ^= 1;
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &p), RBF_E_MAGIC);
    CHECK_EQ(rbf_snapshot_check(snap, 128, &p), RBF_E_MAGIC); /* before the length */
    snap[0] ^= 1;
    snap[30] ^= 1;
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &p), RBF_E_CHECKSUM);
    snap[30] ^= 1;
    snap[8] = 2; /* a newer format, correctly sealed */
    reseal(snap);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &p), RBF_E_VERSION);
    CHECK_EQ(rbf_header_version(snap), 2);
    snap[9] = 3;
    CHECK_EQ(rbf_header_version(snap), 0x0302);
    snap[8] = 1;
    snap[9] = 0;
    snap[13] = 9; /* k that does not belong to the grid index */
    reseal(snap);
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &p), RBF_E_FIELD);
}

TEST(snapshot_check_refuses_a_live_file_image) {
    static uint8_t snap[SNAP_TOTAL];
    rbf_params p, q;
    memset(&q, 0xEE, sizeof q);
    snap_make(snap);
    snap_params(&p);
    rbf_header_encode(&p, RBF_FILE_LIVE, snap); /* same bytes, but marked as a live file */
    CHECK_EQ(rbf_snapshot_check(snap, SNAP_TOTAL, &q), RBF_E_FILETYPE);
    CHECK_EQ(rbf_snapshot_check(snap, 128, &q), RBF_E_FILETYPE); /* before the length */
    CHECK_EQ(q.kind, 0xEE);
}

static void run_snapshot_tests(void) {
    RUN(snapshot_bytes_counts_header_payload_and_trailer);
    RUN(snapshot_write_lays_out_header_payload_and_checksum);
    RUN(snapshot_check_accepts_what_write_produced);
    RUN(snapshot_check_rejects_wrong_lengths);
    RUN(snapshot_check_rejects_every_bit_flip_after_the_header);
    RUN(snapshot_check_reports_header_problems_before_anything_else);
    RUN(snapshot_check_refuses_a_live_file_image);
}
