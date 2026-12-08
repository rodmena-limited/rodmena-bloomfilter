/* rodmena_bloomfilter.FilterView: the lookups of any filter class over a snapshot that stays
 * where the caller has it (SPEC 17 L4-L6). Included by ext_module.c.
 *
 * Nothing of the snapshot is copied. The object holds the caller's buffer exported for as long
 * as it lives, so a bytearray under a view cannot be resized and an mmap cannot be closed. The
 * export ends when the object is destroyed, as for every payload here: close() only switches
 * the methods off, because another thread may be in the middle of a lookup.
 *
 * A view has no method that changes anything, so it needs no lock: any number of threads read. */

typedef struct {
    PyObject_HEAD
    Py_buffer buffer; /* the snapshot */
    int exported;     /* `buffer` holds an export that has to be released */
    uint32_t closed;  /* 0, or 1 after close(): read and written atomically */
    rbf_view core;
} ext_view;

static inline int ext_view_is_closed(ext_view *self) { return __atomic_load_n(&self->closed, __ATOMIC_SEQ_CST) != 0; }

static PyObject *ext_view_raise_closed(ext_view *self) {
    return ext_raise(Py_TYPE(self), RBF_E_CLOSED, "filter is closed");
}

static int ext_view_traverse(PyObject *op, visitproc visit, void *arg) {
    Py_VISIT(Py_TYPE(op));
    Py_VISIT(((ext_view *)op)->buffer.obj);
    return 0;
}

/* Gives the buffer back. Only when nothing can be reading through it any more: the object is
 * being destroyed, or the collector found it unreachable. */
static int ext_view_clear(PyObject *op) {
    ext_view *self = (ext_view *)op;
    __atomic_store_n(&self->closed, 1, __ATOMIC_SEQ_CST);
    if (self->exported) {
        self->exported = 0;
        PyBuffer_Release(&self->buffer);
    }
    return 0;
}

static void ext_view_dealloc(PyObject *op) {
    PyTypeObject *type = Py_TYPE(op);
    PyObject_GC_UnTrack(op);
    (void)ext_view_clear(op);
    type->tp_free(op);
    Py_DECREF(type);
}

static PyObject *ext_view_new(PyTypeObject *type, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"data", NULL};
    PyObject *data;
    unsigned version = 0;
    int in_stages = 0;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "O:FilterView", (char **)names, &data)) return NULL;
    ext_view *self = (ext_view *)type->tp_alloc(type, 0);
    if (self == NULL) return NULL;
    if (ext_get_buffer(type, data, &self->buffer, "data must be a C-contiguous buffer, not %.200s") < 0) {
        Py_DECREF(self);
        return NULL;
    }
    self->exported = 1;
    /* Validation reads every byte once (two checksums). The buffer is pinned by the export, so a
     * long one is read with the thread state released. */
    PyThreadState *ts = ext_detach_if(self->buffer.len > EXT_DETACH_BYTES);
    rbf_status status = rbf_view_open(&self->core, self->buffer.buf, (size_t)self->buffer.len, &version, &in_stages);
    ext_attach(ts);
    if (status != RBF_OK) { /* the exception from_bytes() of the snapshot's own class raises */
        if (in_stages) {
            ext_scalable_stage_error(type, status);
        } else {
            ext_raise_snapshot_error(type, status, version);
        }
        Py_DECREF(self); /* releases the buffer: a refused snapshot leaves no export behind */
        return NULL;
    }
    return (PyObject *)self;
}

static int ext_view_contains(PyObject *op, PyObject *key) {
    ext_view *self = (ext_view *)op;
    rbf_pair h;
    if (ext_view_is_closed(self)) {
        ext_view_raise_closed(self);
        return -1;
    }
    if (ext_key_hash(Py_TYPE(op), key, self->core.params.seed, &h) < 0) return -1;
    return rbf_view_contains(&self->core, h);
}

