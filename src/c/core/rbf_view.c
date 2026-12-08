/* A snapshot read where it lies (SPEC 17 L4-L6): the lookups of every kind over a snapshot image
 * in a buffer that is not ours, without copying its payload and whatever its alignment.
 *
 * The image is validated exactly as rbf_snapshot_check and rbf_scalable_check validate it for a
 * copy. Nothing that decides an address is read from the caller's bytes afterwards: the header
 * is decoded from a private copy (rbf_format.c), and every size and offset used by a lookup is
 * recomputed from that copy's capacity, rate and kind. A caller who rewrites the buffer while
 * a view exists changes answers; no lookup leaves the `len` bytes that were validated. */

/* The second instance of the lookups: words read with memcpy from a byte pointer. */
static inline uint64_t rbf_view_word(const uint8_t *bytes, uint64_t index) {
    uint64_t word;
    memcpy(&word, bytes + 8 * index, sizeof word);
    return word;
}

#define RBF_PROBE_NAME(base) base##_view
#define RBF_PROBE_WORDS const uint8_t *
#define RBF_PROBE_LOAD(words, index) rbf_view_word((words), (index))
#define RBF_PROBE_AT(words, index) ((const void *)((words) + 8 * (index)))
#define rbf_word_load(word) RBF_A_VIEW_DOES_NOT_LOAD_ATOMICALLY[-1] /* stops the build: see rbf_probe.c */
#include "core/rbf_probe.c"
#undef rbf_word_load
#undef RBF_PROBE_NAME
#undef RBF_PROBE_WORDS
#undef RBF_PROBE_LOAD
#undef RBF_PROBE_AT

RBF_INTERNAL rbf_status rbf_view_open(rbf_view *v, const uint8_t *data, size_t len, unsigned *version,
                                      int *in_stages) {
    rbf_params outer;
    memset(v, 0, sizeof *v);
    *in_stages = 0;
    rbf_status status = rbf_snapshot_check_seen(data, len, &outer, version);
    if (status != RBF_OK) return status;
    const uint8_t *payload = data + RBF_HEADER_BYTES;
    if (outer.kind == RBF_KIND_SCALABLE) {
        *in_stages = 1;
        status = rbf_scalable_check(&outer, payload);
        if (status != RBF_OK) return status;
        /* Where each stage's bits are follows from the header alone: 8 bytes of count and a
         * 128-byte header before them, a checksum after. The sum over the stages is
         * outer.payload_bytes, which the length check above tied to `len`. */
        uint64_t at = 0;
        for (unsigned i = 0; i < outer.units; i++) {
            rbf_view_stage *stage = &v->stages[i];
            if (!rbf_stage_params(&outer, i, &stage->params)) return RBF_E_FIELD; /* not for a checked header */
            stage->bits = payload + at + 8 + RBF_HEADER_BYTES;
            at += 8 + rbf_snapshot_bytes(&stage->params);
        }
        v->count = (uint32_t)outer.units;
    }
    v->params = outer;
    v->payload = payload;
    return RBF_OK;
}

RBF_INTERNAL int rbf_view_contains(const rbf_view *v, rbf_pair h) {
    if (v->count == 0) return (int)rbf_filter_contains_pairs_view(&v->params, v->payload, &h, 1, NULL);
    for (uint32_t i = v->count; i > 0; i--) { /* newest first, as rbf_scalable_contains */
        const rbf_params *p = &v->stages[i - 1].params;
        const uint8_t *bits = v->stages[i - 1].bits;
        if (p->kind == RBF_KIND_BLOCKED ? rbf_blocked_contains_view(bits, p->units, p->k_or_s, h)
                                        : rbf_classic_contains_view(bits, p->units, p->k_or_s, h)) {
            return 1;
        }
    }
    return 0;
}

RBF_INTERNAL size_t rbf_view_contains_pairs(const rbf_view *v, const rbf_pair *pairs, size_t n, uint8_t *out) {
    if (v->count == 0) return rbf_filter_contains_pairs_view(&v->params, v->payload, pairs, n, out);
    size_t present = 0;
    for (size_t i = 0; i < n; i++) {
        int hit = rbf_view_contains(v, pairs[i]);
        present += (size_t)hit;
        if (out != NULL) out[i] = (uint8_t)hit;
    }
    return present;
}

/* Sums over what the view shows: one filter, or the stages of a Scalable one. */
RBF_INTERNAL uint64_t rbf_view_capacity(const rbf_view *v) {
    uint64_t total = v->count == 0 ? v->params.capacity : 0;
    for (uint32_t i = 0; i < v->count; i++) total += v->stages[i].params.capacity;
    return total;
}

RBF_INTERNAL uint64_t rbf_view_positions(const rbf_view *v) {
    uint64_t total = v->count == 0 ? rbf_filter_positions(&v->params) : 0;
    for (uint32_t i = 0; i < v->count; i++) total += rbf_filter_positions(&v->stages[i].params);
    return total;
}

RBF_INTERNAL uint64_t rbf_view_bytes(const rbf_view *v) {
    uint64_t total = v->count == 0 ? v->params.payload_bytes : 0;
    for (uint32_t i = 0; i < v->count; i++) total += v->stages[i].params.payload_bytes;
    return total;
}
