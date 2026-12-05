/* File-backed filters: failing system calls, missing kernel features, NFS, a path replaced
 * under an open, the guard page, and fork (S4, S5, S6, S8, S13). Helpers: test_storage.c. */
#include <signal.h>
#include <sys/mman.h>
#include <sys/wait.h>

static const rbf_sys_id ST_FAULT_IDS[] = {RBF_SYS_SCRATCH, RBF_SYS_OPEN,  RBF_SYS_PREAD,   RBF_SYS_WRITE,
                                          RBF_SYS_FSTAT,   RBF_SYS_STAT,  RBF_SYS_FALLOCATE, RBF_SYS_MMAP,
                                          RBF_SYS_FLOCK,   RBF_SYS_FSYNC, RBF_SYS_LINK,    RBF_SYS_FSTATFS,
                                          RBF_SYS_MADVISE};
#define ST_FAULT_COUNT (sizeof ST_FAULT_IDS / sizeof ST_FAULT_IDS[0])

/* Make each call of each kind fail in turn until the operation gets through untouched.
 * Returns how many different failures were injected; every one must leave nothing behind. */
static int st_fault_sweep(int creating, const char *path) {
    rbf_params p = st_params(), got = {0};
    rbf_file f;
    uint8_t before[ST_FILE] = {0}, after[ST_FILE] = {0};
    int injected = 0, fds = st_fds(), entries = st_entries(st_dir, 0);
    size_t registered = rbf_storage_registered();
    if (!creating) {
        CHECK_EQ(st_read(path, before, sizeof before), ST_FILE);
        if (st_read(path, before, sizeof before) != ST_FILE) return 0;
    }
    for (size_t k = 0; k < ST_FAULT_COUNT; k++) {
        for (long nth = 1; nth <= 16; nth++) {
            rbf_fault_arm(ST_FAULT_IDS[k], nth, EIO);
            errno = 0;
            rbf_status status = creating ? rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE)
                                         : rbf_file_open(&f, path, 0, RBF_LOCK_EXCLUSIVE, RBF_KIND_CLASSIC, &got);
            int err = errno, hit = !rbf_fault_state.armed;
            rbf_fault_disarm();
            if (!hit) { /* fewer than nth such calls: the operation ran clean */
                CHECK_EQ(status, RBF_OK);
                rbf_file_release(&f);
                if (creating) CHECK_EQ(unlink(path), 0);
                break;
            }
            injected++;
            int clean = status == RBF_E_OS && err == EIO && st_nothing_open(&f) && st_fds() == fds &&
                        st_entries(st_dir, 0) == entries && rbf_storage_registered() == registered;
            if (!creating) clean = clean && st_unlocked(path) == 1 && st_read(path, after, ST_FILE) == ST_FILE &&
                                   memcmp(before, after, ST_FILE) == 0;
            if (!clean) {
                fprintf(stderr, "FAIL %s: fault id %d call %ld: status %d errno %d fd %d entries %d (want %d) fds %d (want %d)\n",
                        creating ? "create" : "open", (int)ST_FAULT_IDS[k], nth, (int)status, err, f.fd,
                        st_entries(st_dir, 0), entries, st_fds(), fds);
                rbf_t_fail++;
                if (status == RBF_OK) rbf_file_release(&f);
                unlink(creating ? path : "/nonexistent");
            }
        }
    }
    return injected;
}

TEST(every_failing_system_call_of_create_leaves_nothing) {
    st_begin();
    int before = rbf_t_fail;
    /* open (directory, then again to sync it), fallocate, write, fsync x2, fstatfs, flock, mmap x2, madvise, link */
    CHECK(st_fault_sweep(1, st_path("f.rbf")) >= 12);
    rbf_storage_test_lacks(RBF_LACKS_TMPFILE); /* and the same through a named temporary file ... */
    CHECK(st_fault_sweep(1, st_path("f.rbf")) >= 12);
    rbf_storage_test_lacks(RBF_LACKS_TMPFILE | RBF_LACKS_FALLOCATE); /* ... writing the space out */
    CHECK(st_fault_sweep(1, st_path("f.rbf")) >= 12);
    rbf_storage_test_lacks(0);
    CHECK_EQ(rbf_t_fail, before);
    CHECK_EQ(st_entries(st_dir, 0), 0);
    st_end();
}

