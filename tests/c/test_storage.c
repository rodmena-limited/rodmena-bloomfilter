/* File-backed filters (S1-S6, S11-S13): create, open, locks, flush and close, and what is left
 * behind when a system call fails. Fork behaviour is in test_storage_fork.c. */
#include <dirent.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static char st_dir[256];

/* A fresh directory for one test: under RBF_TEST_TMP, or out/ of the directory the harness is run
 * from. Never the system's temporary directory: a harness that is killed removes nothing, and what
 * it leaves has to be where its runner looks (tools/harness_run.py). */
static void st_begin(void) {
    const char *root = getenv("RBF_TEST_TMP");
    if (root == NULL) root = "out";
    snprintf(st_dir, sizeof st_dir, "%s/rbf-ctest-XXXXXX", root);
    if (mkdtemp(st_dir) == NULL) {
        fprintf(stderr, "no directory for test files under %s: run from the project, or set RBF_TEST_TMP\n", root);
        abort();
    }
}

static const char *st_path(const char *name) {
    static char buf[4][320];
    static unsigned turn;
    char *out = buf[turn++ % 4];
    snprintf(out, sizeof buf[0], "%s/%s", st_dir, name);
    return out;
}

static int st_entries(const char *dir, int remove_them) {
    int n = 0;
    DIR *d = opendir(dir);
    if (d == NULL) return -1;
    for (struct dirent *e = readdir(d); e != NULL; e = readdir(d)) {
        if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0) continue;
        int fd = dirfd(d);
        n++;
        if (remove_them && fd >= 0) unlinkat(fd, e->d_name, 0);
    }
    closedir(d);
    return n;
}

static void st_end(void) {
    st_entries(st_dir, 1);
    rmdir(st_dir);
}

/* Whether the file system under the test directory accounts for space that was reserved: after
 * fallocate over a megabyte, and after a megabyte of zeros was written and synced, st_blocks
 * covers the megabyte. One that compresses or copies on write does neither: fallocate reports
 * success and reserves nothing, and zeros are stored as a hole (found on a CI node, December
 * 2026). There the library cannot keep H6, and no program could. The checks of a block count are
 * then reported as NOT RUN, once, in place of failing; the rest of their tests still runs.
 * The probe asks the file system itself and never the library, so a library that reserves
 * nothing still fails where the file system would have kept the blocks.
 * RBF_TEST_FS_KEEPS_NO_BLOCKS=1 takes this file system for such a one, to run that side here. */
static int st_fs_keeps_blocks(void) {
    static int known = -1;
    enum { PROBE = 1 << 20 };
    if (known >= 0) return known;
    known = 0;
    if (getenv("RBF_TEST_FS_KEEPS_NO_BLOCKS") == NULL) {
        static uint8_t zeros[PROBE];
        struct stat reserved = {0}, written = {0};
        st_begin();
        int a = open(st_path("reserved"), O_RDWR | O_CREAT | O_EXCL, 0600);
        int b = open(st_path("written"), O_RDWR | O_CREAT | O_EXCL, 0600);
        if (a < 0 || b < 0) abort();
        int got = fallocate(a, 0, 0, PROBE) == 0 && fstat(a, &reserved) == 0;
        got = got && write(b, zeros, PROBE) == PROBE && fsync(b) == 0 && fstat(b, &written) == 0;
        known = got && (long long)reserved.st_blocks * 512 >= PROBE && (long long)written.st_blocks * 512 >= PROBE;
        close(a);
        close(b);
        st_end();
    }
    if (!known) {
        printf("skip the block counts of reserved files: NOT RUN, the file system of the test directory "
               "reports no blocks for reserved space\n");
    }
    return known;
}

static int st_fds(void) { return st_entries("/proc/self/fd", 0); }

static void st_write(const char *path, const void *data, size_t n) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0 || write(fd, data, n) != (ssize_t)n || close(fd) != 0) abort();
}

static size_t st_read(const char *path, uint8_t *out, size_t cap) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return (size_t)-1;
    ssize_t n = read(fd, out, cap);
    close(fd);
    return (size_t)n;
}

/* 1 if nobody holds a lock on the file. */
static int st_unlocked(const char *path) {
    int fd = open(path, O_RDONLY), free_ = 0;
    if (fd < 0) return -1;
    free_ = flock(fd, LOCK_EX | LOCK_NB) == 0;
    close(fd);
    return free_;
}