static PyObject *ext_view_contains_many(PyObject *op, PyObject *keys) {
    ext_view *self = (ext_view *)op;
    rbf_pair pairs[EXT_CHUNK];
    uint8_t flags[EXT_CHUNK];
    PyThreadState *attached = NULL; /* never detached: it calls the caller's iterator */
    ext_pacer pacer = {0};
    int stop = 0;
    if (ext_view_is_closed(self)) return ext_view_raise_closed(self);
    PyObject *it = ext_keys_iter(Py_TYPE(op), keys, "contains_many");
    if (it == NULL) return NULL;
    PyObject *out = PyList_New(0);
    while (out != NULL && !stop) {
        int n = ext_hash_chunk(Py_TYPE(op), it, self->core.params.seed, pairs, &stop);
        rbf_view_contains_pairs(&self->core, pairs, (size_t)n, flags);
        for (int i = 0; i < n && !PyErr_Occurred(); i++) {
            if (PyList_Append(out, flags[i] ? Py_True : Py_False) < 0) stop = 1;
        }
        if (!stop && ext_pace(&pacer, &attached) < 0) stop = 1;
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) Py_CLEAR(out);
    return out;
}

/* Hashes the items 256 at a time and tests them; `flags`, if not NULL, gets 1 or 0 per item.
 * Returns how many may be present, or -1 with an exception set. Both buffers are pinned (the
 * snapshot by the view, the keys by the call), so a long call runs with the thread state released. */
static Py_ssize_t ext_view_fixed_run(ext_view *self, const ext_fixed *fx, uint8_t *flags) {
    rbf_pair pairs[EXT_CHUNK];
    size_t total = 0, done = 0;
    int interrupted = 0, moved = 0;
    ext_pacer pacer = {0};
    int detached = ext_fixed_bytes(fx) > EXT_DETACH_BYTES;
    if (detached) ext_pacer_begin(&pacer);
    PyThreadState *ts = ext_detach_if(detached);
    while (done < fx->n) {
        size_t n = fx->n - done < EXT_CHUNK ? fx->n - done : EXT_CHUNK;
        if (ext_fixed_hash(fx, done, n, self->core.params.seed, pairs) != RBF_OK) {
            moved = 1;
            break;
        }
        total += rbf_view_contains_pairs(&self->core, pairs, n, flags != NULL ? flags + done : NULL);
        done += n;
        if (done < fx->n && ext_pace(&pacer, &ts) < 0) {
            interrupted = 1;
            break;
        }
    }
    ext_attach(ts);
    if (moved) ext_fixed_moved(Py_TYPE(self));
    return interrupted || moved ? -1 : (Py_ssize_t)total;
}

/* The four batch lookups: `parse` is ext_fixed_parse or ext_var_parse; `want_flags` asks for an
 * answer per key (contains_*), otherwise for their number (count_*). */
static PyObject *ext_view_batch(PyObject *op, PyObject *args, PyObject *kwargs, ext_batch_parse parse,
                                const char *format, int want_flags) {
    ext_view *self = (ext_view *)op;
    ext_fixed fx;
    PyObject *out = NULL;
    if (parse(Py_TYPE(op), (uint32_t)ext_view_is_closed(self), args, kwargs, format, &fx) < 0) return NULL;
    if (want_flags) {
        out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)fx.n);
        if (out != NULL && ext_view_fixed_run(self, &fx, (uint8_t *)PyBytes_AS_STRING(out)) < 0) Py_CLEAR(out);
    } else {
        Py_ssize_t present = ext_view_fixed_run(self, &fx, NULL);
        if (present >= 0) out = PyLong_FromSsize_t(present);
    }
    ext_fixed_release(&fx);
    return out;
}

static PyObject *ext_view_contains_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_view_batch(op, args, kwargs, ext_fixed_parse, "On|$s:contains_fixed", 1);
}

static PyObject *ext_view_count_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_view_batch(op, args, kwargs, ext_fixed_parse, "On|$s:count_fixed", 0);
}

static PyObject *ext_view_contains_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_view_batch(op, args, kwargs, ext_var_parse, "OO|$i:contains_var", 1);
}

