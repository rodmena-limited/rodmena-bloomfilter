/* libFuzzer target for the core of FilterView (SPEC 17 L4, L5, L16): rbf_view_open and the lookups
 * over a snapshot that lies in memory which is not the library's.
 *
 * Byte 0 of the input picks where the image lies; the rest is a recipe for an image (fuzz_build.h:
 * a header with edited fields, sealed, or a filled Scalable filter with edited stages). The image
 * is put at the end of a heap block, 0 to 7 bytes after its start: the view begins at every
 * alignment, and the byte after the image is not ours, so a lookup that reads on is a sanitizer
 * report. Each input has to stand:
 *
 *   the view is refused exactly when a copying loader refuses the image, with the same status;
 *   opening it asks the allocator for nothing and changes no byte;
 *   an accepted view answers every key as the filter built from a copy of the image answers;
 *   after the caller overwrites the whole image - header and stage headers included - with zeros,
 *   with ones and with the input, every lookup still reads inside the image, and answers "absent"
 *   for the zeros and "present" for the ones. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE 1
#endif
#define RBF_FUZZ_FIELDS 1
#include "core/core_unity.c"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fuzz_build.h"

#define FZ_ASKED (2 * FZ_KEYS)
static unsigned long fz_inputs, fz_views, fz_scalable_views;

static void fz_report(void) {
    fprintf(stderr, "fuzz: %lu inputs, %lu views accepted, %lu of them over Scalable snapshots\n", fz_inputs, fz_views,
            fz_scalable_views);
}

/* What a loader that copies says of the image, and whether it was the stages it refused. */
static rbf_status fz_copy_verdict(const uint8_t *image, size_t size, rbf_params *p, int *in_stages) {
    *in_stages = 0;
    rbf_status status = rbf_snapshot_check(image, size, p);
    if (status != RBF_OK || p->kind != RBF_KIND_SCALABLE) return status;
    *in_stages = 1;
    return rbf_scalable_check(p, image + RBF_HEADER_BYTES);
}

/* The fixed keys, and as many made from the input: the search can steer those. */
static void fz_asked(const uint8_t *data, size_t size, rbf_pair *pairs) {
    fz_pairs(pairs);
    for (size_t i = FZ_KEYS; i < FZ_ASKED; i++) {
        uint64_t x = UINT64_C(0xD6E8FEB86659FD93) * (i + 1);
        for (size_t j = 0; j < size; j++) x = (x ^ data[j]) * UINT64_C(0x100000001B3);
        pairs[i].h1 = x;
        pairs[i].h2 = (x >> 29) * UINT64_C(0xBF58476D1CE4E5B9) + i;
    }
}

/* The answers of a filter with memory of its own, loaded from the image. */
static void fz_owned_answers(const rbf_params *p, const uint8_t *image, const rbf_pair *pairs, uint8_t *out) {
    const uint8_t *payload = image + RBF_HEADER_BYTES;
    if (p->kind == RBF_KIND_SCALABLE) {
        rbf_scalable s;
        FZ_REQUIRE(rbf_scalable_load(&s, p, payload) == RBF_OK);
        for (size_t i = 0; i < FZ_ASKED; i++) out[i] = (uint8_t)rbf_scalable_contains(&s, pairs[i]);
        rbf_scalable_free(&s);
        return;
    }
    uint64_t *words = (uint64_t *)(void *)fz_copy(payload, (size_t)p->payload_bytes);
    (void)rbf_filter_contains_pairs(p, words, pairs, FZ_ASKED, out);
    free(words);
}

/* Every way of asking the view. Returns how many keys it reports; the batch call with flags, the
 * one without and the single lookups have to agree. */
static size_t fz_view_answers(const rbf_view *v, const rbf_pair *pairs, uint8_t *out) {
    size_t present = rbf_view_contains_pairs(v, pairs, FZ_ASKED, out), single = 0;
    FZ_REQUIRE(rbf_view_contains_pairs(v, pairs, FZ_ASKED, NULL) == present);
    for (size_t i = 0; i < FZ_ASKED; i++) {
        int hit = rbf_view_contains(v, pairs[i]);
        FZ_REQUIRE(hit == out[i]);
        single += (size_t)hit;
    }
    FZ_REQUIRE(single == present);
    return present;
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (fz_inputs++ == 0) atexit(fz_report);
    unsigned shift = size > 0 ? data[0] & 7U : 0;
    size_t image_size = 0;
    uint8_t *image = fz_build(size > 0 ? data + 1 : data, size > 0 ? size - 1 : 0, &image_size);
    uint8_t *block = malloc(shift + image_size);
    FZ_REQUIRE(block != NULL);
    uint8_t *placed = block + shift;
    memset(block, 0xA5, shift);
    memcpy(placed, image, image_size);

    rbf_params p;
    rbf_view v;
    unsigned version = 0;
    int want_stages, in_stages = 7;
    rbf_status want = fz_copy_verdict(image, image_size, &p, &want_stages);
    rbf_sys_reset_stats();
    rbf_status got = rbf_view_open(&v, placed, image_size, &version, &in_stages);
    FZ_REQUIRE(got == want && in_stages == want_stages);
    FZ_REQUIRE(rbf_sys_calls(RBF_SYS_ALLOC) == 0 && rbf_sys_calls(RBF_SYS_SCRATCH) == 0);
    FZ_REQUIRE(memcmp(placed, image, image_size) == 0);
    if (got != RBF_OK) {
        FZ_REQUIRE(v.payload == NULL && v.count == 0 && v.params.payload_bytes == 0);
    } else {
        rbf_pair pairs[FZ_ASKED];
        uint8_t owned[FZ_ASKED], seen[FZ_ASKED];
        fz_views++;
        fz_scalable_views += p.kind == RBF_KIND_SCALABLE;
        fz_params_are_sane(&v.params);
        FZ_REQUIRE(v.params.kind == p.kind && v.params.k_or_s == p.k_or_s && v.params.grid == p.grid);
        FZ_REQUIRE(v.params.seed == p.seed && v.params.capacity == p.capacity && v.params.units == p.units);
        FZ_REQUIRE(v.params.payload_bytes == p.payload_bytes && v.payload == placed + RBF_HEADER_BYTES);
        FZ_REQUIRE(v.count == (p.kind == RBF_KIND_SCALABLE ? p.units : 0));
        FZ_REQUIRE(rbf_view_bytes(&v) >= 8 && rbf_view_bytes(&v) <= image_size - RBF_HEADER_BYTES - RBF_TRAILER_BYTES);
        FZ_REQUIRE(rbf_view_capacity(&v) >= p.capacity && rbf_view_positions(&v) >= rbf_view_capacity(&v));
        fz_asked(data, size, pairs);
        fz_owned_answers(&p, image, pairs, owned);
        (void)fz_view_answers(&v, pairs, seen);
        FZ_REQUIRE(memcmp(seen, owned, sizeof owned) == 0);
        /* The caller rewrites its buffer under the view. */
        memset(placed, 0, image_size);
        FZ_REQUIRE(fz_view_answers(&v, pairs, seen) == 0);
        memset(placed, 0xFF, image_size);
        FZ_REQUIRE(fz_view_answers(&v, pairs, seen) == FZ_ASKED);
        for (size_t i = 0; i < image_size && size > 0; i++) placed[i] = data[i % size];
        (void)fz_view_answers(&v, pairs, seen);
    }
    free(block);
    free(image);
    return 0;
}
