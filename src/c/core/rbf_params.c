/* Filter parameters and sizing (SPEC 3.4). Integers and table lookups only: no libm,
 * so every compiler and C library gives the same size for the same request. */
#include "gen/rbf_sizing.inc"

RBF_INTERNAL int rbf_grid_index(double fpr) {
    /* Written so that NaN fails both tests. */
    if (!(fpr <= rbf_grid_fpr_table[0]) || !(fpr >= rbf_grid_fpr_table[RBF_GRID_USER_MAX - RBF_GRID_MIN])) return -1;
    /* The table falls as j rises: find the smallest j whose value is <= fpr. */
    unsigned lo = RBF_GRID_MIN, hi = RBF_GRID_USER_MAX;
    while (lo < hi) {
        unsigned mid = (lo + hi) / 2;
        if (rbf_grid_fpr_table[mid - RBF_GRID_MIN] <= fpr) {
            hi = mid;
        } else {
            lo = mid + 1;
        }
    }
    return (int)lo;
}

RBF_INTERNAL double rbf_grid_fpr(unsigned grid) { return rbf_grid_fpr_table[grid - RBF_GRID_MIN]; }

RBF_INTERNAL uint64_t rbf_classic_units(uint64_t capacity, unsigned grid) {
    uint64_t bpk_q16 = rbf_classic_bpk_q16_table[grid - RBF_GRID_MIN];
    /* capacity <= 2^40 and bpk_q16 < 2^23, so the product stays below 2^63. */
    uint64_t bits = (capacity * bpk_q16 + 65535) / 65536 + rbf_classic_k_table[grid - RBF_GRID_MIN];
    return (bits + 63) & ~UINT64_C(63);
}

RBF_INTERNAL int rbf_params_derive(rbf_params *p) {
    switch (p->kind) {
    case RBF_KIND_CLASSIC:
        p->k_or_s = rbf_classic_k_table[p->grid - RBF_GRID_MIN];
        p->units = rbf_classic_units(p->capacity, p->grid);
        p->payload_bytes = p->units / 8;
        return 1;
    case RBF_KIND_COUNTING:
        p->k_or_s = rbf_classic_k_table[p->grid - RBF_GRID_MIN];
        p->units = rbf_counting_units(p->capacity, p->grid);
        p->payload_bytes = p->units / 2; /* four bits a counter */
        return 1;
    case RBF_KIND_BLOCKED:
        if (p->grid < RBF_BLOCKED_GRID_MIN) return 0; /* looser than 2^-4: Blocked would waste 15 % and more */
        p->k_or_s = rbf_blocked_s_table[p->grid - RBF_BLOCKED_GRID_MIN];
        p->units = rbf_blocked_units(p->capacity, p->grid);
        p->payload_bytes = p->units * 64;
        return 1;
    case RBF_KIND_SCALABLE:
        p->payload_bytes = rbf_scalable_payload_bytes(p);
        return p->payload_bytes != 0;
    default:
        return 0;
    }
}

RBF_INTERNAL rbf_status rbf_params_init(rbf_params *p, uint8_t kind, uint64_t capacity, double fpr, uint64_t seed) {
    if (capacity < 1 || capacity > RBF_CAPACITY_MAX) return RBF_E_CAPACITY;
    int grid = rbf_grid_index(fpr);
    if (grid < RBF_GRID_MIN) return RBF_E_FPR;
    rbf_params made = {.kind = kind, .grid = (uint16_t)grid, .seed = seed, .capacity = capacity};
    if (!rbf_params_derive(&made)) return RBF_E_FPR;
    *p = made;
    return RBF_OK;
}

RBF_INTERNAL rbf_status rbf_params_classic(rbf_params *p, uint64_t capacity, double fpr, uint64_t seed) {
    return rbf_params_init(p, RBF_KIND_CLASSIC, capacity, fpr, seed);
}

static const char *const rbf_status_names[RBF_STATUS__COUNT] = {
#define RBF_STATUS_NAME(name, cls) #name,
    RBF_STATUS_LIST(RBF_STATUS_NAME)
#undef RBF_STATUS_NAME
};

RBF_INTERNAL const char *rbf_status_name(rbf_status status) {
    return (unsigned)status < RBF_STATUS__COUNT ? rbf_status_names[status] : "RBF_E_UNKNOWN";
}
