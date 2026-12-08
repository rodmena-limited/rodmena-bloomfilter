/* What a filter reports about its contents, the set operations of BloomFilter and
 * BlockedBloomFilter, and copy / pickle. Included by ext_filter.c. */

/* ---- statistics (SPEC 3.5) ------------------------------------------------------------------ */

static PyObject *ext_filter_get_fill_ratio(PyObject *op, void *closure) {
    ext_filter *self = (ext_filter *)op;
    (void)closure;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    return PyFloat_FromDouble((double)rbf_filter_occupied(&self->params, self->words) /
                              (double)rbf_filter_positions(&self->params));
}

static PyObject *ext_filter_estimate_count(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    return PyFloat_FromDouble(rbf_filter_estimate_count(&self->params, rbf_filter_occupied(&self->params, self->words)));
}

static PyObject *ext_filter_estimated_fpr(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    return PyFloat_FromDouble(rbf_filter_estimated_fpr(&self->params, self->words));
}

/* ---- set operations ------------------------------------------------------------------------- */

/* 1 if the two can be combined; 0 if this is not for us to decide (NotImplemented); -1 with an
 * exception set. Only two filters of one class, made with the same arguments, have bits that
 * mean the same thing. */
static int ext_setop_operands(PyObject *left, PyObject *right) {
    /* Either operand may be anything at all: `1 | filter` comes here too. */
    const ext_state *st = ext_state_if_ours(Py_TYPE(left));
    if (st == NULL || Py_TYPE(left) != Py_TYPE(right) ||
        (Py_TYPE(left) != st->types[RBF_KIND_CLASSIC] && Py_TYPE(left) != st->types[RBF_KIND_BLOCKED])) {
        return 0;
    }
    ext_filter *a = (ext_filter *)left, *b = (ext_filter *)right;
    if (ext_is_closed(a) || ext_is_closed(b)) {
        ext_raise_closed(ext_is_closed(a) ? a : b);
        return -1;
    }
    if (a->params.units != b->params.units || a->params.k_or_s != b->params.k_or_s || a->params.seed != b->params.seed) {
        ext_raise(Py_TYPE(left), RBF_E_MISMATCH, "the filters differ in size, number of hashes or seed: only filters "
                                                 "made with the same capacity, fpr and seed can be combined");
        return -1;
    }
    return 1;
}

static void ext_setop_apply(uint64_t *dst, const ext_filter *a, const ext_filter *b, int intersect) {
    size_t n = (size_t)(a->params.payload_bytes / 8);
    if (intersect) {
        rbf_words_and(dst, a->words, b->words, n);
    } else {
        rbf_words_or(dst, a->words, b->words, n);
    }
}

/* a | b, a & b: a new filter in memory, not concurrent, with the left operand's arguments. */
static PyObject *ext_setop(PyObject *left, PyObject *right, int intersect) {
    int ok = ext_setop_operands(left, right);
    if (ok == 0) Py_RETURN_NOTIMPLEMENTED;
    if (ok < 0) return NULL;
    ext_filter *out = ext_filter_alloc(Py_TYPE(left), &((ext_filter *)left)->params, 0);
    if (out != NULL) ext_setop_apply(out->words, (ext_filter *)left, (ext_filter *)right, intersect);
    return (PyObject *)out;
}

/* a |= b, a &= b: into a, which must be a filter its one writer may rewrite. */
static PyObject *ext_setop_inplace(PyObject *left, PyObject *right, int intersect) {
    int ok = ext_setop_operands(left, right);
    if (ok == 0) Py_RETURN_NOTIMPLEMENTED;
    if (ok < 0) return NULL;
    ext_filter *self = (ext_filter *)left;
    if (ext_refuse_readonly(self)) return NULL;
    if (self->concurrent) { /* other writers may be in the middle of a key */
        return ext_raise(Py_TYPE(left), RBF_E_MODE, "%s is not available on a concurrent filter", intersect ? "&=" : "|=");
    }
    ext_entry entry = ext_write_enter(self, EXT_STAYS); /* the other filter is kept as it is by the GIL */
    if (!entry.how) return ext_raise_closed(self);
    ext_setop_apply(self->words, self, (ext_filter *)right, intersect);
    ext_write_leave(self, entry);
    Py_INCREF(left);
    return left;
}

static PyObject *ext_filter_or(PyObject *left, PyObject *right) { return ext_setop(left, right, 0); }
static PyObject *ext_filter_and(PyObject *left, PyObject *right) { return ext_setop(left, right, 1); }
static PyObject *ext_filter_ior(PyObject *left, PyObject *right) { return ext_setop_inplace(left, right, 0); }
static PyObject *ext_filter_iand(PyObject *left, PyObject *right) { return ext_setop_inplace(left, right, 1); }

/* ---- copy and pickle ------------------------------------------------------------------------- */

/* A filter in memory with the same bits and the same mode, whatever the original lives in. */
static PyObject *ext_filter_copy(PyObject *op, PyObject *ignored) {
    ext_filter *self = (ext_filter *)op;
    (void)ignored; /* nothing for copy() and __copy__(), the memo for __deepcopy__() */
    if (ext_is_closed(self)) return ext_raise_closed(self);
    ext_filter *out = ext_filter_alloc(Py_TYPE(op), &self->params, self->concurrent);
    if (out == NULL) return NULL;
    ext_copy_payload(self, (uint8_t *)out->words); /* as to_bytes(): the filter at one moment, or each racing key in part */
    return (PyObject *)out;
}

/* (function that rebuilds, its arguments) for pickle: the class, a snapshot, the mode. */
static PyObject *ext_reduce_value(PyObject *op, PyObject *snapshot, int concurrent) {
    PyObject *module = PyType_GetModule(Py_TYPE(op)); /* borrowed: the module this class belongs to */
    PyObject *rebuild = module == NULL ? NULL : PyObject_GetAttrString(module, "_unpickle");
    PyObject *out = rebuild == NULL ? NULL
                                    : Py_BuildValue("(O(OOO))", rebuild, (PyObject *)Py_TYPE(op), snapshot,
                                                    concurrent ? Py_True : Py_False);
    Py_XDECREF(rebuild);
    return out;
}

static PyObject *ext_filter_reduce(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (self->file_backed) {
        return ext_raise(Py_TYPE(op), RBF_E_TYPE, "a file-backed filter cannot be pickled: pickle its copy(), or pass "
                                                  "the path and open the file where it is needed");
    }
    PyObject *snapshot = ext_filter_to_bytes(op, noargs);
    if (snapshot == NULL) return NULL;
    PyObject *out = ext_reduce_value(op, snapshot, self->concurrent);
    Py_DECREF(snapshot);
    return out;
}
