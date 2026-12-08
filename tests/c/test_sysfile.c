/* The system-call wrappers (rbf_sysfile.c) and what only a kernel glitch reaches: an interrupted
 * call, a read or write that moves less than asked, a temporary name already taken, descriptor 0,
 * a payload of more than one copy block. Helpers: test_storage.c, test_snapfile.c. */

#define SY_FAULTED(id, call)                 \
    do {                                     \
        errno = 0;                           \
        rbf_fault_arm(id, 1, EXDEV);         \
        CHECK_EQ(call, -1);                  \
        CHECK_EQ(errno, EXDEV);              \
        CHECK_EQ(rbf_fault_state.armed, 0);  \
    } while (0)

static int sy_closed(int fd) {
    errno = 0;
    return fcntl(fd, F_GETFD) == -1 && errno == EBADF;
}

/* 1 if the page at `address` is mapped, 0 if nothing is there. */
static int sy_mapped(void *address) {
    unsigned char in_core = 0;
    errno = 0;
    if (mincore(address, 1, &in_core) == 0) return 1;
    return errno == ENOMEM ? 0 : -1;
}

/* A filter whose payload is more than two copy blocks and not a whole number of them. */
static rbf_params sy_big_params(void) {
    rbf_params p;
    if (rbf_params_classic(&p, 2000000, 0.01, 3) != RBF_OK) abort();
    return p;
}

static uint64_t *sy_big_words(const rbf_params *p) {
    uint64_t *words = rbf_alloc_aligned((size_t)p->payload_bytes), x = 88172645463325252ULL;
    if (words == NULL) abort();
    for (size_t i = 0; i < p->payload_bytes / 8; i++) { /* xorshift: no two blocks alike */
        x ^= x << 13U;
        x ^= x >> 7U;
        x ^= x << 17U;
        words[i] = x;
    }
    return words;
}

