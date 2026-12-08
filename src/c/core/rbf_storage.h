/* File-backed filters: a live file is the 128-byte header (file type 2) followed by the
 * payload, mapped shared. No payload checksum: it could not be kept true while bits are set.
 *
 * Locks are flock(2) locks on the one descriptor a handle owns. Such a lock belongs to the open
 * file description, so a forked child would hold it too; every handle is therefore kept in a
 * registry, and a fork handler closes the descriptors in the child and marks the handles dead.
 * The mapping is not inherited by a child at all (MADV_DONTFORK). */
#ifndef RBF_STORAGE_H
#define RBF_STORAGE_H

typedef enum {
    RBF_LOCK_NONE = 0,  /* read-only handles */
    RBF_LOCK_SHARED,    /* concurrent writers, any number of them */
    RBF_LOCK_EXCLUSIVE, /* the one non-concurrent writer */
} rbf_lock;

typedef struct rbf_file {
    int fd;                /* -1: closed, dead or never opened */
    uint8_t *base;         /* the mapping, header first; NULL: none */
    size_t file_bytes;     /* 128 + payload */
    size_t reserved_bytes; /* address space taken: the file rounded up to pages, and a guard page */
    int readonly;
    uint32_t dead;         /* set in a forked child: nothing here may be touched any more */
    uint32_t *fork_flag;   /* if not NULL, set to RBF_FORK_FLAG in a forked child (the owner's closed flag) */
    struct rbf_file *prev, *next; /* registry */
    bool registered;
    unsigned version_seen; /* after RBF_E_VERSION from rbf_file_open: the format version the file declares */
} rbf_file;

#define RBF_FORK_FLAG 2

/* How many forks lie between the first process that loaded the library and this one: 0 there, one
 * more in every child. What a process inherits from its parent's other threads - a lock one of
 * them held, a count of them - belongs to an older number (SPEC 17 L18). Counted from the first
 * rbf_fork_watch() or the first file opened; rbf_fork_watch returns -1 if the handler could not
 * be installed (ENOMEM). */
RBF_INTERNAL int rbf_fork_watch(void);
RBF_INTERNAL uint32_t rbf_fork_epoch(void);

/* A hold keeps fork() out while fields that belong together are changed (SPEC 17 L21): no fork
 * copies the process while a thread is between rbf_fork_hold() and rbf_fork_release(). Inside,
 * a thread takes no lock, does not wait and does not fork. Works once rbf_fork_watch() has
 * installed the handlers; before that a fork does not wait. */
RBF_INTERNAL uint32_t *rbf_fork_hold(void);
RBF_INTERNAL void rbf_fork_release(uint32_t *hold);
#define RBF_NFS_SUPER_MAGIC 0x6969

/* Make *f an empty handle (no descriptor, no mapping). */
RBF_INTERNAL void rbf_file_init(rbf_file *f);

/* Create the file for a filter with parameters *p and map it. The file appears at `path`
 * complete or not at all. RBF_E_OS: errno says what failed (EEXIST: the path is taken);
 * RBF_E_NFS. On any failure nothing is left: no file, no descriptor, no mapping. */
RBF_INTERNAL rbf_status rbf_file_create(rbf_file *f, const char *path, const rbf_params *p, rbf_lock lock);

/* Open and map a live file of the given kind, after validating its header and length.
 * RBF_E_OS (errno), RBF_E_LOCKED, RBF_E_NFS, RBF_E_KIND (*p is filled: the caller can say which
 * kind the file holds), or any status of rbf_header_decode, RBF_E_FILETYPE, RBF_E_LENGTH.
 * lock must be RBF_LOCK_NONE exactly when readonly. */
RBF_INTERNAL rbf_status rbf_file_open(rbf_file *f, const char *path, int readonly, rbf_lock lock, uint8_t kind,
                                      rbf_params *p);

static inline uint64_t *rbf_file_words(const rbf_file *f) { return (uint64_t *)(void *)(f->base + RBF_HEADER_BYTES); }

/* msync(MS_SYNC) over the whole mapping. 0, or -1 with errno. Nothing to do (0) for a
 * read-only, closed or dead handle. */
RBF_INTERNAL int rbf_file_flush(rbf_file *f);

/* Flush, unlock, close the descriptor and leave the registry. The mapping stays until
 * rbf_file_release. 0, or -1 with errno if the flush failed (the handle is closed either way).
 * Safe to call twice, and on a dead handle (does nothing). */
RBF_INTERNAL int rbf_file_close(rbf_file *f);

/* Close if still open, then unmap. A dead handle is left alone. */
RBF_INTERNAL void rbf_file_release(rbf_file *f);

/* ---- Snapshot files (save / load) -------------------------------------------------------- */

/* Write a snapshot of (p, words) to `path` through a temporary file in the same directory and
 * a rename: the path holds what it held before or the complete snapshot, never a part of one.
 * The checksum is taken over what is written, so the file verifies even if bits are being set
 * meanwhile. own: a file-backed handle whose file must not be replaced (or NULL).
 * RBF_E_OS (errno), RBF_E_OWNFILE. No temporary file is left behind. */
RBF_INTERNAL rbf_status rbf_snapshot_save(const char *path, const rbf_params *p, const uint64_t *words,
                                          const rbf_file *own);
/* What keeps the one writer of a payload out while a block of it is copied. */
typedef struct {
    void (*enter)(void *owner);
    void (*leave)(void *owner);
    void *owner;
} rbf_guard;
/* The same with `guard` (or NULL) entered for the copy of each block of 1 MiB and left again
 * before that block is written: no lock is held across file I/O. */
RBF_INTERNAL rbf_status rbf_snapshot_save_guarded(const char *path, const rbf_params *p, const uint64_t *words,
                                                  const rbf_file *own, const rbf_guard *guard);

typedef struct {
    int fd; /* -1: not open */
    rbf_params params;
    unsigned version_seen; /* after RBF_E_VERSION */
} rbf_snapshot_file;

/* Open a snapshot file and verify all of it - header, length, payload checksum - reading the
 * payload through a small buffer: nothing is allocated for a file that does not verify.
 * RBF_E_OS (errno), RBF_E_KIND (params is filled), or any status of rbf_snapshot_check. On
 * failure nothing is left open. */
RBF_INTERNAL rbf_status rbf_snapshot_open(rbf_snapshot_file *s, const char *path, uint8_t kind);
/* Read the payload into `words` (params.payload_bytes of room), checking the checksum once
 * more: the file may have changed since it was verified. RBF_E_OS, RBF_E_PAYLOAD, RBF_E_LENGTH. */
RBF_INTERNAL rbf_status rbf_snapshot_read(rbf_snapshot_file *s, uint64_t *words);
RBF_INTERNAL void rbf_snapshot_close(rbf_snapshot_file *s);

#ifdef RBF_TESTING
/* Pretend every file system is of this type (0: ask the kernel). */
RBF_INTERNAL void rbf_storage_test_fs_type(long type);
/* Called once, after the lock is taken and before the path is checked against the descriptor. */
RBF_INTERNAL void rbf_storage_test_before_stat(void (*hook)(void));
/* Behave as on a kernel or file system that lacks these (0: lacks nothing). Without O_TMPFILE
 * create goes through a named temporary file; without fallocate it writes the space out. */
#define RBF_LACKS_TMPFILE 1U
#define RBF_LACKS_FALLOCATE 2U
RBF_INTERNAL void rbf_storage_test_lacks(unsigned what);
/* How many handles the registry holds. */
RBF_INTERNAL size_t rbf_storage_registered(void);
#endif

#endif
