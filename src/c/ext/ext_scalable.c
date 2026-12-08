/* rodmena_bloomfilter.ScalableBloomFilter: a filter that opens a new, larger stage whenever the
 * last one is full (core/rbf_scalable.h). Included by ext_filter.c.
 *
 * An object of its own, not the ext_filter of the other classes: it has no single payload, no
 * file behind it and no concurrent mode. The rules are the same otherwise - keys are hashed
 * first and applied afterwards, one writer at a time (the gate's mutex, or the GIL before
 * CPython 3.13: ext_gate.c), readers never wait, and the memory is released only with the
 * object. What only the writer changes - the stages' key counts, the size of the snapshot - is
 * read under the same lock. */

typedef struct {
    PyObject_HEAD
    rbf_scalable core;
    uint32_t closed;
    ext_gate gate;
} ext_scalable;

static const char *const ext_stage_kinds[] = {[RBF_KIND_CLASSIC] = "classic", [RBF_KIND_BLOCKED] = "blocked"};

static inline void ext_scalable_lock(ext_scalable *self) { ext_gate_lock(&self->gate); }
static inline void ext_scalable_unlock(ext_scalable *self) { ext_gate_unlock(&self->gate); }

static ext_scalable *ext_scalable_alloc(PyTypeObject *type) {
    ext_scalable *self = (ext_scalable *)type->tp_alloc(type, 0); /* zeroed: open, unlocked, no stage */
    if (self != NULL) ext_gate_init(&self->gate);
    return self;
}

static inline int ext_scalable_is_closed(ext_scalable *self) {
    return __atomic_load_n(&self->closed, __ATOMIC_SEQ_CST) != 0;
}

static PyObject *ext_scalable_raise_closed(ext_scalable *self) {
    return ext_raise(Py_TYPE(self), RBF_E_CLOSED, "filter is closed");
}

static void ext_scalable_dealloc(PyObject *op) {
    PyTypeObject *type = Py_TYPE(op);
    rbf_scalable_free(&((ext_scalable *)op)->core); /* nothing to free in an object that was never filled in */
    type->tp_free(op);
    Py_DECREF(type);
}

static PyObject *ext_scalable_new(PyTypeObject *type, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"initial_capacity", "fpr", "seed", "kind", NULL};
    PyObject *capacity_obj, *fpr_obj = NULL, *seed_obj = NULL, *kind_obj = NULL;
    uint8_t stage_kind = RBF_KIND_CLASSIC;
    rbf_params p;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "O|O$OO:ScalableBloomFilter", (char **)names, &capacity_obj,
                                     &fpr_obj, &seed_obj, &kind_obj)) {
        return NULL;
    }
    if (kind_obj != NULL) {
        if (ext_require(type, kind_obj, PyUnicode_Check(kind_obj), "kind", "a str") < 0) return NULL;
        if (PyUnicode_CompareWithASCIIString(kind_obj, "blocked") == 0) {
            stage_kind = RBF_KIND_BLOCKED;
        } else if (PyUnicode_CompareWithASCIIString(kind_obj, "classic") != 0) {
            return ext_raise(type, RBF_E_ARG, "kind must be 'classic' or 'blocked'");
        }
    }
    /* The arguments are those of a first stage of that kind: checked the same way, before any memory is asked for. */
    if (ext_sizing_args(type, stage_kind, "initial_capacity", capacity_obj, fpr_obj, seed_obj, &p) < 0) return NULL;
    ext_scalable *self = ext_scalable_alloc(type);
    if (self == NULL) return NULL;
    if (rbf_scalable_init(&self->core, stage_kind, p.capacity, rbf_grid_fpr(p.grid), p.seed) != RBF_OK) {
        Py_DECREF(self);
        return ext_raise_nomem(type); /* the arguments were checked: memory is all that can be missing */
    }
    return (PyObject *)self;
}

/* Insert the hashed keys that no stage reports, one writer at a time. 0, or what stopped it:
 * -1 the filter is closed, -2 a key could not be inserted (*why). *added counts what went in. */
