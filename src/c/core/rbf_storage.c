/* File-backed filters. See rbf_storage.h. */
#include "core/rbf_core.h"

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#ifdef RBF_TESTING
static unsigned rbf_storage_lacks;
static void (*rbf_storage_stat_hook)(void);
RBF_INTERNAL void rbf_storage_test_lacks(unsigned what) { rbf_storage_lacks = what; }
RBF_INTERNAL void rbf_storage_test_before_stat(void (*hook)(void)) { rbf_storage_stat_hook = hook; }
#define RBF_LACKS(what) ((rbf_storage_lacks & (what)) != 0)
#else
#define RBF_LACKS(what) 0
#endif

/* ---- The registry: every handle that owns a descriptor --------------------------------- */

/* Holds are counted in a few places and a thread always uses the same one, so threads that
 * change different filters seldom write to the same cache line. */
#define RBF_FORK_PLACES 8
#define RBF_FORK_PLACE_WORDS 16 /* 64 bytes of uint32_t: a cache line each */

static struct {
    pthread_mutex_t lock;
    rbf_file *head;
    size_t count;
    bool handlers;    /* the fork handlers are installed */
    uint32_t epoch;   /* forks between the first process and this one (rbf_fork_epoch) */
    uint32_t forking; /* threads of this process that are inside fork() */
    uint32_t inside[RBF_FORK_PLACES * RBF_FORK_PLACE_WORDS]; /* threads inside a hold, by place */
} rbf_registry = {.lock = PTHREAD_MUTEX_INITIALIZER};

/* A hold: the caller is about to change fields that belong together, and a fork must not copy
 * the process in between (SPEC 17 L21). fork() waits until nobody is inside one, and a hold
 * asked for while a fork is under way begins after it. Inside a hold a thread takes no lock,
 * does not wait and does not fork. Returns what rbf_fork_release wants back.
 *
 * The thread says it is inside and then looks for a fork; fork() says it is under way and then
 * looks for threads inside. Whatever the order, one of the two sees the other. */
RBF_INTERNAL uint32_t *rbf_fork_hold(void) {
    uintptr_t self = (uintptr_t)pthread_self();
    size_t place = (size_t)(((uint64_t)self * 0x9E3779B97F4A7C15ULL) >> 61); /* 0 to RBF_FORK_PLACES - 1 */
    uint32_t *inside = &rbf_registry.inside[place * RBF_FORK_PLACE_WORDS];
    for (;;) {
        __atomic_fetch_add(inside, 1, __ATOMIC_SEQ_CST);
        if (__atomic_load_n(&rbf_registry.forking, __ATOMIC_SEQ_CST) == 0) return inside;
        __atomic_fetch_sub(inside, 1, __ATOMIC_SEQ_CST);
        while (__atomic_load_n(&rbf_registry.forking, __ATOMIC_SEQ_CST) != 0) sched_yield();
    }
}

RBF_INTERNAL void rbf_fork_release(uint32_t *hold) { __atomic_fetch_sub(hold, 1, __ATOMIC_SEQ_CST); }

/* fork() waits for the holds to end, then takes the lock, so the child's copy of the list and
 * of every filter is never half-changed. */
static void rbf_registry_before_fork(void) {
    __atomic_fetch_add(&rbf_registry.forking, 1, __ATOMIC_SEQ_CST);
    for (size_t place = 0; place < RBF_FORK_PLACES; place++) {
        while (__atomic_load_n(&rbf_registry.inside[place * RBF_FORK_PLACE_WORDS], __ATOMIC_SEQ_CST) != 0) sched_yield();
    }
    pthread_mutex_lock(&rbf_registry.lock);
}

static void rbf_registry_in_parent(void) {
    pthread_mutex_unlock(&rbf_registry.lock);
    __atomic_fetch_sub(&rbf_registry.forking, 1, __ATOMIC_SEQ_CST);
}

/* In the child: give up every descriptor (the lock would otherwise be held for as long as the
 * child lives) and mark the handles dead. The mappings were not inherited. */
