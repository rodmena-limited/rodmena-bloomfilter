/* libFuzzer target for every decoder that reads bytes it did not write (H7): the in-memory
 * snapshot check, the snapshot file reader, and live-file open, read-only and writable.
 *
 * Three builds of this one file. "raw" hands the input over as it is. "sealed"
 * (-DRBF_FUZZ_SEALED) first puts the magic and both checksums right, so that a mutated field
 * reaches the code behind the checksums instead of failing at them every time. "fields"
 * (-DRBF_FUZZ_FIELDS) reads the input as a recipe for a header (see fz_build): it reaches the
 * boundary values of each field, and valid filters of every rate, capacity and kind.
 * A fourth build (-DRBF_FUZZ_SEEDS) is not a fuzz target: it writes the seed corpus.
 *
 * No crash is the weakest thing asked. Each input also has to stand, restated here:
 *   H3  an accepted image is exactly what the encoder writes for the parameters decoded from it;
 *   H4  the file readers give the verdict the in-memory check gives;
 *   H5  no decoder asks the allocator for payload memory - whatever a header declares;
 *   H2  nothing stays open, locked or registered after an input, accepted or not.
 * Files live in a memfd named through /proc/self/fd: real descriptors, no disk. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE 1
#endif
#include "core/core_unity.c"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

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
static unsigned long fz_inputs, fz_snapshots, fz_lives, fz_scalables;
static int fz_file = -1;
static char fz_path[64];

static void fz_report(void) {
    fprintf(stderr, "fuzz: %lu inputs, %lu snapshots accepted, %lu live images accepted\n", fz_inputs,
            fz_snapshots, fz_lives);
    fprintf(stderr, "fuzz: %lu of the snapshots were Scalable filters whose stages were accepted\n", fz_scalables);
}

/* The number the next descriptor would get: it rises if anything was left open. Compared
 * within one input only: between inputs the sanitizer runtime may start its symbolizer and keep
 * the pipes to it. */
static int fz_next_fd(void) {
    int fd = open("/dev/null", O_RDONLY | O_CLOEXEC);
    FZ_REQUIRE(fd >= 0);
    close(fd);
    return fd;
}

static void fz_setup(void) {
    fz_file = memfd_create("rbf-fuzz", MFD_CLOEXEC);
    FZ_REQUIRE(fz_file >= 0);
    snprintf(fz_path, sizeof fz_path, "/proc/self/fd/%d", fz_file);
    atexit(fz_report);
}

static void fz_store(const uint8_t *image, size_t size) {
    FZ_REQUIRE(ftruncate(fz_file, 0) == 0);
    FZ_REQUIRE(size == 0 || pwrite(fz_file, image, size, 0) == (ssize_t)size);
}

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

/* Ask about keys, add them, ask again: every probe has to stay inside `words`. */
static void fz_use(const rbf_params *p, uint64_t *words) {
    rbf_pair pairs[FZ_KEYS];
    uint8_t found[FZ_KEYS];
    fz_pairs(pairs);
    size_t before = rbf_filter_contains_pairs(p, words, pairs, FZ_KEYS, found);
    size_t fresh = rbf_filter_add_pairs(p, words, pairs, FZ_KEYS, 0);
    FZ_REQUIRE(before <= FZ_KEYS && fresh <= FZ_KEYS - before);
    FZ_REQUIRE(rbf_filter_contains_pairs(p, words, pairs, FZ_KEYS, NULL) == FZ_KEYS);
    if (p->kind == RBF_KIND_COUNTING) { /* a key that was just added can always be taken out */
        for (int i = 0; i < FZ_KEYS; i++) FZ_REQUIRE(rbf_counting_remove(words, p->units, p->k_or_s, pairs[i]) == 1);
    }
}

/* A snapshot of kind 4 whose header and outer checksum are good: its stages are validated, and
 * if they pass, the filter is built, compared with the image, checked against G1 and G2 as
 * restated here, and grown. */
