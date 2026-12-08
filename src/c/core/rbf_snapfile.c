/* Snapshot files: save through a temporary file and a rename, load after verifying everything.
 * See rbf_storage.h. Included after rbf_storage.c, whose path and system-call helpers it uses. */
#include "core/rbf_core.h"

#define RBF_SNAP_BLOCK ((size_t)1 << 20) /* the payload is copied, summed and written this much at a time */

static int rbf_same_file(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

RBF_INTERNAL rbf_status rbf_snapshot_save_guarded(const char *path, const rbf_params *p, const uint64_t *words,
                                                  const rbf_file *own, const rbf_guard *guard) {
    uint8_t header[RBF_HEADER_BYTES], trailer[RBF_TRAILER_BYTES];
    struct stat at_path, mine;
    rbf_checksum_state sum;
    size_t length = rbf_path_length(path), room = length + RBF_TEMP_ROOM, payload = (size_t)p->payload_bytes;
    int fd = -1, saved;
    bool made = false;
    rbf_status status = RBF_E_OS;
    if (length > RBF_PATH_MAX) return RBF_E_OS;
    if (own != NULL && own->fd >= 0) { /* is `path` the file this filter lives in, under whatever name? */
        if (rbf_sys_stat(path, &at_path) == 0) {
            if (rbf_sys_fstat(own->fd, &mine) != 0) return RBF_E_OS;
            if (rbf_same_file(&at_path, &mine)) return RBF_E_OWNFILE;
        } else if (errno != ENOENT) {
            return RBF_E_OS;
        }
    }
    char *dir = rbf_scratch_alloc(length + 2), *temp = rbf_scratch_alloc(room);
    uint8_t *block = rbf_scratch_alloc(RBF_SNAP_BLOCK);
    if (dir == NULL || temp == NULL || block == NULL) goto out;
    rbf_path_dir(path, dir);
    for (int attempt = 0; attempt < 16; attempt++) {
        rbf_temp_name(dir, temp, room);
        fd = rbf_sys_open(temp, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0600);
        if (fd >= 0 || errno != EEXIST) break; /* EEXIST: the name is taken, ask for another */
    }
    if (fd < 0) goto out;
    made = true;
    rbf_header_encode(p, RBF_FILE_SNAPSHOT, header);
    if (rbf_sys_pwrite_full(fd, header, sizeof header, 0) != 0) goto out;
    rbf_checksum_begin(&sum);
    for (size_t done = 0; done < payload;) {
        size_t n = payload - done < RBF_SNAP_BLOCK ? payload - done : RBF_SNAP_BLOCK;
        /* Copy, then sum and write the copy: bits set meanwhile cannot make the checksum wrong.
         * The copy is a load per word, with the payload's one writer kept out if it has one. */
        if (guard != NULL) guard->enter(guard->owner);
        rbf_words_copy(block, words + done / 8, n / 8);
        if (guard != NULL) guard->leave(guard->owner);
        rbf_checksum_update(&sum, block, n);
        if (rbf_sys_pwrite_full(fd, block, n, (off_t)(RBF_HEADER_BYTES + done)) != 0) goto out;
        done += n;
    }
    rbf_put64(trailer, rbf_checksum_end(&sum));
    if (rbf_sys_pwrite_full(fd, trailer, sizeof trailer, (off_t)(RBF_HEADER_BYTES + payload)) != 0) goto out;
    if (rbf_sys_fsync(fd) != 0) goto out; /* the content is on disk before the name points at it */
    close(fd);
    fd = -1;
    if (rbf_sys_rename(temp, path) != 0) goto out;
    made = false; /* from here on the path holds the new snapshot, whatever happens next */
    if (rbf_sync_dir(dir) != 0) goto out;
    status = RBF_OK;
out:
    saved = errno;
    if (fd >= 0) close(fd);
    if (made) unlink(temp);
    rbf_scratch_free(block);
    rbf_scratch_free(temp);
    rbf_scratch_free(dir);
    errno = saved;
    return status;
}

RBF_INTERNAL rbf_status rbf_snapshot_save(const char *path, const rbf_params *p, const uint64_t *words,
                                          const rbf_file *own) {
    return rbf_snapshot_save_guarded(path, p, words, own, NULL);
}

/* Read the whole payload and compare its checksum with the one in the file. out == NULL:
 * only verify, through a scratch block. */
static rbf_status rbf_snapshot_pass(const rbf_snapshot_file *s, uint8_t *out) {
    uint8_t trailer[RBF_TRAILER_BYTES];
    rbf_checksum_state sum;
    size_t payload = (size_t)s->params.payload_bytes, got = 0;
    rbf_status status = RBF_E_OS;
    uint8_t *block = out == NULL ? rbf_scratch_alloc(RBF_SNAP_BLOCK) : NULL;
    int saved;
    if (out == NULL && block == NULL) return RBF_E_OS;
    rbf_checksum_begin(&sum);
    for (size_t done = 0; done < payload;) {
        size_t n = payload - done < RBF_SNAP_BLOCK ? payload - done : RBF_SNAP_BLOCK;
        uint8_t *to = out != NULL ? out + done : block;
        if (rbf_sys_pread_full(s->fd, to, n, (off_t)(RBF_HEADER_BYTES + done), &got) != 0) goto out;
        status = RBF_E_LENGTH; /* shorter than when its length was looked at */
        if (got < n) goto out;
        status = RBF_E_OS;
        rbf_checksum_update(&sum, to, n);
        done += n;
    }
    if (rbf_sys_pread_full(s->fd, trailer, sizeof trailer, (off_t)(RBF_HEADER_BYTES + payload), &got) != 0) goto out;
    status = got < sizeof trailer ? RBF_E_LENGTH : rbf_get64(trailer) == rbf_checksum_end(&sum) ? RBF_OK : RBF_E_PAYLOAD;
out:
    saved = errno;
    rbf_scratch_free(block);
    errno = saved;
    return status;
}

RBF_INTERNAL rbf_status rbf_snapshot_open(rbf_snapshot_file *s, const char *path, uint8_t kind) {
    uint8_t header[RBF_HEADER_BYTES], file_type = 0;
    struct stat st;
    rbf_params found;
    size_t got = 0;
    rbf_status status = RBF_E_OS;
    int saved;
    memset(s, 0, sizeof *s);
    s->fd = rbf_sys_open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK, 0);
    if (s->fd < 0) return RBF_E_OS;
    if (rbf_sys_fstat(s->fd, &st) != 0) goto fail;
    if (!S_ISREG(st.st_mode)) {
        errno = S_ISDIR(st.st_mode) ? EISDIR : EINVAL;
        goto fail;
    }
    if (rbf_sys_pread_full(s->fd, header, sizeof header, 0, &got) != 0) goto fail;
    status = got < sizeof header ? RBF_E_SHORT : rbf_header_decode(header, &found, &file_type);
    if (status == RBF_E_VERSION) s->version_seen = rbf_header_version(header);
    if (status != RBF_OK) goto fail;
    status = RBF_E_FILETYPE;
    if (file_type != RBF_FILE_SNAPSHOT) goto fail;
    status = RBF_E_LENGTH;
    if ((uint64_t)st.st_size != rbf_snapshot_bytes(&found)) goto fail;
    s->params = found;
    status = RBF_E_KIND;
    if (found.kind != kind) goto fail;
    status = rbf_snapshot_pass(s, NULL);
    if (status == RBF_OK) return RBF_OK;
fail:
    saved = errno;
    close(s->fd);
    s->fd = -1;
    errno = saved;
    return status;
}

RBF_INTERNAL rbf_status rbf_snapshot_read(rbf_snapshot_file *s, uint64_t *words) {
    return rbf_snapshot_pass(s, (uint8_t *)words);
}

RBF_INTERNAL void rbf_snapshot_close(rbf_snapshot_file *s) {
    if (s->fd >= 0) close(s->fd);
    s->fd = -1;
}