static int ext_scalable_apply(ext_scalable *self, const rbf_pair *pairs, size_t n, int standing, size_t *added,
                              rbf_status *why) {
    int rc = 0;
    ext_turn turn = ext_gate_enter(&self->gate, standing);
    ext_gate_count(turn, standing);
    /* A key is in when its bits are set and its stage has counted it. A fork between the two
     * would give the child a filter no calls produce, with a snapshot that may be refused. A
     * writer that the GIL covers needs no hold: the thread that forks has the GIL. */
    uint32_t *hold = turn.took ? rbf_fork_hold() : NULL;
    if (ext_scalable_is_closed(self)) rc = -1;
    for (size_t i = 0; rc == 0 && i < n; i++) {
        int one = rbf_scalable_add(&self->core, pairs[i], why);
        if (one < 0) {
            rc = -2;
        } else {
            *added += (size_t)one;
        }
    }
    if (hold != NULL) rbf_fork_release(hold);
    ext_gate_leave(&self->gate, turn);
    return rc;
}

static PyObject *ext_scalable_raise(ext_scalable *self, int rc, rbf_status why) {
    if (rc == -1) return ext_scalable_raise_closed(self);
    if (why == RBF_E_FULL) {
        return ext_raise(Py_TYPE(self), why, "the filter cannot grow any further: its last stage is full and it is "
                                             "stage 40, or the next would hold more than 2**40 keys");
    }
    return ext_raise_nomem(Py_TYPE(self));
}

static PyObject *ext_scalable_add(PyObject *op, PyObject *key) {
    ext_scalable *self = (ext_scalable *)op;
    rbf_pair h;
    rbf_status why = RBF_OK;
    size_t added = 0;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    if (ext_key_hash(Py_TYPE(op), key, self->core.params.seed, &h) < 0) return NULL;
    int rc = ext_scalable_apply(self, &h, 1, EXT_MAY_GO, &added, &why);
    return rc != 0 ? ext_scalable_raise(self, rc, why) : PyBool_FromLong(added != 0);
}

static int ext_scalable_contains(PyObject *op, PyObject *key) {
    ext_scalable *self = (ext_scalable *)op;
    rbf_pair h;
    if (ext_scalable_is_closed(self)) {
        ext_scalable_raise_closed(self);
        return -1;
    }
    if (ext_key_hash(Py_TYPE(op), key, self->core.params.seed, &h) < 0) return -1;
    return rbf_scalable_contains(&self->core, h);
}

static PyObject *ext_scalable_update(PyObject *op, PyObject *keys) {
    ext_scalable *self = (ext_scalable *)op;
    rbf_pair pairs[EXT_CHUNK];
    PyThreadState *attached = NULL;
    ext_pacer pacer = {0};
    rbf_status why = RBF_OK;
    size_t added = 0;
    int stop = 0, rc = 0;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    PyObject *it = ext_keys_iter(Py_TYPE(op), keys, "update");
    if (it == NULL) return NULL;
    while (!stop && rc == 0) {
        /* Keys hashed before a failure are still added: update() stops at the key that failed. */
        int n = ext_hash_chunk(Py_TYPE(op), it, self->core.params.seed, pairs, &stop);
        if (n > 0) rc = ext_scalable_apply(self, pairs, (size_t)n, EXT_MAY_GO, &added, &why);
        if (!stop && rc == 0 && ext_pace(&pacer, &attached) < 0) break;
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) return NULL;
    return rc != 0 ? ext_scalable_raise(self, rc, why) : PyLong_FromSize_t(added);
}

