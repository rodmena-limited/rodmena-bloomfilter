/* rodmena_bloomfilter.BloomFilter: the Classic filter.
 *
 * Lifetime: the payload is allocated when the object is created and released only when
 * the object is destroyed, never in between, so no method can see freed memory.
 * Keys are turned into hash pairs first and applied to the bits afterwards, in chunks:
 * nothing that can call back into Python runs while bits are being changed. */

#define EXT_CHUNK 256

typedef struct {
    PyObject_HEAD
    rbf_params params;
    uint64_t *words;
} ext_filter;

static PyObject *ext_CorruptFilterError;

static ext_filter *ext_filter_alloc(PyTypeObject *type, const rbf_params *p) {
    ext_filter *self = (ext_filter *)type->tp_alloc(type, 0);
    if (self == NULL) return NULL;
    self->params = *p;
    self->words = rbf_alloc_aligned((size_t)p->payload_bytes);
    if (self->words == NULL) {
        Py_DECREF(self);
        PyErr_NoMemory();
        return NULL;
    }
    return self;
}

static void ext_filter_dealloc(PyObject *op) {
    ext_filter *self = (ext_filter *)op;
    rbf_free_aligned(self->words, (size_t)self->params.payload_bytes);
    Py_TYPE(op)->tp_free(op);
}

static int ext_require(PyObject *obj, int ok, const char *name, const char *wanted) {
    if (!ok) PyErr_Format(PyExc_TypeError, "%s must be %s, not %.200s", name, wanted, Py_TYPE(obj)->tp_name);
    return ok ? 0 : -1;
}

/* Every argument is checked before anything is allocated (C13). */
static PyObject *ext_filter_new(PyTypeObject *type, PyObject *args, PyObject *kwargs) {
    static char *names[] = {"capacity", "fpr", "seed", NULL};
    PyObject *capacity_obj, *fpr_obj = NULL, *seed_obj = NULL;
    rbf_params p;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "O|O$O:BloomFilter", names, &capacity_obj, &fpr_obj, &seed_obj)) {
        return NULL;
    }
    if (ext_require(capacity_obj, PyLong_Check(capacity_obj), "capacity", "an int") < 0) return NULL;
    if (fpr_obj != NULL && ext_require(fpr_obj, PyFloat_Check(fpr_obj), "fpr", "a float") < 0) return NULL;
    if (seed_obj != NULL && ext_require(seed_obj, PyLong_Check(seed_obj), "seed", "an int") < 0) return NULL;

    int overflow = 0;
    long long capacity = PyLong_AsLongLongAndOverflow(capacity_obj, &overflow); /* cannot fail for an int */
    double fpr = fpr_obj != NULL ? PyFloat_AS_DOUBLE(fpr_obj) : 0.01;
    switch (rbf_params_classic(&p, overflow != 0 || capacity < 0 ? 0 : (uint64_t)capacity, fpr, 0)) {
    case RBF_OK:
        break;
    case RBF_E_CAPACITY:
        PyErr_SetString(PyExc_ValueError, "capacity must be between 1 and 2**40");
        return NULL;
    default:
        PyErr_SetString(PyExc_ValueError, "fpr must be between 2**-30 and 0.5");
        return NULL;
    }
    if (seed_obj != NULL) {
        p.seed = PyLong_AsUnsignedLongLong(seed_obj);
        if (p.seed == (uint64_t)-1 && PyErr_Occurred()) { /* negative, or 2**64 and above */
            PyErr_Clear();
            PyErr_SetString(PyExc_ValueError, "seed must be between 0 and 2**64 - 1");
            return NULL;
        }
    }
    return (PyObject *)ext_filter_alloc(type, &p);
}

static PyObject *ext_filter_add(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    if (ext_key_hash(key, self->params.seed, &h) < 0) return NULL;
    return PyBool_FromLong(rbf_classic_add(self->words, self->params.units, self->params.k_or_s, h));
}

static int ext_filter_contains(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    if (ext_key_hash(key, self->params.seed, &h) < 0) return -1;
    return rbf_classic_contains(self->words, self->params.units, self->params.k_or_s, h);
}

/* An iterator over `keys`. One str or bytes object is refused: iterating it would
 * silently add its characters or byte values instead of the key the caller meant. */
