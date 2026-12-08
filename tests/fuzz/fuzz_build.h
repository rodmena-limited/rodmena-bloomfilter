/* What the fuzz targets share: the oracle macro, the keys every accepted filter is asked about,
 * exact-size copies, and the builders that turn an input into an image - one with its checksums
 * put right (RBF_FUZZ_SEALED, RBF_FUZZ_FIELDS) or one made from a recipe (RBF_FUZZ_FIELDS).
 * Included after core/core_unity.c by fuzz_decode.c and fuzz_view.c. */
#ifndef RBF_FUZZ_BUILD_H
#define RBF_FUZZ_BUILD_H

#define FZ_REQUIRE(c)                                                         \
    do {                                                                      \
        if (!(c)) {                                                           \
            fprintf(stderr, "ORACLE %s:%d: %s\n", __FILE__, __LINE__, #c);    \
            abort();                                                          \
        }                                                                     \
    } while (0)

#define FZ_KEYS 24

/* Key hashes that do not depend on the input: any accepted filter is asked about the same keys. */
static void fz_pairs(rbf_pair *out) {
    uint64_t x = UINT64_C(0x9E3779B97F4A7C15);
    for (int i = 0; i < FZ_KEYS; i++) {
        x ^= x << 13U;
        x ^= x >> 7U;
        x ^= x << 17U;
        out[i].h1 = x;
        out[i].h2 = x * UINT64_C(0xBF58476D1CE4E5B9) + (uint64_t)i;
    }
}

#ifndef RBF_FUZZ_SEEDS

static const uint8_t fz_kinds[4] = {RBF_KIND_CLASSIC, RBF_KIND_BLOCKED, RBF_KIND_COUNTING, RBF_KIND_SCALABLE};
#define FZ_PLAIN_KINDS 3 /* the kinds that are one filter with one payload */

/* An exact-size copy: one byte read or written past it is a sanitizer report. */
static uint8_t *fz_copy(const uint8_t *data, size_t size) {
    uint8_t *copy = malloc(size != 0 ? size : 1);
    FZ_REQUIRE(copy != NULL);
    if (size != 0) memcpy(copy, data, size);
    return copy;
}

#if defined(RBF_FUZZ_SEALED) || defined(RBF_FUZZ_FIELDS)
static void fz_seal(uint8_t *image, size_t size, int trailer) {
    if (size < RBF_HEADER_BYTES) return;
    memcpy(image, rbf_magic, sizeof rbf_magic);
    rbf_put64(image + RBF_HEADER_SUM_AT, rbf_checksum64(image, RBF_HEADER_SUM_AT));
    if (trailer && size >= RBF_HEADER_BYTES + RBF_TRAILER_BYTES) {
        size_t payload = size - RBF_HEADER_BYTES - RBF_TRAILER_BYTES;
        rbf_put64(image + size - RBF_TRAILER_BYTES, rbf_checksum64(image + RBF_HEADER_BYTES, payload));
    }
}
#endif

#ifdef RBF_FUZZ_FIELDS
/* The input is a recipe, not an image. Byte 0 picks kind, file type and whether the sizes follow
 * the edits; bytes 1-4 a rate and a capacity (always valid ones); byte 5 how many header fields
 * to edit, each edit being a field, a way to make a value, and the value: literal, or one of the
 * values where a range check can be off by one. What is left fills the payload. The header is
 * then sealed. Random bytes almost never put 31 into a two-byte field at offset 14; this does. */
#define FZ_RECIPE 6
#define FZ_EDIT 10
#define FZ_PAYLOAD_MAX ((uint64_t)1 << 16)
static const uint64_t fz_edges[] = {0,    1,    2,     3,     4,     30,    31,   32,   33,   127,  128,  129,
                                    959,  960,  961,   1359,  1360,  1361,  65535, (UINT64_C(1) << 40) - 1,
                                    UINT64_C(1) << 40, (UINT64_C(1) << 40) + 1, UINT64_C(1) << 63, UINT64_MAX};
static const struct {
    uint8_t at, width;
} fz_fields[] = {{8, 2},  {10, 1}, {11, 1}, {12, 1}, {13, 1}, {14, 2},
                 {16, 8}, {24, 8}, {32, 8}, {40, 8}, {48, 1}, {119, 1}};

/* A recipe for a Scalable filter: a small one is made and filled, then up to three bytes of its
 * snapshot's payload are overwritten (the counts in front of the stages are where that matters:
 * they lie outside the stages' own checksums) and the outer checksum is put right. */
static uint8_t *fz_build_scalable(const uint8_t *recipe, const uint8_t *rest, size_t left, size_t *image_size) {
    rbf_scalable s;
    rbf_pair pairs[FZ_KEYS];
    rbf_status why = RBF_OK;
    int blocked = recipe[0] & 1;
    unsigned low = blocked ? RBF_BLOCKED_GRID_MIN : RBF_GRID_MIN;
    double fpr = rbf_grid_fpr(low + rbf_get16(recipe + 1) % (RBF_GRID_USER_MAX - low + 1));
    FZ_REQUIRE(rbf_scalable_init(&s, blocked ? RBF_KIND_BLOCKED : RBF_KIND_CLASSIC, 1 + recipe[3] % 6, fpr, recipe[4]) == RBF_OK);
    fz_pairs(pairs);
    for (int i = 0; i < recipe[5] % (FZ_KEYS + 1); i++) (void)rbf_scalable_add(&s, pairs[i], &why);
    *image_size = (size_t)rbf_snapshot_bytes(&s.params);
    uint8_t *image = malloc(*image_size);
    FZ_REQUIRE(image != NULL);
    FZ_REQUIRE(rbf_scalable_write(&s, image, *image_size));
    rbf_scalable_free(&s);
    size_t payload = *image_size - RBF_HEADER_BYTES - RBF_TRAILER_BYTES;
    for (int edit = 0; edit < 3 && left >= 4; edit++, rest += 4, left -= 4) {
        if (rest[0] & 1) image[RBF_HEADER_BYTES + (rbf_get16(rest + 1) % payload)] = rest[3];
    }
    fz_seal(image, *image_size, 1);
    return image;
}

static uint8_t *fz_build(const uint8_t *data, size_t size, size_t *image_size) {
    uint8_t recipe[FZ_RECIPE] = {0}, header[RBF_HEADER_BYTES];
    memcpy(recipe, data, size < FZ_RECIPE ? size : FZ_RECIPE);
    const uint8_t *rest = size > FZ_RECIPE ? data + FZ_RECIPE : NULL;
    size_t left = size > FZ_RECIPE ? size - FZ_RECIPE : 0;
    if ((recipe[0] >> 3) % 4 == 3) return fz_build_scalable(recipe, rest, left, image_size);
    uint8_t kind = fz_kinds[(recipe[0] >> 3) % FZ_PLAIN_KINDS];
    int blocked = kind == RBF_KIND_BLOCKED, live = (recipe[0] >> 1) & 1, keep_sizes = (recipe[0] >> 2) & 1;
    unsigned low = blocked ? RBF_BLOCKED_GRID_MIN : RBF_GRID_MIN;
    rbf_params p = {.kind = kind,
                    .grid = (uint16_t)(low + rbf_get16(recipe + 1) % (RBF_GRID_USER_MAX - low + 1)),
                    .seed = recipe[0],
                    .capacity = 1 + rbf_get16(recipe + 3) % 3000};
    FZ_REQUIRE(rbf_params_derive(&p));
    rbf_header_encode(&p, live ? RBF_FILE_LIVE : RBF_FILE_SNAPSHOT, header);
    for (unsigned edit = recipe[5] % 4; edit > 0 && left >= FZ_EDIT; edit--, rest += FZ_EDIT, left -= FZ_EDIT) {
        unsigned field = rest[0] % (sizeof fz_fields / sizeof fz_fields[0]);
        uint64_t value = rbf_get64(rest + 2);
        if (rest[1] & 1) value = fz_edges[value % (sizeof fz_edges / sizeof fz_edges[0])] + (value >> 32) % 5 - 2;
        memcpy(header + fz_fields[field].at, &value, fz_fields[field].width);
    }
    uint64_t payload = p.payload_bytes;
    rbf_params edited = {.kind = header[10], .grid = rbf_get16(header + 14), .capacity = rbf_get64(header + 24)};
    if (!keep_sizes && edited.grid >= RBF_GRID_MIN && edited.grid <= RBF_GRID_USER_MAX && edited.capacity >= 1 &&
        edited.capacity <= RBF_CAPACITY_MAX && rbf_params_derive(&edited)) {
        header[13] = edited.k_or_s; /* the sizes that go with the edited kind, rate and capacity */
        rbf_put64(header + 32, edited.units);
        rbf_put64(header + 40, edited.payload_bytes);
        payload = edited.payload_bytes;
    }
    if (payload > FZ_PAYLOAD_MAX) payload = 8; /* a header that declares more than the file holds */
    *image_size = RBF_HEADER_BYTES + (size_t)payload + (live ? 0 : RBF_TRAILER_BYTES);
    uint8_t *image = calloc(1, *image_size);
    FZ_REQUIRE(image != NULL);
    memcpy(image, header, sizeof header);
    for (size_t i = 0; i < payload && left > 0; i++) image[RBF_HEADER_BYTES + i] = rest[i % left];
    fz_seal(image, *image_size, !live);
    return image;
}
#endif

/* What a valid header may say, from SPEC 4 and 3.4 - not from the decoder's own tables. */
static void fz_params_are_sane(const rbf_params *p) {
    FZ_REQUIRE(p->kind >= RBF_KIND_CLASSIC && p->kind <= RBF_KIND_SCALABLE);
    FZ_REQUIRE(p->capacity >= 1 && p->capacity <= (UINT64_C(1) << 40));
    FZ_REQUIRE(p->grid >= 32 && p->grid <= 960);
    FZ_REQUIRE(p->payload_bytes >= 8 && p->payload_bytes % 8 == 0);
    if (p->kind == RBF_KIND_SCALABLE) { /* units: stages; k_or_s: their kind; each stage is 8 + 128 + bits + 8 bytes */
        FZ_REQUIRE(p->units >= 1 && p->units <= 40 && (p->k_or_s == RBF_KIND_CLASSIC || p->k_or_s == RBF_KIND_BLOCKED));
        FZ_REQUIRE(p->payload_bytes >= p->units * 152 && (p->capacity << (p->units - 1)) <= (UINT64_C(1) << 40));
        return;
    }
    if (p->kind == RBF_KIND_CLASSIC) {
        FZ_REQUIRE(p->units == p->payload_bytes * 8 && p->k_or_s >= 1 && p->k_or_s <= 30);
        FZ_REQUIRE(p->units >= p->capacity); /* never less than a bit per key */
    } else if (p->kind == RBF_KIND_COUNTING) {
        FZ_REQUIRE(p->units == p->payload_bytes * 2 && p->k_or_s >= 1 && p->k_or_s <= 30); /* four bits a counter */
        FZ_REQUIRE(p->units >= p->capacity);
    } else {
        FZ_REQUIRE(p->units * 64 == p->payload_bytes && p->k_or_s >= 1 && p->k_or_s <= 3 && p->grid >= 128);
    }
}

#endif /* not RBF_FUZZ_SEEDS */
#endif
