/* Many keys of different lengths in one buffer: see rbf_var.c. */
#ifndef RBF_VAR_H
#define RBF_VAR_H

/* Why a set of offsets was refused (RBF_E_OFFSETS); `at` names the offset. */
typedef enum {
    RBF_VAR_OK = 0,
    RBF_VAR_LENGTH,  /* the offsets are not a whole number of integers of that width */
    RBF_VAR_EMPTY,   /* no offset at all: n keys need n + 1 */
    RBF_VAR_ORDER,   /* offset `at` is smaller than the one before it */
    RBF_VAR_RANGE,   /* offset `at` is past the end of the keys */
} rbf_var_fault;

typedef struct {
    const uint8_t *offsets; /* n + 1 little-endian unsigned integers, at any alignment */
    const uint8_t *data;    /* key i is data[offset i .. offset i+1) */
    size_t data_len;
    size_t n;       /* keys */
    unsigned width; /* bytes in an offset: 4 or 8 */
    rbf_var_fault fault; /* after RBF_E_OFFSETS from rbf_var_open */
    size_t at;
} rbf_var;

/* Check every offset, and describe the keys in *v. RBF_E_ARG for a width other than 4 or 8,
 * RBF_E_OFFSETS with v->fault and v->at for the rest. Reads offsets[0..offsets_len) only. */
RBF_INTERNAL rbf_status rbf_var_open(rbf_var *v, const uint8_t *offsets, size_t offsets_len, unsigned width,
                                     const uint8_t *data, size_t data_len);
/* out[i] is what rbf_hash_key gives for key first + i as a bytes key, for i < n. Each offset is
 * read once more, into a local, and checked again before it is used: if the caller's buffer has
 * been changed since rbf_var_open, this returns RBF_E_OFFSETS and has read nothing outside
 * data[0..data_len). first + n must not pass v->n. */
RBF_INTERNAL rbf_status rbf_var_hash(const rbf_var *v, size_t first, size_t n, uint64_t seed, rbf_pair *out);

#endif