static void rbf_registry_in_child(void) {
    for (rbf_file *f = rbf_registry.head, *next; f != NULL; f = next) {
        next = f->next;
        close(f->fd);
        f->fd = -1;
        f->base = NULL;
        f->reserved_bytes = 0;
        f->registered = false;
        f->prev = f->next = NULL;
        f->dead = 1;
        if (f->fork_flag != NULL) __atomic_store_n(f->fork_flag, RBF_FORK_FLAG, __ATOMIC_SEQ_CST);
    }
    rbf_registry.head = NULL;
    rbf_registry.count = 0;
    __atomic_fetch_add(&rbf_registry.epoch, 1, __ATOMIC_SEQ_CST);
    pthread_mutex_init(&rbf_registry.lock, NULL);
    /* The one thread of the child is this one, and it is not inside fork() any more. Another
     * thread of the parent may have been inside fork() as well: its count goes too. */
    memset(rbf_registry.inside, 0, sizeof rbf_registry.inside);
    __atomic_store_n(&rbf_registry.forking, 0, __ATOMIC_SEQ_CST);
}

/* Install the fork handlers once. Called with the registry locked. 0, or -1 with errno set. */
static int rbf_registry_watch(void) {
    if (rbf_registry.handlers) return 0;
    if (pthread_atfork(rbf_registry_before_fork, rbf_registry_in_parent, rbf_registry_in_child) != 0) {
        errno = ENOMEM;
        return -1;
    }
    rbf_registry.handlers = true;
    return 0;
}

RBF_INTERNAL int rbf_fork_watch(void) {
    pthread_mutex_lock(&rbf_registry.lock);
    int rc = rbf_registry_watch(), saved = errno;
    pthread_mutex_unlock(&rbf_registry.lock);
    errno = saved;
    return rc;
}

RBF_INTERNAL uint32_t rbf_fork_epoch(void) { return __atomic_load_n(&rbf_registry.epoch, __ATOMIC_RELAXED); }

/* Open a descriptor and enter the handle in the registry as one step: a fork in between
 * would give the child a descriptor nobody closes, and with it a share in the lock. */
static int rbf_registry_open(rbf_file *f, const char *path, int flags, mode_t mode) {
    int rc = -1, saved;
    pthread_mutex_lock(&rbf_registry.lock);
    if (rbf_registry_watch() == 0) {
        f->fd = rbf_sys_open(path, flags, mode);
        if (f->fd >= 0) {
            f->prev = NULL;
            f->next = rbf_registry.head;
            if (f->next != NULL) f->next->prev = f;
            rbf_registry.head = f;
            rbf_registry.count++;
            f->registered = true;
            rc = 0;
        }
    }
    saved = errno;
    pthread_mutex_unlock(&rbf_registry.lock);
    errno = saved;
    return rc;
}

/* Unlock, close the descriptor and leave the registry. */
static void rbf_registry_close(rbf_file *f) {
    pthread_mutex_lock(&rbf_registry.lock);
    if (f->registered) {
        flock(f->fd, LOCK_UN); /* said out loud: close alone would not unlock a description shared with a child */
        close(f->fd);
        if (f->prev != NULL) f->prev->next = f->next;
        if (f->next != NULL) f->next->prev = f->prev;
        if (rbf_registry.head == f) rbf_registry.head = f->next;
        rbf_registry.count--;
        f->prev = f->next = NULL;
        f->registered = false;
        f->fd = -1;
    }
    pthread_mutex_unlock(&rbf_registry.lock);
}

#ifdef RBF_TESTING
RBF_INTERNAL size_t rbf_storage_registered(void) {
    pthread_mutex_lock(&rbf_registry.lock);
    size_t n = rbf_registry.count;
    pthread_mutex_unlock(&rbf_registry.lock);
    return n;
}
#endif

/* ---- Pieces shared by create and open -------------------------------------------------- */

RBF_INTERNAL void rbf_file_init(rbf_file *f) {
    memset(f, 0, sizeof *f);
    f->fd = -1;
}

/* Undo everything a failed create or open has done to *f. errno is kept. */
static void rbf_file_abandon(rbf_file *f) {
    int saved = errno;
    rbf_registry_close(f);
    if (f->base != NULL) munmap(f->base, f->reserved_bytes);
    rbf_file_init(f);
    errno = saved;
}