static PyObject *ext_view_count_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_view_batch(op, args, kwargs, ext_var_parse, "OO|$i:count_var", 0);
}

static PyObject *ext_view_close(PyObject *op, PyObject *noargs) {
    (void)noargs;
    __atomic_store_n(&((ext_view *)op)->closed, 1, __ATOMIC_SEQ_CST);
    Py_RETURN_NONE;
}

static PyObject *ext_view_reduce(PyObject *op, PyObject *noargs) {
    (void)noargs;
    return ext_raise(Py_TYPE(op), RBF_E_TYPE, "a FilterView cannot be copied or pickled: it reads memory that is not "
                                              "its own; pass the snapshot and make a view where it is needed");
}

/* The parameters: read from the header at construction, readable after close() as for a filter. */
static const char *const ext_view_kinds[] = {
    [RBF_KIND_CLASSIC] = "classic", [RBF_KIND_BLOCKED] = "blocked", [RBF_KIND_COUNTING] = "counting",
    [RBF_KIND_SCALABLE] = "scalable"};

enum { EXT_VIEW_KIND, EXT_VIEW_CAPACITY, EXT_VIEW_FPR, EXT_VIEW_SEED, EXT_VIEW_BITS, EXT_VIEW_BYTES, EXT_VIEW_CLOSED };

static PyObject *ext_view_get(PyObject *op, void *what) {
    ext_view *self = (ext_view *)op;
    const rbf_params *p = &self->core.params;
    switch ((int)(intptr_t)what) {
    case EXT_VIEW_KIND:
        return PyUnicode_FromString(ext_view_kinds[p->kind]);
    case EXT_VIEW_CAPACITY:
        return PyLong_FromUnsignedLongLong(rbf_view_capacity(&self->core));
    case EXT_VIEW_FPR:
        return PyFloat_FromDouble(rbf_grid_fpr(p->grid));
    case EXT_VIEW_SEED:
        return PyLong_FromUnsignedLongLong(p->seed);
    case EXT_VIEW_BITS:
        return PyLong_FromUnsignedLongLong(rbf_view_positions(&self->core));
    case EXT_VIEW_BYTES:
        return PyLong_FromUnsignedLongLong(rbf_view_bytes(&self->core));
    default:
        return PyBool_FromLong(ext_view_is_closed(self));
    }
}

static PyObject *ext_view_repr(PyObject *op) {
    ext_view *self = (ext_view *)op;
    int closed = ext_view_is_closed(self);
    PyObject *fpr = PyFloat_FromDouble(rbf_grid_fpr(self->core.params.grid));
    if (fpr == NULL) return NULL;
    PyObject *text = PyUnicode_FromFormat("%sFilterView(kind='%s', capacity=%llu, fpr=%R, seed=%llu)%s",
                                          closed ? "<closed " : "", ext_view_kinds[self->core.params.kind],
                                          (unsigned long long)rbf_view_capacity(&self->core), fpr,
                                          (unsigned long long)self->core.params.seed, closed ? ">" : "");
    Py_DECREF(fpr);
    return text;
}

#define EXT_VIEW_WHAT(n) ((void *)(intptr_t)(n))
static const PyGetSetDef ext_view_getset[] = {
    {"kind", ext_view_get, NULL,
     "'classic', 'blocked', 'counting' or 'scalable': the class of filter that wrote the snapshot.",
     EXT_VIEW_WHAT(EXT_VIEW_KIND)},
    {"capacity", ext_view_get, NULL,
     "Number of keys the filter was sized for; for a scalable filter, of its stages together.",
     EXT_VIEW_WHAT(EXT_VIEW_CAPACITY)},
    {"fpr", ext_view_get, NULL, "False-positive rate the filter was made for.", EXT_VIEW_WHAT(EXT_VIEW_FPR)},
    {"seed", ext_view_get, NULL, "Hash seed.", EXT_VIEW_WHAT(EXT_VIEW_SEED)},
    {"num_bits", ext_view_get, NULL, "What num_bits of the filter that wrote the snapshot reports.",
     EXT_VIEW_WHAT(EXT_VIEW_BITS)},
    {"size_in_bytes", ext_view_get, NULL, "Bytes of the snapshot that hold the bits or counters.",
     EXT_VIEW_WHAT(EXT_VIEW_BYTES)},
    {"closed", ext_view_get, NULL, "True once close() has been called.", EXT_VIEW_WHAT(EXT_VIEW_CLOSED)},
    {NULL, NULL, NULL, NULL, NULL},
};

