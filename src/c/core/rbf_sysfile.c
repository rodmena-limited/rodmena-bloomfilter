/* The file system calls of rbf_storage.c, each behind a fault point (rbf_sys.h): a test can make
 * the n-th call of a kind fail with an errno of its choice, or have the kernel interrupt a call
 * or move fewer bytes than asked (a glitch). All return -1 with errno on failure.
 * close, unlink and munmap are not here: they are used on the way out and cannot be allowed
 * to fail the clean-up. */
#include "core/rbf_core.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <unistd.h>

#ifdef RBF_TESTING
static long rbf_sys_fake_fs_type;
RBF_INTERNAL void rbf_storage_test_fs_type(long type) { rbf_sys_fake_fs_type = type; }
#endif

static int rbf_sys_open(const char *path, int flags, mode_t mode) {
    int fd;
    if (RBF_FAULT(RBF_SYS_OPEN)) return -1;
    do {
        fd = RBF_GLITCHED(RBF_SYS_OPEN, open(path, flags, mode));
    } while (fd < 0 && errno == EINTR);
    return fd;
}

/* Read up to n bytes at `offset`; *got is less than n only at the end of the file. */
static int rbf_sys_pread_full(int fd, uint8_t *out, size_t n, off_t offset, size_t *got) {
    if (RBF_FAULT(RBF_SYS_PREAD)) return -1;
    for (*got = 0; *got < n;) {
        size_t want = RBF_GLITCH_SHORTENED(RBF_SYS_PREAD, n - *got);
        ssize_t r = RBF_GLITCHED(RBF_SYS_PREAD, pread(fd, out + *got, want, offset + (off_t)*got));
        if (r < 0 && errno == EINTR) continue;
        if (r < 0) return -1;
        if (r == 0) break;
        *got += (size_t)r;
    }
    return 0;
}

static int rbf_sys_pwrite_full(int fd, const uint8_t *data, size_t n, off_t offset) {
    if (RBF_FAULT(RBF_SYS_WRITE)) return -1;
    for (size_t done = 0; done < n;) {
        size_t want = RBF_GLITCH_SHORTENED(RBF_SYS_WRITE, n - done);
        ssize_t w = RBF_GLITCHED(RBF_SYS_WRITE, pwrite(fd, data + done, want, offset + (off_t)done));
        if (w < 0 && errno == EINTR) continue;
        if (w < 0) return -1;
        done += (size_t)w;
    }
    return 0;
}

static int rbf_sys_fstat(int fd, struct stat *st) { return RBF_FAULT(RBF_SYS_FSTAT) ? -1 : fstat(fd, st); }

static int rbf_sys_stat(const char *path, struct stat *st) { return RBF_FAULT(RBF_SYS_STAT) ? -1 : stat(path, st); }

/* Reserve the blocks now: a full disk is an error here, not a SIGBUS at some later write. */
static int rbf_sys_fallocate(int fd, off_t bytes) {
    int rc;
    if (RBF_FAULT(RBF_SYS_FALLOCATE)) return -1;
    do {
        /* posix_fallocate returns the error instead of setting errno */
        rc = RBF_GLITCHED_ERRNO(RBF_SYS_FALLOCATE, posix_fallocate(fd, 0, bytes));
    } while (rc == EINTR);
    if (rc == 0) return 0;
    errno = rc;
    return -1;
}

/* Give every hole of an existing file its blocks, changing no byte. fallocate(2) itself, never
 * posix_fallocate: where the file system has no fallocate, glibc emulates it by reading and
 * rewriting a byte in every block, which can undo a bit another writer sets in between. */
static int rbf_sys_fill_holes(int fd, off_t bytes) {
    int rc;
    if (RBF_FAULT(RBF_SYS_FALLOCATE)) return -1;
    do {
        rc = RBF_GLITCHED(RBF_SYS_FALLOCATE, fallocate(fd, 0, 0, bytes));
    } while (rc != 0 && errno == EINTR);
    return rc;
}

static void *rbf_sys_mmap(void *where, size_t bytes, int prot, int flags, int fd) {
    if (RBF_FAULT(RBF_SYS_MMAP)) return MAP_FAILED;
    return mmap(where, bytes, prot, flags, fd, 0);
}

static int rbf_sys_msync(void *base, size_t bytes) { return RBF_FAULT(RBF_SYS_MSYNC) ? -1 : msync(base, bytes, MS_SYNC); }

static int rbf_sys_madvise(void *base, size_t bytes, int advice) {
    return RBF_FAULT(RBF_SYS_MADVISE) ? -1 : madvise(base, bytes, advice);
}

static int rbf_sys_flock(int fd, int how) {
    int rc;
    if (RBF_FAULT(RBF_SYS_FLOCK)) return -1;
    do {
        rc = RBF_GLITCHED(RBF_SYS_FLOCK, flock(fd, how));
    } while (rc != 0 && errno == EINTR);
    return rc;
}

static int rbf_sys_fsync(int fd) {
    int rc;
    if (RBF_FAULT(RBF_SYS_FSYNC)) return -1;
    do {
        rc = RBF_GLITCHED(RBF_SYS_FSYNC, fsync(fd));
    } while (rc != 0 && errno == EINTR);
    return rc;
}

static int rbf_sys_link(const char *from, const char *to) { return RBF_FAULT(RBF_SYS_LINK) ? -1 : link(from, to); }

/* Give a name to a file opened with O_TMPFILE. Never replaces an existing file (EEXIST). */
static int rbf_sys_link_fd(int fd, const char *to) {
    char name[40];
    if (RBF_FAULT(RBF_SYS_LINK)) return -1;
    snprintf(name, sizeof name, "/proc/self/fd/%d", fd);
    return linkat(AT_FDCWD, name, AT_FDCWD, to, AT_SYMLINK_FOLLOW);
}

RBF_INTERNAL int rbf_sys_rename(const char *from, const char *to) { return RBF_FAULT(RBF_SYS_RENAME) ? -1 : rename(from, to); }

/* The file system's type number (statfs f_type). */
static int rbf_sys_fs_type(int fd, long *type) {
    struct statfs fs;
    if (RBF_FAULT(RBF_SYS_FSTATFS) || fstatfs(fd, &fs) != 0) return -1;
    *type = (long)fs.f_type;
#ifdef RBF_TESTING
    if (rbf_sys_fake_fs_type != 0) *type = rbf_sys_fake_fs_type;
#endif
    return 0;
}
