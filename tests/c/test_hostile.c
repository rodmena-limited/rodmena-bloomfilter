/* Files that did not come from create (H6): a live file that was copied or restored may be
 * sparse, and a writable open must give it its blocks without rewriting a byte.
 * Helpers: test_storage.c, test_sysfile.c. */

static long long ho_blocks(const char *path) {
    struct stat st;
    return stat(path, &st) == 0 ? (long long)st.st_blocks : -1;
}

/* A live file for *p with `written` bytes of its payload stored and the rest a hole. */
static void ho_sparse(const char *path, const rbf_params *p, const uint64_t *words, size_t written) {
    uint8_t header[RBF_HEADER_BYTES];
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    rbf_header_encode(p, RBF_FILE_LIVE, header);
    if (fd < 0 || write(fd, header, sizeof header) != (ssize_t)sizeof header) abort();
    if (written > 0 && write(fd, words, written) != (ssize_t)written) abort();
    if (ftruncate(fd, (off_t)(RBF_HEADER_BYTES + p->payload_bytes)) != 0 || close(fd) != 0) abort();
}

/* 1 if the file has the holes it had when ho_sparse left it with `sparse` blocks. A file system that
 * accounts for its blocks at once must report that very count. One that copies on write counts them
 * when it next syncs, and the count of a file nobody touches moves by itself: 2 blocks and then 610
 * on a CI node (pipeline 8934, 8 December). There the file must still be less than half blocks. */
static int ho_sparse_count(long long now, long long sparse, long long size, int keeps) {
    return keeps ? now == sparse : now >= 0 && now * 512 < size / 2;
}

static int ho_still_sparse(const char *path, long long sparse, long long size) {
    return ho_sparse_count(ho_blocks(path), sparse, size, st_fs_keeps_blocks());
}

/* 1 if the file holds the header for *p, then `written` bytes of `words`, then zeros to its end. */
static int ho_holds(const char *path, const rbf_params *p, const uint64_t *words, size_t written) {
    size_t size = RBF_HEADER_BYTES + (size_t)p->payload_bytes;
    uint8_t *image = malloc(size + 1), header[RBF_HEADER_BYTES];
    int same = 0;
    if (image == NULL) abort();
    rbf_header_encode(p, RBF_FILE_LIVE, header);
    if (st_read(path, image, size + 1) == size && memcmp(image, header, sizeof header) == 0 &&
        memcmp(image + RBF_HEADER_BYTES, words, written) == 0) {
        same = 1;
        for (size_t i = RBF_HEADER_BYTES + written; i < size; i++) same = same && image[i] == 0;
    }
    free(image);
    return same;
}

TEST(a_writable_open_gives_a_sparse_file_its_blocks_and_changes_no_byte) {
    st_begin();
    const char *path = st_path("sparse.rbf");
    rbf_params p = sy_big_params(), got;
    uint64_t *words = sy_big_words(&p);
    long long size = (long long)(RBF_HEADER_BYTES + p.payload_bytes);
    size_t written = 300000; /* the head of the payload is stored, the rest is a hole */
    rbf_file f;
    ho_sparse(path, &p, words, written);
    long long sparse = ho_blocks(path);
    CHECK(sparse > 0 && sparse * 512 < size / 2); /* the file system really left a hole */
    /* the rule for a count that moves by itself takes the two readings of the CI node for one sparse
     * file and refuses a file that has its blocks; the rule for a count that keeps still refuses both */
    CHECK(ho_sparse_count(2, 2, size, 0) && ho_sparse_count(610, 2, size, 0));
    CHECK(!ho_sparse_count(size / 512, 2, size, 0) && !ho_sparse_count(-1, 2, size, 0));
    CHECK(ho_sparse_count(2, 2, size, 1) && !ho_sparse_count(610, 2, size, 1));

    /* read-only: nothing is reserved, the file keeps its holes */
    rbf_sys_reset_stats();
    CHECK_EQ(rbf_file_open(&f, path, 1, RBF_LOCK_NONE, RBF_KIND_CLASSIC, &got), RBF_OK);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_FALLOCATE), 0);
    rbf_file_release(&f);
    CHECK(ho_still_sparse(path, sparse, size));

    /* a writer: every block is there when open returns, and no byte has changed */
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got), RBF_OK);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_FALLOCATE), 1);
    if (st_fs_keeps_blocks()) CHECK(ho_blocks(path) * 512 >= size);
    CHECK(ho_holds(path, &p, words, written));
    CHECK(f.base != NULL && memcmp(f.base + RBF_HEADER_BYTES, words, written) == 0);
    rbf_file_release(&f);
    CHECK(ho_holds(path, &p, words, written));

    /* a concurrent writer reserves as well */
    ho_sparse(path, &p, words, written);
    CHECK(ho_still_sparse(path, sparse, size));
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_SHARED, RBF_KIND_CLASSIC, &got), RBF_OK);
    if (st_fs_keeps_blocks()) CHECK(ho_blocks(path) * 512 >= size);
    rbf_file_release(&f);
    rbf_free_aligned(words, (size_t)p.payload_bytes);
    st_end();
}

