/* Who runs when. Included by _ext.c.
 *
 * The thread state. A call that holds every one of its inputs pinned - an exported buffer, an
 * immutable object it has a reference to, memory of its own - and has more than EXT_DETACH_BYTES
 * of them to work through gives up the thread state for that work (SPEC 17 L10): other Python
 * threads run meanwhile, on a build with a GIL too.
 *
 * The gate. What keeps the writers of one filter apart (SPEC 2.3):
 *
 *   concurrent=True    nothing: the atomic OR makes any number of writers safe. They count
 *                      themselves in and out, which is what close() waits for.
 *   concurrent=False   CPython 3.13 and later: the filter's own mutex, so these writers too
 *                      can work with the thread state released.
 *                      Before 3.13 (no public mutex): the GIL, which they keep.
 *
 * A write section is at most 256 keys long, calls nothing in Python and asks for no memory.
 * Readers never enter the gate.
 *
 * Where the GIL is enough (SPEC 17 L22). On a build with a GIL a writer that keeps the thread
 * state holds the GIL from the first to the last instruction of its write section, and so do the
 * calls that copy or close a filter. The GIL keeps all of those apart, as it did before there was
 * a mutex. What it cannot keep out is a thread that works without it. Such a thread says so on
 * the gate while it still has the GIL (ext_gate_announce) and takes that back after its last
 * write section, and before every pause in which it waits for the GIL to look at signals. A
 * thread under the GIL that finds nobody announced enters without the mutex:
 * nobody can become announced before it is done. Locking and unlocking the mutex for every add
 * cost 34 cycles of 162 on a Skylake core, which is why this is here. Without a GIL every writer
 * takes the mutex.
 *
 * A thread under the GIL that does find somebody announced needs the mutex. It may have to wait
 * for it, and the mutex goes to those who wait in the order they came. A thread that came with
 * the GIL gave it up to wait and has to get it back before it can use the mutex it was handed,
 * and until then every other writer waits behind it: the bulk add too, which needs no GIL. With
 * snapshots being taken of a filter that sixteen threads wrote to, a round of adds and removes
 * that takes 0.7 s took 6 s that way, and more than 34 s on a machine with more processors. So a
 * writer of one key or one chunk announces itself, gives up the GIL, takes the mutex, writes and
 * only then asks for the GIL again (ext_gate_step_out): the mutex is held for the write alone.
 * The calls that copy, clear, combine or close keep the GIL while they wait: what they read
 * besides the filter needs it.
 *
 * That is the slow way to write single keys, and it is meant to be rare. Whoever needs the mutex
 * for the sake of a thread that works without the GIL knocks on the gate (ext_gate_knock), and a
 * bulk add that hears it takes the GIL back and goes on under it, as every add did in 1.0.0
 * (ext_object.c, "A long call next to other writers"). The writer that knocked has the mutex
 * within a millisecond: a PyMutex is handed to a thread that has waited that long.
 *
 * The rule this rests on: whoever writes under a gate's mutex without holding the GIL is
 * announced on that gate. The dev build remembers for each thread the gate it is announced on
 * and counts the threads that take a mutex without the GIL and are not (ext_unannounced).
 *
 * After a fork. The child gets every filter as it stood at that instant: a mutex that another
 * thread held stays locked, a writer that was in flight stays counted, and neither thread
 * exists in the child. The core counts the forks behind a process (rbf_fork_epoch); a gate last
 * used under an older count is made new before it is used again (SPEC 17 L18). The bits are
 * what they were: of the up to 256 keys a writer had in hand, some are in and some are not.
 * A Scalable filter is the exception: a key there is bits and a count, and a fork waits for
 * the writer (rbf_fork_hold, SPEC 17 L21). */
#include <sched.h>

#define EXT_DETACH_BYTES 4096

#if PY_VERSION_HEX >= 0x030D0000
#define EXT_HAVE_MUTEX 1
#else
#define EXT_HAVE_MUTEX 0
#endif

#if EXT_HAVE_MUTEX && !defined(Py_GIL_DISABLED)
#define EXT_GIL_COVERS 1
#else
#define EXT_GIL_COVERS 0
#endif