TEST(every_wrapper_returns_zero_when_it_works_and_minus_one_with_the_errno_when_it_fails) {
    st_begin();
    const char *path = st_path("w"), *other = st_path("other");
    struct stat st = {0};
    uint8_t byte[1] = {0};
    size_t got = 0;
    long type = 0;
    st_write(path, "x", 1);
    int fd = open(path, O_RDWR);
    void *page = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (fd < 0 || page == MAP_FAILED) abort();

    SY_FAULTED(RBF_SYS_OPEN, rbf_sys_open(path, O_RDONLY, 0));
    SY_FAULTED(RBF_SYS_PREAD, rbf_sys_pread_full(fd, byte, 1, 0, &got));
    SY_FAULTED(RBF_SYS_WRITE, rbf_sys_pwrite_full(fd, byte, 1, 0));
    SY_FAULTED(RBF_SYS_FSTAT, rbf_sys_fstat(fd, &st));
    SY_FAULTED(RBF_SYS_STAT, rbf_sys_stat(path, &st));
    SY_FAULTED(RBF_SYS_FALLOCATE, rbf_sys_fallocate(fd, 1));
    SY_FAULTED(RBF_SYS_MSYNC, rbf_sys_msync(page, 4096));
    SY_FAULTED(RBF_SYS_MADVISE, rbf_sys_madvise(page, 4096, MADV_NORMAL));
    SY_FAULTED(RBF_SYS_FLOCK, rbf_sys_flock(fd, LOCK_SH | LOCK_NB));
    SY_FAULTED(RBF_SYS_FSYNC, rbf_sys_fsync(fd));
    SY_FAULTED(RBF_SYS_LINK, rbf_sys_link(path, other));
    SY_FAULTED(RBF_SYS_LINK, rbf_sys_link_fd(fd, other));
    SY_FAULTED(RBF_SYS_RENAME, rbf_sys_rename(path, other));
    SY_FAULTED(RBF_SYS_FSTATFS, rbf_sys_fs_type(fd, &type));
    rbf_fault_arm(RBF_SYS_MMAP, 1, EXDEV);
    CHECK(rbf_sys_mmap(NULL, 4096, PROT_READ, MAP_PRIVATE | MAP_ANONYMOUS, -1) == MAP_FAILED);
    CHECK_EQ(errno, EXDEV);
    CHECK_EQ(st_read(path, byte, 1), 1); /* and none of the failed calls did anything */
    CHECK_EQ(byte[0], 'x');
    CHECK_EQ(st_entries(st_dir, 0), 1);
    CHECK_EQ(st_unlocked(path), 1);

    CHECK_EQ(rbf_sys_pread_full(fd, byte, 1, 0, &got), 0); /* the same calls, left alone */
    CHECK_EQ(got, 1);
    CHECK_EQ(rbf_sys_pread_full(fd, byte, 1, 1, &got), 0); /* at the end of the file: nothing, and no error */
    CHECK_EQ(got, 0);
    CHECK_EQ(rbf_sys_pwrite_full(fd, (const uint8_t *)"y", 1, 0), 0);
    CHECK_EQ(rbf_sys_fstat(fd, &st), 0);
    CHECK_EQ(st.st_size, 1);
    CHECK_EQ(rbf_sys_stat(path, &st), 0);
    CHECK_EQ(rbf_sys_fallocate(fd, 3), 0);
    CHECK_EQ(rbf_sys_msync(page, 4096), 0);
    CHECK_EQ(rbf_sys_madvise(page, 4096, MADV_NORMAL), 0);
    CHECK_EQ(rbf_sys_flock(fd, LOCK_SH | LOCK_NB), 0);
    CHECK_EQ(rbf_sys_fsync(fd), 0);
    CHECK_EQ(rbf_sys_fs_type(fd, &type), 0);
    CHECK(type != 0);
    CHECK_EQ(rbf_sys_link(path, other), 0);
    CHECK_EQ(rbf_sys_rename(other, st_path("third")), 0);
    CHECK_EQ(st_entries(st_dir, 0), 2);
    CHECK_EQ(stat(st_path("third"), &st), 0);
    CHECK_EQ(st.st_size, 3);

    /* The helpers built on them keep the same promise. */
    rbf_file f;
    char name[320];
    rbf_file_init(&f);
    f.fd = fd;
    f.file_bytes = 3;
    for (long nth = 1; nth <= 2; nth++) { /* the address range, then the file put into it */
        SY_FAULTED(RBF_SYS_MMAP, rbf_map(&f, 0));
        if (f.base != NULL) munmap(f.base, f.reserved_bytes);
        f.base = NULL;
        rbf_fault_arm(RBF_SYS_MMAP, 2, EXDEV);
    }
    rbf_fault_disarm();
    SY_FAULTED(RBF_SYS_MADVISE, rbf_map(&f, 0));
    if (f.base != NULL) munmap(f.base, f.reserved_bytes);
    SY_FAULTED(RBF_SYS_FALLOCATE, rbf_reserve(fd, 10));
    rbf_storage_test_lacks(RBF_LACKS_FALLOCATE);
    SY_FAULTED(RBF_SYS_WRITE, rbf_reserve(fd, 10));
    rbf_storage_test_lacks(0);
    SY_FAULTED(RBF_SYS_OPEN, rbf_sync_dir(st_dir));
    SY_FAULTED(RBF_SYS_FSYNC, rbf_sync_dir(st_dir));
    rbf_fault_arm(RBF_SYS_FSYNC, 1, EINVAL); /* a file system that cannot sync a directory: not an error */
    CHECK_EQ(rbf_sync_dir(st_dir), 0);
    CHECK_EQ(rbf_sync_dir(st_dir), 0);
    errno = 0;
    CHECK_EQ(rbf_sync_dir(st_path("third")), -1); /* and it is a directory that is synced, nothing else */
    CHECK_EQ(errno, ENOTDIR);
    rbf_file_init(&f);
    SY_FAULTED(RBF_SYS_OPEN, rbf_open_named(&f, st_dir, name, sizeof name));
    SY_FAULTED(RBF_SYS_OPEN, rbf_registry_open(&f, st_path("third"), O_RDONLY, 0));
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_entries(st_dir, 0), 2);
    munmap(page, 4096);
    close(fd);
    st_end();
}