static PyObject *ext_scalable_contains_many(PyObject *op, PyObject *keys) {
    ext_scalable *self = (ext_scalable *)op;
    rbf_pair pairs[EXT_CHUNK];
    PyThreadState *attached = NULL;
    ext_pacer pacer = {0};
    int stop = 0;
    if (ext_scalable_is_closed(self)) return ext_scalable_raise_closed(self);
    PyObject *it = ext_keys_iter(Py_TYPE(op), keys, "contains_many");
    if (it == NULL) return NULL;
    PyObject *out = PyList_New(0);
    while (out != NULL && !stop) {
        int n = ext_hash_chunk(Py_TYPE(op), it, self->core.params.seed, pairs, &stop);
        for (int i = 0; i < n && !PyErr_Occurred(); i++) {
            if (PyList_Append(out, rbf_scalable_contains(&self->core, pairs[i]) ? Py_True : Py_False) < 0) stop = 1;
        }
        if (!stop && ext_pace(&pacer, &attached) < 0) stop = 1;
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) Py_CLEAR(out);
    return out;
}

/* The *_fixed methods: hash the items 256 at a time, then add them (`writing`) or test them. Returns
 * how many were new or present, or -1 with an exception set (the chunks before a stop are in).
 * As for the other classes (ext_fixed.c), a long buffer is worked through with the thread state
 * released; a stage opened on the way gets its memory from the system, not from Python. */
static Py_ssize_t ext_scalable_fixed_run(ext_scalable *self, const ext_fixed *fx, int writing, uint8_t *flags) {
    rbf_pair pairs[EXT_CHUNK];
    ext_pacer pacer = {0};
    rbf_status why = RBF_OK;
    size_t total = 0, done = 0;
    int rc = 0, interrupted = 0, moved = 0;
    int detached = ext_fixed_bytes(fx) > EXT_DETACH_BYTES && (!writing || EXT_HAVE_MUTEX);
    int announced = detached && writing; /* it will take the mutex without the GIL */
    ext_bulk bulk;
    if (detached) ext_pacer_begin(&pacer);
    ext_bulk_begin(&bulk, announced ? &self->gate : NULL, detached);
    while (done < fx->n) {
        size_t n = fx->n - done < EXT_CHUNK ? fx->n - done : EXT_CHUNK;
        if (ext_fixed_hash(fx, done, n, self->core.params.seed, pairs) != RBF_OK) {
            moved = 1;
            break;
        }
        if (writing) {
            rc = ext_scalable_apply(self, pairs, n, ext_bulk_standing(&bulk), &total, &why);
            if (rc != 0) break;
        } else {
            for (size_t i = 0; i < n; i++) {
                int hit = rbf_scalable_contains(&self->core, pairs[i]);
                total += (size_t)hit;
                if (flags != NULL) flags[done + i] = (uint8_t)hit;
            }
        }
        done += n;
        if (done < fx->n && ext_bulk_pace(&bulk, &pacer) < 0) {
            interrupted = 1;
            break;
        }
    }
    ext_bulk_end(&bulk);
    if (rc != 0) ext_scalable_raise(self, rc, why);
    if (moved) ext_fixed_moved(Py_TYPE(self));
    return rc != 0 || interrupted || moved ? -1 : (Py_ssize_t)total;
}

/* The six batch methods: `parse` is ext_fixed_parse or ext_var_parse. */
static PyObject *ext_scalable_fixed(PyObject *op, PyObject *args, PyObject *kwargs, ext_batch_parse parse,
                                    const char *format, int writing, int want_flags) {
    ext_scalable *self = (ext_scalable *)op;
    ext_fixed fx;
    PyObject *out = NULL;
    if (parse(Py_TYPE(op), (uint32_t)ext_scalable_is_closed(self), args, kwargs, format, &fx) < 0) return NULL;
    if (want_flags) {
        out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)fx.n);
        if (out != NULL && ext_scalable_fixed_run(self, &fx, 0, (uint8_t *)PyBytes_AS_STRING(out)) < 0) Py_CLEAR(out);
    } else {
        Py_ssize_t count = ext_scalable_fixed_run(self, &fx, writing, NULL);
        if (count >= 0) out = PyLong_FromSsize_t(count);
    }
    ext_fixed_release(&fx);
    return out;
}

static PyObject *ext_scalable_add_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_scalable_fixed(op, args, kwargs, ext_fixed_parse, "On|$s:add_fixed", 1, 0);
}