#ifdef RBF_TESTING
static unsigned long ext_detaches;       /* read by a test hook, absent from a release build */
/* The next two are counted for each thread: a test asks what its own writes did. */
static __thread unsigned long ext_attached_locks; /* sections that came with the thread state and needed the mutex */
static __thread unsigned long ext_stepped_out;    /* those of them that gave up the thread state to wait for it */
static unsigned long ext_called_back;    /* bulk adds that took the GIL back because another writer knocked */
static unsigned long ext_unannounced;    /* threads that took a mutex without the GIL and had not said so */
static __thread const void *ext_said_on; /* the gate this thread is announced on */
#define EXT_COUNT(counter) ((void)__atomic_fetch_add(&(counter), 1, __ATOMIC_RELAXED))
#define EXT_SAID_ON(gate) ((void)(ext_said_on = (gate)))
#else
#define EXT_COUNT(counter) ((void)0)
#define EXT_SAID_ON(gate) ((void)0)
#endif
#define EXT_COUNT_DETACH() EXT_COUNT(ext_detaches)

static inline PyThreadState *ext_detach(void) {
    EXT_COUNT_DETACH();
    return PyEval_SaveThread();
}

/* The saved thread state, or NULL if the caller keeps it. */
static inline PyThreadState *ext_detach_if(int wanted) { return wanted ? ext_detach() : NULL; }

static inline void ext_attach(PyThreadState *ts) {
    if (ts != NULL) PyEval_RestoreThread(ts);
}

typedef struct {
    uint32_t epoch;     /* twice the fork count this state belongs to; odd while it is being made new */
    uint32_t in_flight; /* writers inside a write section that no lock covers */
    uint32_t away;      /* threads at work on the filter without the GIL; added to under the GIL */
    uint32_t knocks;    /* times a thread under the GIL needed the mutex for their sake */
#if EXT_HAVE_MUTEX
    PyMutex mutex; /* the writers of a non-concurrent filter, one at a time */
#endif
} ext_gate;

/* For an object nobody else has seen yet (zeroed memory: unlocked, nobody in flight). */
static inline void ext_gate_init(ext_gate *g) { g->epoch = rbf_fork_epoch() << 1; }

