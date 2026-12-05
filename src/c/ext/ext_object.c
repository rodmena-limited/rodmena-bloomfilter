/* The filter object behind every filter class: its memory, its lifetime and who may write
 * when. Included by ext_filter.c.
 *
 * Lifetime: the payload is allocated when the object is created and released only when
 * the object is destroyed, never in between, so no method can see freed memory. close()
 * only stops the methods from working.
 *
 * Writers (SPEC 2.3). Keys are turned into hash pairs first and applied to the bits
 * afterwards, 256 at a time: nothing that can call back into Python, allocate or raise
 * runs inside a write section. What keeps writers apart:
 *
 *   concurrent=False  the GIL, or on a free-threaded build the filter's mutex
 *   concurrent=True   nothing: the atomic OR makes any number of writers safe
 *
 * Readers never lock. */
#include <sched.h>

#define EXT_CHUNK 256
#define EXT_PAUSE_CHUNKS 256 /* a long call pauses every 65,536 keys: a few milliseconds */
#define EXT_DETACH_MIN 4096  /* items from which a call is worth running without the GIL */

typedef struct {
    PyObject_HEAD
    rbf_params params;
    uint64_t *words;    /* the payload: memory of our own, or inside file.base */
    rbf_file file;      /* the file behind the filter, if file_backed */
    int file_backed;
    int concurrent;     /* fixed when the object is created */
    uint32_t closed;    /* 0, then 1 by close(); RBF_FORK_FLAG in a forked child (file-backed only) */
    uint32_t in_flight; /* writers inside a write section that no lock covers */
#ifdef Py_GIL_DISABLED
    PyMutex mutex; /* the writers of a non-concurrent filter, one at a time */
#endif
} ext_filter;

static PyObject *ext_CorruptFilterError;
static PyTypeObject ext_filter_type, ext_blocked_type; /* defined in ext_filter.c */
static PyTypeObject ext_counting_type;                 /* defined in ext_counting.c */

/* What differs between the filter classes; everything else is shared. Indexed by kind. */
typedef struct {
    const char *name;       /* the class */
    const char *new_format; /* constructor arguments */
    const char *fpr_range;  /* what to say about a refused fpr */
} ext_class;

static const ext_class ext_classes[] = {
    [RBF_KIND_CLASSIC] = {"BloomFilter", "O|O$OO:BloomFilter", "fpr must be between 2**-30 and 0.5"},
    [RBF_KIND_BLOCKED] = {"BlockedBloomFilter", "O|O$OO:BlockedBloomFilter", "fpr must be between 2**-30 and 2**-4"},
    [RBF_KIND_COUNTING] = {"CountingBloomFilter", "O|O$OO:CountingBloomFilter", "fpr must be between 2**-30 and 0.5"},
    [RBF_KIND_SCALABLE] = {"ScalableBloomFilter", NULL, NULL}, /* an object of its own: ext_scalable.c */
};

static uint8_t ext_kind_of(const PyTypeObject *type) {
    return type == &ext_blocked_type ? RBF_KIND_BLOCKED : type == &ext_counting_type ? RBF_KIND_COUNTING : RBF_KIND_CLASSIC;
}

static ext_filter *ext_filter_alloc(PyTypeObject *type, const rbf_params *p, int concurrent) {
    ext_filter *self = (ext_filter *)type->tp_alloc(type, 0); /* zeroed: open, no writers, unlocked */
    if (self == NULL) return NULL;
    self->params = *p;
    self->concurrent = concurrent;
    rbf_file_init(&self->file);
    self->words = rbf_alloc_aligned((size_t)p->payload_bytes);
    if (self->words == NULL) {
        Py_DECREF(self);
        PyErr_NoMemory();
        return NULL;
    }
    return self;
}

static void ext_filter_dealloc(PyObject *op) {
    ext_filter *self = (ext_filter *)op;
    if (self->file_backed) {
        rbf_file_release(&self->file); /* unlock, close, unmap; nothing at all in a forked child */
    } else {
        rbf_free_aligned(self->words, (size_t)self->params.payload_bytes);
    }
    Py_TYPE(op)->tp_free(op);
}

static inline uint32_t ext_closed_state(ext_filter *self) { return __atomic_load_n(&self->closed, __ATOMIC_SEQ_CST); }
static inline int ext_is_closed(ext_filter *self) { return ext_closed_state(self) != 0; }

