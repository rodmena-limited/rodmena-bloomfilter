/* System shim: every allocation and system call the core makes goes through
 * here so tests can count calls and make the n-th one fail (RBF_TESTING).
 * In release builds the hooks compile to nothing. */
#ifndef RBF_SYS_H
#define RBF_SYS_H

typedef enum {
    RBF_SYS_ALLOC = 0,
    RBF_SYS_SCRATCH,
    RBF_SYS_OPEN,
    RBF_SYS_PREAD,
    RBF_SYS_WRITE,
    RBF_SYS_FSTAT,
    RBF_SYS_STAT,
    RBF_SYS_FALLOCATE,
    RBF_SYS_MMAP,
    RBF_SYS_MSYNC,
    RBF_SYS_FLOCK,
    RBF_SYS_FSYNC,
    RBF_SYS_LINK,
    RBF_SYS_RENAME,
    RBF_SYS_FSTATFS,
    RBF_SYS_MADVISE,
    RBF_SYS__COUNT
} rbf_sys_id;

RBF_INTERNAL size_t rbf_round_up_cacheline(size_t bytes);
/* Zeroed, 64-byte-aligned memory. NULL with errno set on failure. */
RBF_INTERNAL void *rbf_alloc_aligned(size_t bytes);
RBF_INTERNAL void rbf_free_aligned(void *p, size_t bytes);

/* Short-lived scratch memory (encoded keys, copy buffers): plain malloc, unzeroed.
 * NULL with errno = ENOMEM on failure. A zero-byte request returns a valid pointer. */
RBF_INTERNAL void *rbf_scratch_alloc(size_t bytes);
RBF_INTERNAL void rbf_scratch_free(void *p);

#ifdef RBF_TESTING
/* Make the nth call (1-based, counted from now) with this id fail once. */
RBF_INTERNAL void rbf_fault_arm(rbf_sys_id id, long nth, int err);
RBF_INTERNAL void rbf_fault_disarm(void);
/* Returns 1 (and sets errno) if this call must fail. Also counts the call. */
RBF_INTERNAL int rbf_fault_hit(rbf_sys_id id);
RBF_INTERNAL unsigned long rbf_sys_calls(rbf_sys_id id);
RBF_INTERNAL size_t rbf_sys_max_alloc(void);
RBF_INTERNAL void rbf_sys_reset_stats(void);
#define RBF_FAULT(id) rbf_fault_hit(id)
#define RBF_NOTE_ALLOC(n) rbf_sys_note_alloc(n)
#else
#define RBF_FAULT(id) 0
#define RBF_NOTE_ALLOC(n) ((void)0)
#endif

#endif