TEST(an_interrupted_system_call_is_made_again) {
    static const rbf_sys_id ids[] = {RBF_SYS_OPEN, RBF_SYS_FALLOCATE, RBF_SYS_WRITE, RBF_SYS_FSYNC, RBF_SYS_FLOCK};
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params(), back = {0};
    rbf_file f;
    int fds = st_fds();
    for (size_t i = 0; i < sizeof ids / sizeof ids[0]; i++) {
        rbf_glitch_arm(ids[i], EINTR, 3);
        CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
        CHECK_EQ(rbf_glitch_state.times, 0); /* all three interruptions happened */
        st_add(&f, 0, 50);
        CHECK_EQ(rbf_file_close(&f), 0);
        rbf_file_release(&f);
        rbf_glitch_arm(RBF_SYS_PREAD, EINTR, 3);
        CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &back), RBF_OK);
        CHECK_EQ(rbf_glitch_state.times, 0);
        CHECK_EQ(st_present(&f, 0, 50), 50);
        rbf_file_release(&f);
        CHECK_EQ(unlink(path), 0);
    }
    /* A file that ends early, read after an interruption: the end is the end, not one more interruption. */
    st_write(path, "RDMNBLM", 7);
    rbf_glitch_arm(RBF_SYS_PREAD, EINTR, 1);
    CHECK_EQ(rbf_file_open(&f, path, 1, RBF_LOCK_NONE, RBF_KIND_CLASSIC, &back), RBF_E_SHORT);
    CHECK_EQ(rbf_glitch_state.times, 0);
    /* An error that is not an interruption is not tried again. */
    rbf_glitch_arm(RBF_SYS_FSYNC, EIO, 2);
    errno = 0;
    CHECK_EQ(rbf_file_create(&f, st_path("g.rbf"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
    CHECK_EQ(errno, EIO);
    CHECK_EQ(rbf_glitch_state.times, 1);
    rbf_glitch_disarm();
    CHECK_EQ(st_entries(st_dir, 0), 1);
    CHECK_EQ(st_fds(), fds);
    st_end();
}

TEST(reads_and_writes_that_move_a_single_byte_still_move_everything) {
    st_begin();
    const char *path = st_path("s.rbf"), *live = st_path("f.rbf");
    rbf_params p = st_params(), back = {0};
    uint64_t words[ST_PAYLOAD / 8] = {0}, loaded[ST_PAYLOAD / 8] = {0};
    rbf_snapshot_file s;
    rbf_file f;
    struct stat st = {0};
    sf_fill(words, 0, 300);
    for (long times = 1; times <= 1000000; times *= 1000000) { /* the first call only, then every call */
        rbf_glitch_arm(RBF_SYS_WRITE, 0, times);
        CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
        CHECK_EQ(times - rbf_glitch_state.times, times == 1 ? 1 : SF_BYTES); /* one byte a call */
        rbf_glitch_disarm();
        CHECK(sf_holds(path, &p, words));

        memset(loaded, 0, sizeof loaded);
        rbf_glitch_arm(RBF_SYS_PREAD, 0, times);
        CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_OK);
        CHECK_EQ(rbf_snapshot_read(&s, loaded), RBF_OK);
        CHECK_EQ(times - rbf_glitch_state.times, times == 1 ? 1 : 128 + 2 * (ST_PAYLOAD + 8)); /* header, two passes */
        rbf_glitch_disarm();
        rbf_snapshot_close(&s);
        CHECK_EQ(memcmp(loaded, words, ST_PAYLOAD), 0);
    }
    /* A live file whose space is written out (no fallocate), a byte at a time. */
    rbf_storage_test_lacks(RBF_LACKS_FALLOCATE);
    rbf_glitch_arm(RBF_SYS_WRITE, 0, 1000000);
    CHECK_EQ(rbf_file_create(&f, live, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(1000000 - rbf_glitch_state.times, ST_FILE + 128); /* the zeros, then the header */
    rbf_glitch_disarm();
    rbf_storage_test_lacks(0);
    st_add(&f, 0, 40);
    rbf_file_release(&f);
    CHECK_EQ(stat(live, &st), 0);
    CHECK_EQ(st.st_size, ST_FILE);
    rbf_glitch_arm(RBF_SYS_PREAD, 0, 1000000);
    CHECK_EQ(rbf_file_open(&f, live, 1, RBF_LOCK_NONE, RBF_KIND_CLASSIC, &back), RBF_OK);
    CHECK_EQ(1000000 - rbf_glitch_state.times, 128);
    rbf_glitch_disarm();
    CHECK_EQ(st_present(&f, 0, 40), 40);
    CHECK(same_params(&back, &p));
    rbf_file_release(&f);
    st_end();
}

TEST(a_temporary_name_that_is_taken_is_replaced_by_another_sixteen_times_at_most) {
    st_begin();
    const char *path = st_path("s.rbf"), *live = st_path("f.rbf");
    rbf_params p = st_params();
    uint64_t words[ST_PAYLOAD / 8] = {0};
    rbf_file f;
    int fds = st_fds();
    unsigned long opens = rbf_sys_calls(RBF_SYS_OPEN);
    sf_fill(words, 0, 100);
    rbf_glitch_arm(RBF_SYS_OPEN, EEXIST, 1);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_OPEN) - opens, 3); /* the taken name, the free one, the directory */
    CHECK_EQ(st_entries(st_dir, 0), 1);
    rbf_glitch_arm(RBF_SYS_OPEN, EEXIST, 15);
    sf_fill(words, 100, 100);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    CHECK_EQ(rbf_glitch_state.times, 0);
    CHECK(sf_holds(path, &p, words));
    rbf_glitch_arm(RBF_SYS_OPEN, EEXIST, 16);
    errno = 0;
    CHECK_EQ(rbf_snapshot_save(st_path("t.rbf"), &p, words, NULL), RBF_E_OS);
    CHECK_EQ(errno, EEXIST);
    CHECK_EQ(rbf_glitch_state.times, 0); /* sixteen names were tried, and no seventeenth */
    CHECK_EQ(st_entries(st_dir, 0), 1);

    rbf_storage_test_lacks(RBF_LACKS_TMPFILE); /* the live file built under a temporary name */
    rbf_glitch_arm(RBF_SYS_OPEN, EEXIST, 15);
    CHECK_EQ(rbf_file_create(&f, live, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(rbf_glitch_state.times, 0);
    CHECK_EQ(st_entries(st_dir, 0), 2);
    rbf_file_release(&f);
    rbf_glitch_arm(RBF_SYS_OPEN, EEXIST, 16);
    errno = 0;
    CHECK_EQ(rbf_file_create(&f, st_path("g.rbf"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
    CHECK_EQ(errno, EEXIST);
    CHECK_EQ(rbf_glitch_state.times, 0);
    CHECK(st_nothing_open(&f));
    rbf_storage_test_lacks(0);
    CHECK_EQ(st_entries(st_dir, 0), 2);
    CHECK_EQ(st_fds(), fds);
    st_end();
}

/* A process started with its standard input closed gets descriptor 0 for the next file it opens. */
TEST(descriptor_zero_is_a_descriptor_like_any_other) {
    st_begin();
    const char *path = st_path("f.rbf"), *snap = st_path("s.rbf");
    rbf_params p = st_params(), back = {0};
    uint64_t words[ST_PAYLOAD / 8] = {0}, loaded[ST_PAYLOAD / 8] = {0};
    rbf_snapshot_file s;
    rbf_file f;
    int keep = dup(0);
    close(0);
    CHECK(sy_closed(0));
    rbf_glitch_arm(RBF_SYS_OPEN, EINTR, 1); /* errno is still EINTR when descriptor 0 comes back */
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(f.fd, 0);
    CHECK_EQ(rbf_storage_registered() > 0, 1);
    st_add(&f, 0, 100);
    unsigned long syncs = rbf_sys_calls(RBF_SYS_MSYNC);
    CHECK_EQ(rbf_file_flush(&f), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MSYNC) - syncs, 1);
    sf_fill(words, 0, 100);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, &f), RBF_E_OWNFILE);
    CHECK_EQ(rbf_file_close(&f), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MSYNC) - syncs, 2);
    CHECK(sy_closed(0));
    CHECK_EQ(st_unlocked(path), 1);
    rbf_file_release(&f);
    CHECK_EQ(rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &back), RBF_OK);
    CHECK_EQ(f.fd, 0);
    CHECK_EQ(st_present(&f, 0, 100), 100);
    rbf_file_release(&f);
    CHECK(sy_closed(0));

    rbf_glitch_arm(RBF_SYS_OPEN, EEXIST, 1); /* the temporary file is descriptor 0, and so is the directory after it */
    CHECK_EQ(rbf_snapshot_save(snap, &p, words, NULL), RBF_OK);
    CHECK(sy_closed(0));
    CHECK(sf_holds(snap, &p, words));
    CHECK_EQ(st_entries(st_dir, 0), 2);
    rbf_fault_arm(RBF_SYS_WRITE, 2, EIO);
    CHECK_EQ(rbf_snapshot_save(st_path("t.rbf"), &p, words, NULL), RBF_E_OS);
    CHECK(sy_closed(0)); /* a save that fails closes it too */
    CHECK_EQ(st_entries(st_dir, 0), 2);
    CHECK_EQ(rbf_snapshot_open(&s, snap, RBF_KIND_CLASSIC), RBF_OK);
    CHECK_EQ(s.fd, 0);
    CHECK_EQ(rbf_snapshot_read(&s, loaded), RBF_OK);
    CHECK_EQ(memcmp(loaded, words, ST_PAYLOAD), 0);
    rbf_snapshot_close(&s);
    CHECK(sy_closed(0));
    if (keep >= 0) {
        dup2(keep, 0);
        close(keep);
    }
    st_end();
}

TEST(a_payload_of_several_blocks_is_saved_and_loaded_whole) {
    st_begin();
    const char *path = st_path("big.rbf");
    rbf_params p = sy_big_params();
    size_t payload = (size_t)p.payload_bytes, total = (size_t)rbf_snapshot_bytes(&p);
    uint64_t *words = sy_big_words(&p), *loaded = rbf_alloc_aligned(payload);
    uint8_t *want = rbf_scratch_alloc(total), *image = rbf_scratch_alloc(total + 8);
    rbf_snapshot_file s;
    CHECK(payload > 2 * RBF_SNAP_BLOCK && payload % RBF_SNAP_BLOCK != 0);
    CHECK(want != NULL && image != NULL && loaded != NULL);
    rbf_snapshot_write(&p, words, want);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    CHECK_EQ(st_read(path, image, total + 8), total);
    CHECK_EQ(memcmp(image, want, total), 0);
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_OK);
    CHECK_EQ(rbf_snapshot_read(&s, loaded), RBF_OK);
    CHECK_EQ(memcmp(loaded, words, payload), 0);
    rbf_snapshot_close(&s);

    image[128 + payload - 1] ^= 0x10U; /* a flipped bit in the last, partial block is seen */
    st_write(path, image, total);
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_E_PAYLOAD);
    image[128 + payload - 1] ^= 0x10U;
    image[128 + RBF_SNAP_BLOCK] ^= 0x01U; /* and one in the first byte of the second block */
    st_write(path, image, total);
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_E_PAYLOAD);
    rbf_scratch_free(image);
    rbf_scratch_free(want);
    rbf_free_aligned(loaded, payload);
    rbf_free_aligned(words, payload);
    st_end();
}