static void fz_check_scalable(const rbf_params *outer, const uint8_t *image, size_t size) {
    const uint8_t *payload = image + RBF_HEADER_BYTES;
    rbf_scalable s;
    rbf_pair pairs[FZ_KEYS];
    rbf_status inner = rbf_scalable_check(outer, payload), why = RBF_OK;
    FZ_REQUIRE(rbf_sys_calls(RBF_SYS_ALLOC) == 0 && rbf_sys_calls(RBF_SYS_SCRATCH) == 0);
    if (inner != RBF_OK) {
        FZ_REQUIRE(inner == RBF_E_FIELD || inner == RBF_E_PAYLOAD);
        return;
    }
    fz_scalables++;
    FZ_REQUIRE(rbf_scalable_load(&s, outer, payload) == RBF_OK);
    FZ_REQUIRE(s.count == outer->units);
    uint64_t inserted = 0, grown = 0;
    for (uint32_t i = 0; i < s.count; i++) {
        const rbf_stage *stage = &s.stages[i];
        FZ_REQUIRE(stage->params.kind == outer->k_or_s && stage->params.seed == outer->seed);
        FZ_REQUIRE(stage->params.capacity == outer->capacity << i);
        FZ_REQUIRE(stage->params.grid == outer->grid + 88 + 8 * i);
        FZ_REQUIRE(stage->inserted <= stage->params.capacity);
        FZ_REQUIRE(i + 1 == s.count || stage->inserted == stage->params.capacity); /* only the last has room */
        FZ_REQUIRE(i == 0 || stage->inserted >= 1);
        inserted += stage->inserted;
    }
    uint8_t *again = fz_copy(image, size);
    memset(again, 0x5A, size);
    FZ_REQUIRE(rbf_scalable_write(&s, again, size)); /* H3: one encoding */
    FZ_REQUIRE(memcmp(again, image, size) == 0);
    free(again);
    fz_pairs(pairs);
    for (int i = 0; i < FZ_KEYS; i++) {
        int one = rbf_scalable_add(&s, pairs[i], &why);
        FZ_REQUIRE(one == 0 || one == 1 || why == RBF_E_FULL);
        grown += one == 1;
        FZ_REQUIRE(one < 0 || rbf_scalable_contains(&s, pairs[i]));
    }
    for (uint32_t i = 0; i < s.count; i++) inserted -= s.stages[i].inserted;
    FZ_REQUIRE(inserted + grown == 0); /* the stages count exactly the keys that went in */
    rbf_scalable_free(&s);
    rbf_sys_reset_stats(); /* the stages were this harness's own doing, not a decoder's */
}

/* The in-memory check. Returns its verdict; *p is filled only on RBF_OK. */
static rbf_status fz_check_memory(const uint8_t *image, size_t size, rbf_params *p) {
    rbf_params untouched;
    memset(&untouched, 0xA5, sizeof untouched);
    memcpy(p, &untouched, sizeof *p);
    rbf_status status = rbf_snapshot_check(image, size, p);
    FZ_REQUIRE(rbf_sys_calls(RBF_SYS_ALLOC) == 0 && rbf_sys_calls(RBF_SYS_SCRATCH) == 0);
    if (status != RBF_OK) {
        FZ_REQUIRE(memcmp(p, &untouched, sizeof *p) == 0);
        return status;
    }
    fz_snapshots++;
    fz_params_are_sane(p);
    size_t payload = (size_t)p->payload_bytes;
    FZ_REQUIRE(size == RBF_HEADER_BYTES + payload + RBF_TRAILER_BYTES);
    uint8_t *again = fz_copy(image, size);
    memset(again, 0x5A, size);
    rbf_snapshot_write(p, image + RBF_HEADER_BYTES, again); /* H3: one encoding */
    FZ_REQUIRE(memcmp(again, image, size) == 0);
    free(again);
    if (p->kind == RBF_KIND_SCALABLE) {
        fz_check_scalable(p, image, size);
        return status;
    }
    uint64_t *words = (uint64_t *)(void *)fz_copy(image + RBF_HEADER_BYTES, payload);
    fz_use(p, words);
    free(words);
    return status;
}

/* The snapshot file reader, asked for one kind, against the verdict of the in-memory check. */
static void fz_check_snapshot_file(const uint8_t *image, size_t size, rbf_status memory, uint8_t kind) {
    rbf_snapshot_file s;
    rbf_params header;
    uint8_t type = 0;
    rbf_status want = memory;
    if ((memory == RBF_OK || memory == RBF_E_PAYLOAD) && rbf_header_decode(image, &header, &type) == RBF_OK &&
        header.kind != kind) {
        want = RBF_E_KIND; /* the reader looks at the kind before it reads the payload */
    }
    rbf_status status = rbf_snapshot_open(&s, fz_path, kind);
    FZ_REQUIRE(status == want);
    if (status == RBF_E_VERSION) FZ_REQUIRE(s.version_seen == rbf_get16(image + 8));
    if (status != RBF_OK) {
        FZ_REQUIRE(s.fd == -1);
        return;
    }
    size_t payload = (size_t)s.params.payload_bytes;
    FZ_REQUIRE(size == RBF_HEADER_BYTES + payload + RBF_TRAILER_BYTES);
    uint64_t *words = (uint64_t *)(void *)fz_copy(image, payload); /* any bytes: the read replaces them */
    FZ_REQUIRE(rbf_snapshot_read(&s, words) == RBF_OK);
    FZ_REQUIRE(memcmp(words, image + RBF_HEADER_BYTES, payload) == 0);
    free(words);
    rbf_snapshot_close(&s);
    FZ_REQUIRE(s.fd == -1);
}