static PyObject *ext_scalable_contains_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_scalable_fixed(op, args, kwargs, ext_fixed_parse, "On|$s:contains_fixed", 0, 1);
}

static PyObject *ext_scalable_count_fixed(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_scalable_fixed(op, args, kwargs, ext_fixed_parse, "On|$s:count_fixed", 0, 0);
}

static PyObject *ext_scalable_add_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_scalable_fixed(op, args, kwargs, ext_var_parse, "OO|$i:add_var", 1, 0);
}

static PyObject *ext_scalable_contains_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_scalable_fixed(op, args, kwargs, ext_var_parse, "OO|$i:contains_var", 0, 1);
}

static PyObject *ext_scalable_count_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_scalable_fixed(op, args, kwargs, ext_var_parse, "OO|$i:count_var", 0, 0);
}

static PyObject *ext_scalable_clear(PyObject *op, PyObject *noargs) {
    ext_scalable *self = (ext_scalable *)op;
    (void)noargs;
    ext_scalable_lock(self);
    uint32_t *hold = rbf_fork_hold(); /* the stages are emptied and their counts set to 0 as one change */
    int closed = ext_scalable_is_closed(self);
    if (!closed) rbf_scalable_clear(&self->core);
    rbf_fork_release(hold);
    ext_scalable_unlock(self);
    if (closed) return ext_scalable_raise_closed(self);
    Py_RETURN_NONE;
}

static PyObject *ext_scalable_close(PyObject *op, PyObject *noargs) {
    ext_scalable *self = (ext_scalable *)op;
    (void)noargs;
    ext_scalable_lock(self); /* a writer inside its section finishes first */
    __atomic_store_n(&self->closed, 1, __ATOMIC_SEQ_CST);
    ext_scalable_unlock(self);
    Py_RETURN_NONE;
}

#include "ext/ext_scalable_io.c"

/* Sums over the stages in use. Reads only stages below a stage count it loaded once. */
static PyObject *ext_scalable_get_total(PyObject *op, void *what) {
    const rbf_scalable *s = &((ext_scalable *)op)->core;
    uint32_t count = __atomic_load_n(&s->count, __ATOMIC_ACQUIRE);
    uint64_t total = 0;
    for (uint32_t i = 0; i < count; i++) {
        const rbf_params *p = &s->stages[i].params;
        switch ((int)(intptr_t)what) {
        case 0:
            total += p->capacity;
            break;
        case 1:
            total += p->kind == RBF_KIND_BLOCKED ? p->units * 512 : p->units;
            break;
        default:
            total += p->payload_bytes;
        }
    }
    return (int)(intptr_t)what == 3 ? PyLong_FromUnsignedLong(count) : PyLong_FromUnsignedLongLong(total);
}

static PyObject *ext_scalable_get_param(PyObject *op, void *what) {
    const rbf_params *p = &((ext_scalable *)op)->core.params;
    switch ((int)(intptr_t)what) {
    case 0:
        return PyLong_FromUnsignedLongLong(p->capacity);
    case 1:
        return PyLong_FromUnsignedLongLong(p->seed);
    case 2:
        return PyFloat_FromDouble(rbf_grid_fpr(p->grid));
    case 3:
        return PyUnicode_FromString(ext_stage_kinds[p->k_or_s]);
    default:
        return PyBool_FromLong(ext_scalable_is_closed((ext_scalable *)op));
    }
}

static PyObject *ext_scalable_repr(PyObject *op) {
    ext_scalable *self = (ext_scalable *)op;
    const rbf_params *p = &self->core.params;
    int closed = ext_scalable_is_closed(self);
    PyObject *fpr = PyFloat_FromDouble(rbf_grid_fpr(p->grid));
    if (fpr == NULL) return NULL;
    PyObject *text = PyUnicode_FromFormat("%sScalableBloomFilter(initial_capacity=%llu, fpr=%R, seed=%llu, kind='%s')%s",
                                          closed ? "<closed " : "", (unsigned long long)p->capacity, fpr,
                                          (unsigned long long)p->seed, ext_stage_kinds[p->k_or_s], closed ? ">" : "");
    Py_DECREF(fpr);
    return text;
}

