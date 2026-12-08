/* The filter object behind every filter class: its memory, its lifetime and who may write
 * when. Included by ext_filter.c.
 *
 * Lifetime: the payload is allocated when the object is created and released only when
 * the object is destroyed, never in between, so no method can see freed memory. close()
 * only stops the methods from working.
 *
 * Writers (SPEC 2.3). Keys are turned into hash pairs first and applied to the bits
 * afterwards, 256 at a time: nothing that can call back into Python, allocate or raise
 * runs inside a write section. What keeps writers apart is the filter's gate (ext_gate.c).
 *
 * Readers never lock. */
#include <time.h>

#define EXT_CHUNK 256

typedef struct {
    PyObject_HEAD
    rbf_params params;
    uint64_t *words;    /* the payload: memory of our own, or inside file.base */
    rbf_file file;      /* the file behind the filter, if file_backed */
    int file_backed;
    int concurrent;     /* fixed when the object is created */
    uint32_t closed;    /* 0, then 1 by close(); RBF_FORK_FLAG in a forked child (file-backed only) */
    ext_gate gate;      /* who may write */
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
    ext_gate_init(&self->gate);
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

/* What a writer came in through, which is what it has to undo on its way out. */
enum { EXT_NOT_ENTERED = 0, EXT_THROUGH_GATE = 1, EXT_UNDER_GIL = 2, EXT_COUNTED = 3 };

typedef struct {
    int how;       /* one of the above; EXT_NOT_ENTERED is false */
    ext_turn turn; /* for EXT_THROUGH_GATE */
} ext_entry;

/* Enter a write section. Returns how it was entered, for ext_write_leave; `how` is 0 if the
 * filter is closed (nothing to leave). `standing`: EXT_AWAY if the caller has given up the
 * thread state, which before CPython 3.13 only writers of a concurrent filter may; EXT_MAY_GO
 * if it holds it and its section touches nothing but the filter's words; EXT_STAYS or
 * EXT_STAYS_QUIETLY otherwise (ext_gate.c). A writer that no lock covers counts itself in and then looks at the closed
 * flag; close() sets the flag and then waits for the count: one of the two sees the other. */
static inline ext_entry ext_write_enter(ext_filter *self, int standing) {
    ext_entry entry = {EXT_NOT_ENTERED, {NULL, 0}};
#if EXT_HAVE_MUTEX
    if (!self->concurrent) {
        entry.turn = ext_gate_enter(&self->gate, standing);
        ext_gate_count(entry.turn, standing);
        if (!ext_is_closed(self)) { /* close() goes through the gate too */
            entry.how = EXT_THROUGH_GATE;
        } else {
            ext_gate_leave(&self->gate, entry.turn);
        }
        return entry;
    }
#endif
    ext_gate_check(&self->gate);
#ifndef Py_GIL_DISABLED
    if (standing != EXT_AWAY) { /* under the GIL, which close() needs too */
        entry.how = ext_is_closed(self) ? EXT_NOT_ENTERED : EXT_UNDER_GIL;
        return entry;
    }
#endif
    __atomic_fetch_add(&self->gate.in_flight, 1, __ATOMIC_SEQ_CST);
    if (!ext_is_closed(self)) {
        entry.how = EXT_COUNTED;
    } else {
        __atomic_fetch_sub(&self->gate.in_flight, 1, __ATOMIC_SEQ_CST);
    }
    return entry;
}

static inline void ext_write_leave(ext_filter *self, ext_entry entry) {
    if (entry.how == EXT_THROUGH_GATE) {
        ext_gate_leave(&self->gate, entry.turn);
    } else if (entry.how == EXT_COUNTED) {
        __atomic_fetch_sub(&self->gate.in_flight, 1, __ATOMIC_SEQ_CST);
    }
}

/* Set the bits of n hashed keys and add the number that were new to *added. `standing`: as for
 * ext_write_enter. Returns 0 if the filter is closed: nothing was written. */
static inline int ext_apply(ext_filter *self, const rbf_pair *pairs, size_t n, int standing, size_t *added) {
    ext_entry entry = ext_write_enter(self, standing);
    if (!entry.how) return 0;
    *added += rbf_filter_add_pairs(&self->params, self->words, pairs, n, self->concurrent);
    ext_write_leave(self, entry);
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

/* ---- a long call next to other writers of the same filter (SPEC 17 L10, L22) ----------------
 *
 * A call that works through more than EXT_DETACH_BYTES of pinned input leaves the GIL for it.
 * An add to a non-concurrent filter does so announced on the gate, with the mutex taken for
 * every chunk. While other threads write to the same filter that is the slower way for all of
 * them: each of their writes gives up the GIL and waits for the mutex, where under the GIL
 * alone a thread adds thousands of keys in one turn. With one thread adding single keys beside
 * one that added a million at a time, the first managed 39,000 adds a second that way and
 * 1.3 million in 1.0.0, where both shared the GIL.
 *
 * So a bulk add that hears a knock (ext_gate.c) after a chunk takes the GIL back and goes on
 * under it, pausing as T6a says. It cannot see whether the others are still writing, so after
 * EXT_PATIENCE_MIN pauses it leaves the GIL again; called back once more it sits through twice
 * as many before the next try, up to EXT_PATIENCE_MAX. */
#define EXT_PATIENCE_MIN 4
#define EXT_PATIENCE_MAX 64

typedef struct {
    ext_gate *gate;    /* where it is announced while it is away; NULL for a call that takes no mutex */
    PyThreadState *ts; /* its thread state while it works without the GIL, else NULL */
    int leaves;        /* 1 if this call works without the GIL where it may */
    uint32_t heard;    /* the gate's knocks when it last left the GIL */
    int calm;          /* pauses under the GIL since it was called back */
    int patience;      /* how many of them it sits through; 0 until it has been called back */
} ext_bulk;

/* Leaves the GIL, which it holds. `counted`: for the test hook; a pause is not a new release. */
static void ext_bulk_leave(ext_bulk *b, int counted) {
    if (b->gate != NULL) b->heard = ext_gate_announce(b->gate);
    b->ts = counted ? ext_detach() : PyEval_SaveThread();
}

/* Takes the GIL back, after its last write section so far. */
static void ext_bulk_return(ext_bulk *b) {
    if (b->ts == NULL) return;
    if (b->gate != NULL) ext_gate_withdraw(b->gate); /* while it waits for the GIL it is not at work */
    PyEval_RestoreThread(b->ts);
    b->ts = NULL;
}

/* `gate`: the gate of a non-concurrent filter this call adds to, else NULL. The pacer of a
 * call that leaves has to have begun (ext_pacer_begin). */
static inline void ext_bulk_begin(ext_bulk *b, ext_gate *gate, int leaves) {
    *b = (ext_bulk){gate, NULL, leaves, 0, 0, 0};
    if (leaves) ext_bulk_leave(b, 1);
}

/* Called between chunks by a call that has more to do. The first time it only begins (a call
 * that leaves the GIL has begun before); later it pauses if a pause is due: it looks at signals
 * and lets the threads that wait for the GIL have it. A call that is away comes back for that,
 * withdrawn from the gate meanwhile, and leaves again. Returns -1 with an exception set if a
 * signal handler raised; the call then holds the GIL. */
static int ext_bulk_pace(ext_bulk *b, ext_pacer *p) {
    if (b->gate != NULL && b->ts != NULL && __atomic_load_n(&b->gate->knocks, __ATOMIC_RELAXED) != b->heard) {
        ext_bulk_return(b); /* another writer needs the mutex for our sake: on under the GIL */
        EXT_COUNT(ext_called_back);
        b->calm = 0;
        b->patience = b->patience == 0                 ? EXT_PATIENCE_MIN
                      : b->patience < EXT_PATIENCE_MAX ? 2 * b->patience
                                                       : EXT_PATIENCE_MAX;
        p->due = ext_now() + p->period; /* T6a: counted from when it got the GIL */
        return 0;
    }
    if (p->period == 0) {
        ext_pacer_begin(p);
        return 0;
    }
    if (ext_now() < p->due) return 0;
    int away = b->ts != NULL;
    if (away && b->gate != NULL) ext_gate_withdraw(b->gate);
    EXT_COUNT_PAUSE(); /* after that: a test that sees the count knows what the gate says */
    if (away) PyEval_RestoreThread(b->ts);
    b->ts = NULL;
    int rc = PyErr_CheckSignals();
    int again = b->leaves && b->patience != 0 && ++b->calm >= b->patience; /* called back, and patient enough */
    if (rc == 0 && (away || again)) {
        ext_bulk_leave(b, again && !away);
    } else {
        PyThreadState *saved = PyEval_SaveThread();
        PyEval_RestoreThread(saved);
    }
    p->due = ext_now() + p->period;
    return rc;
}

static inline void ext_bulk_end(ext_bulk *b) { ext_bulk_return(b); }

/* How its next write section stands to the GIL (ext_gate.c). A bulk add that was called back
 * keeps the GIL when it finds the writer that called it still at its one key. If it gave the
 * GIL up for that chunk it would be announced itself, the other writer's next key would give
 * the GIL up for the mutex in turn, and the two went on like that: in a trial 26 to 361 of
 * the next 1,000 single adds needed the mutex. It knocks on nobody either: two bulk adds to
 * one filter would call each other back for the rest of their work. */
static inline int ext_bulk_standing(const ext_bulk *b) {
    return b->ts != NULL ? EXT_AWAY : b->patience != 0 ? EXT_STAYS_QUIETLY : EXT_MAY_GO;
}

/* The pause of a call that takes no gate. *ts is the saved thread state if the caller works
 * without the GIL, NULL if it holds it; it is NULL after a signal handler raised (-1). */
static inline int ext_pace(ext_pacer *p, PyThreadState **ts) {
    ext_bulk b = {NULL, *ts, *ts != NULL, 0, 0, 0};
    int rc = ext_bulk_pace(&b, p);
    *ts = b.ts;
    return rc;
}

/* A snapshot copies the whole payload. For a non-concurrent filter it keeps the one writer
 * out meanwhile (the GIL the caller holds, and the mutex where a writer works without the GIL),
 * so the copy is the filter at one moment and may be taken with memcpy. */
static inline ext_turn ext_copy_begin(ext_filter *self) {
    ext_gate_check(&self->gate);
    return self->concurrent ? (ext_turn){NULL, 0} : ext_gate_enter(&self->gate, EXT_STAYS);
}

static inline void ext_copy_end(ext_filter *self, ext_turn turn) { ext_gate_leave(&self->gate, turn); }

/* 1 if the payload may change under a copy that holds ext_copy_begin: lock-free writers, or
 * another process writing the file. Such a payload is copied a word at a time, each word with
 * one load (rbf_words_copy). */
static inline int ext_is_shared(const ext_filter *self) { return self->concurrent || self->file_backed; }

/* The payload into params.payload_bytes bytes at `dst`. */
static void ext_copy_payload(ext_filter *self, uint8_t *dst) {
    ext_turn turn = ext_copy_begin(self);
    if (ext_is_shared(self)) {
        rbf_words_copy(dst, self->words, (size_t)(self->params.payload_bytes / 8));
    } else {
        memcpy(dst, self->words, (size_t)self->params.payload_bytes);
    }
    ext_copy_end(self, turn);
}
