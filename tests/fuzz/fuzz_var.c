/* libFuzzer target for the offsets of add_var / contains_var / count_var (SPEC 17 L15, L16):
 * rbf_var_open and rbf_var_hash in core/rbf_var.c.
 *
 * The input: byte 0 has the offset width (bit 0: 8 bytes, else 4), where the offsets lie in their
 * heap block (bits 1-3: 0 to 7 bytes after its start) and how they are written (bit 4: as they
 * come, else one byte per offset that says how far it is from the one before). Byte 1 is the
 * number of offsets, byte 2 the number of offsets to change after the check, and the bytes after
 * the offsets are the keys. Offsets and keys each end where their heap block ends, so a read past
 * either is a sanitizer report. Each input has to stand:
 *
 *   a set of offsets is accepted exactly when a second reading of the rules here accepts it, and
 *   a refusal names the same fault at the same offset;
 *   the hashes of an accepted set, asked for in pieces, are those of the keys cut out by hand;
 *   after offsets have been overwritten, as another thread of the caller might, hashing either
 *   refuses or gives the hashes of the keys the offsets now describe - and reads inside the keys. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE 1
#endif
#include "core/core_unity.c"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define VZ_REQUIRE(c)                                                         \
    do {                                                                      \
        if (!(c)) {                                                           \
            fprintf(stderr, "ORACLE %s:%d: %s\n", __FILE__, __LINE__, #c);    \
            abort();                                                          \
        }                                                                     \
    } while (0)

#define VZ_OFFSETS_MAX 255
static unsigned long vz_inputs, vz_accepted, vz_changed_refused, vz_changed_hashed;

static void vz_report(void) {
    fprintf(stderr, "fuzz: %lu inputs, %lu sets of offsets accepted, %lu changed sets refused\n", vz_inputs, vz_accepted,
            vz_changed_refused);
    fprintf(stderr, "fuzz: %lu changed sets were hashed\n", vz_changed_hashed);
}

/* An exact-size block: one byte read past it is a sanitizer report. */
static uint8_t *vz_block(size_t size) {
    uint8_t *block = malloc(size != 0 ? size : 1);
    VZ_REQUIRE(block != NULL);
    return block;
}

/* Offset i, read a byte at a time: not the library's way of reading it. */
static uint64_t vz_offset(const uint8_t *offsets, unsigned width, size_t i) {
    uint64_t value = 0;
    for (unsigned b = 0; b < width; b++) value |= (uint64_t)offsets[(size_t)width * i + b] << (8 * b);
    return value;
}

/* The rules, read a second time: the fault of the first offset that breaks one, and where. */
static rbf_var_fault vz_verdict(const uint8_t *offsets, size_t count, unsigned width, size_t data_len, size_t *at) {
    *at = 0;
    if (count == 0) return RBF_VAR_EMPTY;
    for (size_t i = 0; i < count; i++) {
        uint64_t here = vz_offset(offsets, width, i);
        *at = i;
        if (i > 0 && here < vz_offset(offsets, width, i - 1)) return RBF_VAR_ORDER;
        if (here > data_len) return RBF_VAR_RANGE;
    }
    *at = 0;
    return RBF_VAR_OK;
}

/* Hash keys first .. first + n in pieces of 1, 2, 3 ... and compare with the keys cut out by hand. */
static void vz_hashes_are_right(const rbf_var *v, const uint8_t *offsets, const uint8_t *data, uint64_t seed) {
    rbf_pair got[VZ_OFFSETS_MAX];
    size_t done = 0, piece = 1;
    while (done < v->n) {
        size_t n = v->n - done < piece ? v->n - done : piece;
        VZ_REQUIRE(rbf_var_hash(v, done, n, seed, got + done) == RBF_OK);
        done += n;
        piece++;
    }
    for (size_t i = 0; i < v->n; i++) {
        uint64_t begin = vz_offset(offsets, v->width, i), end = vz_offset(offsets, v->width, i + 1);
        rbf_pair want = rbf_hash_key(data + begin, (size_t)(end - begin), seed, RBF_DOMAIN_BYTES);
        VZ_REQUIRE(got[i].h1 == want.h1 && got[i].h2 == want.h2);
    }
}

