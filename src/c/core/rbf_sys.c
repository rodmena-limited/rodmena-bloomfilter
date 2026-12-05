/* System shim implementation. See rbf_sys.h. */
#include "core/rbf_core.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

/* At or above this size payloads come from anonymous mmap: pages are zeroed
 * lazily by the kernel, so a huge sparse filter costs nothing until touched.
 * Sanitizer builds always use malloc so ASan can see overruns. */
#define RBF_MMAP_THRESHOLD ((size_t)1 << 20)

#ifdef RBF_TESTING
static struct {
    int armed;
    rbf_sys_id id;
    long countdown;
    int err;
} rbf_fault_state;
static unsigned long rbf_sys_call_count[RBF_SYS__COUNT];
static size_t rbf_sys_alloc_max;

RBF_INTERNAL void rbf_sys_note_alloc(size_t n) {
    size_t cur = __atomic_load_n(&rbf_sys_alloc_max, __ATOMIC_RELAXED);
    while (n > cur &&
           !__atomic_compare_exchange_n(&rbf_sys_alloc_max, &cur, n, 1,
                                        __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
    }
}

RBF_INTERNAL void rbf_fault_arm(rbf_sys_id id, long nth, int err) {
    rbf_fault_state.id = id;
    rbf_fault_state.countdown = nth;
    rbf_fault_state.err = err;
    rbf_fault_state.armed = 1;
}

RBF_INTERNAL void rbf_fault_disarm(void) { rbf_fault_state.armed = 0; }

RBF_INTERNAL int rbf_fault_hit(rbf_sys_id id) {
    __atomic_fetch_add(&rbf_sys_call_count[id], 1, __ATOMIC_RELAXED);
    if (!rbf_fault_state.armed || rbf_fault_state.id != id) return 0;
    if (--rbf_fault_state.countdown > 0) return 0;
    rbf_fault_state.armed = 0;
    errno = rbf_fault_state.err;
    return 1;
}

static struct {
    rbf_sys_id id;
    int err;
    long times;
} rbf_glitch_state;

RBF_INTERNAL void rbf_glitch_arm(rbf_sys_id id, int err, long times) {
    rbf_glitch_state.id = id;
    rbf_glitch_state.err = err;
    rbf_glitch_state.times = times;
}

RBF_INTERNAL void rbf_glitch_disarm(void) { rbf_glitch_state.times = 0; }

static int rbf_glitch_take(rbf_sys_id id, int failing) {
    if (rbf_glitch_state.times < 1 || rbf_glitch_state.id != id || (rbf_glitch_state.err != 0) != failing) return 0;
    rbf_glitch_state.times--;
    return 1;
}

RBF_INTERNAL int rbf_glitch_fails(rbf_sys_id id) {
    if (!rbf_glitch_take(id, 1)) return 0;
    errno = rbf_glitch_state.err;
    return 1;
}

RBF_INTERNAL int rbf_glitch_shortens(rbf_sys_id id) { return rbf_glitch_take(id, 0); }

RBF_INTERNAL unsigned long rbf_sys_calls(rbf_sys_id id) {
    return __atomic_load_n(&rbf_sys_call_count[id], __ATOMIC_RELAXED);
}

RBF_INTERNAL size_t rbf_sys_max_alloc(void) {
    return __atomic_load_n(&rbf_sys_alloc_max, __ATOMIC_RELAXED);
}

RBF_INTERNAL void rbf_sys_reset_stats(void) {
    for (int i = 0; i < RBF_SYS__COUNT; i++)
        __atomic_store_n(&rbf_sys_call_count[i], 0, __ATOMIC_RELAXED);
    __atomic_store_n(&rbf_sys_alloc_max, 0, __ATOMIC_RELAXED);
}
#endif /* RBF_TESTING */

RBF_INTERNAL size_t rbf_round_up_cacheline(size_t bytes) {
    return (bytes + RBF_CACHELINE - 1) & ~(size_t)(RBF_CACHELINE - 1);
}

static int rbf_alloc_uses_mmap(size_t bytes) {
#ifdef RBF_SANITIZE
    (void)bytes;
    return 0;
#else
    return bytes >= RBF_MMAP_THRESHOLD;
#endif
}

RBF_INTERNAL void *rbf_alloc_aligned(size_t bytes) {
    if (bytes == 0 || bytes > SIZE_MAX - RBF_CACHELINE) {
        errno = EINVAL;
        return NULL;
    }
    RBF_NOTE_ALLOC(bytes);
    if (RBF_FAULT(RBF_SYS_ALLOC)) return NULL;
    if (rbf_alloc_uses_mmap(bytes)) {
        void *m = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (m == MAP_FAILED) {
            errno = ENOMEM; /* one errno for "no memory", whatever the kernel said */
            return NULL;
        }
        return m;
    }
    size_t rounded = rbf_round_up_cacheline(bytes);
    void *p = NULL;
    int rc = posix_memalign(&p, RBF_CACHELINE, rounded);
    if (rc != 0) {
        errno = rc;
        return NULL;
    }
    memset(p, 0, rounded);
    return p;
}

RBF_INTERNAL void rbf_free_aligned(void *p, size_t bytes) {
    if (!p) return;
    if (rbf_alloc_uses_mmap(bytes))
        munmap(p, bytes);
    else
        free(p);
}

RBF_INTERNAL void *rbf_scratch_alloc(size_t bytes) {
    if (RBF_FAULT(RBF_SYS_SCRATCH)) return NULL;
    return malloc(bytes ? bytes : 1); /* POSIX: NULL with errno = ENOMEM on failure */
}

RBF_INTERNAL void rbf_scratch_free(void *p) { free(p); }