#define EXT_WHAT(n) ((void *)(intptr_t)(n))
static const PyGetSetDef ext_scalable_getset[] = {
    {"initial_capacity", ext_scalable_get_param, NULL, "Number of keys the first stage was sized for.", EXT_WHAT(0)},
    {"seed", ext_scalable_get_param, NULL, "Hash seed.", EXT_WHAT(1)},
    {"fpr", ext_scalable_get_param, NULL,
     "False-positive rate the filter keeps to however many keys are added: the requested rate\n"
     "rounded down to the grid 2**(-j/32).", EXT_WHAT(2)},
    {"kind", ext_scalable_get_param, NULL, "'classic' or 'blocked': what the stages are.", EXT_WHAT(3)},
    {"closed", ext_scalable_get_param, NULL, "True once close() has been called.", EXT_WHAT(4)},
    {"capacity", ext_scalable_get_total, NULL, "Keys the stages in use hold between them before the next is opened.",
     EXT_WHAT(0)},
    {"num_bits", ext_scalable_get_total, NULL, "Size of the bit arrays of the stages in use, together.", EXT_WHAT(1)},
    {"size_in_bytes", ext_scalable_get_total, NULL, "Memory used by the bit arrays of the stages in use.", EXT_WHAT(2)},
    {"num_stages", ext_scalable_get_total, NULL, "Stages in use: 1 for a new filter, at most 40.", EXT_WHAT(3)},
    {"fill_ratio", ext_scalable_get_fill_ratio, NULL, "Share of the bits of the stages in use that are set.", NULL},
    {NULL, NULL, NULL, NULL, NULL},
};

