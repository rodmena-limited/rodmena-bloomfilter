/* File-backed filters: create / open / flush, and closing the file. Included by ext_filter.c.
 * The work is in core/rbf_storage.c; this turns arguments into it and its results into
 * Python objects and exceptions. File system calls run without the GIL. */

/* Why a file was refused, by rbf_status. As for snapshots: another format version, another
 * kind of file or another class is not damage (ValueError); the rest is CorruptFilterError. */
static const char *const ext_file_reason[] = {
    [RBF_E_MAGIC] = "not a rodmena_bloomfilter file (bad magic)",
    [RBF_E_CHECKSUM] = "header checksum mismatch",
    [RBF_E_FIELD] = "header fields are inconsistent",
    [RBF_E_SHORT] = "file is shorter than a header",
    [RBF_E_LENGTH] = "file length does not match its header",
};

static void ext_raise_file_error(PyTypeObject *type, rbf_status status, int code, PyObject *path, const rbf_file *file,
                                 const rbf_params *found) {
    switch (status) {
    case RBF_E_OS:
        ext_raise_os(type, status, code, strerror(code), path); /* names the file; MemoryError for ENOMEM */
        break;
    case RBF_E_LOCKED:
        ext_raise_os(type, status, EWOULDBLOCK, "another writer has the filter open", path);
        break;
    case RBF_E_NFS:
        ext_raise_os(type, status, ENOTSUP, "a filter on NFS can only be opened with readonly=True", path);
        break;
    case RBF_E_KIND:
        ext_raise(type, status, "this file holds a %s; open it with %s.open()", ext_classes[found->kind].name,
                  ext_classes[found->kind].name);
        break;
    case RBF_E_FILETYPE:
        ext_raise(type, status, "this file is a snapshot, not a live filter file; read it with load()");
        break;
    case RBF_E_VERSION:
        ext_raise(type, status, "format version %u is not supported by this release", file->version_seen);
        break;
    default:
        ext_raise(type, status, "%s", ext_file_reason[status]);
    }
}

/* Create (p != NULL) or open the file and return the filter object for it. */
static PyObject *ext_file_filter(PyTypeObject *type, PyObject *path, const rbf_params *p, int readonly, int concurrent) {
    ext_filter *self = (ext_filter *)type->tp_alloc(type, 0);
    rbf_lock lock = readonly ? RBF_LOCK_NONE : concurrent ? RBF_LOCK_SHARED : RBF_LOCK_EXCLUSIVE;
    rbf_params found = {.kind = 0};
    rbf_status status;
    int code;
    if (self == NULL) return NULL;
    ext_gate_init(&self->gate);
    rbf_file_init(&self->file);
    self->file_backed = 1;
    self->concurrent = concurrent;
    Py_BEGIN_ALLOW_THREADS /* reserving and syncing a large file takes as long as the disk needs */
    if (p != NULL) {
        found = *p;
        status = rbf_file_create(&self->file, PyBytes_AS_STRING(path), p, lock);
    } else {
        status = rbf_file_open(&self->file, PyBytes_AS_STRING(path), readonly, lock, ext_kind_of(type), &found);
    }
    code = errno;
    Py_END_ALLOW_THREADS
    if (status != RBF_OK) {
        ext_raise_file_error(type, status, code, path, &self->file, &found);
        Py_DECREF(self); /* the handle holds nothing: release does nothing */
        return NULL;
    }
    self->params = found;
    self->words = rbf_file_words(&self->file);
    self->file.fork_flag = &self->closed; /* a forked child finds the handle closed for good */
    return (PyObject *)self;
}

static PyObject *ext_filter_create(PyObject *cls, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"path", "capacity", "fpr", "seed", "concurrent", NULL};
    PyObject *path = NULL, *capacity_obj, *fpr_obj = NULL, *seed_obj = NULL, *concurrent_obj = NULL, *out = NULL;
    rbf_params p;
    int concurrent;
    if (!ext_parse(ext_kind_of((PyTypeObject *)cls), args, kwargs, "O&O|O$OO:create", names, PyUnicode_FSConverter,
                   &path, &capacity_obj, &fpr_obj, &seed_obj, &concurrent_obj)) {
        return NULL;
    }
    if (ext_sizing_args((PyTypeObject *)cls, ext_kind_of((PyTypeObject *)cls), "capacity", capacity_obj, fpr_obj,
                        seed_obj, &p) == 0 &&
        ext_bool_arg((PyTypeObject *)cls, concurrent_obj, "concurrent", &concurrent) == 0) {
        out = ext_file_filter((PyTypeObject *)cls, path, &p, 0, concurrent);
    }
    Py_DECREF(path);
    return out;
}

static PyObject *ext_filter_open(PyObject *cls, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"path", "readonly", "concurrent", NULL};
    PyObject *path = NULL, *readonly_obj = NULL, *concurrent_obj = NULL, *out = NULL;
    int readonly, concurrent;
    if (!ext_parse(ext_kind_of((PyTypeObject *)cls), args, kwargs, "O&|$OO:open", names, PyUnicode_FSConverter, &path,
                   &readonly_obj, &concurrent_obj)) {
        return NULL;
    }
    if (ext_bool_arg((PyTypeObject *)cls, readonly_obj, "readonly", &readonly) == 0 &&
        ext_bool_arg((PyTypeObject *)cls, concurrent_obj, "concurrent", &concurrent) == 0) {
        out = ext_file_filter((PyTypeObject *)cls, path, NULL, readonly, concurrent);
    }
    Py_DECREF(path);
    return out;
}

