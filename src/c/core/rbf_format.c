/* The 128-byte header (SPEC 4), little-endian:
 *
 *   0  magic "RDMNBLM\0"      16  seed u64            48  reserved, zero
 *   8  format version u16     24  capacity u64       120  XXH3-64 of bytes 0..119
 *  10  kind u8                32  units u64
 *  11  scheme u8              40  payload bytes u64
 *  12  file type u8
 *  13  k or s u8
 *  14  grid index u16
 *
 * Every later format version keeps the magic, the version field and the checksum where
 * they are, so a reader can tell "a newer format" from "a damaged file". */
#define RBF_SCHEME 1
#define RBF_HEADER_SUM_AT 120

#ifdef RBF_TESTING
/* A test rewrites the caller's header right after the decoder has taken its copy: the result
 * must not change. NULL in every other run. */
static void (*rbf_test_after_header_copy)(const uint8_t *data);
#define RBF_TEST_AFTER_HEADER_COPY(data) \
    do {                                 \
        if (rbf_test_after_header_copy != NULL) rbf_test_after_header_copy(data); \
    } while (0)
#else
#define RBF_TEST_AFTER_HEADER_COPY(data) ((void)0)
#endif

static const uint8_t rbf_magic[8] = {'R', 'D', 'M', 'N', 'B', 'L', 'M', 0};

/* Little-endian hosts only (rbf_core.h refuses the rest): an integer's bytes in memory
 * are its bytes in the file. */
static void rbf_put16(uint8_t *out, uint16_t v) { memcpy(out, &v, sizeof v); }
static void rbf_put64(uint8_t *out, uint64_t v) { memcpy(out, &v, sizeof v); }

static uint16_t rbf_get16(const uint8_t *in) {
    uint16_t v;
    memcpy(&v, in, sizeof v);
    return v;
}

static uint64_t rbf_get64(const uint8_t *in) {
    uint64_t v;
    memcpy(&v, in, sizeof v);
    return v;
}

RBF_INTERNAL void rbf_header_encode(const rbf_params *p, uint8_t file_type, uint8_t out[RBF_HEADER_BYTES]) {
    memset(out, 0, RBF_HEADER_BYTES);
    memcpy(out, rbf_magic, sizeof rbf_magic);
    rbf_put16(out + 8, RBF_FORMAT_VERSION);
    out[10] = p->kind;
    out[11] = RBF_SCHEME;
    out[12] = file_type;
    out[13] = p->k_or_s;
    rbf_put16(out + 14, p->grid);
    rbf_put64(out + 16, p->seed);
    rbf_put64(out + 24, p->capacity);
    rbf_put64(out + 32, p->units);
    rbf_put64(out + 40, p->payload_bytes);
    rbf_put64(out + RBF_HEADER_SUM_AT, rbf_checksum64(out, RBF_HEADER_SUM_AT));
}

/* The checks, on a header that nobody else can be changing: the caller's own copy. */
static rbf_status rbf_header_decode_own(const uint8_t in[RBF_HEADER_BYTES], rbf_params *p, uint8_t *file_type) {
    if (memcmp(in, rbf_magic, sizeof rbf_magic) != 0) return RBF_E_MAGIC;
    if (rbf_get64(in + RBF_HEADER_SUM_AT) != rbf_checksum64(in, RBF_HEADER_SUM_AT)) return RBF_E_CHECKSUM;
    if (rbf_get16(in + 8) != RBF_FORMAT_VERSION) return RBF_E_VERSION;

    /* The checksum only says the bytes are the ones that were written. Everything below
     * is recomputed from (kind, capacity, grid) and must agree, so a sealed header with
     * invented sizes is rejected before anyone allocates from it. */
    uint8_t type = in[12];
    unsigned grid = rbf_get16(in + 14);
    uint64_t capacity = rbf_get64(in + 24);
    if (in[11] != RBF_SCHEME) return RBF_E_FIELD;
    if (type != RBF_FILE_SNAPSHOT && type != RBF_FILE_LIVE) return RBF_E_FIELD;
    if (grid < RBF_GRID_MIN || grid > RBF_GRID_USER_MAX) return RBF_E_FIELD;
    if (capacity < 1 || capacity > RBF_CAPACITY_MAX) return RBF_E_FIELD;
    for (int i = 48; i < RBF_HEADER_SUM_AT; i++) {
        if (in[i] != 0) return RBF_E_FIELD;
    }
    /* k-or-s and units are recomputed for every kind but Scalable, which is told them here. */
    const uint8_t k_or_s = in[13];
    const uint64_t units = rbf_get64(in + 32);
    rbf_params want = {.kind = in[10], .k_or_s = k_or_s, .grid = (uint16_t)grid, .seed = rbf_get64(in + 16),
                       .capacity = capacity, .units = units};
    if (!rbf_params_derive(&want)) return RBF_E_FIELD;
    if (want.kind == RBF_KIND_SCALABLE && type != RBF_FILE_SNAPSHOT) return RBF_E_FIELD; /* never a live file */
    if (k_or_s != want.k_or_s) return RBF_E_FIELD;
    if (units != want.units || rbf_get64(in + 40) != want.payload_bytes) return RBF_E_FIELD;

    *p = want;
    *file_type = type;
    return RBF_OK;
}

