/* to_bytes / from_bytes of every filter class. Included by ext_filter.c. */

/* Why a snapshot was refused, by rbf_status. A different format version and a live file
 * are not damage, so those two are plain ValueError; everything else is CorruptFilterError. */
static const char *const ext_corrupt_reason[] = {
    [RBF_E_MAGIC] = "not a rodmena_bloomfilter snapshot (bad magic)",
    [RBF_E_CHECKSUM] = "header checksum mismatch",
    [RBF_E_FIELD] = "header fields are inconsistent",
    [RBF_E_SHORT] = "snapshot is shorter than a header",
    [RBF_E_LENGTH] = "snapshot is truncated or has extra bytes",
    [RBF_E_PAYLOAD] = "payload checksum mismatch",
};

static void ext_raise_snapshot_error(rbf_status status, const uint8_t *data) {
    if (status == RBF_E_VERSION) {
        PyErr_Format(PyExc_ValueError, "format version %u is not supported by this release",
                     rbf_header_version(data));
    } else if (status == RBF_E_FILETYPE) {
        PyErr_SetString(PyExc_ValueError, "this is a live filter file, not a snapshot");
    } else {
        PyErr_SetString(ext_CorruptFilterError, ext_corrupt_reason[status]);
    }
}

static PyObject *ext_filter_to_bytes(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    /* At most 2**40 keys x 44 bits: far below PY_SSIZE_T_MAX on the 64-bit targets we build for. */
    PyObject *out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)rbf_snapshot_bytes(&self->params));
    if (out != NULL) {
        /* The checksum is taken over the copy, so a snapshot made while keys are being
         * added still verifies: it holds each of those keys entirely or in part. */
        ext_copy_begin(self);
        rbf_snapshot_write(&self->params, self->words, (uint8_t *)PyBytes_AS_STRING(out));
        ext_copy_end(self);
    }
    return out;
}

static PyObject *ext_filter_from_bytes(PyObject *cls, PyObject *args, PyObject *kwargs) {
    static char *names[] = {"data", "concurrent", NULL};
    PyObject *data, *concurrent_obj = NULL;
    Py_buffer view;
    int concurrent;
    if (!ext_parse(ext_kind_of((PyTypeObject *)cls), args, kwargs, "O|$O:from_bytes", names, &data, &concurrent_obj)) {
        return NULL;
    }
    if (ext_concurrent_arg(concurrent_obj, &concurrent) < 0) return NULL;
    rbf_params p;
    ext_filter *self = NULL;
    if (PyObject_GetBuffer(data, &view, PyBUF_SIMPLE) < 0) return NULL;
    /* Everything is validated on the caller's bytes; memory is requested only for a
     * snapshot that is intact and exactly as long as its header says (P2). */
    rbf_status status = rbf_snapshot_check(view.buf, (size_t)view.len, &p);
    if (status != RBF_OK) {
        ext_raise_snapshot_error(status, view.buf);
    } else if (p.kind != ext_kind_of((PyTypeObject *)cls)) { /* intact, but another class's: not damage */
        PyErr_Format(PyExc_ValueError, "this snapshot holds a %s; load it with %s.from_bytes()",
                     ext_classes[p.kind].name, ext_classes[p.kind].name);
    } else {
        self = ext_filter_alloc((PyTypeObject *)cls, &p, concurrent);
        if (self != NULL) memcpy(self->words, (const uint8_t *)view.buf + RBF_HEADER_BYTES, (size_t)p.payload_bytes);
    }
    PyBuffer_Release(&view);
    return (PyObject *)self;
}
