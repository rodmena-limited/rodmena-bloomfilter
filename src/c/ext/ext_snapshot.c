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

/* `version`: the format version the decoder read, for a status that says it is not ours. */
static void ext_raise_snapshot_error(PyTypeObject *type, rbf_status status, unsigned version) {
    if (status == RBF_E_VERSION) {
        ext_raise(type, status, "format version %u is not supported by this release", version);
    } else if (status == RBF_E_FILETYPE) {
        ext_raise(type, status, "this is a live filter file, not a snapshot");
    } else {
        ext_raise(type, status, "%s", ext_corrupt_reason[status]);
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
        ext_turn turn = ext_copy_begin(self);
        if (ext_is_shared(self)) {
            rbf_snapshot_write_shared(&self->params, self->words, (uint8_t *)PyBytes_AS_STRING(out));
        } else {
            rbf_snapshot_write(&self->params, self->words, (uint8_t *)PyBytes_AS_STRING(out));
        }
        ext_copy_end(self, turn);
    }
    return out;
}

static PyObject *ext_filter_from_bytes(PyObject *cls, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"data", "concurrent", NULL};
    PyObject *data, *concurrent_obj = NULL;
    Py_buffer view;
    int concurrent;
    if (!ext_parse(ext_kind_of((PyTypeObject *)cls), args, kwargs, "O|$O:from_bytes", names, &data, &concurrent_obj)) {
        return NULL;
    }
    if (ext_concurrent_arg((PyTypeObject *)cls, concurrent_obj, &concurrent) < 0) return NULL;
    rbf_params p;
    ext_filter *self = NULL;
    if (ext_get_buffer((PyTypeObject *)cls, data, &view, "data must be a C-contiguous buffer, not %.200s") < 0) return NULL;
    /* Everything is validated on the caller's bytes; memory is requested only for a
     * snapshot that is intact and exactly as long as its header says (P2). The bytes are pinned
     * by the export: a long snapshot is checked and copied with the thread state released. */
    unsigned version;
    int detached = (size_t)view.len > EXT_DETACH_BYTES;
    PyThreadState *ts = ext_detach_if(detached);
    rbf_status status = rbf_snapshot_check_seen(view.buf, (size_t)view.len, &p, &version);
    ext_attach(ts);
    if (status != RBF_OK) {
        ext_raise_snapshot_error((PyTypeObject *)cls, status, version);
    } else if (p.kind != ext_kind_of((PyTypeObject *)cls)) { /* intact, but another class's: not damage */
        ext_raise((PyTypeObject *)cls, RBF_E_KIND, "this snapshot holds a %s; load it with %s.from_bytes()",
                  ext_classes[p.kind].name, ext_classes[p.kind].name);
    } else {
        self = ext_filter_alloc((PyTypeObject *)cls, &p, concurrent);
        if (self != NULL) {
            ts = ext_detach_if(detached);
            memcpy(self->words, (const uint8_t *)view.buf + RBF_HEADER_BYTES, (size_t)p.payload_bytes);
            ext_attach(ts);
        }
    }
    PyBuffer_Release(&view);
    return (PyObject *)self;
}