TEST(space_written_out_in_place_of_fallocate_covers_the_whole_file) {
    st_begin();
    const char *path = st_path("big.rbf");
    rbf_params p = sy_big_params();
    size_t payload = (size_t)p.payload_bytes, nonzero = 0;
    rbf_file f;
    struct stat st = {0};
    rbf_storage_test_lacks(RBF_LACKS_FALLOCATE);
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    rbf_storage_test_lacks(0);
    CHECK_EQ(stat(path, &st), 0);
    CHECK_EQ(st.st_size, 128 + payload);
    /* the blocks are there, not a hole to be filled later (where the file system can say so) */
    if (st_fs_keeps_blocks()) CHECK((size_t)st.st_blocks * 512 >= 128 + payload);
    for (size_t i = 0; f.base != NULL && i < payload / 8; i++) nonzero += rbf_file_words(&f)[i] != 0;
    CHECK_EQ(nonzero, 0);
    rbf_file_release(&f);
    st_end();
}

TEST(handles_keep_their_descriptor_from_programs_they_exec) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params(), back = {0};
    rbf_file f;
    for (unsigned lacks = 0; lacks <= RBF_LACKS_TMPFILE; lacks++) { /* both ways of creating */
        rbf_storage_test_lacks(lacks);
        CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
        rbf_storage_test_lacks(0);
        CHECK_EQ((unsigned)fcntl(f.fd, F_GETFD) & (unsigned)FD_CLOEXEC, FD_CLOEXEC);
        rbf_file_release(&f);
        for (int readonly = 0; readonly <= 1; readonly++) {
            CHECK_EQ(rbf_file_open(&f, path, readonly, readonly ? RBF_LOCK_NONE : RBF_LOCK_SHARED, RBF_KIND_CLASSIC, &back),
                     RBF_OK);
            CHECK_EQ((unsigned)fcntl(f.fd, F_GETFD) & (unsigned)FD_CLOEXEC, FD_CLOEXEC);
            CHECK_EQ((unsigned)fcntl(f.fd, F_GETFL) & (unsigned)O_ACCMODE, readonly ? O_RDONLY : O_RDWR);
            rbf_file_release(&f);
        }
        CHECK_EQ(unlink(path), 0);
    }
    uint64_t words[ST_PAYLOAD / 8] = {0};
    rbf_snapshot_file s;
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK); /* and the one a snapshot is read through */
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_OK);
    CHECK_EQ((unsigned)fcntl(s.fd, F_GETFD) & (unsigned)FD_CLOEXEC, FD_CLOEXEC);
    rbf_snapshot_close(&s);
    st_end();
}

