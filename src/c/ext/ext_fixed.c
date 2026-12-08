/* add_fixed / contains_fixed / count_fixed of every filter class: many keys of one size, laid end
 * to end in one buffer. No Python object is made per key. Included by ext_filter.c.
 * The *_var methods (ext_var.c) run through the same loops: there the keys are of any size, and a
 * second buffer says where each one ends. */

typedef struct {
    Py_buffer view; /* the keys: holds the caller's buffer for the whole call */
    size_t itemsize, n;
    rbf_domain domain;
    Py_buffer offsets; /* *_var only (var.width is not 0): held for the whole call too */
    rbf_var var;
} ext_fixed;

/* The bytes of input a call works through: more than EXT_DETACH_BYTES are worked through with the
 * thread state released (SPEC 17 L10). */
static inline size_t ext_fixed_bytes(const ext_fixed *fx) {
    return (size_t)fx->view.len + (fx->var.width != 0 ? (size_t)fx->offsets.len : 0);
}

/* (h1, h2) of keys done .. done + n. Only *_var can fail: with RBF_E_OFFSETS, if an offset is no
 * longer what it was when the call checked it. */
static inline rbf_status ext_fixed_hash(const ext_fixed *fx, size_t done, size_t n, uint64_t seed, rbf_pair *pairs) {
    if (fx->var.width != 0) return rbf_var_hash(&fx->var, done, n, seed, pairs);
    rbf_hash_fixed((const uint8_t *)fx->view.buf + done * fx->itemsize, fx->itemsize, n, seed, fx->domain, pairs);
    return RBF_OK;
}

static void *ext_fixed_moved(PyTypeObject *type) {
    return ext_raise(type, RBF_E_OFFSETS, "offsets were changed while the call was reading them");
}

static void ext_fixed_release(ext_fixed *fx) {
    if (fx->var.width != 0) PyBuffer_Release(&fx->offsets);
    PyBuffer_Release(&fx->view);
}

static int ext_fixed_value_error(PyTypeObject *type, const char *message) {
    ext_raise(type, RBF_E_ARG, "%s", message);
    return -1;
}

/* Parses (data, itemsize, *, domain="bytes"). 0 on success: the caller releases fx->view.
 * closed: the filter's closed flag, read by the caller; not 0 raises once the arguments are known to parse. */
static int ext_fixed_parse(PyTypeObject *type, uint32_t closed, PyObject *args, PyObject *kwargs, const char *format,
                           ext_fixed *fx) {
    static char *const names[] = {"data", "itemsize", "domain", NULL};
    PyObject *data;
    Py_ssize_t itemsize;
    const char *domain = "bytes";
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, format, (char **)names, &data, &itemsize, &domain)) return -1;
    if (closed != 0) {
        ext_closed_error(type, closed);
        return -1;
    }
    int as_int = strcmp(domain, "int") == 0;
    if (!as_int && strcmp(domain, "bytes") != 0) return ext_fixed_value_error(type, "domain must be 'bytes' or 'int'");
    if (itemsize < 1) return ext_fixed_value_error(type, "itemsize must be at least 1");
    if (as_int && itemsize != 8) return ext_fixed_value_error(type, "domain 'int' needs itemsize 8");
    /* Any C-contiguous buffer, read as raw bytes whatever its own item type is. */
    if (ext_get_buffer(type, data, &fx->view, "data must be a C-contiguous buffer, not %.200s") < 0) return -1;
    if (fx->view.len % itemsize != 0) {
        ext_raise(type, RBF_E_ARG, "data length %zd is not a multiple of itemsize %zd", fx->view.len, itemsize);
        PyBuffer_Release(&fx->view);
        return -1;
    }
    fx->itemsize = (size_t)itemsize;
    fx->n = (size_t)(fx->view.len / itemsize);
    fx->domain = as_int ? RBF_DOMAIN_INT : RBF_DOMAIN_BYTES;
    fx->var.width = 0;
    return 0;
}

/* Hashes the items 256 at a time and adds them (`writing`) or tests them. `flags`, if not
 * NULL, receives 1 or 0 per item tested. Returns how many were new or present, or -1 with
 * an exception set; a writer that is stopped has added the chunks before the stop. */
static Py_ssize_t ext_fixed_run(ext_filter *self, const ext_fixed *fx, int writing, uint8_t *flags) {
    rbf_pair pairs[EXT_CHUNK];
    size_t total = 0, done = 0;
    int closed = 0, interrupted = 0, moved = 0;
    ext_pacer pacer = {0};
    /* The keys are pinned by the caller's buffer: more than EXT_DETACH_BYTES of them are worked
     * through with the thread state released. Before CPython 3.13 the adds to a non-concurrent
     * filter keep it: there the GIL is what keeps its writers apart (ext_gate.c). */
    int detached = ext_fixed_bytes(fx) > EXT_DETACH_BYTES && (!writing || self->concurrent || EXT_HAVE_MUTEX);
    int announced = detached && writing && !self->concurrent; /* it will take the mutex without the GIL */
    ext_bulk bulk;
    if (detached) ext_pacer_begin(&pacer);
    ext_bulk_begin(&bulk, announced ? &self->gate : NULL, detached);
    while (done < fx->n) {
        size_t n = fx->n - done < EXT_CHUNK ? fx->n - done : EXT_CHUNK;
        if (ext_fixed_hash(fx, done, n, self->params.seed, pairs) != RBF_OK) {
            moved = 1;
            break;
        }
        if (!writing) {
            total += rbf_filter_contains_pairs(&self->params, self->words, pairs, n,
                                               flags != NULL ? flags + done : NULL);
        } else if (!ext_apply(self, pairs, n, ext_bulk_standing(&bulk), &total)) {
            closed = 1;
            break;
        }
        done += n;
        if (done < fx->n && ext_bulk_pace(&bulk, &pacer) < 0) {
            interrupted = 1;
            break;
        }
    }
    ext_bulk_end(&bulk);
    if (closed) ext_raise_closed(self);
    if (moved) ext_fixed_moved(Py_TYPE(self));
    return closed || interrupted || moved ? -1 : (Py_ssize_t)total;
}

static PyObject *ext_filter_add_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    ext_filter *self = (ext_filter *)op;
    ext_fixed fx;
    if (ext_fixed_parse(Py_TYPE(op), ext_closed_state(self), args, kwargs, "On|$s:add_fixed", &fx) < 0) return NULL;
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
    if (ext_fixed_parse(Py_TYPE(op), ext_closed_state(self), args, kwargs, "On|$s:contains_fixed", &fx) < 0) return NULL;
    PyObject *out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)fx.n);
    if (out != NULL && ext_fixed_run(self, &fx, 0, (uint8_t *)PyBytes_AS_STRING(out)) < 0) Py_CLEAR(out);
    PyBuffer_Release(&fx.view);
    return out;
}

static PyObject *ext_filter_count_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    ext_filter *self = (ext_filter *)op;
    ext_fixed fx;
    if (ext_fixed_parse(Py_TYPE(op), ext_closed_state(self), args, kwargs, "On|$s:count_fixed", &fx) < 0) return NULL;
    Py_ssize_t present = ext_fixed_run(self, &fx, 0, NULL);
    PyBuffer_Release(&fx.view);
    return present < 0 ? NULL : PyLong_FromSsize_t(present);
}
