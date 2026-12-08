/* Scalable filter: see rbf_scalable.h. */

RBF_INTERNAL int rbf_stage_params(const rbf_params *outer, unsigned i, rbf_params *stage) {
    if (i >= RBF_STAGES_MAX || outer->capacity > (RBF_CAPACITY_MAX >> i)) return 0;
    rbf_params p = {.kind = outer->k_or_s,
                    .grid = (uint16_t)(outer->grid + RBF_STAGE_GRID_FIRST + RBF_STAGE_GRID_STEP * i),
                    .seed = outer->seed,
                    .capacity = outer->capacity << i};
    if (!rbf_params_derive(&p)) return 0; /* cannot happen for an *outer that rbf_scalable_payload_bytes accepts */
    *stage = p;
    return 1;
}

RBF_INTERNAL uint64_t rbf_scalable_payload_bytes(const rbf_params *outer) {
    uint64_t bytes = 0;
    rbf_params stage;
    if (outer->k_or_s != RBF_KIND_CLASSIC && outer->k_or_s != RBF_KIND_BLOCKED) return 0;
    if (outer->k_or_s == RBF_KIND_BLOCKED && outer->grid < RBF_BLOCKED_GRID_MIN) return 0;
    if (outer->units < 1 || outer->units > RBF_STAGES_MAX) return 0;
    for (unsigned i = 0; i < outer->units; i++) {
        if (!rbf_stage_params(outer, i, &stage)) return 0;
        bytes += 8 + rbf_snapshot_bytes(&stage); /* 40 stages of at most 2^40 keys x 61 bits: far below 2^64 */
    }
    return bytes;
}

static void rbf_scalable_set_count(rbf_scalable *s, uint32_t count) {
    s->params.units = count;
    s->params.payload_bytes = rbf_scalable_payload_bytes(&s->params);
    __atomic_store_n(&s->count, count, __ATOMIC_RELEASE); /* last: the stage it uncovers is complete */
}

RBF_INTERNAL rbf_status rbf_scalable_init(rbf_scalable *s, uint8_t stage_kind, uint64_t initial_capacity, double fpr,
                                          uint64_t seed) {
    rbf_params stage;
    memset(s, 0, sizeof *s); /* whatever happens next, *s is something rbf_scalable_free accepts */
    if (initial_capacity < 1 || initial_capacity > RBF_CAPACITY_MAX) return RBF_E_CAPACITY;
    int grid = rbf_grid_index(fpr);
    if (grid < RBF_GRID_MIN) return RBF_E_FPR;
    rbf_params outer = {.kind = RBF_KIND_SCALABLE, .k_or_s = stage_kind, .grid = (uint16_t)grid, .seed = seed,
                        .capacity = initial_capacity, .units = 1};
    if (rbf_scalable_payload_bytes(&outer) == 0 || !rbf_stage_params(&outer, 0, &stage)) return RBF_E_FPR;
    s->params = outer;
    s->stages[0].params = stage;
    s->stages[0].words = rbf_alloc_aligned((size_t)stage.payload_bytes);
    if (s->stages[0].words == NULL) return RBF_E_OS;
    rbf_scalable_set_count(s, 1);
    return RBF_OK;
}

RBF_INTERNAL void rbf_scalable_free(rbf_scalable *s) {
    for (unsigned i = 0; i < RBF_STAGES_MAX; i++) {
        rbf_free_aligned(s->stages[i].words, (size_t)s->stages[i].params.payload_bytes);
        s->stages[i].words = NULL;
    }
}

static inline int rbf_stage_contains(const rbf_stage *stage, rbf_pair h) {
    const rbf_params *p = &stage->params;
    if (p->kind == RBF_KIND_BLOCKED) return rbf_blocked_contains(stage->words, p->units, p->k_or_s, h);
    return rbf_classic_contains(stage->words, p->units, p->k_or_s, h);
}