/* The file's part of close(): write through, unlock, close the descriptor. The caller has set
 * the closed flag and no write is in flight. The mapping stays until the object goes. */
static PyObject *ext_file_close(ext_filter *self) {
    int rc, code;
    Py_BEGIN_ALLOW_THREADS
    rc = rbf_file_close(&self->file);
    code = errno;
    Py_END_ALLOW_THREADS
    if (rc == 0) Py_RETURN_NONE;
    return ext_raise_os(Py_TYPE(self), RBF_E_OS, code, strerror(code), NULL);
}

static PyObject *ext_filter_flush(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    int rc = 0, code = 0;
    (void)noargs;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (self->file_backed) {
        Py_BEGIN_ALLOW_THREADS
        rc = rbf_file_flush(&self->file);
        code = errno;
        Py_END_ALLOW_THREADS
    }
    if (rc == 0) Py_RETURN_NONE;
    return ext_raise_os(Py_TYPE(op), RBF_E_OS, code, strerror(code), NULL);
}

static PyObject *ext_filter_get_readonly(PyObject *op, void *closure) {
    (void)closure;
    return PyBool_FromLong(((ext_filter *)op)->file.readonly);
}

/* ---- Snapshot files ---------------------------------------------------------------------- */

static void ext_save_enter(void *owner) { ext_gate_lock(&((ext_filter *)owner)->gate); }
static void ext_save_leave(void *owner) { ext_gate_unlock(&((ext_filter *)owner)->gate); }

static PyObject *ext_filter_save(PyObject *op, PyObject *arg) {
    ext_filter *self = (ext_filter *)op;
    PyObject *path = NULL;
    rbf_status status;
    int code;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (!PyUnicode_FSConverter(arg, &path)) return NULL;
    /* The payload goes out a block at a time. The one writer of a non-concurrent filter is kept
     * out while a block is copied and let in again while that block is written to the file. */
    const rbf_guard guard = {ext_save_enter, ext_save_leave, self};
    int guarded = EXT_HAVE_MUTEX && !self->concurrent;
    /* the mutex is taken for every block, without the GIL */
    if (guarded) (void)ext_gate_announce(&self->gate);
    Py_BEGIN_ALLOW_THREADS
    status = rbf_snapshot_save_guarded(PyBytes_AS_STRING(path), &self->params, self->words,
                                       self->file_backed ? &self->file : NULL, guarded ? &guard : NULL);
    code = errno;
    if (guarded) ext_gate_withdraw(&self->gate);
    Py_END_ALLOW_THREADS
    if (status == RBF_E_OWNFILE) {
        ext_raise(Py_TYPE(op), status, "save() would replace the file this filter lives in");
    } else if (status != RBF_OK) {
        ext_raise_file_error(Py_TYPE(op), status, code, path, &self->file, &self->params);
    }
    Py_DECREF(path);
    if (status != RBF_OK) return NULL;
    Py_RETURN_NONE;
}

static void ext_raise_load_error(PyTypeObject *type, rbf_status status, int code, PyObject *path,
                                 const rbf_snapshot_file *snap) {
    switch (status) {
    case RBF_E_OS:
        ext_raise_file_error(type, status, code, path, NULL, NULL);
        break;
    case RBF_E_KIND:
        ext_raise(type, status, "this snapshot holds a %s; load it with %s.load()", ext_classes[snap->params.kind].name,
                  ext_classes[snap->params.kind].name);
        break;
    case RBF_E_FILETYPE:
        ext_raise(type, status, "this file is a live filter file, not a snapshot; open it with open()");
        break;
    case RBF_E_VERSION:
        ext_raise(type, status, "format version %u is not supported by this release", snap->version_seen);
        break;
    default:
        ext_raise(type, status, "%s", ext_corrupt_reason[status]);
    }
}

/* The file is verified in full - header, length, payload checksum - before memory for the
 * filter is asked for (P2), and its checksum is checked again as the payload is read in. */
static PyObject *ext_filter_load(PyObject *cls, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"path", "concurrent", NULL};
    PyObject *path = NULL, *concurrent_obj = NULL;
    ext_filter *self = NULL;
    rbf_snapshot_file snap;
    rbf_status status;
    int concurrent, code;
    if (!ext_parse(ext_kind_of((PyTypeObject *)cls), args, kwargs, "O&|$O:load", names, PyUnicode_FSConverter, &path,
                   &concurrent_obj)) {
        return NULL;
    }
    if (ext_bool_arg((PyTypeObject *)cls, concurrent_obj, "concurrent", &concurrent) < 0) {
        Py_DECREF(path);
        return NULL;
    }
    Py_BEGIN_ALLOW_THREADS
    status = rbf_snapshot_open(&snap, PyBytes_AS_STRING(path), ext_kind_of((PyTypeObject *)cls));
    code = errno;
    Py_END_ALLOW_THREADS
    if (status == RBF_OK) {
        self = ext_filter_alloc((PyTypeObject *)cls, &snap.params, concurrent); /* NULL: MemoryError is set */
        if (self != NULL) {
            Py_BEGIN_ALLOW_THREADS
            status = rbf_snapshot_read(&snap, self->words);
            code = errno;
            Py_END_ALLOW_THREADS
            if (status != RBF_OK) Py_CLEAR(self);
        }
        rbf_snapshot_close(&snap);
    }
    if (status != RBF_OK) ext_raise_load_error((PyTypeObject *)cls, status, code, path, &snap);
    Py_DECREF(path);
    return (PyObject *)self;
}
