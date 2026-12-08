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
#include <time.h>

#define EXT_CHUNK 256
#define EXT_DETACH_MIN 4096  /* items from which a call is worth running without the GIL */
/* Input bytes above which a call that holds every input pinned runs with the thread state
 * released (SPEC 17 L10). */
#define EXT_DETACH_BYTES 4096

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

/* The kind of filter one of the three classes of this object makes. */
static uint8_t ext_kind_of(PyTypeObject *type) {
    const ext_state *st = ext_state_of(type);
    return type == st->types[RBF_KIND_BLOCKED]    ? RBF_KIND_BLOCKED
           : type == st->types[RBF_KIND_COUNTING] ? RBF_KIND_COUNTING
                                                  : RBF_KIND_CLASSIC;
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
        ext_raise_nomem(type);
        return NULL;
    }
    return self;
}

static void ext_filter_dealloc(PyObject *op) {
    ext_filter *self = (ext_filter *)op;
    PyTypeObject *type = Py_TYPE(op);
    if (self->file_backed) {
        rbf_file_release(&self->file); /* unlock, close, unmap; nothing at all in a forked child */
    } else {
        rbf_free_aligned(self->words, (size_t)self->params.payload_bytes);
    }
    type->tp_free(op);
    Py_DECREF(type); /* an object of a class made at run time holds its class */
}

static inline uint32_t ext_closed_state(ext_filter *self) { return __atomic_load_n(&self->closed, __ATOMIC_SEQ_CST); }
static inline int ext_is_closed(ext_filter *self) { return ext_closed_state(self) != 0; }

/* Sets the FilterStateError for an object of `type` whose closed flag reads `state` (not 0).
 * Returns NULL. */
static PyObject *ext_closed_error(PyTypeObject *type, uint32_t state) {
    if (state == RBF_FORK_FLAG) {
        return ext_raise(type, RBF_E_FORKED, "a file-backed filter cannot be used in a forked child; open the file again");
    }
    return ext_raise(type, RBF_E_CLOSED, "filter is closed");
}

static PyObject *ext_raise_closed(ext_filter *self) {
    return ext_closed_error(Py_TYPE(self), __atomic_load_n(&self->closed, __ATOMIC_SEQ_CST));
}

static PyObject *ext_file_close(ext_filter *self); /* ext_file.c */

/* 1 (with ReadOnlyError set) if the filter may not be changed. */
static inline int ext_refuse_readonly(ext_filter *self) {
    if (!self->file.readonly) return 0;
    ext_raise(Py_TYPE(self), RBF_E_READONLY, "filter is read-only");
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

/* ---- the pauses of a long call (SPEC T6, T6a) ------------------------------------------------
 *
 * A call that works through many keys lets go of the GIL from time to time, outside any write
 * section: pending signal handlers run and other threads get a turn. How often matters. The
 * interpreter hands the GIL over for certain only to a thread that has waited one switch
 * interval and asked for it; every release wakes the waiting threads and starts their wait
 * again. A call that pauses more often than the interval therefore never lets them ask, and
 * they get the GIL only by winning a race against the call taking it back. So a pause is due
 * 1.5 switch intervals after the call last got the GIL: by then whoever waits has asked, and the
 * release does not return before they have it. Nothing is lost when nobody waits. */
#define EXT_PACE_MIN_NS INT64_C(500000)    /* however small the interval: not a pause per chunk */
#define EXT_PACE_MAX_NS INT64_C(100000000) /* however large: signals are looked at 10 times a second */

typedef struct {
    int64_t period; /* ns from getting the GIL to the next pause; 0 until the call has begun */
    int64_t due;    /* when the next pause is due, on the monotonic clock */
} ext_pacer;

#ifdef RBF_TESTING
static unsigned long ext_pauses; /* how many there have been: read by a test hook, absent from a release build */
#define EXT_COUNT_PAUSE() ((void)__atomic_fetch_add(&ext_pauses, 1, __ATOMIC_RELAXED))
#else
#define EXT_COUNT_PAUSE() ((void)0)
#endif

static int64_t ext_now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * INT64_C(1000000000) + (int64_t)t.tv_nsec;
}

/* Reads the switch interval and starts the clock. Needs the GIL and no exception pending. */
static void ext_pacer_begin(ext_pacer *p) {
    double seconds = 0.005;
    PyObject *get = PySys_GetObject("getswitchinterval"); /* borrowed */
    PyObject *value = get == NULL ? NULL : PyObject_CallNoArgs(get);
    if (value != NULL) seconds = PyFloat_AsDouble(value);
    Py_XDECREF(value);
    PyErr_Clear(); /* a sys without the function, or with another in its place: the default interval */
    double ns = 1.5e9 * seconds;
    p->period = !(ns >= (double)EXT_PACE_MIN_NS)  ? EXT_PACE_MIN_NS
                : ns > (double)EXT_PACE_MAX_NS ? EXT_PACE_MAX_NS
                                               : (int64_t)ns;
    p->due = ext_now() + p->period;
}

/* Called between chunks by a call that has more to do. The first time it only begins (a call
 * that runs detached has begun before letting go of the GIL); later it pauses if a pause is due.
 * *ts is the saved thread state if the caller runs detached, NULL if it holds the GIL; the
 * caller continues as it came. Returns -1 with an exception set if a signal handler raised. */
static int ext_pace(ext_pacer *p, PyThreadState **ts) {
    if (p->period == 0) {
        ext_pacer_begin(p);
        return 0;
    }
    if (ext_now() < p->due) return 0;
    int detached = *ts != NULL;
    EXT_COUNT_PAUSE();
    if (detached) PyEval_RestoreThread(*ts);
    int rc = PyErr_CheckSignals();
    PyThreadState *saved = PyEval_SaveThread();
    if (detached) {
        *ts = saved;
    } else {
        PyEval_RestoreThread(saved);
    }
    p->due = ext_now() + p->period;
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
