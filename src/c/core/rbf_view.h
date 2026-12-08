/* A read-only view of a snapshot in the caller's own memory: see rbf_view.c. */
#ifndef RBF_VIEW_H
#define RBF_VIEW_H

typedef struct {
    rbf_params params;   /* Classic or Blocked */
    const uint8_t *bits; /* params.payload_bytes bytes inside the caller's buffer */
} rbf_view_stage;

typedef struct {
    rbf_params params;      /* the snapshot's header, decoded from a copy of it */
    const uint8_t *payload; /* the first byte after the header, at any alignment */
    uint32_t count;         /* stages of a Scalable snapshot; 0 for the other kinds */
    rbf_view_stage stages[RBF_STAGES_MAX];
} rbf_view;

/* Validate the snapshot image data[0..len) and describe it in *v without copying its payload or
 * asking for memory. The statuses of rbf_snapshot_check, and for a Scalable snapshot those of
 * rbf_scalable_check; *in_stages says which of the two refused it (1: the stages).
 * *version: as rbf_snapshot_check_seen. On failure *v describes nothing. */
RBF_INTERNAL rbf_status rbf_view_open(rbf_view *v, const uint8_t *data, size_t len, unsigned *version,
                                      int *in_stages);
/* What the filter that wrote the snapshot answers. They read only bytes of data[0..len). */
RBF_INTERNAL int rbf_view_contains(const rbf_view *v, rbf_pair h);
RBF_INTERNAL size_t rbf_view_contains_pairs(const rbf_view *v, const rbf_pair *pairs, size_t n, uint8_t *out);
/* Keys it was sized for, positions (bits or counters) and bytes of them: sums over the stages
 * for a Scalable snapshot. */
RBF_INTERNAL uint64_t rbf_view_capacity(const rbf_view *v);
RBF_INTERNAL uint64_t rbf_view_positions(const rbf_view *v);
RBF_INTERNAL uint64_t rbf_view_bytes(const rbf_view *v);

#endif
