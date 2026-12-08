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

#include "fuzz_build.h"

#ifndef RBF_FUZZ_SEEDS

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