static const PyMethodDef ext_view_methods[] = {
    {"contains_many", ext_view_contains_many, METH_O,
     "contains_many($self, keys, /)\n--\n\nTest every key of an iterable; returns a list of bool, one per key."},
    {"contains_fixed", (PyCFunction)(void (*)(void))ext_view_contains_fixed, METH_VARARGS | METH_KEYWORDS,
     "contains_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "Test many keys of `itemsize` bytes laid end to end in one buffer; returns bytes, one per key:\n"
     "1 if it may be present, 0 if it is not. domain='int': each item is a little-endian int64."},
    {"count_fixed", (PyCFunction)(void (*)(void))ext_view_count_fixed, METH_VARARGS | METH_KEYWORDS,
     "count_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "How many of the fixed-size keys may be present."},
    {"contains_var", (PyCFunction)(void (*)(void))ext_view_contains_var, METH_VARARGS | METH_KEYWORDS,
     EXT_DOC_CONTAINS_VAR},
    {"count_var", (PyCFunction)(void (*)(void))ext_view_count_var, METH_VARARGS | METH_KEYWORDS, EXT_DOC_COUNT_VAR},
    {"close", ext_view_close, METH_NOARGS,
     "close($self, /)\n--\n\nStop using the view: every later lookup raises FilterStateError.\n\n"
     "The buffer stays exported until the view object is destroyed. Closing twice is harmless."},
    {"__reduce__", ext_view_reduce, METH_NOARGS, "__reduce__($self, /)\n--\n\nA view cannot be pickled: TypeError."},
    {NULL, NULL, 0, NULL},
};

static const PyType_Slot ext_view_slots[] = {
    {Py_tp_doc,
     (void *)"FilterView(data)\n--\n\n"
             "The lookups of a filter over its snapshot, without copying it.\n\n"
             "`data` is what to_bytes() or save() of any of the four filter classes wrote, in any\n"
             "C-contiguous buffer: bytes, bytearray, a memoryview, an mmap. It is checked as\n"
             "from_bytes() checks it and then read in place, at whatever address it starts. `in`,\n"
             "contains_many, contains_fixed, count_fixed, contains_var and count_var answer as the\n"
             "filter that wrote it.\n\n"
             "A view cannot be changed. It keeps the buffer exported until the view object is\n"
             "destroyed: a bytearray under a view cannot be resized, an mmap cannot be closed.\n"
             "Do not change the bytes while a view reads them: lookups then answer for the\n"
             "changed bytes, though no lookup reads outside the buffer.\n\n"
             "Any number of threads may use one view."},
    {Py_tp_new, ext_view_new},
    {Py_tp_dealloc, ext_view_dealloc},
    {Py_tp_traverse, ext_view_traverse},
    {Py_tp_clear, ext_view_clear},
    {Py_tp_repr, ext_view_repr},
    {Py_tp_methods, (void *)ext_view_methods},
    {Py_tp_getset, (void *)ext_view_getset},
    {Py_sq_contains, ext_view_contains},
    {0, NULL},
};

static const PyType_Spec ext_view_spec = {"rodmena_bloomfilter.FilterView", sizeof(ext_view), 0,
                                          Py_TPFLAGS_DEFAULT | Py_TPFLAGS_IMMUTABLETYPE | Py_TPFLAGS_HAVE_GC,
                                          (PyType_Slot *)ext_view_slots};