#define ST_PAYLOAD 1208 /* BloomFilter(1000, 0.01): 9664 bits */
#define ST_FILE (128 + ST_PAYLOAD)

static rbf_params st_params(void) {
    rbf_params p;
    if (rbf_params_classic(&p, 1000, 0.01, 7) != RBF_OK || p.payload_bytes != ST_PAYLOAD) abort();
    return p;
}

/* Both do nothing on a handle without a mapping (a create or open that failed its check). */
static void st_add(rbf_file *f, uint64_t first, uint64_t n) {
    if (f->base == NULL) return;
    for (uint64_t i = first; i < first + n; i++) rbf_classic_add(rbf_file_words(f), 9664, 7, test_pair(i));
}

static uint64_t st_present(const rbf_file *f, uint64_t first, uint64_t n) {
    uint64_t found = 0;
    if (f->base == NULL) return 0;
    for (uint64_t i = first; i < first + n; i++) found += (uint64_t)rbf_classic_contains(rbf_file_words(f), 9664, 7, test_pair(i));
    return found;
}

static int st_nothing_open(const rbf_file *f) { return f->fd == -1 && f->base == NULL && f->registered == 0; }

TEST(create_makes_a_complete_live_file) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params(), back = {0};
    rbf_file f;
    uint8_t image[ST_FILE + 8] = {0}, zeros[ST_PAYLOAD] = {0}, type = 0;
    struct stat st = {0};
    int fds = st_fds();
    size_t registered = rbf_storage_registered();
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(stat(path, &st), 0);
    CHECK_EQ(st.st_size, ST_FILE);
    CHECK_EQ(st.st_mode & 07777, 0600);
    CHECK(S_ISREG(st.st_mode));
    CHECK_EQ(st_entries(st_dir, 0), 1); /* the file and nothing else */
    CHECK(f.fd >= 0 && f.base != NULL);
    CHECK_EQ(f.file_bytes, ST_FILE);
    CHECK_EQ(f.readonly, 0);
    CHECK_EQ(f.dead, 0);
    CHECK(f.base != NULL && (uintptr_t)rbf_file_words(&f) % 64 == 0); /* a Blocked block is one cache line */
    CHECK_EQ(st_fds(), fds + 1);                      /* exactly one descriptor per handle */
    CHECK_EQ(rbf_storage_registered(), registered + 1);
    CHECK_EQ(st_read(path, image, sizeof image), ST_FILE);
    CHECK_EQ(rbf_header_decode(image, &back, &type), RBF_OK);
    CHECK_EQ(type, RBF_FILE_LIVE);
    CHECK(same_params(&back, &p));
    CHECK_EQ(memcmp(image + 128, zeros, ST_PAYLOAD), 0);
    CHECK_EQ(st_present(&f, 0, 100), 0);

    st_add(&f, 0, 100);
    CHECK_EQ(rbf_file_flush(&f), 0);
    CHECK_EQ(st_read(path, image, sizeof image), ST_FILE);
    CHECK(f.base != NULL && memcmp(image + 128, rbf_file_words(&f), ST_PAYLOAD) == 0);
    CHECK(memcmp(image + 128, zeros, ST_PAYLOAD) != 0);

    CHECK_EQ(rbf_file_close(&f), 0);
    CHECK_EQ(f.fd, -1);
    CHECK_EQ(st_fds(), fds);
    CHECK_EQ(rbf_storage_registered(), registered);
    CHECK_EQ(st_unlocked(path), 1);
    CHECK(f.base != NULL);                 /* the mapping outlives close() ... */
    CHECK_EQ(st_present(&f, 0, 100), 100); /* ... and can still be read */
    CHECK_EQ(rbf_file_close(&f), 0);       /* twice is fine */
    CHECK_EQ(rbf_file_flush(&f), 0);       /* nothing to do */
    rbf_file_release(&f);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(f.reserved_bytes, 0);
    rbf_file_release(&f);
    CHECK_EQ(st_read(path, image, sizeof image), ST_FILE); /* the file stays */
    st_end();
}

