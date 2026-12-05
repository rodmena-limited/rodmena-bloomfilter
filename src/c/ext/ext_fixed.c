/* add_fixed / contains_fixed / count_fixed of every filter class: many keys of one size, laid end
 * to end in one buffer. No Python object is made per key. Included by ext_filter.c. */

typedef struct {
    Py_buffer view; /* holds the caller's buffer for the whole call */
    size_t itemsize, n;
    rbf_domain domain;
} ext_fixed;

static int ext_fixed_value_error(const char *message) {
    PyErr_SetString(PyExc_ValueError, message);
    return -1;
}

/* Parses (data, itemsize, *, domain="bytes"). 0 on success: the caller releases fx->view.
 * closed: the filter's closed flag, read by the caller; not 0 raises once the arguments are known to parse. */
static int ext_fixed_parse(uint32_t closed, PyObject *args, PyObject *kwargs, const char *format, ext_fixed *fx) {
    static char *names[] = {"data", "itemsize", "domain", NULL};
    PyObject *data;
    Py_ssize_t itemsize;
    const char *domain = "bytes";
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, format, names, &data, &itemsize, &domain)) return -1;
    if (closed != 0) {
        ext_closed_error(closed);
        return -1;
    }
    int as_int = strcmp(domain, "int") == 0;
    if (!as_int && strcmp(domain, "bytes") != 0) return ext_fixed_value_error("domain must be 'bytes' or 'int'");
    if (itemsize < 1) return ext_fixed_value_error("itemsize must be at least 1");
    if (as_int && itemsize != 8) return ext_fixed_value_error("domain 'int' needs itemsize 8");
    /* Any C-contiguous buffer, read as raw bytes whatever its own item type is. */
    if (!PyObject_CheckBuffer(data) || PyObject_GetBuffer(data, &fx->view, PyBUF_SIMPLE) < 0) {
        if (!PyErr_Occurred() || PyErr_ExceptionMatches(PyExc_BufferError)) {
            PyErr_Format(PyExc_TypeError, "data must be a C-contiguous buffer, not %.200s", Py_TYPE(data)->tp_name);
        }
        return -1;
    }
    if (fx->view.len % itemsize != 0) {
        PyErr_Format(PyExc_ValueError, "data length %zd is not a multiple of itemsize %zd", fx->view.len, itemsize);
        PyBuffer_Release(&fx->view);
        return -1;
    }
    fx->itemsize = (size_t)itemsize;
    fx->n = (size_t)(fx->view.len / itemsize);
    fx->domain = as_int ? RBF_DOMAIN_INT : RBF_DOMAIN_BYTES;
    return 0;
}

/* Hashes the items 256 at a time and adds them (`writing`) or tests them. `flags`, if not
 * NULL, receives 1 or 0 per item tested. Returns how many were new or present, or -1 with
 * an exception set; a writer that is stopped has added the chunks before the stop. */
static Py_ssize_t ext_fixed_run(ext_filter *self, const ext_fixed *fx, int writing, uint8_t *flags) {
    rbf_pair pairs[EXT_CHUNK];
    const uint8_t *data = fx->view.buf;
    size_t total = 0, done = 0;
    int closed = 0, interrupted = 0;
    ext_pacer pacer = {0};
    /* Without the GIL where nothing needs it: tests, and adds to a concurrent filter. A short
     * call keeps it: getting the GIL back can take longer than the call. */
    int detached = fx->n >= EXT_DETACH_MIN && (!writing || self->concurrent);
    if (detached) ext_pacer_begin(&pacer);
    PyThreadState *ts = detached ? PyEval_SaveThread() : NULL;
    while (done < fx->n) {
        size_t n = fx->n - done < EXT_CHUNK ? fx->n - done : EXT_CHUNK;
        rbf_hash_fixed(data + done * fx->itemsize, fx->itemsize, n, self->params.seed, fx->domain, pairs);
        if (!writing) {
            total += rbf_filter_contains_pairs(&self->params, self->words, pairs, n,
                                               flags != NULL ? flags + done : NULL);
        } else if (!ext_apply(self, pairs, n, detached, &total)) {
            closed = 1;
            break;
        }
        done += n;
        if (done < fx->n && ext_pace(&pacer, &ts) < 0) {
            interrupted = 1;
            break;
        }
    }
    if (ts != NULL) PyEval_RestoreThread(ts);
    if (closed) ext_raise_closed(self);
    return closed || interrupted ? -1 : (Py_ssize_t)total;
}

static PyObject *ext_filter_add_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    ext_filter *self = (ext_filter *)op;
    ext_fixed fx;
    if (ext_fixed_parse(ext_closed_state(self), args, kwargs, "On|$s:add_fixed", &fx) < 0) return NULL;
    if (ext_refuse_readonly(self)) {
        PyBuffer_Release(&fx.view);
        return NULL;
    }
    Py_ssize_t added = ext_fixed_run(self, &fx, 1, NULL);
    PyBuffer_Release(&fx.view);
    return added < 0 ? NULL : PyLong_FromSsize_t(added);
}

static PyObject *ext_filter_contains_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    ext_filter *self = (ext_filter *)op;
    ext_fixed fx;
    if (ext_fixed_parse(ext_closed_state(self), args, kwargs, "On|$s:contains_fixed", &fx) < 0) return NULL;
    PyObject *out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)fx.n);
    if (out != NULL && ext_fixed_run(self, &fx, 0, (uint8_t *)PyBytes_AS_STRING(out)) < 0) Py_CLEAR(out);
    PyBuffer_Release(&fx.view);
    return out;
}

static PyObject *ext_filter_count_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    ext_filter *self = (ext_filter *)op;
    ext_fixed fx;
    if (ext_fixed_parse(ext_closed_state(self), args, kwargs, "On|$s:count_fixed", &fx) < 0) return NULL;
    Py_ssize_t present = ext_fixed_run(self, &fx, 0, NULL);
    PyBuffer_Release(&fx.view);
    return present < 0 ? NULL : PyLong_FromSsize_t(present);
}