TEST(a_closed_handle_syncs_nothing_and_release_gives_the_address_range_back) {
    st_begin();
    rbf_params p = st_params();
    rbf_file f;
    CHECK_EQ(rbf_file_create(&f, st_path("f.rbf"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    uint8_t *base = f.base;
    CHECK_EQ(rbf_file_close(&f), 0);
    unsigned long syncs = rbf_sys_calls(RBF_SYS_MSYNC);
    CHECK_EQ(rbf_file_flush(&f), 0);
    CHECK_EQ(rbf_file_close(&f), 0);
    CHECK_EQ(rbf_sys_calls(RBF_SYS_MSYNC), syncs);
    CHECK(f.base == base);
    CHECK_EQ(sy_mapped(base), 1); /* still mapped: a reader in flight may be looking at it */
    rbf_file_release(&f);
    CHECK_EQ(sy_mapped(base), 0); /* nothing is there any more */
    CHECK(f.base == NULL && f.reserved_bytes == 0);
    st_end();
}

TEST(a_path_longer_than_any_file_system_takes_is_refused_before_memory_is_asked_for) {
    static char path[65538];
    rbf_params p = st_params();
    uint64_t words[ST_PAYLOAD / 8] = {0};
    rbf_file f;
    for (size_t length = 65535; length <= 65536; length++) { /* the longest path looked at, and one more */
        memset(path, 'a', length);
        path[length] = '\0';
        unsigned long scratch = rbf_sys_calls(RBF_SYS_SCRATCH);
        errno = 0;
        CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
        CHECK_EQ(errno, ENAMETOOLONG); /* from the kernel for the first, from the library for the second */
        CHECK(st_nothing_open(&f));
        CHECK_EQ(rbf_sys_calls(RBF_SYS_SCRATCH) > scratch, length == 65535);
        scratch = rbf_sys_calls(RBF_SYS_SCRATCH);
        errno = 0;
        CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_E_OS);
        CHECK_EQ(errno, ENAMETOOLONG);
        CHECK_EQ(rbf_sys_calls(RBF_SYS_SCRATCH) > scratch, length == 65535);
    }
}

/* Opening a FIFO for reading waits for a writer. The library must not: it opens without blocking
 * and then finds that the thing is no regular file. (Under a broken build this test hangs.) */
TEST(a_fifo_at_the_path_is_refused_at_once) {
    st_begin();
    const char *path = st_path("pipe");
    rbf_params back = {0};
    rbf_snapshot_file s;
    rbf_file f;
    int fds = st_fds();
    CHECK_EQ(mkfifo(path, 0600), 0);
    for (int readonly = 0; readonly <= 1; readonly++) {
        errno = 0;
        CHECK_EQ(rbf_file_open(&f, path, readonly, RBF_LOCK_NONE, RBF_KIND_CLASSIC, &back), RBF_E_OS);
        CHECK_EQ(errno, EINVAL);
        CHECK(st_nothing_open(&f));
    }
    errno = 0;
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_E_OS);
    CHECK_EQ(errno, EINVAL);
    CHECK_EQ(s.fd, -1);
    CHECK_EQ(st_fds(), fds);
    st_end();
}

static void run_sysfile_tests(void) {
    RUN(every_wrapper_returns_zero_when_it_works_and_minus_one_with_the_errno_when_it_fails);
    RUN(an_interrupted_system_call_is_made_again);
    RUN(reads_and_writes_that_move_a_single_byte_still_move_everything);
    RUN(a_temporary_name_that_is_taken_is_replaced_by_another_sixteen_times_at_most);
    RUN(descriptor_zero_is_a_descriptor_like_any_other);
    RUN(a_payload_of_several_blocks_is_saved_and_loaded_whole);
    RUN(space_written_out_in_place_of_fallocate_covers_the_whole_file);
    RUN(handles_keep_their_descriptor_from_programs_they_exec);
    RUN(a_closed_handle_syncs_nothing_and_release_gives_the_address_range_back);
    RUN(a_path_longer_than_any_file_system_takes_is_refused_before_memory_is_asked_for);
    RUN(a_fifo_at_the_path_is_refused_at_once);
}