static void ext_gate_renew(ext_gate *g, uint32_t now) {
    for (;;) {
        uint32_t seen = __atomic_load_n(&g->epoch, __ATOMIC_SEQ_CST);
        if (seen == now << 1) return;
        if (seen == ((now << 1) | 1)) { /* another thread of this process is at it */
            sched_yield();
            continue;
        }
        /* An older count - also an odd one, left by a fork that caught its process half-way through here. */
        if (__atomic_compare_exchange_n(&g->epoch, &seen, (now << 1) | 1, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
#if EXT_HAVE_MUTEX
            g->mutex = (PyMutex){0};
#endif
            __atomic_store_n(&g->in_flight, 0, __ATOMIC_SEQ_CST);
            __atomic_store_n(&g->away, 0, __ATOMIC_RELAXED); /* the threads that were are not in this process */
            __atomic_store_n(&g->epoch, now << 1, __ATOMIC_SEQ_CST);
            return;
        }
    }
}

/* Before anything that locks the mutex or waits for the count. */
static inline void ext_gate_check(ext_gate *g) {
    uint32_t now = rbf_fork_epoch();
    if (__builtin_expect(__atomic_load_n(&g->epoch, __ATOMIC_RELAXED) != now << 1, 0)) ext_gate_renew(g, now);
}

/* Said with the GIL held by a thread that is about to give it up and will take this gate's
 * mutex without it. Returns the knocks there have been: one more means somebody waits. */
static inline uint32_t ext_gate_announce(ext_gate *g) {
    ext_gate_check(g); /* a count from before a fork is not added to */
    __atomic_fetch_add(&g->away, 1, __ATOMIC_SEQ_CST);
    EXT_SAID_ON(g);
    return __atomic_load_n(&g->knocks, __ATOMIC_RELAXED);
}

/* Said under the GIL by a thread that needs the mutex because somebody is announced. */
static inline void ext_gate_knock(ext_gate *g) { __atomic_fetch_add(&g->knocks, 1, __ATOMIC_RELAXED); }

/* Taken back after a write section and before the next, with or without the GIL: a thread under
 * the GIL that reads zero afterwards sees everything that thread wrote. No thread runs Python
 * code between the two, so none forks there: a signal handler runs in a pause, after this. */
static inline void ext_gate_withdraw(ext_gate *g) {
    __atomic_fetch_sub(&g->away, 1, __ATOMIC_SEQ_CST);
    EXT_SAID_ON(NULL);
}

/* A thread is about to take the mutex. Without the GIL it has to be announced. */
static inline void ext_gate_seen_locking(ext_gate *g) {
#if defined(RBF_TESTING) && EXT_GIL_COVERS
    if (PyThreadState_GetUnchecked() == NULL && ext_said_on != (const void *)g) EXT_COUNT(ext_unannounced);
#else
    (void)g;
#endif
}

/* The mutex, where there is one. Taken with or without the thread state: a thread that has to
 * wait for it gives up the thread state while it waits, so nobody waits for the GIL with the
 * mutex held by a thread that waits for it. */
static inline void ext_gate_lock(ext_gate *g) {
    ext_gate_check(g);
#if EXT_HAVE_MUTEX
    ext_gate_seen_locking(g);
    PyMutex_Lock(&g->mutex);
#endif
}

static inline void ext_gate_unlock(ext_gate *g) {
#if EXT_HAVE_MUTEX
    PyMutex_Unlock(&g->mutex);
#else
    (void)g;
#endif
}

/* How the caller of ext_gate_enter stands to the thread state. */
enum {
    EXT_AWAY = 0, /* it has given it up, and has announced itself if it is a writer */
    EXT_STAYS,    /* it holds it and what it does needs it: it waits for the mutex as it is */
    EXT_MAY_GO,   /* it holds it and its section needs none of it */
    EXT_STAYS_QUIETLY /* a bulk add that was called back: it keeps the GIL and calls nobody back in turn */
};

/* What ext_gate_enter did, which is what ext_gate_leave undoes. */
typedef struct {
    PyThreadState *ts; /* the thread state given up for the section, or NULL */
    int took;          /* 1 with the mutex held, 0 where the GIL covers the section */
} ext_turn;

#if EXT_GIL_COVERS
/* Somebody works on the filter without the GIL: the mutex is needed, and nobody shall wait for
 * the GIL with it. */
static __attribute__((noinline, cold)) ext_turn ext_gate_step_out(ext_gate *g) {
    (void)ext_gate_announce(g);
    EXT_COUNT(ext_stepped_out);
    ext_turn turn = {PyEval_SaveThread(), 1};
    ext_gate_seen_locking(g);
    PyMutex_Lock(&g->mutex);
    return turn;
}
#endif

/* Before a section that no other writer may share. */
static inline ext_turn ext_gate_enter(ext_gate *g, int standing) {
    (void)standing; /* without a GIL, and before there was a mutex, all three do the same */
    ext_gate_check(g);
#if EXT_GIL_COVERS
    if (standing != EXT_AWAY) {
        if (__builtin_expect(__atomic_load_n(&g->away, __ATOMIC_ACQUIRE) == 0, 1)) return (ext_turn){NULL, 0};
        if (standing != EXT_STAYS_QUIETLY) ext_gate_knock(g);
        if (standing == EXT_MAY_GO) return ext_gate_step_out(g);
    }
#endif
#if EXT_HAVE_MUTEX
    ext_gate_seen_locking(g);
    PyMutex_Lock(&g->mutex);
    return (ext_turn){NULL, 1};
#else
    return (ext_turn){NULL, 0};
#endif
}

static inline void ext_gate_leave(ext_gate *g, ext_turn turn) {
    if (turn.took) ext_gate_unlock(g);
    if (__builtin_expect(turn.ts != NULL, 0)) {
        ext_gate_withdraw(g);
        PyEval_RestoreThread(turn.ts);
    }
}

/* A writer that came with the thread state and needed the mutex all the same. */
static inline void ext_gate_count(ext_turn turn, int standing) {
    if (turn.took && standing != EXT_AWAY) EXT_COUNT(ext_attached_locks);
}