TEST(a_reservation_that_fails_fails_the_open_unless_the_file_system_has_none) {
    st_begin();
    const char *path = st_path("sparse.rbf");
    rbf_params p = sy_big_params(), got;
    uint64_t *words = sy_big_words(&p);
    long long size = (long long)(RBF_HEADER_BYTES + p.payload_bytes);
    rbf_file f;
    ho_sparse(path, &p, words, 4096);
    long long sparse = ho_blocks(path);
    int fds = st_fds();

    /* the disk is full: an error now, not a signal at some later add */
    rbf_fault_arm(RBF_SYS_FALLOCATE, 1, ENOSPC);
    errno = 0;
    rbf_status refused = rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got);
    int err = errno;
    CHECK_EQ(refused, RBF_E_OS);
    CHECK_EQ(err, ENOSPC);
    CHECK_EQ(rbf_fault_state.armed, 0);
    rbf_fault_disarm();
    if (refused == RBF_OK) rbf_file_release(&f); /* a wrong answer must not hide what the next steps show */
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_fds(), fds);
    CHECK_EQ(st_unlocked(path), 1);
    CHECK_EQ(rbf_storage_registered(), 0);
    CHECK(ho_holds(path, &p, words, 4096));

    /* a file system that cannot reserve: the open goes ahead, the holes stay */
    rbf_fault_arm(RBF_SYS_FALLOCATE, 1, EOPNOTSUPP);
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got), RBF_OK);
    CHECK_EQ(rbf_fault_state.armed, 0);
    rbf_fault_disarm();
    CHECK(ho_still_sparse(path, sparse, size));
    rbf_file_release(&f);

    /* interrupted three times: asked again, and then every block is there */
    rbf_sys_reset_stats();
    rbf_glitch_arm(RBF_SYS_FALLOCATE, EINTR, 3);
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got), RBF_OK);
    CHECK_EQ(rbf_glitch_state.times, 0);
    rbf_glitch_disarm();
    if (st_fs_keeps_blocks()) CHECK(ho_blocks(path) * 512 >= size);
    rbf_file_release(&f);
    CHECK(ho_holds(path, &p, words, 4096));
    rbf_free_aligned(words, (size_t)p.payload_bytes);
    st_end();
}

/* H5: what a header declares never decides how much memory is asked for. */
TEST(a_header_that_declares_terabytes_gets_no_memory_from_any_reader) {
    st_begin();
    const char *path = st_path("huge");
    rbf_params huge = {0}, got;
    const rbf_params untouched = {.kind = 0xA5, .k_or_s = 0xA5, .grid = 0xA5A5, .seed = 1, .capacity = 2, .units = 3,
                                  .payload_bytes = 4};
    uint8_t image[RBF_HEADER_BYTES + RBF_TRAILER_BYTES] = {0};
    rbf_snapshot_file s;
    rbf_file f;
    CHECK_EQ(rbf_params_classic(&huge, RBF_CAPACITY_MAX, 1e-9, 1), RBF_OK);
    CHECK(huge.payload_bytes > (UINT64_C(1) << 42)); /* more than 4 TiB */
    int fds = st_fds();

    /* a sealed snapshot header for it, with eight bytes behind it */
    rbf_header_encode(&huge, RBF_FILE_SNAPSHOT, image);
    st_write(path, image, sizeof image);
    rbf_sys_reset_stats();
    got = untouched;
    CHECK_EQ(rbf_snapshot_check(image, sizeof image, &got), RBF_E_LENGTH);
    CHECK(same_params(&got, &untouched));
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_E_LENGTH);
    CHECK_EQ(s.fd, -1);
    CHECK_EQ(rbf_sys_max_alloc(), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC) + rbf_sys_calls(RBF_SYS_SCRATCH) + rbf_sys_calls(RBF_SYS_MMAP), 0);

    /* the same as a live file: nothing is mapped */
    rbf_header_encode(&huge, RBF_FILE_LIVE, image);
    st_write(path, image, sizeof image);
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got), RBF_E_LENGTH);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MMAP) + rbf_sys_calls(RBF_SYS_FALLOCATE) + rbf_sys_calls(RBF_SYS_FLOCK), 0);

    /* A file that is as long as its header says, and sparse: 60 MB of zeros with a checksum that
     * is not theirs. The reader goes through all of it with its one fixed buffer. */
    rbf_params big = {0};
    CHECK_EQ(rbf_params_classic(&big, 50000000, 0.01, 1), RBF_OK);
    CHECK(big.payload_bytes > UINT64_C(50000000));
    rbf_header_encode(&big, RBF_FILE_SNAPSHOT, image);
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    CHECK(fd >= 0 && write(fd, image, RBF_HEADER_BYTES) == RBF_HEADER_BYTES);
    CHECK(fd >= 0 && ftruncate(fd, (off_t)rbf_snapshot_bytes(&big)) == 0 && close(fd) == 0);
    rbf_sys_reset_stats();
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_E_PAYLOAD);
    CHECK_EQ(s.fd, -1);
    CHECK_EQ(rbf_sys_max_alloc(), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_ALLOC), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_SCRATCH), 1);
    /* the header, the payload a megabyte at a time, the checksum */
    CHECK_EQ(rbf_sys_calls(RBF_SYS_PREAD), 1 + (big.payload_bytes + (1U << 20U) - 1) / (1U << 20U) + 1);
    CHECK_EQ(st_fds(), fds);
    st_end();
}

static void run_hostile_tests(void) {
    RUN(a_header_that_declares_terabytes_gets_no_memory_from_any_reader);
    RUN(a_writable_open_gives_a_sparse_file_its_blocks_and_changes_no_byte);
    RUN(a_reservation_that_fails_fails_the_open_unless_the_file_system_has_none);
}
