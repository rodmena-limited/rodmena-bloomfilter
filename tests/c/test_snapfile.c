/* Snapshot files (S14): save through a temporary file and a rename, load after verifying
 * everything. Helpers: test_storage.c. */

#define SF_BYTES (ST_FILE + 8) /* header, payload, payload checksum */

/* 1 if the file at path is byte for byte the snapshot of (p, words). */
static int sf_holds(const char *path, const rbf_params *p, const uint64_t *words) {
    uint8_t image[SF_BYTES + 8] = {0}, want[SF_BYTES] = {0};
    rbf_snapshot_write(p, words, want);
    return st_read(path, image, sizeof image) == SF_BYTES && memcmp(image, want, SF_BYTES) == 0;
}

static void sf_fill(uint64_t *words, uint64_t first, uint64_t n) {
    for (uint64_t i = first; i < first + n; i++) rbf_classic_add(words, 9664, 7, test_pair(i));
}

TEST(save_writes_a_snapshot_and_load_reads_it_back) {
    st_begin();
    const char *path = st_path("s.rbf");
    rbf_params p = st_params();
    uint64_t words[ST_PAYLOAD / 8] = {0}, back[ST_PAYLOAD / 8] = {0};
    rbf_snapshot_file s;
    struct stat st = {0};
    int fds = st_fds();
    sf_fill(words, 0, 200);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    CHECK(sf_holds(path, &p, words));
    CHECK_EQ(stat(path, &st), 0);
    CHECK_EQ(st.st_mode & 07777, 0600);
    CHECK_EQ(st_entries(st_dir, 0), 1); /* no temporary file left */
    CHECK_EQ(st_fds(), fds);
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_OK);
    CHECK(s.fd >= 0);
    CHECK(same_params(&s.params, &p));
    CHECK_EQ(rbf_snapshot_read(&s, back), RBF_OK);
    CHECK_EQ(memcmp(back, words, ST_PAYLOAD), 0);
    rbf_snapshot_close(&s);
    CHECK_EQ(s.fd, -1);
    rbf_snapshot_close(&s); /* twice is fine */
    CHECK_EQ(st_fds(), fds);

    sf_fill(words, 200, 200); /* a second save replaces the first, whole */
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    CHECK(sf_holds(path, &p, words));
    CHECK_EQ(st_entries(st_dir, 0), 1);
    st_write(st_path("other"), "something else entirely", 23);
    CHECK_EQ(rbf_snapshot_save(st_path("other"), &p, words, NULL), RBF_OK); /* whatever was there */
    CHECK(sf_holds(st_path("other"), &p, words));
    errno = 0;
    CHECK_EQ(rbf_snapshot_save(st_path("no-such-dir/s"), &p, words, NULL), RBF_E_OS);
    CHECK_EQ(errno, ENOENT);
    CHECK_EQ(st_entries(st_dir, 0), 2);
    st_end();
}

TEST(save_refuses_the_file_the_filter_lives_in) {
    st_begin();
    const char *path = st_path("live.rbf"), *link_ = st_path("another-name");
    rbf_params p = st_params();
    rbf_file f;
    uint8_t before[ST_FILE] = {0}, after[ST_FILE] = {0};
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    st_add(&f, 0, 50);
    CHECK_EQ(rbf_file_flush(&f), 0);
    CHECK_EQ(link(path, link_), 0);
    CHECK_EQ(st_read(path, before, ST_FILE), ST_FILE);
    if (f.base != NULL) {
        CHECK_EQ(rbf_snapshot_save(path, &p, rbf_file_words(&f), &f), RBF_E_OWNFILE);
        CHECK_EQ(rbf_snapshot_save(link_, &p, rbf_file_words(&f), &f), RBF_E_OWNFILE); /* the same file by another name */
        CHECK_EQ(st_entries(st_dir, 0), 2);
        CHECK_EQ(st_read(path, after, ST_FILE), ST_FILE);
        CHECK_EQ(memcmp(before, after, ST_FILE), 0);
        CHECK_EQ(rbf_snapshot_save(st_path("copy"), &p, rbf_file_words(&f), &f), RBF_OK); /* any other path is fine */
        CHECK(sf_holds(st_path("copy"), &p, rbf_file_words(&f)));
    }
    CHECK_EQ(st_present(&f, 0, 50), 50);
    rbf_file_release(&f);
    st_end();
}

static void sf_rejected(const char *path, rbf_status want, int line) {
    rbf_snapshot_file s;
    int fds = st_fds();
    rbf_status status = rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC);
    if (status != want || s.fd != -1 || st_fds() != fds) {
        fprintf(stderr, "FAIL %s:%d: load gave status %d (want %d), fd %d\n", __FILE__, line, (int)status, (int)want, s.fd);
        rbf_t_fail++;
    }
    rbf_snapshot_close(&s);
}