TEST(every_failing_system_call_of_open_leaves_nothing) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params();
    rbf_file f;
    int before = rbf_t_fail;
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    st_add(&f, 0, 40);
    rbf_file_release(&f);
    /* open, fstat, pread, fstatfs, flock, stat, mmap x2, madvise */
    CHECK(st_fault_sweep(0, path) >= 9);
    CHECK_EQ(rbf_t_fail, before);
    st_end();
}

/* A created file is complete: right size, live header, zero payload, alone in its directory. */
static int st_complete(const char *path, int entries) {
    uint8_t image[ST_FILE + 8] = {0}, zeros[ST_PAYLOAD] = {0}, type = 0;
    rbf_params back = {0}, p = st_params();
    return st_read(path, image, sizeof image) == ST_FILE && rbf_header_decode(image, &back, &type) == RBF_OK &&
           type == RBF_FILE_LIVE && same_params(&back, &p) && memcmp(image + 128, zeros, ST_PAYLOAD) == 0 &&
           st_entries(st_dir, 0) == entries;
}

TEST(create_works_where_the_kernel_lacks_a_feature) {
    st_begin();
    rbf_params p = st_params();
    rbf_file f;
    uint8_t back[16] = {0};
    rbf_fault_arm(RBF_SYS_OPEN, 1, EOPNOTSUPP); /* no O_TMPFILE on this file system */
    CHECK_EQ(rbf_file_create(&f, st_path("a"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK(!rbf_fault_state.armed);
    CHECK(st_complete(st_path("a"), 1)); /* and the temporary name is gone */
    rbf_file_release(&f);
    rbf_fault_arm(RBF_SYS_FALLOCATE, 1, EOPNOTSUPP); /* no fallocate: the space is written out */
    CHECK_EQ(rbf_file_create(&f, st_path("b"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK(!rbf_fault_state.armed);
    CHECK(st_complete(st_path("b"), 2));
    rbf_file_release(&f);
    rbf_fault_arm(RBF_SYS_LINK, 1, ENOENT); /* no /proc to name the anonymous file through */
    CHECK_EQ(rbf_file_create(&f, st_path("c"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK(!rbf_fault_state.armed);
    CHECK(st_complete(st_path("c"), 3));
    st_add(&f, 0, 20);
    CHECK_EQ(rbf_file_close(&f), 0);
    rbf_file_release(&f);
    CHECK_EQ(st_open(&f, st_path("c"), RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(st_present(&f, 0, 20), 20);
    rbf_file_release(&f);

    rbf_fault_arm(RBF_SYS_FSYNC, 2, EINVAL); /* a file system that cannot sync a directory */
    CHECK_EQ(rbf_file_create(&f, st_path("e"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK(!rbf_fault_state.armed);
    rbf_file_release(&f);
    CHECK_EQ(unlink(st_path("e")), 0);
    rbf_fault_arm(RBF_SYS_FSYNC, 1, EINVAL); /* but the file itself must sync */
    CHECK_EQ(rbf_file_create(&f, st_path("e"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
    CHECK_EQ(st_entries(st_dir, 0), 3);

    rbf_storage_test_lacks(RBF_LACKS_TMPFILE | RBF_LACKS_FALLOCATE);
    CHECK_EQ(rbf_file_create(&f, st_path("d"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK(st_complete(st_path("d"), 4));
    rbf_file_release(&f);
    st_write(st_path("taken"), "precious", 8);
    errno = 0;
    CHECK_EQ(rbf_file_create(&f, st_path("taken"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS); /* never replaces a file */
    CHECK_EQ(errno, EEXIST);
    CHECK_EQ(st_read(st_path("taken"), back, sizeof back), 8);
    CHECK_EQ(st_entries(st_dir, 0), 5);
    rbf_storage_test_lacks(0);
    st_end();
}

TEST(a_full_disk_fails_create_and_leaves_no_file) {
    st_begin();
    rbf_params p = st_params();
    rbf_file f;
    for (unsigned lacks = 0; lacks <= 3; lacks++) { /* with and without O_TMPFILE and fallocate */
        rbf_storage_test_lacks(lacks);
        /* The space is reserved by fallocate, or else by the first write. */
        rbf_fault_arm((lacks & RBF_LACKS_FALLOCATE) ? RBF_SYS_WRITE : RBF_SYS_FALLOCATE, 1, ENOSPC);
        errno = 0;
        CHECK_EQ(rbf_file_create(&f, st_path("f.rbf"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
        CHECK_EQ(errno, ENOSPC);
        CHECK(!rbf_fault_state.armed);
        CHECK(st_nothing_open(&f));
        CHECK_EQ(st_entries(st_dir, 0), 0);
    }
    rbf_storage_test_lacks(0);
    st_end();
}

TEST(writers_are_refused_on_nfs) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params();
    rbf_file f;
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    st_add(&f, 0, 10);
    rbf_file_release(&f);
    rbf_storage_test_fs_type(RBF_NFS_SUPER_MAGIC);
    CHECK_EQ(st_open(&f, path, RBF_LOCK_EXCLUSIVE), RBF_E_NFS);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_open(&f, path, RBF_LOCK_SHARED), RBF_E_NFS);
    CHECK_EQ(rbf_file_create(&f, st_path("new"), &p, RBF_LOCK_EXCLUSIVE), RBF_E_NFS);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_entries(st_dir, 0), 1);
    CHECK_EQ(st_open(&f, path, RBF_LOCK_NONE), RBF_OK); /* reading needs no lock, so it is allowed */
    CHECK_EQ(st_present(&f, 0, 10), 10);
    rbf_file_release(&f);
    rbf_storage_test_fs_type(0);
    CHECK_EQ(st_open(&f, path, RBF_LOCK_EXCLUSIVE), RBF_OK);
    rbf_file_release(&f);
    st_end();
}

static char st_swap_from[320], st_swap_to[320];
static void st_swap(void) {
    if (rename(st_swap_from, st_swap_to) != 0) abort();
}

TEST(a_path_replaced_while_opening_is_refused) {
    st_begin();
    const char *path = st_path("f.rbf"), *other = st_path("other");
    rbf_params p = st_params();
    rbf_file f;
    int fds = st_fds();
    CHECK_EQ(rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    rbf_file_release(&f);
    CHECK_EQ(rbf_file_create(&f, other, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    rbf_file_release(&f);
    snprintf(st_swap_from, sizeof st_swap_from, "%s", other);
    snprintf(st_swap_to, sizeof st_swap_to, "%s", path);
    rbf_storage_test_before_stat(st_swap); /* the lock would be on a file that is no longer at the path */
    errno = 0;
    CHECK_EQ(st_open(&f, path, RBF_LOCK_EXCLUSIVE), RBF_E_OS);
    CHECK_EQ(errno, ESTALE);
    CHECK(st_nothing_open(&f));
    CHECK_EQ(st_fds(), fds);
    CHECK_EQ(st_entries(st_dir, 0), 1);
    CHECK_EQ(st_open(&f, path, RBF_LOCK_EXCLUSIVE), RBF_OK); /* the hook fires once; a retry gets the new file */
    rbf_file_release(&f);
    st_end();
}

TEST(the_mapping_ends_in_a_page_that_cannot_be_touched) {
    st_begin();
    rbf_params p = st_params();
    rbf_file f;
    char line[256], *rest = NULL;
    int found = 0;
    size_t page = (size_t)sysconf(_SC_PAGESIZE);
    CHECK_EQ(rbf_file_create(&f, st_path("f.rbf"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    size_t mapped = (ST_FILE + page - 1) / page * page;
    CHECK_EQ(f.reserved_bytes, mapped + page);
    uintptr_t guard = (uintptr_t)f.base + mapped;
    FILE *maps = fopen("/proc/self/maps", "r");
    while (maps != NULL && fgets(line, sizeof line, maps) != NULL) { /* parsed: valgrind pads the numbers */
        unsigned long from = strtoul(line, &rest, 16), to = *rest == '-' ? strtoul(rest + 1, &rest, 16) : 0;
        if (to == 0 || *rest != ' ') continue;
        found += from <= guard && to >= guard + page && strncmp(rest + 1, "---", 3) == 0;
        found += 100 * (from < guard && to > guard); /* the file's pages and the guard are never one region */
    }
    if (maps != NULL) fclose(maps);
    CHECK_EQ(found, 1);
    rbf_file_release(&f);
    st_end();
}

TEST(a_forked_child_gets_dead_handles_and_cannot_disturb_the_parent) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params();
    rbf_file a, heap_like, b;
    uint32_t flag = 0;
    unsigned char vec;
    int status = 0;
    CHECK_EQ(rbf_file_create(&a, path, &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(rbf_file_create(&heap_like, st_path("second"), &p, RBF_LOCK_SHARED), RBF_OK); /* no fork flag given */
    a.fork_flag = &flag;
    st_add(&a, 0, 100);
    const uint8_t *base = a.base;
    fflush(NULL);
    pid_t child = fork();
    if (child == 0) {
        unsigned code = 0;
        if (a.dead != 1 || heap_like.dead != 1) code |= 1U;
        if (a.fd != -1 || heap_like.fd != -1) code |= 2U;
        if (flag != RBF_FORK_FLAG) code |= 4U;
        if (rbf_storage_registered() != 0) code |= 8U;
        if (mincore((void *)(uintptr_t)base, 1, &vec) != -1 || errno != ENOMEM) code |= 16U; /* not mapped here */
        if (rbf_file_flush(&a) != 0 || rbf_file_close(&a) != 0) code |= 32U;
        rbf_file_release(&a); /* must touch nothing */
        rbf_file_release(&heap_like);
        if (st_open(&b, path, RBF_LOCK_EXCLUSIVE) != RBF_E_LOCKED) code |= 64U; /* the parent still holds it */
        if (st_open(&b, path, RBF_LOCK_NONE) != RBF_OK || st_present(&b, 0, 100) != 100) code |= 128U;
        _exit((int)code);
    }
    CHECK(child > 0);
    CHECK_EQ(waitpid(child, &status, 0), child);
    CHECK(WIFEXITED(status));
    CHECK_EQ(WEXITSTATUS(status), 0);
    CHECK_EQ(a.dead, 0); /* the parent's handle is as it was */
    CHECK_EQ(flag, 0);
    CHECK(a.fd >= 0);
    st_add(&a, 100, 100);
    CHECK_EQ(st_present(&a, 0, 200), 200);
    CHECK_EQ(st_open(&b, path, RBF_LOCK_EXCLUSIVE), RBF_E_LOCKED); /* and so is its lock */
    CHECK_EQ(rbf_file_close(&a), 0);
    CHECK_EQ(st_open(&b, path, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(st_present(&b, 0, 200), 200);
    rbf_file_release(&a);
    rbf_file_release(&b);
    rbf_file_release(&heap_like);
    st_end();
}

/* Which of three handles a forked child finds dead, as a bit mask (bit i: handle i). */
static unsigned st_dead_in_child(const rbf_file f[3]) {
    int status = 0;
    fflush(NULL);
    pid_t child = fork();
    if (child == 0) _exit((int)(f[0].dead | (f[1].dead << 1U) | (f[2].dead << 2U) | (rbf_storage_registered() << 3U)));
    if (child < 0 || waitpid(child, &status, 0) != child || !WIFEXITED(status)) return 0xFFU;
    return (unsigned)WEXITSTATUS(status);
}

/* The count alone would not show a list that has lost or kept the wrong entry. */
TEST(the_registry_is_right_whichever_handle_leaves_first) {
    st_begin();
    rbf_params p = st_params();
    for (unsigned order = 0; order < 6; order++) { /* every order in which three handles can leave */
        unsigned first = order / 2, second = (first + 1 + order % 2) % 3, last = 3 - first - second;
        rbf_file f[3]; /* 2 is opened last: the head of the list; 0 is its tail */
        for (int i = 0; i < 3; i++) {
            CHECK_EQ(rbf_file_create(&f[i], st_path(i == 0 ? "a" : i == 1 ? "b" : "c"), &p, RBF_LOCK_EXCLUSIVE), RBF_OK);
        }
        CHECK_EQ(st_dead_in_child(f), 7U);
        CHECK_EQ(rbf_file_close(&f[first]), 0);
        CHECK_EQ(st_dead_in_child(f), 7U & ~(1U << first)); /* the two still open, and only those */
        CHECK_EQ(rbf_file_close(&f[second]), 0);
        CHECK_EQ(st_dead_in_child(f), 1U << last);
        for (int i = 0; i < 3; i++) rbf_file_release(&f[i]);
        CHECK_EQ(st_dead_in_child(f), 0U);
        CHECK_EQ(st_entries(st_dir, 1), 3);
    }
    st_end();
}

TEST(a_killed_writer_frees_the_lock_even_while_its_child_lives) {
    st_begin();
    const char *path = st_path("f.rbf");
    rbf_params p = st_params();
    rbf_file f;
    int pipefd[2], status = 0;
    pid_t grandchild = 0;
    if (pipe(pipefd) != 0) abort();
    fflush(NULL);
    pid_t writer = fork();
    if (writer == 0) { /* the writer: takes the file, forks, reports, and waits to be killed */
        close(pipefd[0]);
        if (rbf_file_create(&f, path, &p, RBF_LOCK_EXCLUSIVE) != RBF_OK) _exit(3);
        st_add(&f, 0, 100);
        pid_t g = fork();
        if (g == 0) {
            /* The child of the writer: lives on. It reports itself, so the test goes on only once
             * this child has run - until then it holds the file exactly as the writer does. */
            g = getpid();
            if (write(pipefd[1], &g, sizeof g) != (ssize_t)sizeof g) _exit(4);
            close(pipefd[1]);
            for (;;) pause();
        }
        close(pipefd[1]);
        for (;;) pause();
    }
    CHECK(writer > 0);
    close(pipefd[1]); /* a writer that gives up is then seen as the end of the pipe, not waited for for ever */
    CHECK_EQ(read(pipefd[0], &grandchild, sizeof grandchild), (ssize_t)sizeof grandchild);
    CHECK(grandchild > 0);
    CHECK_EQ(st_open(&f, path, RBF_LOCK_EXCLUSIVE), RBF_E_LOCKED); /* control: the live writer holds it */
    CHECK_EQ(writer > 0 ? kill(writer, SIGKILL) : -1, 0);
    CHECK_EQ(waitpid(writer, &status, 0), writer);
    CHECK(WIFSIGNALED(status));
    CHECK_EQ(kill(grandchild, 0), 0); /* its child is still there */
    CHECK_EQ(st_open(&f, path, RBF_LOCK_EXCLUSIVE), RBF_OK);
    CHECK_EQ(st_present(&f, 0, 100), 100); /* and what the killed writer added is in the file */
    rbf_file_release(&f);
    if (grandchild > 0) kill(grandchild, SIGKILL); /* never kill(0): that is this whole process group */
    close(pipefd[0]);
    st_end();
}

static void run_storage_fork_tests(void) {
    RUN(every_failing_system_call_of_create_leaves_nothing);
    RUN(every_failing_system_call_of_open_leaves_nothing);
    RUN(create_works_where_the_kernel_lacks_a_feature);
    RUN(a_full_disk_fails_create_and_leaves_no_file);
    RUN(writers_are_refused_on_nfs);
    RUN(a_path_replaced_while_opening_is_refused);
    RUN(the_mapping_ends_in_a_page_that_cannot_be_touched);
    RUN(a_forked_child_gets_dead_handles_and_cannot_disturb_the_parent);
    RUN(the_registry_is_right_whichever_handle_leaves_first);
    RUN(a_killed_writer_frees_the_lock_even_while_its_child_lives);
}