/* What live-file open must answer, from the image alone. */
static rbf_status fz_live_verdict(const uint8_t *image, size_t size, uint8_t kind, rbf_params *header) {
    uint8_t type = 0;
    if (size < RBF_HEADER_BYTES) return RBF_E_SHORT;
    rbf_status status = rbf_header_decode(image, header, &type);
    if (status != RBF_OK) return status;
    if (type != RBF_FILE_LIVE) return RBF_E_FILETYPE;
    if (size != RBF_HEADER_BYTES + header->payload_bytes) return RBF_E_LENGTH;
    return header->kind == kind ? RBF_OK : RBF_E_KIND;
}

static void fz_check_live_file(const uint8_t *image, size_t size, uint8_t kind, int readonly) {
    rbf_file f;
    rbf_params header, found;
    uint8_t canonical[RBF_HEADER_BYTES];
    rbf_status want = fz_live_verdict(image, size, kind, &header);
    rbf_status status = rbf_file_open(&f, fz_path, readonly, readonly ? RBF_LOCK_NONE : RBF_LOCK_EXCLUSIVE, kind, &found);
    FZ_REQUIRE(status == want);
    if (status != RBF_OK) {
        FZ_REQUIRE(f.fd == -1 && f.base == NULL && !f.registered);
        return;
    }
    fz_lives++;
    fz_params_are_sane(&found);
    FZ_REQUIRE(f.file_bytes == size && rbf_storage_registered() == 1);
    rbf_header_encode(&found, RBF_FILE_LIVE, canonical); /* H3: the header create would write */
    FZ_REQUIRE(memcmp(canonical, image, RBF_HEADER_BYTES) == 0);
    FZ_REQUIRE(memcmp(f.base, image, size) == 0); /* the whole mapping can be read and is the file */
    if (!readonly) {
        /* The same keys added through the mapping and to a copy on the heap leave the same bits. */
        size_t payload = size - RBF_HEADER_BYTES;
        uint64_t *heap = (uint64_t *)(void *)fz_copy(image + RBF_HEADER_BYTES, payload);
        uint8_t *back = fz_copy(image, size);
        fz_use(&found, heap);
        fz_use(&found, rbf_file_words(&f));
        FZ_REQUIRE(rbf_file_close(&f) == 0);
        FZ_REQUIRE(pread(fz_file, back, size, 0) == (ssize_t)size);
        FZ_REQUIRE(memcmp(back, image, RBF_HEADER_BYTES) == 0);
        FZ_REQUIRE(memcmp(back + RBF_HEADER_BYTES, heap, payload) == 0);
        free(back);
        free(heap);
    }
    rbf_file_release(&f);
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (fz_file < 0) fz_setup();
    fz_inputs++;
    int free_fd = fz_next_fd();
#ifdef RBF_FUZZ_FIELDS
    uint8_t *image = fz_build(data, size, &size);
#else
    uint8_t *image = fz_copy(data, size);
#endif
#ifdef RBF_FUZZ_SEALED
    fz_seal(image, size, 1);
#endif
    rbf_params p;
    rbf_sys_reset_stats();
    rbf_status memory = fz_check_memory(image, size, &p);
    for (size_t k = 0; k < sizeof fz_kinds; k++) {
        fz_store(image, size);
        fz_check_snapshot_file(image, size, memory, fz_kinds[k]);
        fz_check_live_file(image, size, fz_kinds[k], 1);
        fz_check_live_file(image, size, fz_kinds[k], 0);
    }
    /* H5: the harness itself uses malloc; the allocator of filters was never asked, and the
     * readers took at most their one fixed buffer per snapshot they went through. */
    FZ_REQUIRE(rbf_sys_max_alloc() == 0 && rbf_sys_calls(RBF_SYS_ALLOC) == 0);
    FZ_REQUIRE(rbf_sys_calls(RBF_SYS_SCRATCH) <= 1);
    FZ_REQUIRE(rbf_storage_registered() == 0); /* H2 */
    FZ_REQUIRE(fz_next_fd() == free_fd);
    free(image);
    return 0;
}

