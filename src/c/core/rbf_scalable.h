/* Scalable filter (SPEC 3.4, G1-G8): a row of ordinary Classic or Blocked filters ("stages").
 * Stage i holds initial_capacity << i keys at grid index j0 + 88 + 8i, so each stage is 2^(-1/4)
 * tighter than the one before and the whole stays below 0.934 x the requested rate however
 * many stages there are. A key is looked for in every stage and inserted into the last.
 *
 * One writer at a time. Readers never wait: a stage is filled in completely before the stage
 * count that makes it visible is published, and no stage is freed while the object lives. */
#ifndef RBF_SCALABLE_H
#define RBF_SCALABLE_H

#define RBF_STAGES_MAX 40
#define RBF_STAGE_GRID_FIRST 88
#define RBF_STAGE_GRID_STEP 8

typedef struct {
    rbf_params params; /* an ordinary filter of kind Classic or Blocked */
    uint64_t *words;   /* NULL: never needed so far */
    uint64_t inserted; /* keys inserted into this stage: it is full when this reaches its capacity */
} rbf_stage;

typedef struct {
    /* kind 4; k_or_s: the kind of the stages; grid: j0; capacity: of stage 0; units: stages in
     * use; payload_bytes: of the snapshot (rbf_params_derive). */
    rbf_params params;
    uint32_t count; /* = params.units, for readers: loaded and stored atomically */
    rbf_stage stages[RBF_STAGES_MAX];
} rbf_scalable;

/* The parameters of stage i of a filter described by *outer. 0 if there is no such stage: i is
 * 40 or more, or its capacity would exceed 2^40. */
RBF_INTERNAL int rbf_stage_params(const rbf_params *outer, unsigned i, rbf_params *stage);
/* The length of a snapshot's payload: for each stage 8 bytes and its own snapshot. 0 if *outer
 * does not describe a filter (stage kind, stage count, rate, capacity). */
RBF_INTERNAL uint64_t rbf_scalable_payload_bytes(const rbf_params *outer);

/* A new filter with one empty stage. RBF_E_CAPACITY, RBF_E_FPR (also: a rate Blocked does not
 * take, a stage kind that is neither), RBF_E_OS with ENOMEM. On failure nothing is held and *s
 * has no stage: it may be given to rbf_scalable_free, and to nothing else. */
RBF_INTERNAL rbf_status rbf_scalable_init(rbf_scalable *s, uint8_t stage_kind, uint64_t initial_capacity, double fpr,
                                          uint64_t seed);
RBF_INTERNAL void rbf_scalable_free(rbf_scalable *s);

/* 1 if some stage reports the key. Safe while the one writer writes. */
RBF_INTERNAL int rbf_scalable_contains(const rbf_scalable *s, rbf_pair h);
/* 1: the key was in no stage and is now in the last. 0: some stage reports it; nothing changed.
 * -1: it had to be inserted and could not be - RBF_E_FULL (stage 40 is full, or the next stage
 * would exceed 2^40 keys) or RBF_E_OS with ENOMEM in *why; nothing changed. */
RBF_INTERNAL int rbf_scalable_add(rbf_scalable *s, rbf_pair h, rbf_status *why);
/* Empty the filter: one stage in use. The memory of the others is kept for the next growth. */
RBF_INTERNAL void rbf_scalable_clear(rbf_scalable *s);

/* Write the snapshot (SPEC 4, G7) into `bytes` bytes, which must be rbf_snapshot_bytes(&s->params):
 * 1, or 0 with nothing useful written if that is not the size the stages come to. */
RBF_INTERNAL int rbf_scalable_write(const rbf_scalable *s, uint8_t *out, size_t bytes);
/* The payload alone into `room` bytes. Returns its length (s->params.payload_bytes), or 0 if it
 * does not fit; no byte is written past `room`. */
RBF_INTERNAL size_t rbf_scalable_write_payload(const rbf_scalable *s, uint8_t *out, size_t room);
/* The payload in scratch memory of its own (rbf_scratch_free), or NULL with errno set. */
RBF_INTERNAL uint64_t *rbf_scalable_payload_copy(const rbf_scalable *s);
/* Validate the payload of a snapshot whose header (*outer, kind 4) and checksum are known good:
 * every stage is the one its place calls for, intact, with a count its bits can have. RBF_OK,
 * RBF_E_FIELD or RBF_E_PAYLOAD. Asks for no memory. */
RBF_INTERNAL rbf_status rbf_scalable_check(const rbf_params *outer, const uint8_t *payload);
/* The same, and the stages' key counts as they were read into seen[0 .. outer->units), if `seen`
 * is not NULL. For a payload in memory that somebody else may be writing (SPEC 17 L5): each count
 * is read from it once, and what was judged is what rbf_scalable_load_seen takes. */
RBF_INTERNAL rbf_status rbf_scalable_check_seen(const rbf_params *outer, const uint8_t *payload, uint64_t *seen);
/* Build the filter from a payload that rbf_scalable_check accepted. RBF_OK, or RBF_E_OS with
 * ENOMEM (nothing is held then). */
RBF_INTERNAL rbf_status rbf_scalable_load(rbf_scalable *s, const rbf_params *outer, const uint8_t *payload);
/* The same with the counts rbf_scalable_check_seen saw: the payload's own are not read again. */
RBF_INTERNAL rbf_status rbf_scalable_load_seen(rbf_scalable *s, const rbf_params *outer, const uint8_t *payload,
                                               const uint64_t *seen);

/* --- What a filter says about its contents (SPEC 3.5), and the word-wise set operations. --- */
/* Positions (m): bits; counters for Counting. */
RBF_INTERNAL uint64_t rbf_filter_positions(const rbf_params *p);
/* Positions that are set / not zero (X). */
RBF_INTERNAL uint64_t rbf_filter_occupied(const rbf_params *p, const uint64_t *words);
/* About how many distinct keys set `occupied` positions; a full filter answers for one short of full. */
RBF_INTERNAL double rbf_filter_estimate_count(const rbf_params *p, uint64_t occupied);
/* The false-positive rate the bits give now. */
RBF_INTERNAL double rbf_filter_estimated_fpr(const rbf_params *p, const uint64_t *words);
/* dst = a | b, a & b over n words; dst may be a or b. */
RBF_INTERNAL void rbf_words_or(uint64_t *dst, const uint64_t *a, const uint64_t *b, size_t n);
RBF_INTERNAL void rbf_words_and(uint64_t *dst, const uint64_t *a, const uint64_t *b, size_t n);
/* Sums over the stages in use, and 1 - prod(1 - rate of stage i). */
RBF_INTERNAL void rbf_scalable_fill(const rbf_scalable *s, uint64_t *occupied, uint64_t *positions);
RBF_INTERNAL double rbf_scalable_estimated_fpr(const rbf_scalable *s);

#endif