static PyObject *ext_keys_iter(PyObject *keys, const char *method) {
    if (PyUnicode_Check(keys) || PyBytes_Check(keys) || PyByteArray_Check(keys) || PyMemoryView_Check(keys)) {
        PyErr_Format(PyExc_TypeError, "%s() takes an iterable of keys, not one key (%.200s); use a list",
                     method, Py_TYPE(keys)->tp_name);
        return NULL;
    }
    return PyObject_GetIter(keys);
}

/* Hash up to EXT_CHUNK keys. Returns how many; sets *stop when the iterator is exhausted
 * or something raised (the caller tells the two apart with PyErr_Occurred()). */
static int ext_hash_chunk(PyObject *it, uint64_t seed, rbf_pair *out, int *stop) {
    int n = 0;
    while (n < EXT_CHUNK) {
        PyObject *key = PyIter_Next(it);
        if (key == NULL) {
            *stop = 1;
            break;
        }
        int rc = ext_key_hash(key, seed, &out[n]);
        Py_DECREF(key);
        if (rc < 0) {
            *stop = 1;
            break;
        }
        n++;
    }
    return n;
}

static PyObject *ext_filter_update(PyObject *op, PyObject *keys) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair pairs[EXT_CHUNK];
    unsigned long long added = 0;
    int stop = 0;
    PyObject *it = ext_keys_iter(keys, "update");
    if (it == NULL) return NULL;
    while (!stop) {
        /* Keys hashed before a failure are still added: update() stops at the bad key. */
        int n = ext_hash_chunk(it, self->params.seed, pairs, &stop);
        for (int i = 0; i < n; i++) {
            added += (unsigned)rbf_classic_add(self->words, self->params.units, self->params.k_or_s, pairs[i]);
        }
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) return NULL;
    return PyLong_FromUnsignedLongLong(added);
}

static PyObject *ext_filter_contains_many(PyObject *op, PyObject *keys) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair pairs[EXT_CHUNK];
    int stop = 0;
    PyObject *it = ext_keys_iter(keys, "contains_many");
    if (it == NULL) return NULL;
    PyObject *out = PyList_New(0);
    while (out != NULL && !stop) {
        int n = ext_hash_chunk(it, self->params.seed, pairs, &stop);
        for (int i = 0; i < n && !PyErr_Occurred(); i++) {
            int hit = rbf_classic_contains(self->words, self->params.units, self->params.k_or_s, pairs[i]);
            if (PyList_Append(out, hit ? Py_True : Py_False) < 0) stop = 1;
        }
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) Py_CLEAR(out);
    return out;
}

static PyObject *ext_filter_clear(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    memset(self->words, 0, (size_t)self->params.payload_bytes);
    Py_RETURN_NONE;
}

static PyObject *ext_filter_get_u64(PyObject *op, void *offset) {
    return PyLong_FromUnsignedLongLong(*(const uint64_t *)((const char *)op + (size_t)offset));
}

static PyObject *ext_filter_get_num_hashes(PyObject *op, void *closure) {
    (void)closure;
    return PyLong_FromLong(((ext_filter *)op)->params.k_or_s);
}

static PyObject *ext_filter_get_fpr(PyObject *op, void *closure) {
    (void)closure;
    return PyFloat_FromDouble(rbf_grid_fpr(((ext_filter *)op)->params.grid));
}

static PyObject *ext_filter_repr(PyObject *op) {
    ext_filter *self = (ext_filter *)op;
    PyObject *fpr = ext_filter_get_fpr(op, NULL);
    if (fpr == NULL) return NULL;
    PyObject *text = PyUnicode_FromFormat("BloomFilter(capacity=%llu, fpr=%R, seed=%llu)",
                                          (unsigned long long)self->params.capacity, fpr,
                                          (unsigned long long)self->params.seed);
    Py_DECREF(fpr);
    return text;
}

#include "ext/ext_snapshot.c"