TEST(create_refuses_a_path_that_is_taken_or_cannot_exist) {
    st_begin();
    const char *path = st_path("taken");
    rbf_params p = st_params();
    rbf_file f;
    uint8_t back[32] = {0};
    int fds = st_fds();
    st_write(path, "precious", 8);
    errno = 0;
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
    CHECK_EQ(errno, EEXIST);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_read(path, back, sizeof back), 8);
    CHECK_EQ(memcmp(back, "precious", 8), 0);
    CHECK_EQ(st_entries(st_dir, 0), 1);
    errno = 0;
    CHECK_EQ(rbf_file_create(&f, st_path("no-such-dir/f"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
    CHECK_EQ(errno, ENOENT);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_fds(), fds);
    st_end();
}

TEST(open_maps_what_was_written) {
    st_begin();
    const char *path = st_path("f.rbf"), *blocked_path = st_path("b.rbf");
    rbf_params p = st_params(), got = {0}, blocked = {0};
    rbf_file f;
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    st_add(&f, 0, 300);
    rbf_file_release(&f); /* no close first: release closes */
    CHECK(st_nothing_open(&f));

    memset(&got, 0, sizeof got);
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got), RBF_OK);
    CHECK(same_params(&got, &p));
    CHECK_EQ(f.file_bytes, ST_FILE);
    CHECK_EQ(f.readonly, 0);
    CHECK_EQ(st_present(&f, 0, 300), 300);
    CHECK(st_present(&f, 300, 300) < 30);
    st_add(&f, 300, 300);
    CHECK_EQ(rbf_file_close(&f), 0);
    rbf_file_release(&f);

    unsigned long syncs = rbf_sys_calls(RBF_SYS_MSYNC);
    CHECK_EQ(rbf_file_open(&f, path, 1, RBF_LOCK_NONE, RBF_KIND_CLASSIC, &got), RBF_OK);
    CHECK_EQ(f.readonly, 1);
    CHECK_EQ(st_present(&f, 0, 600), 600);
    CHECK_EQ(rbf_file_flush(&f), 0);
    CHECK_EQ(rbf_file_close(&f), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MSYNC), syncs); /* a read-only handle has nothing to write back */
    rbf_file_release(&f);

    CHECK_EQ(rbf_params_blocked(&blocked, 1000, 0.01, 7), RBF_OK);
    CHECK_EQ(rbf_file_create(&f, blocked_path, &blocked, RBF_LOCK_SHARED), RBF_OK);
    CHECK_EQ(f.file_bytes, 128 + 20 * 64);
    rbf_file_release(&f);
    CHECK_EQ(rbf_file_open(&f, blocked_path, 0, RBF_LOCK_SHARED, RBF_KIND_BLOCKED, &got), RBF_OK);
    CHECK(same_params(&got, &blocked));
    rbf_file_release(&f);
    memset(&got, 0, sizeof got);
    CHECK_EQ(rbf_file_open(&f, blocked_path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got), RBF_E_KIND);
    CHECK_EQ(got.kind, RBF_KIND_BLOCKED); /* the caller can say what the file holds */
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_unlocked(blocked_path), 1);
    st_end();
}

/* One rejected open: the status, and nothing left behind. */
static void st_rejected(const char *path, int readonly, rbf_status want, int want_errno, int line) {
    rbf_params got = {0};
    rbf_file f;
    int fds = st_fds();
    size_t registered = rbf_storage_registered();
    errno = 0;
    rbf_status status = rbf_file_open(&f, path, readonly, readonly ? RBF_LOCK_NONE : RBF_LOCK_EXCLUSIVE,
                                      RBF_KIND_CLASSIC, &got);
    int err = errno;
    if (status != want || (want == RBF_E_OS && err != want_errno) || !st_nothing_open(&f) || st_fds() != fds ||
        rbf_storage_registered() != registered) {
        fprintf(stderr, "FAIL %s:%d: open gave status %d errno %d (want %d / %d), fd %d\n", __FILE__, line, (int)status,
                err, (int)want, want_errno, f.fd);
        rbf_t_fail++;
    }
    if (status == RBF_OK) rbf_file_release(&f);
}