/* Sets the ValueError for a filter whose closed flag reads `state` (not 0). Returns NULL. */
static PyObject *ext_closed_error(uint32_t state) {
    PyErr_SetString(PyExc_ValueError, state == RBF_FORK_FLAG
                                          ? "a file-backed filter cannot be used in a forked child; open the file again"
                                          : "filter is closed");
    return NULL;
}

static PyObject *ext_raise_closed(ext_filter *self) {
    return ext_closed_error(__atomic_load_n(&self->closed, __ATOMIC_SEQ_CST));
}

static PyObject *ext_ReadOnlyError, *ext_LockedError; /* created in ext_file.c */
static PyObject *ext_file_close(ext_filter *self);   /* ext_file.c */

/* 1 (with ReadOnlyError set) if the filter may not be changed. */
static inline int ext_refuse_readonly(ext_filter *self) {
    if (!self->file.readonly) return 0;
    PyErr_SetString(ext_ReadOnlyError, "filter is read-only");
    return 1;
}

/* Enter a write section. Returns 1 when entered, 0 if the filter is closed (nothing to
 * leave). `detached`: the caller runs without the GIL, which only writers of a concurrent
 * filter do. A writer that no lock covers counts itself in and then looks at the closed
 * flag; close() sets the flag and then waits for the count: one of the two sees the other. */
static inline int ext_write_enter(ext_filter *self, int detached) {
#ifdef Py_GIL_DISABLED
    (void)detached;
    if (!self->concurrent) {
        PyMutex_Lock(&self->mutex);
        if (!ext_is_closed(self)) return 1;
        PyMutex_Unlock(&self->mutex);
        return 0;
    }
#else
    if (!detached) return !ext_is_closed(self); /* under the GIL, which close() needs too */
#endif
    __atomic_fetch_add(&self->in_flight, 1, __ATOMIC_SEQ_CST);
    if (!ext_is_closed(self)) return 1;
    __atomic_fetch_sub(&self->in_flight, 1, __ATOMIC_SEQ_CST);
    return 0;
}

static inline void ext_write_leave(ext_filter *self, int detached) {
#ifdef Py_GIL_DISABLED
    (void)detached;
    if (!self->concurrent) {
        PyMutex_Unlock(&self->mutex);
        return;
    }
#else
    if (!detached) return;
#endif
    __atomic_fetch_sub(&self->in_flight, 1, __ATOMIC_SEQ_CST);
}

/* Set the bits of n hashed keys and add the number that were new to *added.
 * Returns 0 if the filter is closed: nothing was written. */
static inline int ext_apply(ext_filter *self, const rbf_pair *pairs, size_t n, int detached, size_t *added) {
    if (!ext_write_enter(self, detached)) return 0;
    *added += rbf_filter_add_pairs(&self->params, self->words, pairs, n, self->concurrent);
    ext_write_leave(self, detached);
    return 1;
}

/* A long call stops here every EXT_PAUSE_CHUNKS chunks, outside any write section: pending
 * signal handlers run, and on a build with a GIL the other threads get a turn (T6).
 * *ts is the saved thread state if the caller runs detached, NULL if it holds the GIL; the
 * caller continues as it came. Returns -1 with an exception set if a handler raised. */
static int ext_pause(PyThreadState **ts) {
    int detached = *ts != NULL;
    if (detached) PyEval_RestoreThread(*ts);
    int rc = PyErr_CheckSignals();
    PyThreadState *saved = PyEval_SaveThread();
    if (detached) {
        *ts = saved;
    } else {
        PyEval_RestoreThread(saved);
    }
    return rc;
}

/* A snapshot copies the whole payload. For a non-concurrent filter on a free-threaded
 * build it keeps the writers out meanwhile, so the copy is the filter at one moment. */
static inline void ext_copy_begin(ext_filter *self) {
#ifdef Py_GIL_DISABLED
    if (!self->concurrent) PyMutex_Lock(&self->mutex);
#else
    (void)self;
#endif
}

static inline void ext_copy_end(ext_filter *self) {
#ifdef Py_GIL_DISABLED
    if (!self->concurrent) PyMutex_Unlock(&self->mutex);
#else
    (void)self;
#endif
}