int LLVMFuzzerTestOneInput(const uint8_t *input, size_t size) {
    if (vz_inputs++ == 0) atexit(vz_report);
    if (size < 3) return 0;
    unsigned width = (input[0] & 1U) ? 8 : 4, shift = (input[0] >> 1U) & 7U, raw = (input[0] >> 4U) & 1U;
    size_t count = input[1], changes = input[2] & 7U;
    const uint8_t *rest = input + 3;
    size_t left = size - 3, each = raw ? width : 1;
    if (count * each > left) count = left / each;
    size_t data_len = left - count * each;
    const uint8_t *keys = rest + count * each;
    /* the last bytes of the input say what the changed offsets become; they are keys as well */
    uint8_t *block = vz_block(shift + count * width), *offsets = block + shift;
    uint8_t *data = vz_block(data_len);
    if (data_len != 0) memcpy(data, keys, data_len);
    uint64_t at_byte = 0;
    for (size_t i = 0; i < count; i++) {
        if (raw) {
            memcpy(offsets + i * width, rest + i * width, width);
        } else {
            /* 0..199: so many bytes on; 200..249: back; 250..255: far outside */
            unsigned step = rest[i];
            at_byte = step < 200 ? at_byte + step % 40 : step < 250 ? at_byte - (step - 199) : ~at_byte << (step - 250);
            uint64_t value = width == 4 ? (uint32_t)at_byte : at_byte;
            memcpy(offsets + i * width, &value, width);
        }
    }

    rbf_var v;
    size_t want_at = 0;
    rbf_var_fault want = vz_verdict(offsets, count, width, data_len, &want_at);
    rbf_status status = rbf_var_open(&v, offsets, count * width, width, data, data_len);
    VZ_REQUIRE((status == RBF_OK) == (want == RBF_VAR_OK));
    if (status != RBF_OK) {
        VZ_REQUIRE(status == RBF_E_OFFSETS && v.fault == want && v.at == want_at && v.n == 0);
        /* a length that is not whole is refused before anything is read */
        if (count > 0) {
            VZ_REQUIRE(rbf_var_open(&v, offsets, count * width - 1, width, data, data_len) == RBF_E_OFFSETS);
            VZ_REQUIRE(v.fault == RBF_VAR_LENGTH);
        }
    } else {
        vz_accepted++;
        VZ_REQUIRE(v.n == count - 1 && v.width == width);
        vz_hashes_are_right(&v, offsets, data, input[0]);
        /* Another thread of the caller rewrites offsets after the check. */
        for (size_t c = 0; c < changes && data_len >= 2 * (c + 1); c++) {
            size_t which = data[data_len - 1 - 2 * c] % count;
            unsigned how = data[data_len - 2 - 2 * c];
            uint64_t value = how < 128 ? how % (data_len + 2) : how < 192 ? (uint64_t)how << 24U : ~(uint64_t)how;
            memcpy(offsets + which * width, &value, width);
        }
        size_t ignored = 0;
        if (vz_verdict(offsets, count, width, data_len, &ignored) == RBF_VAR_OK) {
            vz_hashes_are_right(&v, offsets, data, input[0]);
            vz_changed_hashed += changes != 0;
        } else if (v.n == 0) {
            /* One offset, no key: nothing is hashed, so the offset is never followed and the call
             * has nothing to refuse. (Found by this harness, which first asked for a refusal.) */
            rbf_pair none;
            VZ_REQUIRE(rbf_var_hash(&v, 0, 0, input[0], &none) == RBF_OK);
        } else {
            rbf_pair got[VZ_OFFSETS_MAX];
            VZ_REQUIRE(rbf_var_hash(&v, 0, v.n, input[0], got) == RBF_E_OFFSETS);
            vz_changed_refused++;
        }
    }
    free(data);
    free(block);
    return 0;
}