TEST(open_rejects_what_is_not_an_intact_live_file) {
    st_begin();
    const char *good = st_path("good"), *bad = st_path("bad");
    rbf_params p = st_params(), forged;
    rbf_file f;
    uint8_t image[ST_FILE + 16] = {0}, changed[ST_FILE + 16] = {0}, snapshot[ST_FILE + 8] = {0};
    CHECK_EQ(rbf_file_create(&f, good, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    st_add(&f, 0, 50);
    rbf_file_release(&f);
    CHECK_EQ(st_read(good, image, sizeof image), ST_FILE);
    for (int readonly = 0; readonly <= 1; readonly++) {
        int before = rbf_t_fail;
        st_rejected(st_path("missing"), readonly, RBF_E_OS, ENOENT, __LINE__);
        st_rejected(st_dir, readonly, RBF_E_OS, EISDIR, __LINE__);
        st_write(bad, image, 0);
        st_rejected(bad, readonly, RBF_E_SHORT, 0, __LINE__);
        st_write(bad, image, 127);
        st_rejected(bad, readonly, RBF_E_SHORT, 0, __LINE__);
        st_write(bad, image, 128); /* a header alone */
        st_rejected(bad, readonly, RBF_E_LENGTH, 0, __LINE__);
        st_write(bad, image, ST_FILE - 1);
        st_rejected(bad, readonly, RBF_E_LENGTH, 0, __LINE__);
        st_write(bad, image, ST_FILE + 1);
        st_rejected(bad, readonly, RBF_E_LENGTH, 0, __LINE__);
        st_write(bad, image, ST_FILE + 8); /* the size a snapshot of it would have */
        st_rejected(bad, readonly, RBF_E_LENGTH, 0, __LINE__);
        rbf_snapshot_write(&p, image + 128, snapshot);
        st_write(bad, snapshot, sizeof snapshot);
        st_rejected(bad, readonly, RBF_E_FILETYPE, 0, __LINE__);
        for (int bit = 0; bit < 128 * 8; bit += 37) { /* any damaged header bit */
            memcpy(changed, image, ST_FILE);
            changed[bit / 8] ^= (uint8_t)(1U << ((unsigned)bit % 8));
            st_write(bad, changed, ST_FILE);
            st_rejected(bad, readonly, bit < 64 ? RBF_E_MAGIC : RBF_E_CHECKSUM, 0, __LINE__);
        }
        forged = p; /* sealed with a correct checksum, but one block too many */
        forged.units += 64;
        forged.payload_bytes += 8;
        memcpy(changed, image, ST_FILE);
        rbf_header_encode(&forged, RBF_FILE_LIVE, changed);
        st_write(bad, changed, ST_FILE + 8);
        st_rejected(bad, readonly, RBF_E_FIELD, 0, __LINE__);
        memcpy(changed, image, ST_FILE); /* a later format version, sealed: not damage, and the caller is told which */
        changed[8] = 7;
        uint64_t sum = rbf_checksum64(changed, 120);
        memcpy(changed + 120, &sum, 8);
        st_write(bad, changed, ST_FILE);
        st_rejected(bad, readonly, RBF_E_VERSION, 0, __LINE__);
        CHECK_EQ(rbf_file_open(&f, bad, 1, RBF_LOCK_NONE, RBF_KIND_CLASSIC, &forged), RBF_E_VERSION);
        CHECK_EQ(f.version_seen, 7);
        CHECK_EQ(rbf_t_fail, before);
    }
    st_write(bad, image, ST_FILE); /* control: the same bytes, untouched, do open */
    CHECK_EQ(rbf_file_open(&f, bad, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &forged), RBF_OK);
    CHECK_EQ(st_present(&f, 0, 50), 50);
    rbf_file_release(&f);
    st_end();
}

static rbf_status st_open(rbf_file *f, const char *path, rbf_lock lock) {
    rbf_params got = {0};
    return rbf_file_open(f, path, lock == RBF_LOCK_NONE, lock, RBF_KIND_CLASSIC, &got);
}

TEST(writers_exclude_each_other_and_readers_never_wait) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params();
    rbf_file a, b, c, r;
    CHECK_EQ(rbf_file_create(&a, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(st_unlocked(path), 0);
    CHECK_EQ(st_open(&b, path, RBF_LOCK_EXCLUSIVE), RBF_E_LOCKED);
    CHECK(st_nothing_open(&b));
    CHECK_EQ(st_open(&b, path, RBF_LOCK_SHARED), RBF_E_LOCKED);
    CHECK_EQ(st_open(&r, path, RBF_LOCK_NONE), RBF_OK); /* a reader takes no lock */
    CHECK_EQ(rbf_file_close(&a), 0);
    CHECK_EQ(st_open(&b, path, RBF_LOCK_EXCLUSIVE), RBF_OK); /* at once, and the reader did not keep it out */
    rbf_file_release(&r);
    rbf_file_release(&a);
    CHECK_EQ(st_open(&a, path, RBF_LOCK_SHARED), RBF_E_LOCKED);
    rbf_file_release(&b); /* release without close also gives the lock up */
    CHECK_EQ(st_unlocked(path), 1);

    CHECK_EQ(st_open(&a, path, RBF_LOCK_SHARED), RBF_OK); /* concurrent writers share */
    CHECK_EQ(st_open(&b, path, RBF_LOCK_SHARED), RBF_OK);
    CHECK_EQ(st_open(&c, path, RBF_LOCK_EXCLUSIVE), RBF_E_LOCKED);
    CHECK_EQ(st_open(&r, path, RBF_LOCK_NONE), RBF_OK);
    rbf_file_release(&r);
    CHECK_EQ(rbf_file_close(&a), 0);
    CHECK_EQ(st_open(&c, path, RBF_LOCK_EXCLUSIVE), RBF_E_LOCKED); /* b still holds it */
    CHECK_EQ(rbf_file_close(&b), 0);
    CHECK_EQ(st_open(&c, path, RBF_LOCK_EXCLUSIVE), RBF_OK);
    rbf_file_release(&a);
    rbf_file_release(&b);
    rbf_file_release(&c);

    CHECK_EQ(rbf_file_create(&a, st_path("shared"), &p, RBF_LOCK_SHARED), RBF_OK);
    CHECK_EQ(st_open(&b, st_path("shared"), RBF_LOCK_SHARED), RBF_OK);
    CHECK_EQ(st_open(&c, st_path("shared"), RBF_LOCK_EXCLUSIVE), RBF_E_LOCKED);
    rbf_file_release(&a);
    rbf_file_release(&b);
    st_end();
}

TEST(registry_holds_exactly_the_open_handles) {
    st_begin();
    rbf_params p = st_params();
    rbf_file f[3];
    size_t base = rbf_storage_registered();
    for (int i = 0; i < 3; i++) {
        CHECK_EQ(rbf_file_create(&f[i], st_path(i == 0 ? "a" : i == 1 ? "b" : "c"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
        CHECK_EQ(rbf_storage_registered(), base + (size_t)i + 1);
    }
    CHECK_EQ(rbf_file_close(&f[1]), 0); /* middle, first, last: every position of the list */
    CHECK_EQ(rbf_storage_registered(), base + 2);
    CHECK_EQ(rbf_file_close(&f[0]), 0);
    CHECK_EQ(rbf_storage_registered(), base + 1);
    st_add(&f[2], 0, 10); /* the one still open is untouched by the others leaving */
    CHECK_EQ(st_present(&f[2], 0, 10), 10);
    CHECK_EQ(rbf_file_close(&f[2]), 0);
    CHECK_EQ(rbf_storage_registered(), base);
    for (int i = 0; i < 3; i++) rbf_file_release(&f[i]);
    st_end();
}

TEST(flush_is_one_msync_and_its_failure_is_reported) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params();
    rbf_file f;
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    unsigned long syncs = rbf_sys_calls(RBF_SYS_MSYNC);
    CHECK_EQ(rbf_file_flush(&f), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MSYNC), syncs + 1);
    rbf_fault_arm(RBF_SYS_MSYNC, 1, EIO);
    errno = 0;
    CHECK_EQ(rbf_file_flush(&f), -1);
    CHECK_EQ(errno, EIO);
    CHECK(f.fd >= 0); /* a failed flush closes nothing */
    rbf_fault_arm(RBF_SYS_MSYNC, 1, EIO);
    errno = 0;
    CHECK_EQ(rbf_file_close(&f), -1); /* close reports the failed flush ... */
    CHECK_EQ(errno, EIO);
    CHECK_EQ(f.fd, -1); /* ... and is closed all the same */
    CHECK_EQ(st_unlocked(path), 1);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MSYNC), syncs + 3);
    rbf_file_release(&f);
    st_end();
}

static void run_storage_tests(void) {
    RUN(create_makes_a_complete_live_file);
    RUN(create_refuses_a_path_that_is_taken_or_cannot_exist);
    RUN(open_maps_what_was_written);
    RUN(open_rejects_what_is_not_an_intact_live_file);
    RUN(writers_exclude_each_other_and_readers_never_wait);
    RUN(registry_holds_exactly_the_open_handles);
    RUN(flush_is_one_msync_and_its_failure_is_reported);
}