static rbf_status rbf_take_lock(int fd, rbf_lock lock) {
    long fs_type = 0;
    if (lock == RBF_LOCK_NONE) return RBF_OK;
    if (rbf_sys_fs_type(fd, &fs_type) != 0) return RBF_E_OS;
    if (fs_type == RBF_NFS_SUPER_MAGIC) return RBF_E_NFS;
    if (rbf_sys_flock(fd, lock == RBF_LOCK_SHARED ? (LOCK_SH | LOCK_NB) : (LOCK_EX | LOCK_NB)) == 0) return RBF_OK;
    return errno == EWOULDBLOCK ? RBF_E_LOCKED : RBF_E_OS;
}

/* Map the file from its first byte. The address range is taken first, one page longer than
 * the file needs, and that last page stays inaccessible: a read past the end faults at once
 * instead of reading whatever happens to be mapped next. */
static int rbf_map(rbf_file *f, int readonly) {
    size_t page = (size_t)sysconf(_SC_PAGESIZE);
    size_t mapped = (f->file_bytes + page - 1) / page * page;
    void *area = rbf_sys_mmap(NULL, mapped + page, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1);
    if (area == MAP_FAILED) return -1;
    f->base = area;
    f->reserved_bytes = mapped + page;
    f->readonly = readonly;
    if (rbf_sys_mmap(area, f->file_bytes, readonly ? PROT_READ : PROT_READ | PROT_WRITE, MAP_SHARED | MAP_FIXED,
                     f->fd) == MAP_FAILED) {
        return -1;
    }
    return rbf_sys_madvise(area, f->reserved_bytes, MADV_DONTFORK);
}

/* ---- create ---------------------------------------------------------------------------- */

static int rbf_reserve(int fd, size_t bytes) {
    static const uint8_t zeros[1 << 16];
    if (!RBF_LACKS(RBF_LACKS_FALLOCATE)) {
        if (rbf_sys_fallocate(fd, (off_t)bytes) == 0) return 0;
        if (errno != EOPNOTSUPP) return -1;
    }
    for (size_t done = 0; done < bytes;) { /* no fallocate here (musl on some file systems): write it out */
        size_t n = bytes - done < sizeof zeros ? bytes - done : sizeof zeros;
        if (rbf_sys_pwrite_full(fd, zeros, n, (off_t)done) != 0) return -1;
        done += n;
    }
    return 0;
}

/* Make the new directory entry durable. EINVAL: a file system that cannot sync a directory. */
static int rbf_sync_dir(const char *dir) {
    int fd = rbf_sys_open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
    if (fd < 0) return -1;
    int rc = rbf_sys_fsync(fd), saved = errno;
    close(fd);
    errno = saved;
    return rc != 0 && errno != EINVAL ? -1 : 0;
}

/* The directory a path is in: "." for a bare name, "/" for "/name". dir: strlen(path) + 2 bytes. */
static void rbf_path_dir(const char *path, char *dir) {
    const char *slash = strrchr(path, '/');
    if (slash == NULL) {
        memcpy(dir, ".", 2);
        return;
    }
    size_t n = slash == path ? 1 : (size_t)(slash - path);
    memcpy(dir, path, n);
    dir[n] = '\0';
}

/* A fresh name for a temporary file in `dir`; the caller opens it with O_EXCL and asks again
 * if it exists. */
static unsigned rbf_temp_counter; /* one of the two pieces of process-wide state (tools/check_globals.py) */

static void rbf_temp_name(const char *dir, char *name, size_t size) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    unsigned long long salt = (unsigned long long)now.tv_nsec ^ ((unsigned long long)now.tv_sec << 30U);
    salt += __atomic_fetch_add(&rbf_temp_counter, 1, __ATOMIC_RELAXED);
    snprintf(name, size, "%s/.rbf-%ld-%llx.tmp", dir, (long)getpid(), salt);
}
#define RBF_TEMP_ROOM 64 /* what rbf_temp_name adds to the directory's length */
#define RBF_PATH_MAX 65535 /* a longer path is refused before memory is asked for its directory */

