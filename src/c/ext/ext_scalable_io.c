/* to_bytes / from_bytes / save / load of ScalableBloomFilter. Included by ext_scalable.c.
 *
 * A snapshot is the ordinary one - header, payload, checksum - whose payload is the stages
 * (SPEC 4). The header and the outer checksum are checked by the code every class uses; what
 * the payload holds is checked by rbf_scalable_check before any stage is given memory. */

/* The exception for stages that rbf_scalable_check refused with `status`. Returns NULL. */
static PyObject *ext_scalable_stage_error(PyTypeObject *type, rbf_status status) {
    return ext_raise(type, status, "%s",
                     status == RBF_E_PAYLOAD ? "payload checksum mismatch" : "the stages are not those of a filter");
}

/* A new object from the payload of a snapshot whose header (*outer) and checksum are good. The
 * payload is the caller's and stays where it is for the call: each stage's count is read from it
 * once (SPEC 17 L5), and a long one is checked and copied with the thread state released. */
static PyObject *ext_scalable_from_payload(PyTypeObject *type, const rbf_params *outer, const uint8_t *payload) {
    uint64_t seen[RBF_STAGES_MAX];
    int detached = outer->payload_bytes > EXT_DETACH_BYTES;
    PyThreadState *ts = ext_detach_if(detached);
    rbf_status status = rbf_scalable_check_seen(outer, payload, seen);
    ext_attach(ts);
    if (status != RBF_OK) return ext_scalable_stage_error(type, status);
    ext_scalable *self = ext_scalable_alloc(type);
    if (self == NULL) return NULL;
    ts = ext_detach_if(detached);
    status = rbf_scalable_load_seen(&self->core, outer, payload, seen);
    ext_attach(ts);
    if (status != RBF_OK) {
        Py_DECREF(self);
        return ext_raise_nomem(type);
    }
    return (PyObject *)self;
}

static PyObject *ext_scalable_to_bytes(PyObject *op, PyObject *noargs) {
    ext_scalable *self = (ext_scalable *)op;
    (void)noargs;
    for (;;) {
        if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
        /* The size is read, the bytes object made with no lock held (making it may run other
         * code), and the filter written only if it still has that size: a stage may have been
         * opened in between. */
        ext_scalable_lock(self);
        uint64_t bytes = rbf_snapshot_bytes(&self->core.params);
        ext_scalable_unlock(self);
        PyObject *out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)bytes);
        if (out == NULL) return NULL;
        ext_scalable_lock(self);
        int same = rbf_snapshot_bytes(&self->core.params) == bytes &&
                   rbf_scalable_write(&self->core, (uint8_t *)PyBytes_AS_STRING(out), (size_t)bytes);
        ext_scalable_unlock(self);
        if (same) return out;
        Py_DECREF(out);
    }
}

static PyObject *ext_scalable_from_bytes(PyObject *cls, PyObject *data) {
    Py_buffer view;
    rbf_params p;
    PyObject *out = NULL;
    unsigned version;
    if (ext_get_buffer((PyTypeObject *)cls, data, &view, "data must be a C-contiguous buffer, not %.200s") < 0) return NULL;
    PyThreadState *ts = ext_detach_if((size_t)view.len > EXT_DETACH_BYTES);
    rbf_status status = rbf_snapshot_check_seen(view.buf, (size_t)view.len, &p, &version);
    ext_attach(ts);
    if (status != RBF_OK) {
        ext_raise_snapshot_error((PyTypeObject *)cls, status, version);
    } else if (p.kind != RBF_KIND_SCALABLE) { /* intact, but another class's: not damage */
        ext_raise((PyTypeObject *)cls, RBF_E_KIND, "this snapshot holds a %s; load it with %s.from_bytes()",
                  ext_classes[p.kind].name, ext_classes[p.kind].name);
    } else {
        out = ext_scalable_from_payload((PyTypeObject *)cls, &p, (const uint8_t *)view.buf + RBF_HEADER_BYTES);
    }
    PyBuffer_Release(&view);
    return out;
}

/* The stages are copied out first (one writer at a time, as for to_bytes) and the copy is
 * written to the file without the GIL: saving takes the filter's size in memory once more. */
