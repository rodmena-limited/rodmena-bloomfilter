/* Many keys of different lengths in one buffer (SPEC 17 L15): the keys lie end to end in `data`,
 * and `offsets` says where each begins and the last one ends. This is how an Arrow binary or
 * string column is laid out, so a caller holding one adds or looks up its values without making
 * a Python object for any of them.
 *
 * Both buffers are the caller's and may be changed by another thread during the call. The offsets
 * are checked in full before the first key is used, so that a bad set adds nothing; and each
 * offset is read again into a local and checked again where it is used, so that a changed one
 * cannot lead outside the keys. What such a caller gets is unspecified, and memory-safe. */

static inline uint64_t rbf_var_load(const uint8_t *offsets, unsigned width, size_t i) {
    if (width == 4) {
        uint32_t narrow;
        memcpy(&narrow, offsets + 4 * i, 4);
        return narrow;
    }
    uint64_t wide;
    memcpy(&wide, offsets + 8 * i, 8);
    return wide;
}

static rbf_status rbf_var_refuse(rbf_var *v, rbf_var_fault fault, size_t at) {
    v->fault = fault;
    v->at = at;
    return RBF_E_OFFSETS;
}

RBF_INTERNAL rbf_status rbf_var_open(rbf_var *v, const uint8_t *offsets, size_t offsets_len, unsigned width,
                                     const uint8_t *data, size_t data_len) {
    memset(v, 0, sizeof *v);
    if (width != 4 && width != 8) return RBF_E_ARG;
    if (offsets_len % width != 0) return rbf_var_refuse(v, RBF_VAR_LENGTH, 0);
    if (offsets_len == 0) return rbf_var_refuse(v, RBF_VAR_EMPTY, 0);
    size_t count = offsets_len / width;
    uint64_t before = rbf_var_load(offsets, width, 0);
    if (before > data_len) return rbf_var_refuse(v, RBF_VAR_RANGE, 0);
    for (size_t i = 1; i < count; i++) {
        uint64_t here = rbf_var_load(offsets, width, i);
        if (here < before) return rbf_var_refuse(v, RBF_VAR_ORDER, i);
        if (here > data_len) return rbf_var_refuse(v, RBF_VAR_RANGE, i);
        before = here;
    }
    v->offsets = offsets;
    v->data = data;
    v->data_len = data_len;
    v->n = count - 1;
    v->width = width;
    return RBF_OK;
}

RBF_INTERNAL rbf_status rbf_var_hash(const rbf_var *v, size_t first, size_t n, uint64_t seed, rbf_pair *out) {
    uint64_t begin = rbf_var_load(v->offsets, v->width, first);
    for (size_t i = 0; i < n; i++) {
        uint64_t end = rbf_var_load(v->offsets, v->width, first + i + 1);
        /* begin <= end <= data_len: a `begin` past the keys cannot pass, whatever `end` is */
        if (end < begin || end > v->data_len) return RBF_E_OFFSETS;
        out[i] = rbf_hash_key(v->data + begin, (size_t)(end - begin), seed, RBF_DOMAIN_BYTES);
        begin = end;
    }
    return RBF_OK;
}