#define EXT_U64_FIELD(name) ((void *)offsetof(ext_filter, params.name))
static PyGetSetDef ext_filter_getset[] = {
    {"capacity", ext_filter_get_u64, NULL, "Number of keys the filter was sized for.", EXT_U64_FIELD(capacity)},
    {"fpr", ext_filter_get_fpr, NULL,
     "False-positive rate at capacity: the requested rate rounded down to the grid 2**(-j/32).", NULL},
    {"seed", ext_filter_get_u64, NULL, "Hash seed. Filters with different seeds set different bits.",
     EXT_U64_FIELD(seed)},
    {"num_bits", ext_filter_get_u64, NULL, "Size of the bit array.", EXT_U64_FIELD(units)},
    {"num_hashes", ext_filter_get_num_hashes, NULL, "Bits set per key.", NULL},
    {"size_in_bytes", ext_filter_get_u64, NULL, "Memory used by the bit array.", EXT_U64_FIELD(payload_bytes)},
    {NULL, NULL, NULL, NULL, NULL},
};

static PyMethodDef ext_filter_methods[] = {
    {"add", ext_filter_add, METH_O,
     "add($self, key, /)\n--\n\nAdd a key (bytes-like, str or int).\n\n"
     "Returns True if the key was definitely not in the filter before, False if it may have been."},
    {"update", ext_filter_update, METH_O,
     "update($self, keys, /)\n--\n\nAdd every key of an iterable.\n\n"
     "Returns how many were definitely new. If a key raises, the keys before it have been added."},
    {"contains_many", ext_filter_contains_many, METH_O,
     "contains_many($self, keys, /)\n--\n\nTest every key of an iterable; returns a list of bool, one per key."},
    {"clear", ext_filter_clear, METH_NOARGS, "clear($self, /)\n--\n\nRemove every key."},
    {"to_bytes", ext_filter_to_bytes, METH_NOARGS,
     "to_bytes($self, /)\n--\n\nA checksummed snapshot of the filter: header, bits, checksum.\n\n"
     "The checksums detect damage; they are not a signature. Load only snapshots you trust."},
    {"from_bytes", ext_filter_from_bytes, METH_O | METH_CLASS,
     "from_bytes($type, data, /)\n--\n\nRebuild a filter from to_bytes() output.\n\n"
     "Raises CorruptFilterError if the data is damaged, truncated or not a snapshot."},
    {NULL, NULL, 0, NULL},
};

static PySequenceMethods ext_filter_as_sequence = {.sq_contains = ext_filter_contains};

static PyTypeObject ext_filter_type = {
    PyVarObject_HEAD_INIT(NULL, 0).tp_name = "rodmena_bloomfilter.BloomFilter",
    .tp_doc = "BloomFilter(capacity, fpr=0.01, *, seed=0)\n--\n\n"
              "Classic Bloom filter: a set that may report a key it never saw (at most about `fpr`\n"
              "of the time once `capacity` keys are in) and never misses a key that was added.\n\n"
              "Keys are bytes-like objects, str (hashed as UTF-8, so 'abc' and b'abc' are one key)\n"
              "and int. capacity: 1 .. 2**40. fpr: 2**-30 .. 0.5. seed: 0 .. 2**64 - 1.",
    .tp_basicsize = sizeof(ext_filter),
    .tp_flags = Py_TPFLAGS_DEFAULT, /* not a base type: subclasses could not keep the lifetime rules */
    .tp_new = ext_filter_new,
    .tp_dealloc = ext_filter_dealloc,
    .tp_repr = ext_filter_repr,
    .tp_methods = ext_filter_methods,
    .tp_getset = ext_filter_getset,
    .tp_as_sequence = &ext_filter_as_sequence,
};

static int ext_filter_register(PyObject *module) {
    if (PyType_Ready(&ext_filter_type) < 0) return -1;
    if (ext_CorruptFilterError == NULL) {
        ext_CorruptFilterError = PyErr_NewExceptionWithDoc(
            "rodmena_bloomfilter.CorruptFilterError",
            "The data is not an intact filter: damaged, truncated, or not one of ours.", PyExc_ValueError, NULL);
        if (ext_CorruptFilterError == NULL) return -1;
    }
    Py_INCREF(&ext_filter_type);
    if (PyModule_AddObject(module, "BloomFilter", (PyObject *)&ext_filter_type) < 0) return -1;
    Py_INCREF(ext_CorruptFilterError);
    return PyModule_AddObject(module, "CorruptFilterError", ext_CorruptFilterError);
}