static PyObject *ext_scalable_save(PyObject *op, PyObject *arg) {
    ext_scalable *self = (ext_scalable *)op;
    PyObject *path = NULL;
    rbf_status status = RBF_E_OS;
    int code = ENOMEM;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    if (!PyUnicode_FSConverter(arg, &path)) return NULL;
    ext_scalable_lock(self);
    rbf_params outer = self->core.params;
    uint64_t *copy = rbf_scalable_payload_copy(&self->core);
    ext_scalable_unlock(self);
    if (copy != NULL) {
        Py_BEGIN_ALLOW_THREADS
        status = rbf_snapshot_save(PyBytes_AS_STRING(path), &outer, copy, NULL);
        code = errno;
        Py_END_ALLOW_THREADS
        rbf_scratch_free(copy);
    }
    if (status != RBF_OK) ext_raise_file_error(Py_TYPE(op), status, code, path, NULL, NULL);
    Py_DECREF(path);
    if (status != RBF_OK) return NULL;
    Py_RETURN_NONE;
}

/* The file is verified in full before its payload is read into memory (one buffer of the
 * file's own length); the stages get theirs only once that payload has been checked. */
static PyObject *ext_scalable_load(PyObject *cls, PyObject *arg) {
    PyObject *path = NULL, *out = NULL;
    rbf_snapshot_file snap;
    rbf_status status;
    uint8_t *payload = NULL;
    int code;
    if (!PyUnicode_FSConverter(arg, &path)) return NULL;
    Py_BEGIN_ALLOW_THREADS
    status = rbf_snapshot_open(&snap, PyBytes_AS_STRING(path), RBF_KIND_SCALABLE);
    code = errno;
    if (status == RBF_OK) {
        payload = rbf_scratch_alloc((size_t)snap.params.payload_bytes);
        status = payload == NULL ? RBF_E_OS : rbf_snapshot_read(&snap, (uint64_t *)(void *)payload);
        code = errno;
        rbf_snapshot_close(&snap);
    }
    Py_END_ALLOW_THREADS
    if (status == RBF_OK) {
        out = ext_scalable_from_payload((PyTypeObject *)cls, &snap.params, payload);
    } else {
        ext_raise_load_error((PyTypeObject *)cls, status, code, path, &snap);
    }
    rbf_scratch_free(payload);
    Py_DECREF(path);
    return out;
}

/* ---- statistics, copy, pickle (SPEC 3.5, A1-A7) ------------------------------------------------ */

static PyObject *ext_scalable_get_fill_ratio(PyObject *op, void *closure) {
    ext_scalable *self = (ext_scalable *)op;
    uint64_t occupied, positions;
    (void)closure;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    rbf_scalable_fill(&self->core, &occupied, &positions);
    return PyFloat_FromDouble((double)occupied / (double)positions);
}

/* The keys inserted: the stages' own counts, which the one writer changes - so under its lock. */
static PyObject *ext_scalable_estimate_count(PyObject *op, PyObject *noargs) {
    ext_scalable *self = (ext_scalable *)op;
    uint64_t inserted = 0;
    (void)noargs;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    ext_scalable_lock(self);
    for (uint32_t i = 0; i < self->core.count; i++) inserted += self->core.stages[i].inserted;
    ext_scalable_unlock(self);
    return PyFloat_FromDouble((double)inserted);
}

static PyObject *ext_scalable_estimated_fpr(PyObject *op, PyObject *noargs) {
    ext_scalable *self = (ext_scalable *)op;
    (void)noargs;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    return PyFloat_FromDouble(rbf_scalable_estimated_fpr(&self->core));
}

/* An equal filter with stages of its own: through the payload of a snapshot, as save() takes it. */
static PyObject *ext_scalable_copy(PyObject *op, PyObject *ignored) {
    ext_scalable *self = (ext_scalable *)op;
    (void)ignored; /* nothing for copy() and __copy__(), the memo for __deepcopy__() */
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    ext_scalable_lock(self);
    rbf_params outer = self->core.params;
    uint64_t *payload = rbf_scalable_payload_copy(&self->core);
    ext_scalable_unlock(self);
    if (payload == NULL) return ext_raise_nomem(Py_TYPE(op));
    ext_scalable *out = ext_scalable_alloc(Py_TYPE(op));
    if (out != NULL && rbf_scalable_load(&out->core, &outer, (const uint8_t *)payload) != RBF_OK) {
        Py_CLEAR(out);
        ext_raise_nomem(Py_TYPE(op));
    }
    rbf_scratch_free(payload);
    return (PyObject *)out;
}

static PyObject *ext_scalable_reduce(PyObject *op, PyObject *noargs) {
    PyObject *snapshot = ext_scalable_to_bytes(op, noargs); /* ValueError if closed */
    if (snapshot == NULL) return NULL;
    PyObject *out = ext_reduce_value(op, snapshot, 0);
    Py_DECREF(snapshot);
    return out;
}
