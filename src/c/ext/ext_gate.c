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
 *   concurrent=False   CPython 3.13 and later: the filter's own mutex, on every build, so these
 *                      writers too can work with the thread state released.
 *                      Before 3.13 (no public mutex): the GIL, which they keep.
 *
 * A write section is at most 256 keys long, calls nothing in Python and asks for no memory.
 * Readers never enter the gate.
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

#ifdef RBF_TESTING
static unsigned long ext_detaches; /* read by a test hook, absent from a release build */
#define EXT_COUNT_DETACH() ((void)__atomic_fetch_add(&ext_detaches, 1, __ATOMIC_RELAXED))
#else
#define EXT_COUNT_DETACH() ((void)0)
#endif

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

/* The mutex, where there is one. Taken with or without the thread state: a thread that has to
 * wait for it gives up the thread state while it waits, so nobody waits for the GIL with the
 * mutex held by a thread that waits for it. */
static inline void ext_gate_lock(ext_gate *g) {
    ext_gate_check(g);
#if EXT_HAVE_MUTEX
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