RBF_INTERNAL int rbf_scalable_contains(const rbf_scalable *s, rbf_pair h) {
    /* newest first: it holds about half of all keys */
    for (uint32_t i = __atomic_load_n(&s->count, __ATOMIC_ACQUIRE); i > 0; i--) {
        if (rbf_stage_contains(&s->stages[i - 1], h)) return 1;
    }
    return 0;
}

/* Make stage `count` the last one. Its memory is new, or left over (and zeroed) from before a
 * clear. A stage that has been in use before keeps its description untouched: it is what it was
 * (a stage's parameters follow from its place), and a reader that began before the clear may
 * still be looking at it. */
static rbf_status rbf_scalable_grow(rbf_scalable *s) {
    uint32_t next = s->count;
    rbf_stage *stage = &s->stages[next];
    rbf_params p;
    if (!rbf_stage_params(&s->params, next, &p)) return RBF_E_FULL;
    if (stage->words == NULL) {
        uint64_t *words = rbf_alloc_aligned((size_t)p.payload_bytes);
        if (words == NULL) return RBF_E_OS;
        stage->params = p;
        stage->words = words;
    }
    stage->inserted = 0;
    rbf_scalable_set_count(s, next + 1);
    return RBF_OK;
}

RBF_INTERNAL int rbf_scalable_add(rbf_scalable *s, rbf_pair h, rbf_status *why) {
    if (rbf_scalable_contains(s, h)) return 0;
    rbf_stage *last = &s->stages[s->count - 1];
    if (last->inserted >= last->params.capacity) {
        *why = rbf_scalable_grow(s);
        if (*why != RBF_OK) return -1;
        last = &s->stages[s->count - 1];
    }
    if (last->params.kind == RBF_KIND_BLOCKED) {
        (void)rbf_blocked_add(last->words, last->params.units, last->params.k_or_s, h);
    } else {
        (void)rbf_classic_add(last->words, last->params.units, last->params.k_or_s, h);
    }
    last->inserted++;
    return 1;
}

RBF_INTERNAL void rbf_scalable_clear(rbf_scalable *s) {
    uint32_t count = s->count;
    rbf_scalable_set_count(s, 1); /* readers stop looking at the later stages before those are wiped */
    for (uint32_t i = 0; i < count; i++) {
        rbf_words_zero(s->stages[i].words, (size_t)(s->stages[i].params.payload_bytes / 8));
        s->stages[i].inserted = 0;
    }
}

RBF_INTERNAL size_t rbf_scalable_write_payload(const rbf_scalable *s, uint8_t *out, size_t room) {
    size_t at = 0;
    for (uint32_t i = 0; i < s->count; i++) {
        const rbf_stage *stage = &s->stages[i];
        size_t need = 8 + (size_t)rbf_snapshot_bytes(&stage->params);
        /* Never, for room = s->params.payload_bytes: that is this very sum, of stages of at least 144 bytes. */
        if (need < 8 + RBF_HEADER_BYTES + RBF_TRAILER_BYTES || need > room - at) return 0;
        rbf_put64(out + at, stage->inserted);
        rbf_snapshot_write(&stage->params, stage->words, out + at + 8);
        at += need;
    }
    return at;
}

RBF_INTERNAL uint64_t *rbf_scalable_payload_copy(const rbf_scalable *s) {
    size_t bytes = (size_t)s->params.payload_bytes;
    uint64_t *copy = bytes != 0 ? rbf_scratch_alloc(bytes) : NULL;
    if (copy != NULL && rbf_scalable_write_payload(s, (uint8_t *)copy, bytes) != bytes) {
        rbf_scratch_free(copy);
        errno = EINVAL;
        return NULL;
    }
    return copy;
}