TEST(load_rejects_what_is_not_an_intact_snapshot) {
    st_begin();
    const char *bad = st_path("bad");
    rbf_params p = st_params(), blocked = {0};
    uint64_t words[ST_PAYLOAD / 8] = {0};
    uint8_t image[SF_BYTES + 16] = {0}, changed[SF_BYTES + 16] = {0};
    rbf_snapshot_file s;
    rbf_file f;
    int before = rbf_t_fail;
    sf_fill(words, 0, 100);
    rbf_snapshot_write(&p, words, image);
    errno = 0;
    CHECK_EQ(rbf_snapshot_open(&s, st_path("missing"), RBF_KIND_CLASSIC), RBF_E_OS);
    CHECK_EQ(errno, ENOENT);
    CHECK_EQ(rbf_snapshot_open(&s, st_dir, RBF_KIND_CLASSIC), RBF_E_OS);
    CHECK_EQ(errno, EISDIR);
    st_write(bad, image, 0);
    sf_rejected(bad, RBF_E_SHORT, __LINE__);
    st_write(bad, image, 127);
    sf_rejected(bad, RBF_E_SHORT, __LINE__);
    st_write(bad, image, 128);
    sf_rejected(bad, RBF_E_LENGTH, __LINE__);
    st_write(bad, image, SF_BYTES - 1);
    sf_rejected(bad, RBF_E_LENGTH, __LINE__);
    st_write(bad, image, SF_BYTES + 1);
    sf_rejected(bad, RBF_E_LENGTH, __LINE__);
    for (size_t bit = 0; bit < (size_t)SF_BYTES * 8; bit += 251) { /* any flipped bit, wherever it is */
        memcpy(changed, image, SF_BYTES);
        changed[bit / 8] ^= (uint8_t)(1U << (bit % 8));
        st_write(bad, changed, SF_BYTES);
        sf_rejected(bad, bit < 64 ? RBF_E_MAGIC : bit < 1024 ? RBF_E_CHECKSUM : RBF_E_PAYLOAD, __LINE__);
    }
    CHECK_EQ(rbf_file_create(&f, st_path("live"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK); /* a live file is not a snapshot */
    rbf_file_release(&f);
    sf_rejected(st_path("live"), RBF_E_FILETYPE, __LINE__);
    CHECK_EQ(rbf_t_fail, before);

    CHECK_EQ(rbf_params_blocked(&blocked, 1000, 0.01, 7), RBF_OK); /* another class's snapshot: say which */
    uint64_t blocks[20 * 8] = {0};
    CHECK_EQ(rbf_snapshot_save(bad, &blocked, blocks, NULL), RBF_OK);
    CHECK_EQ(rbf_snapshot_open(&s, bad, RBF_KIND_CLASSIC), RBF_E_KIND);
    CHECK_EQ(s.params.kind, RBF_KIND_BLOCKED);
    CHECK_EQ(s.fd, -1);
    memcpy(changed, image, SF_BYTES); /* a later format version, sealed */
    changed[8] = 9;
    uint64_t sum = rbf_checksum64(changed, 120);
    memcpy(changed + 120, &sum, 8);
    st_write(bad, changed, SF_BYTES);
    CHECK_EQ(rbf_snapshot_open(&s, bad, RBF_KIND_CLASSIC), RBF_E_VERSION);
    CHECK_EQ(s.version_seen, 9);
    st_write(bad, image, SF_BYTES); /* control: the untouched bytes load */
    CHECK_EQ(rbf_snapshot_open(&s, bad, RBF_KIND_CLASSIC), RBF_OK);
    rbf_snapshot_close(&s);
    st_end();
}

TEST(a_file_changed_between_checking_and_reading_is_refused) {
    st_begin();
    const char *path = st_path("s.rbf");
    rbf_params p = st_params();
    uint64_t words[ST_PAYLOAD / 8] = {0}, back[ST_PAYLOAD / 8] = {0};
    uint8_t image[SF_BYTES] = {0};
    rbf_snapshot_file s;
    sf_fill(words, 0, 100);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    CHECK_EQ(rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC), RBF_OK);
    CHECK_EQ(st_read(path, image, SF_BYTES), SF_BYTES);
    image[700] ^= 0x10; /* written in place, behind the open descriptor */
    int fd = open(path, O_WRONLY);
    CHECK(fd >= 0 && pwrite(fd, image, SF_BYTES, 0) == SF_BYTES);
    if (fd >= 0) close(fd);
    CHECK_EQ(rbf_snapshot_read(&s, back), RBF_E_PAYLOAD);
    CHECK_EQ(truncate(path, SF_BYTES - 16), 0);
    CHECK_EQ(rbf_snapshot_read(&s, back), RBF_E_LENGTH);
    rbf_snapshot_close(&s);
    st_end();
}

TEST(a_failing_system_call_in_save_leaves_the_old_file_or_the_new_one_whole) {
    st_begin();
    const char *path = st_path("s.rbf");
    rbf_params p = st_params();
    uint64_t old_words[ST_PAYLOAD / 8] = {0}, new_words[ST_PAYLOAD / 8] = {0};
    int injected = 0, renamed_then_failed = 0, fds = st_fds(), before = rbf_t_fail;
    sf_fill(old_words, 0, 100);
    sf_fill(new_words, 0, 300);
    for (size_t k = 0; k < ST_FAULT_COUNT + 1; k++) {
        rbf_sys_id id = k < ST_FAULT_COUNT ? ST_FAULT_IDS[k] : RBF_SYS_RENAME;
        for (long nth = 1; nth <= 16; nth++) {
            CHECK_EQ(rbf_snapshot_save(path, &p, old_words, NULL), RBF_OK);
            rbf_fault_arm(id, nth, EIO);
            errno = 0;
            rbf_status status = rbf_snapshot_save(path, &p, new_words, NULL);
            int err = errno, hit = !rbf_fault_state.armed;
            rbf_fault_disarm();
            if (!hit) {
                CHECK_EQ(status, RBF_OK);
                CHECK(sf_holds(path, &p, new_words));
                break;
            }
            injected++;
            int is_old = sf_holds(path, &p, old_words), is_new = sf_holds(path, &p, new_words);
            renamed_then_failed += is_new;
            if (status != RBF_E_OS || err != EIO || is_old + is_new != 1 || st_entries(st_dir, 0) != 1 || st_fds() != fds) {
                fprintf(stderr, "FAIL save: fault id %d call %ld: status %d errno %d old %d new %d entries %d\n", (int)id,
                        nth, (int)status, err, is_old, is_new, st_entries(st_dir, 0));
                rbf_t_fail++;
            }
        }
    }
    CHECK_EQ(injected, 11);            /* scratch x3, open x2, write x3, fsync x2, rename */
    CHECK_EQ(renamed_then_failed, 2);  /* only the directory sync (its open, its fsync) comes after the rename */
    CHECK_EQ(rbf_t_fail, before);
    st_end();
}

TEST(a_failing_system_call_in_load_leaves_nothing_open) {
    st_begin();
    const char *path = st_path("s.rbf");
    rbf_params p = st_params();
    uint64_t words[ST_PAYLOAD / 8] = {0}, back[ST_PAYLOAD / 8] = {0};
    rbf_snapshot_file s;
    int injected = 0, fds = st_fds(), before = rbf_t_fail;
    sf_fill(words, 0, 100);
    CHECK_EQ(rbf_snapshot_save(path, &p, words, NULL), RBF_OK);
    for (size_t k = 0; k < ST_FAULT_COUNT; k++) {
        for (long nth = 1; nth <= 16; nth++) {
            rbf_fault_arm(ST_FAULT_IDS[k], nth, EIO);
            errno = 0;
            rbf_status status = rbf_snapshot_open(&s, path, RBF_KIND_CLASSIC);
            if (status == RBF_OK) status = rbf_snapshot_read(&s, back);
            int err = errno, hit = !rbf_fault_state.armed;
            rbf_fault_disarm();
            rbf_snapshot_close(&s);
            if (!hit) {
                CHECK_EQ(status, RBF_OK);
                CHECK_EQ(memcmp(back, words, ST_PAYLOAD), 0);
                break;
            }
            injected++;
            if (status != RBF_E_OS || err != EIO || st_fds() != fds) {
                fprintf(stderr, "FAIL load: fault id %d call %ld: status %d errno %d\n", (int)ST_FAULT_IDS[k], nth,
                        (int)status, err);
                rbf_t_fail++;
            }
        }
    }
    CHECK_EQ(injected, 8); /* scratch, open, fstat, pread: header, then payload and checksum, twice */
    CHECK_EQ(rbf_t_fail, before);
    st_end();
}

static void run_snapfile_tests(void) {
    RUN(save_writes_a_snapshot_and_load_reads_it_back);
    RUN(save_refuses_the_file_the_filter_lives_in);
    RUN(load_rejects_what_is_not_an_intact_snapshot);
    RUN(a_file_changed_between_checking_and_reading_is_refused);
    RUN(a_failing_system_call_in_save_leaves_the_old_file_or_the_new_one_whole);
    RUN(a_failing_system_call_in_load_leaves_nothing_open);
}