#else /* RBF_FUZZ_SEEDS: write the seed corpus into the directory named on the command line */

static void fz_write(const char *dir, const char *name, const uint8_t *data, size_t size) {
    char path[512];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *out = fopen(path, "wb");
    if (out == NULL || fwrite(data, 1, size, out) != size || fclose(out) != 0) {
        perror(path);
        exit(1);
    }
}

int main(int argc, char **argv) {
    static const struct {
        uint8_t kind;
        uint64_t capacity;
        double fpr;
    } shapes[] = {{RBF_KIND_CLASSIC, 1, 0.5},      {RBF_KIND_CLASSIC, 60, 0.03}, {RBF_KIND_CLASSIC, 200, 0.01},
                  {RBF_KIND_CLASSIC, 40, 1e-6},    {RBF_KIND_BLOCKED, 1, 0.0625}, {RBF_KIND_BLOCKED, 60, 0.03},
                  {RBF_KIND_BLOCKED, 150, 0.001},  {RBF_KIND_COUNTING, 1, 0.5},   {RBF_KIND_COUNTING, 40, 0.01}};
    if (argc != 2) return 2;
    rbf_pair pairs[FZ_KEYS];
    char name[64];
    fz_pairs(pairs);
    for (size_t i = 0; i < sizeof shapes / sizeof shapes[0]; i++) {
        rbf_params p;
        if (rbf_params_init(&p, shapes[i].kind, shapes[i].capacity, shapes[i].fpr, 7 * i) != RBF_OK) return 3;
        size_t payload = (size_t)p.payload_bytes;
        uint64_t *words = calloc(1, payload);
        uint8_t *image = malloc(RBF_HEADER_BYTES + payload + RBF_TRAILER_BYTES);
        if (words == NULL || image == NULL) return 3;
        rbf_filter_add_pairs(&p, words, pairs, FZ_KEYS / 2, 0);
        rbf_snapshot_write(&p, words, image);
        snprintf(name, sizeof name, "snapshot-%zu", i);
        fz_write(argv[1], name, image, RBF_HEADER_BYTES + payload + RBF_TRAILER_BYTES);
        rbf_header_encode(&p, RBF_FILE_LIVE, image);
        snprintf(name, sizeof name, "live-%zu", i);
        fz_write(argv[1], name, image, RBF_HEADER_BYTES + payload);
        free(image);
        free(words);
    }
    /* Scalable filters of both stage kinds, several stages each, and an empty one. */
    static const struct {
        uint8_t kind;
        uint64_t initial;
        int keys;
    } rows[] = {{RBF_KIND_CLASSIC, 3, FZ_KEYS}, {RBF_KIND_BLOCKED, 2, FZ_KEYS / 2}, {RBF_KIND_CLASSIC, 5, 0}};
    for (size_t i = 0; i < sizeof rows / sizeof rows[0]; i++) {
        rbf_scalable s;
        rbf_status why = RBF_OK;
        if (rbf_scalable_init(&s, rows[i].kind, rows[i].initial, 0.03, 11 * i) != RBF_OK) return 3;
        for (int k = 0; k < rows[i].keys; k++) (void)rbf_scalable_add(&s, pairs[k], &why);
        size_t bytes = (size_t)rbf_snapshot_bytes(&s.params);
        uint8_t *image = malloc(bytes);
        if (image == NULL) return 3;
        if (!rbf_scalable_write(&s, image, bytes)) return 3;
        snprintf(name, sizeof name, "scalable-%zu", i);
        fz_write(argv[1], name, image, bytes);
        free(image);
        rbf_scalable_free(&s);
    }
    /* A sealed header that declares the largest filter there is, with nothing behind it. */
    rbf_params huge;
    uint8_t header[RBF_HEADER_BYTES + RBF_TRAILER_BYTES] = {0};
    if (rbf_params_init(&huge, RBF_KIND_CLASSIC, RBF_CAPACITY_MAX, 1e-9, 1) != RBF_OK) return 3;
    rbf_header_encode(&huge, RBF_FILE_SNAPSHOT, header);
    fz_write(argv[1], "declares-terabytes", header, sizeof header);
    fz_write(argv[1], "empty", header, 0);
    return 0;
}

#endif