static const PyMethodDef ext_scalable_methods[] = {
    {"add", ext_scalable_add, METH_O,
     "add($self, key, /)\n--\n\nAdd a key (bytes-like, str or int).\n\n"
     "Returns True if the key was definitely not in the filter before, False if it may have been\n"
     "(it is then not inserted again). OverflowError if the filter cannot grow any further."},
    {"update", ext_scalable_update, METH_O,
     "update($self, keys, /)\n--\n\nAdd every key of an iterable.\n\n"
     "Returns how many were definitely new. If a key raises, the keys before it have been added."},
    {"contains_many", ext_scalable_contains_many, METH_O,
     "contains_many($self, keys, /)\n--\n\nTest every key of an iterable; returns a list of bool, one per key."},
    {"clear", ext_scalable_clear, METH_NOARGS,
     "clear($self, /)\n--\n\nRemove every key: one empty stage is left in use."},
    {"close", ext_scalable_close, METH_NOARGS,
     "close($self, /)\n--\n\nStop using the filter: every later call raises ValueError.\n\n"
     "The parameters stay readable; closing twice is harmless."},
    {"add_fixed", (PyCFunction)(void (*)(void))ext_scalable_add_fixed, METH_VARARGS | METH_KEYWORDS,
     "add_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "Add many keys of `itemsize` bytes laid end to end in one buffer; returns how many were new.\n\n"
     "domain='bytes': each item is a bytes key. domain='int': each item is a little-endian int64\n"
     "(itemsize 8), the same key as that int."},
    {"contains_fixed", (PyCFunction)(void (*)(void))ext_scalable_contains_fixed, METH_VARARGS | METH_KEYWORDS,
     "contains_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "Test many fixed-size keys; returns bytes, one per key: 1 if it may be present, 0 if it is not."},
    {"count_fixed", (PyCFunction)(void (*)(void))ext_scalable_count_fixed, METH_VARARGS | METH_KEYWORDS,
     "count_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "How many of the fixed-size keys may be present."},
    {"add_var", (PyCFunction)(void (*)(void))ext_scalable_add_var, METH_VARARGS | METH_KEYWORDS, EXT_DOC_ADD_VAR},
    {"contains_var", (PyCFunction)(void (*)(void))ext_scalable_contains_var, METH_VARARGS | METH_KEYWORDS,
     EXT_DOC_CONTAINS_VAR},
    {"count_var", (PyCFunction)(void (*)(void))ext_scalable_count_var, METH_VARARGS | METH_KEYWORDS,
     EXT_DOC_COUNT_VAR},
    {"to_bytes", ext_scalable_to_bytes, METH_NOARGS,
     "to_bytes($self, /)\n--\n\nA checksummed snapshot of the filter: header, every stage, checksum.\n\n"
     "The checksums detect damage; they are not a signature. Load only snapshots you trust."},
    {"from_bytes", (PyCFunction)(void (*)(void))ext_scalable_from_bytes, METH_O | METH_CLASS,
     "from_bytes($type, data, /)\n--\n\nRebuild a filter from to_bytes() output.\n\n"
     "Raises CorruptFilterError if the data is damaged, truncated or not a snapshot."},
    {"save", ext_scalable_save, METH_O,
     "save($self, path, /)\n--\n\n"
     "Write a snapshot to `path`. A file already there is replaced in one step: the path holds\n"
     "the old content or the whole snapshot, never a part."},
    {"load", (PyCFunction)(void (*)(void))ext_scalable_load, METH_O | METH_CLASS,
     "load($type, path, /)\n--\n\n"
     "A new filter from a snapshot file. CorruptFilterError unless the whole file verifies."},
    {"estimate_count", ext_scalable_estimate_count, METH_NOARGS,
     "estimate_count($self, /)\n--\n\nThe number of keys inserted (as a float): the adds that returned True."},
    {"estimated_fpr", ext_scalable_estimated_fpr, METH_NOARGS,
     "estimated_fpr($self, /)\n--\n\nThe false-positive rate the filter has now, worked out from the bits of its stages."},
    {"copy", ext_scalable_copy, METH_NOARGS, "copy($self, /)\n--\n\nA new filter with the same stages, of its own."},
    {"__copy__", ext_scalable_copy, METH_NOARGS, "__copy__($self, /)\n--\n\nSame as copy()."},
    {"__deepcopy__", ext_scalable_copy, METH_O, "__deepcopy__($self, memo, /)\n--\n\nSame as copy()."},
    {"__reduce__", ext_scalable_reduce, METH_NOARGS,
     "__reduce__($self, /)\n--\n\nFor pickle: the filter travels as its snapshot."},
    {NULL, NULL, 0, NULL},
};

static const PyType_Slot ext_scalable_slots[] = {
    {Py_tp_doc,
     (void *)"ScalableBloomFilter(initial_capacity, fpr=0.01, *, seed=0, kind='classic')\n--\n\n"
             "A Bloom filter that grows: when it has taken the keys it has room for, it opens another\n"
             "stage of twice the capacity, so `fpr` holds however many keys are added (up to 40\n"
             "stages). It costs more memory per key than a BloomFilter sized right from the start -\n"
             "use this one when the number of keys is not known. kind: 'classic' or 'blocked' stages\n"
             "(see BlockedBloomFilter; fpr at most 2**-4 for 'blocked').\n\n"
             "Keys are bytes-like objects, str (hashed as UTF-8, so 'abc' and b'abc' are one key)\n"
             "and int. initial_capacity: 1 .. 2**40. seed: 0 .. 2**64 - 1.\n\n"
             "Any number of threads may read while one adds; adds are done one at a time. There is\n"
             "no concurrent mode and no file-backed form."},
    {Py_tp_new, ext_scalable_new},
    {Py_tp_dealloc, ext_scalable_dealloc},
    {Py_tp_repr, ext_scalable_repr},
    {Py_tp_methods, (void *)ext_scalable_methods},
    {Py_tp_getset, (void *)ext_scalable_getset},
    {Py_sq_contains, ext_scalable_contains},
    {0, NULL},
};
