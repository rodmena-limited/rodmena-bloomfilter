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
/* A glitch is what a kernel may do and a test cannot otherwise provoke. Where a fault fails a
 * wrapper before it reaches the kernel, a glitch stands in for the call itself, inside the
 * wrapper's own retry loop: the next `times` calls of this kind fail with `err` (EINTR, EEXIST,
 * ...), or with err == 0 each read or write moves a single byte. */
RBF_INTERNAL void rbf_glitch_arm(rbf_sys_id id, int err, long times);
RBF_INTERNAL void rbf_glitch_disarm(void);
RBF_INTERNAL int rbf_glitch_fails(rbf_sys_id id);    /* 1, with errno set: this call fails */
RBF_INTERNAL int rbf_glitch_shortens(rbf_sys_id id); /* 1: this read or write moves one byte */
#define RBF_FAULT(id) rbf_fault_hit(id)
/* A system call, or its failure if a glitch says so: -1 with errno set, or the errno itself. */
#define RBF_GLITCHED(id, call) (rbf_glitch_fails(id) ? -1 : (call))
#define RBF_GLITCHED_ERRNO(id, call) (rbf_glitch_fails(id) ? errno : (call))
/* How much a read or write may ask for: all of it, or one byte if a glitch says so. */
#define RBF_GLITCH_SHORTENED(id, n) (rbf_glitch_shortens(id) ? (size_t)1 : (n))
#define RBF_NOTE_ALLOC(n) rbf_sys_note_alloc(n)
#else
#define RBF_FAULT(id) 0
#define RBF_GLITCHED(id, call) (call)
#define RBF_GLITCHED_ERRNO(id, call) (call)
#define RBF_GLITCH_SHORTENED(id, n) (n)
#define RBF_NOTE_ALLOC(n) ((void)0)
#endif

#endif