/* strlen(path), or RBF_PATH_MAX + 1 with errno = ENAMETOOLONG for a path longer than any
 * file system takes. */
static size_t rbf_path_length(const char *path) {
    size_t length = strnlen(path, RBF_PATH_MAX + 1);
    if (length > RBF_PATH_MAX) errno = ENAMETOOLONG;
    return length;
}

/* A file under a temporary name in `dir`, for kernels and file systems without O_TMPFILE. */
static int rbf_open_named(rbf_file *f, const char *dir, char *name, size_t size) {
    for (int attempt = 0; attempt < 16; attempt++) {
        rbf_temp_name(dir, name, size);
        if (rbf_registry_open(f, name, O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC, 0600) == 0) return 0;
        if (errno != EEXIST) break;
    }
    return -1;
}

/* One attempt. anonymous: the file has no name until it is complete (O_TMPFILE); otherwise it
 * is built under a temporary name. *retry is set when the anonymous way is not available. */
static rbf_status rbf_create_once(rbf_file *f, const char *path, const rbf_params *p, rbf_lock lock, bool anonymous,
                                  bool *retry) {
    uint8_t header[RBF_HEADER_BYTES];
    size_t length = rbf_path_length(path), room = length + RBF_TEMP_ROOM;
    bool named = false, linked = false;
    int saved;
    rbf_status status = RBF_E_OS;
    rbf_file_init(f);
    if (length > RBF_PATH_MAX) return RBF_E_OS;
    char *dir = rbf_scratch_alloc(length + 2), *temp = dir != NULL ? rbf_scratch_alloc(room) : NULL;
    if (temp == NULL) {
        rbf_scratch_free(dir);
        return RBF_E_OS;
    }
    rbf_path_dir(path, dir);
    f->file_bytes = RBF_HEADER_BYTES + (size_t)p->payload_bytes;
    if (anonymous) {
        if (rbf_registry_open(f, dir, O_TMPFILE | O_RDWR | O_CLOEXEC, 0600) != 0) {
            *retry = errno == EOPNOTSUPP || errno == EISDIR; /* file system or kernel without O_TMPFILE */
            goto fail;
        }
    } else {
        if (rbf_open_named(f, dir, temp, room) != 0) goto fail;
        named = true;
    }
    if (rbf_reserve(f->fd, f->file_bytes) != 0) goto fail;
    rbf_header_encode(p, RBF_FILE_LIVE, header);
    if (rbf_sys_pwrite_full(f->fd, header, sizeof header, 0) != 0) goto fail;
    if (rbf_sys_fsync(f->fd) != 0) goto fail;
    status = rbf_take_lock(f->fd, lock); /* before the file has a name: nobody can get in first */
    if (status != RBF_OK) goto fail;
    status = RBF_E_OS;
    if (rbf_map(f, 0) != 0) goto fail;
    if (named) {
        if (rbf_sys_link(temp, path) != 0) goto fail; /* link, not rename: an existing file is never replaced */
        linked = true;
        unlink(temp);
        named = false;
    } else {
        if (rbf_sys_link_fd(f->fd, path) != 0) {
            *retry = errno == ENOENT; /* no /proc to name the file through (or the directory is gone) */
            goto fail;
        }
        linked = true;
    }
    if (rbf_sync_dir(dir) != 0) goto fail;
    rbf_scratch_free(temp);
    rbf_scratch_free(dir);
    return RBF_OK;
fail:
    saved = errno;
    if (linked) unlink(path);
    if (named) unlink(temp);
    rbf_file_abandon(f);
    rbf_scratch_free(temp);
    rbf_scratch_free(dir);
    errno = saved;
    return status;
}

RBF_INTERNAL rbf_status rbf_file_create(rbf_file *f, const char *path, const rbf_params *p, rbf_lock lock) {
    bool retry = false;
    rbf_status status = RBF_E_OS;
    if (!RBF_LACKS(RBF_LACKS_TMPFILE)) {
        status = rbf_create_once(f, path, p, lock, true, &retry);
        if (!retry) return status;
    }
    return rbf_create_once(f, path, p, lock, false, &retry);
}