/* The header may sit in a buffer its owner is rewriting (a bytearray another thread holds). It
 * is copied once and everything is decided on the copy: no field is read from `in` twice, so a
 * length that passed the checks cannot change afterwards (REQ-SYS-007 of the lake kernel). */
RBF_INTERNAL rbf_status rbf_header_decode(const uint8_t in[RBF_HEADER_BYTES], rbf_params *p, uint8_t *file_type) {
    uint8_t own[RBF_HEADER_BYTES];
    memcpy(own, in, sizeof own);
    return rbf_header_decode_own(own, p, file_type);
}

RBF_INTERNAL unsigned rbf_header_version(const uint8_t in[RBF_HEADER_BYTES]) { return rbf_get16(in + 8); }

RBF_INTERNAL uint64_t rbf_snapshot_bytes(const rbf_params *p) {
    return RBF_HEADER_BYTES + p->payload_bytes + RBF_TRAILER_BYTES;
}

/* The header before and the checksum behind a payload that is already in its place in `out`. */
static void rbf_snapshot_seal(const rbf_params *p, uint8_t *out) {
    uint8_t *body = out + RBF_HEADER_BYTES;
    rbf_header_encode(p, RBF_FILE_SNAPSHOT, out);
    rbf_put64(body + p->payload_bytes, rbf_checksum64(body, (size_t)p->payload_bytes));
}

RBF_INTERNAL void rbf_snapshot_write(const rbf_params *p, const void *payload, uint8_t *out) {
    memcpy(out + RBF_HEADER_BYTES, payload, (size_t)p->payload_bytes);
    rbf_snapshot_seal(p, out);
}

RBF_INTERNAL void rbf_snapshot_write_shared(const rbf_params *p, const uint64_t *words, uint8_t *out) {
    rbf_words_copy(out + RBF_HEADER_BYTES, words, (size_t)(p->payload_bytes / 8));
    rbf_snapshot_seal(p, out);
}

RBF_INTERNAL rbf_status rbf_snapshot_check_seen(const uint8_t *data, size_t len, rbf_params *p, unsigned *version) {
    rbf_params decoded;
    uint8_t file_type;
    uint8_t own[RBF_HEADER_BYTES];
    *version = 0;
    if (len < RBF_HEADER_BYTES) return RBF_E_SHORT;
    memcpy(own, data, sizeof own); /* the one read of the header: see rbf_header_decode */
    RBF_TEST_AFTER_HEADER_COPY(data);
    *version = rbf_get16(own + 8);
    rbf_status status = rbf_header_decode_own(own, &decoded, &file_type);
    if (status != RBF_OK) return status;
    if (file_type != RBF_FILE_SNAPSHOT) return RBF_E_FILETYPE;
    /* The header's sizes were recomputed from its own capacity and rate, so this
     * comparison cannot be steered by a forged length field. */
    if (len != rbf_snapshot_bytes(&decoded)) return RBF_E_LENGTH;
    const uint8_t *body = data + RBF_HEADER_BYTES;
    if (rbf_get64(body + decoded.payload_bytes) != rbf_checksum64(body, (size_t)decoded.payload_bytes)) {
        return RBF_E_PAYLOAD;
    }
    *p = decoded;
    return RBF_OK;
}

RBF_INTERNAL rbf_status rbf_snapshot_check(const uint8_t *data, size_t len, rbf_params *p) {
    unsigned version;
    return rbf_snapshot_check_seen(data, len, p, &version);
}