RBF_INTERNAL int rbf_scalable_write(const rbf_scalable *s, uint8_t *out, size_t bytes) {
    if (bytes < RBF_HEADER_BYTES + RBF_TRAILER_BYTES) return 0;
    uint8_t *body = out + RBF_HEADER_BYTES;
    size_t payload = bytes - RBF_HEADER_BYTES - RBF_TRAILER_BYTES;
    if (rbf_scalable_write_payload(s, body, payload) != payload) return 0;
    rbf_header_encode(&s->params, RBF_FILE_SNAPSHOT, out);
    rbf_put64(body + payload, rbf_checksum64(body, payload));
    return 1;
}

static uint64_t rbf_popcount_bytes(const uint8_t *data, size_t bytes) { /* bytes is a multiple of 8 */
    uint64_t bits = 0, word;
    for (size_t i = 0; i < bytes; i += 8) {
        memcpy(&word, data + i, sizeof word);
        bits += (uint64_t)__builtin_popcountll(word);
    }
    return bits;
}

RBF_INTERNAL rbf_status rbf_scalable_check_seen(const rbf_params *outer, const uint8_t *payload, uint64_t *seen) {
    uint8_t expected[RBF_HEADER_BYTES];
    rbf_params p;
    for (unsigned i = 0; i < outer->units; i++) {
        if (!rbf_stage_params(outer, i, &p)) return RBF_E_FIELD;
        uint64_t inserted = rbf_get64(payload); /* the one read of this count: what is judged is what is handed on */
        if (seen != NULL) seen[i] = inserted;
        const uint8_t *header = payload + 8, *bits = header + RBF_HEADER_BYTES;
        size_t bytes = (size_t)p.payload_bytes;
        /* The stage's header is implied by its place: it is compared whole, not decoded. */
        rbf_header_encode(&p, RBF_FILE_SNAPSHOT, expected);
        if (memcmp(header, expected, sizeof expected) != 0) return RBF_E_FIELD;
        if (rbf_get64(bits + bytes) != rbf_checksum64(bits, bytes)) return RBF_E_PAYLOAD;
        /* Every stage before the last is full; a stage after the first was opened for a key. */
        if (inserted > p.capacity || (i + 1 < outer->units && inserted != p.capacity)) return RBF_E_FIELD;
        if (i > 0 && inserted == 0) return RBF_E_FIELD;
        /* Each key inserted set at least one bit that was clear, and at most all of its own. */
        uint64_t set = rbf_popcount_bytes(bits, bytes);
        uint64_t per_key = p.kind == RBF_KIND_BLOCKED ? 8U * p.k_or_s : p.k_or_s;
        if (set < inserted || set > inserted * per_key) return RBF_E_FIELD;
        payload += 8 + rbf_snapshot_bytes(&p);
    }
    return RBF_OK;
}

RBF_INTERNAL rbf_status rbf_scalable_check(const rbf_params *outer, const uint8_t *payload) {
    return rbf_scalable_check_seen(outer, payload, NULL);
}

RBF_INTERNAL rbf_status rbf_scalable_load_seen(rbf_scalable *s, const rbf_params *outer, const uint8_t *payload,
                                               const uint64_t *seen) {
    memset(s, 0, sizeof *s);
    s->params = *outer;
    for (unsigned i = 0; i < outer->units; i++) {
        rbf_stage *stage = &s->stages[i];
        if (!rbf_stage_params(outer, i, &stage->params)) break; /* not for a payload that was checked */
        stage->words = rbf_alloc_aligned((size_t)stage->params.payload_bytes);
        if (stage->words == NULL) {
            rbf_scalable_free(s);
            return RBF_E_OS;
        }
        stage->inserted = seen != NULL ? seen[i] : rbf_get64(payload);
        memcpy(stage->words, payload + 8 + RBF_HEADER_BYTES, (size_t)stage->params.payload_bytes);
        payload += 8 + rbf_snapshot_bytes(&stage->params);
    }
    rbf_scalable_set_count(s, (uint32_t)outer->units);
    return RBF_OK;
}

RBF_INTERNAL rbf_status rbf_scalable_load(rbf_scalable *s, const rbf_params *outer, const uint8_t *payload) {
    return rbf_scalable_load_seen(s, outer, payload, NULL);
}