/* ---- open ------------------------------------------------------------------------------ */

RBF_INTERNAL rbf_status rbf_file_open(rbf_file *f, const char *path, int readonly, rbf_lock lock, uint8_t kind,
                                      rbf_params *p) {
    uint8_t header[RBF_HEADER_BYTES], file_type = 0;
    struct stat st, at_path;
    rbf_params found;
    size_t got = 0;
    rbf_status status = RBF_E_OS;
    rbf_file_init(f);
    /* O_NONBLOCK: a FIFO at the path must not hang the caller. It means nothing for a regular file. */
    int flags = readonly ? (O_RDONLY | O_CLOEXEC | O_NONBLOCK) : (O_RDWR | O_CLOEXEC | O_NONBLOCK);
    if (rbf_registry_open(f, path, flags, 0) != 0) goto fail;
    if (rbf_sys_fstat(f->fd, &st) != 0) goto fail;
    if (!S_ISREG(st.st_mode)) {
        errno = S_ISDIR(st.st_mode) ? EISDIR : EINVAL;
        goto fail;
    }
    if (rbf_sys_pread_full(f->fd, header, sizeof header, 0, &got) != 0) goto fail;
    status = got < sizeof header ? RBF_E_SHORT : rbf_header_decode(header, &found, &file_type);
    if (status != RBF_OK) goto fail;
    status = RBF_E_FILETYPE;
    if (file_type != RBF_FILE_LIVE) goto fail;
    status = RBF_E_LENGTH; /* everything is checked on the bytes read, before anything is mapped */
    if ((uint64_t)st.st_size != RBF_HEADER_BYTES + found.payload_bytes) goto fail;
    *p = found;
    status = RBF_E_KIND;
    if (found.kind != kind) goto fail;
    status = rbf_take_lock(f->fd, lock);
    if (status != RBF_OK) goto fail;
    status = RBF_E_OS;
    if (lock != RBF_LOCK_NONE) { /* is the file we locked still the one at the path? */
#ifdef RBF_TESTING
        void (*hook)(void) = rbf_storage_stat_hook;
        rbf_storage_stat_hook = NULL;
        if (hook != NULL) hook();
#endif
        if (rbf_sys_stat(path, &at_path) != 0) goto fail;
        if (at_path.st_dev != st.st_dev || at_path.st_ino != st.st_ino) {
            errno = ESTALE;
            goto fail;
        }
    }
    /* A file that was copied or restored may be sparse: a writer gets its blocks now, so that a
     * full disk is an error here and not a SIGBUS at some later add. Where the file system
     * cannot reserve, the file is opened as it is. */
    if (!readonly && rbf_sys_fill_holes(f->fd, st.st_size) != 0 && errno != EOPNOTSUPP) goto fail;
    f->file_bytes = (size_t)st.st_size;
    if (rbf_map(f, readonly) != 0) goto fail;
    return RBF_OK;
fail:
    rbf_file_abandon(f);
    if (status == RBF_E_VERSION) f->version_seen = rbf_header_version(header);
    return status;
}

/* ---- flush, close, release ------------------------------------------------------------- */

RBF_INTERNAL int rbf_file_flush(rbf_file *f) {
    if (f->dead || f->fd < 0 || f->readonly) return 0;
    return rbf_sys_msync(f->base, f->file_bytes);
}

/* On a handle that is closed already, or dead, both steps do nothing. */
RBF_INTERNAL int rbf_file_close(rbf_file *f) {
    int rc = rbf_file_flush(f), saved = errno;
    rbf_registry_close(f);
    errno = saved;
    return rc;
}

RBF_INTERNAL void rbf_file_release(rbf_file *f) {
    if (f->dead) return; /* in a forked child: the descriptor is closed and nothing is mapped */
    int saved = errno;
    (void)rbf_file_close(f);
    if (f->base != NULL) munmap(f->base, f->reserved_bytes);
    f->base = NULL;
    f->reserved_bytes = 0;
    errno = saved;
}
