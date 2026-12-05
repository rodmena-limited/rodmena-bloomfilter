/* rodmena_bloomfilter.BloomFilter (Classic) and BlockedBloomFilter: one object and one set of
 * methods; the core picks the algorithm by the kind in the parameters. The object itself, its
 * lifetime and the rules for writers are in ext_object.c. */
#include "ext/ext_object.c"

static int ext_require(PyObject *obj, int ok, const char *name, const char *wanted) {
    if (!ok) PyErr_Format(PyExc_TypeError, "%s must be %s, not %.200s", name, wanted, Py_TYPE(obj)->tp_name);
    return ok ? 0 : -1;
}

/* PyArg_ParseTupleAndKeywords for a call whose last keyword is `concurrent`. A class that has no
 * such mode (Counting) does not take the keyword at all: its name and its "O" are left out. */
static int ext_parse(uint8_t kind, PyObject *args, PyObject *kwargs, const char *format, char **names, ...) {
    char shorter[64];
    char *fewer[8];
    va_list va;
    if (kind == RBF_KIND_COUNTING) {
        const char *colon = strchr(format, ':');
        size_t head = (size_t)(colon - format) - 1, n = 0; /* up to, not with, the last "O" */
        while (head > 0 && (format[head - 1] == '$' || format[head - 1] == '|')) head--; /* nothing follows them now */
        snprintf(shorter, sizeof shorter, "%.*s%s", (int)head, format, colon);
        for (; names[n + 1] != NULL; n++) fewer[n] = names[n];
        fewer[n] = NULL;
        format = shorter;
        names = fewer;
    }
    va_start(va, names);
    int ok = PyArg_VaParseTupleAndKeywords(args, kwargs, format, names, va);
    va_end(va);
    return ok;
}

/* The `concurrent` argument: absent means False; anything but a bool is refused. */
static int ext_concurrent_arg(PyObject *obj, int *concurrent) {
    *concurrent = obj == Py_True;
    return obj == NULL ? 0 : ext_require(obj, PyBool_Check(obj), "concurrent", "a bool");
}

/* A bool argument that may be absent (then false); anything but a bool is refused. */
static int ext_bool_arg(PyObject *obj, const char *name, int *value) {
    *value = obj == Py_True;
    return obj == NULL ? 0 : ext_require(obj, PyBool_Check(obj), name, "a bool");
}

/* capacity, fpr and seed as the constructor and create() take them -> *p. Everything is
 * checked here, before anything is allocated or created (C13). */
static int ext_sizing_args(uint8_t kind, const char *capacity_name, PyObject *capacity_obj, PyObject *fpr_obj,
                           PyObject *seed_obj, rbf_params *p) {
    if (ext_require(capacity_obj, PyLong_Check(capacity_obj), capacity_name, "an int") < 0) return -1;
    if (fpr_obj != NULL && ext_require(fpr_obj, PyFloat_Check(fpr_obj), "fpr", "a float") < 0) return -1;
    if (seed_obj != NULL && ext_require(seed_obj, PyLong_Check(seed_obj), "seed", "an int") < 0) return -1;
    int overflow = 0;
    long long capacity = PyLong_AsLongLongAndOverflow(capacity_obj, &overflow); /* cannot fail for an int */
    double fpr = fpr_obj != NULL ? PyFloat_AS_DOUBLE(fpr_obj) : 0.01;
    switch (rbf_params_init(p, kind, overflow != 0 || capacity < 0 ? 0 : (uint64_t)capacity, fpr, 0)) {
    case RBF_OK:
        break;
    case RBF_E_CAPACITY:
        PyErr_Format(PyExc_ValueError, "%s must be between 1 and 2**40", capacity_name);
        return -1;
    default:
        PyErr_SetString(PyExc_ValueError, ext_classes[kind].fpr_range);
        return -1;
    }
    if (seed_obj != NULL) {
        p->seed = PyLong_AsUnsignedLongLong(seed_obj);
        if (p->seed == (uint64_t)-1 && PyErr_Occurred()) { /* negative, or 2**64 and above */
            PyErr_Clear();
            PyErr_SetString(PyExc_ValueError, "seed must be between 0 and 2**64 - 1");
            return -1;
        }
    }
    return 0;
}

static PyObject *ext_filter_new(PyTypeObject *type, PyObject *args, PyObject *kwargs) {
    static char *names[] = {"capacity", "fpr", "seed", "concurrent", NULL};
    PyObject *capacity_obj, *fpr_obj = NULL, *seed_obj = NULL, *concurrent_obj = NULL;
    const uint8_t kind = ext_kind_of(type);
    rbf_params p;
    int concurrent;
    if (!ext_parse(kind, args, kwargs, ext_classes[kind].new_format, names, &capacity_obj, &fpr_obj, &seed_obj,
                   &concurrent_obj)) {
        return NULL;
    }
    if (ext_sizing_args(kind, "capacity", capacity_obj, fpr_obj, seed_obj, &p) < 0) return NULL;
    if (ext_concurrent_arg(concurrent_obj, &concurrent) < 0) return NULL;
    return (PyObject *)ext_filter_alloc(type, &p, concurrent);
}

static PyObject *ext_filter_add(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    size_t added = 0;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (ext_refuse_readonly(self)) return NULL;
    if (ext_key_hash(key, self->params.seed, &h) < 0) return NULL;
    if (!ext_apply(self, &h, 1, 0, &added)) return ext_raise_closed(self); /* closed while the key was read */
    return PyBool_FromLong(added != 0);
}

static int ext_filter_contains(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    if (ext_is_closed(self)) {
        ext_raise_closed(self);
        return -1;
    }
    if (ext_key_hash(key, self->params.seed, &h) < 0) return -1;
    return (int)rbf_filter_contains_pairs(&self->params, self->words, &h, 1, NULL);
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
    PyThreadState *attached = NULL; /* update() never runs detached: it calls the iterator */
    ext_pacer pacer = {0};
    size_t added = 0;
    int stop = 0, closed = 0;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (ext_refuse_readonly(self)) return NULL;
    PyObject *it = ext_keys_iter(keys, "update");
    if (it == NULL) return NULL;
    while (!stop) {
        /* Keys hashed before a failure are still added: update() stops at the bad key. */
        int n = ext_hash_chunk(it, self->params.seed, pairs, &stop);
        if (n > 0 && !ext_apply(self, pairs, (size_t)n, 0, &added)) {
            closed = 1; /* by the iterator or another thread; the chunks before this one are in */
            break;
        }
        if (!stop && ext_pace(&pacer, &attached) < 0) break;
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) return NULL;
    if (closed) return ext_raise_closed(self);
    return PyLong_FromSize_t(added);
}

static PyObject *ext_filter_contains_many(PyObject *op, PyObject *keys) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair pairs[EXT_CHUNK];
    uint8_t flags[EXT_CHUNK];
    PyThreadState *attached = NULL;
    ext_pacer pacer = {0};
    int stop = 0;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    PyObject *it = ext_keys_iter(keys, "contains_many");
    if (it == NULL) return NULL;
    PyObject *out = PyList_New(0);
    while (out != NULL && !stop) {
        int n = ext_hash_chunk(it, self->params.seed, pairs, &stop);
        rbf_filter_contains_pairs(&self->params, self->words, pairs, (size_t)n, flags);
        for (int i = 0; i < n && !PyErr_Occurred(); i++) {
            if (PyList_Append(out, flags[i] ? Py_True : Py_False) < 0) stop = 1;
        }
        if (!stop && ext_pace(&pacer, &attached) < 0) stop = 1;
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) Py_CLEAR(out);
    return out;
}

static PyObject *ext_filter_clear(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (ext_refuse_readonly(self)) return NULL;
    if (self->concurrent) { /* other writers may be in the middle of a key */
        PyErr_SetString(PyExc_ValueError, "clear() is not available on a concurrent filter");
        return NULL;
    }
    if (!ext_write_enter(self, 0)) return ext_raise_closed(self);
    memset(self->words, 0, (size_t)self->params.payload_bytes);
    ext_write_leave(self, 0);
    Py_RETURN_NONE;
}

/* Stops the filter: sets the closed flag and returns once no write is in flight. After
 * that no method changes or reads the bits. The memory stays until the object goes. */
static PyObject *ext_filter_close(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    uint32_t open_ = 0;
    ext_copy_begin(self); /* free-threaded, non-concurrent: wait for the writer that holds the mutex */
    /* Only an open filter becomes closed: one that died in a fork stays what it is. */
    __atomic_compare_exchange_n(&self->closed, &open_, 1, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    ext_copy_end(self);
    if (__atomic_load_n(&self->in_flight, __ATOMIC_SEQ_CST) != 0) {
        Py_BEGIN_ALLOW_THREADS /* a writer in flight finishes at most one chunk of 256 keys */
        while (__atomic_load_n(&self->in_flight, __ATOMIC_SEQ_CST) != 0) sched_yield();
        Py_END_ALLOW_THREADS
    }
    if (self->file_backed) return ext_file_close(self);
    Py_RETURN_NONE;
}

static PyObject *ext_filter_get_u64(PyObject *op, void *offset) {
    return PyLong_FromUnsignedLongLong(*(const uint64_t *)((const char *)op + (size_t)offset));
}

/* A Blocked filter keeps blocks and bits per sector; what it reports is bits and bits per key. */
static PyObject *ext_filter_get_num_bits(PyObject *op, void *closure) {
    const rbf_params *p = &((ext_filter *)op)->params;
    (void)closure;
    return PyLong_FromUnsignedLongLong(p->kind == RBF_KIND_BLOCKED ? p->units * 512 : p->units);
}

static PyObject *ext_filter_get_num_hashes(PyObject *op, void *closure) {
    const rbf_params *p = &((ext_filter *)op)->params;
    (void)closure;
    return PyLong_FromLong(p->kind == RBF_KIND_BLOCKED ? p->k_or_s * 8 : p->k_or_s);
}

static PyObject *ext_filter_get_fpr(PyObject *op, void *closure) {
    (void)closure;
    return PyFloat_FromDouble(rbf_grid_fpr(((ext_filter *)op)->params.grid));
}

static PyObject *ext_filter_get_concurrent(PyObject *op, void *closure) {
    (void)closure;
    return PyBool_FromLong(((ext_filter *)op)->concurrent);
}

static PyObject *ext_filter_get_closed(PyObject *op, void *closure) {
    (void)closure;
    return PyBool_FromLong(ext_is_closed((ext_filter *)op));
}

static PyObject *ext_filter_repr(PyObject *op) {
    ext_filter *self = (ext_filter *)op;
    int closed = ext_is_closed(self);
    PyObject *fpr = ext_filter_get_fpr(op, NULL);
    if (fpr == NULL) return NULL;
    PyObject *text = PyUnicode_FromFormat("%s%s(capacity=%llu, fpr=%R, seed=%llu%s)%s", closed ? "<closed " : "",
                                          ext_classes[self->params.kind].name,
                                          (unsigned long long)self->params.capacity, fpr,
                                          (unsigned long long)self->params.seed,
                                          self->concurrent ? ", concurrent=True" : "", closed ? ">" : "");
    Py_DECREF(fpr);
    return text;
}

#include "ext/ext_fixed.c"
#include "ext/ext_snapshot.c"
#include "ext/ext_file.c"
#include "ext/ext_stats.c"

#define EXT_U64_FIELD(name) ((void *)offsetof(ext_filter, params.name))
static PyObject *ext_filter_get_readonly(PyObject *op, void *closure); /* ext_file.c */

static PyGetSetDef ext_filter_getset[] = {
    {"capacity", ext_filter_get_u64, NULL, "Number of keys the filter was sized for.", EXT_U64_FIELD(capacity)},
    {"fpr", ext_filter_get_fpr, NULL,
     "False-positive rate at capacity: the requested rate rounded down to the grid 2**(-j/32).", NULL},
    {"seed", ext_filter_get_u64, NULL, "Hash seed. Filters with different seeds set different bits.",
     EXT_U64_FIELD(seed)},
    {"num_bits", ext_filter_get_num_bits, NULL, "Size of the bit array.", NULL},
    {"num_hashes", ext_filter_get_num_hashes, NULL, "Bits set per key.", NULL},
    {"size_in_bytes", ext_filter_get_u64, NULL, "Memory used by the bit array.", EXT_U64_FIELD(payload_bytes)},
    {"concurrent", ext_filter_get_concurrent, NULL,
     "True if several threads may add keys at the same moment without losing any.", NULL},
    {"closed", ext_filter_get_closed, NULL, "True once close() has been called.", NULL},
    {"readonly", ext_filter_get_readonly, NULL, "True for a file opened with readonly=True.", NULL},
    {"fill_ratio", ext_filter_get_fill_ratio, NULL, "Share of the positions that are set: 0.0 empty, 1.0 full.", NULL},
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
    {"close", ext_filter_close, METH_NOARGS,
     "close($self, /)\n--\n\nStop using the filter: every later call raises ValueError.\n\n"
     "Returns once no write is in flight. The parameters stay readable; closing twice is harmless."},
    {"add_fixed", (PyCFunction)(void (*)(void))ext_filter_add_fixed, METH_VARARGS | METH_KEYWORDS,
     "add_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "Add many keys of `itemsize` bytes laid end to end in one buffer; returns how many were new.\n\n"
     "domain='bytes': each item is a bytes key. domain='int': each item is a little-endian int64\n"
     "(itemsize 8), the same key as that int. On a concurrent filter a large call runs without the GIL."},
    {"contains_fixed", (PyCFunction)(void (*)(void))ext_filter_contains_fixed, METH_VARARGS | METH_KEYWORDS,
     "contains_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "Test many fixed-size keys; returns bytes, one per key: 1 if it may be present, 0 if it is not."},
    {"count_fixed", (PyCFunction)(void (*)(void))ext_filter_count_fixed, METH_VARARGS | METH_KEYWORDS,
     "count_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "How many of the fixed-size keys may be present."},
    {"create", (PyCFunction)(void (*)(void))ext_filter_create, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     "create($type, path, capacity, fpr=0.01, *, seed=0, concurrent=False)\n--\n\n"
     "A new filter kept in a file at `path` (which must not exist). Other processes can open it."},
    {"open", (PyCFunction)(void (*)(void))ext_filter_open, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     "open($type, path, *, readonly=False, concurrent=False)\n--\n\n"
     "The filter kept in the file at `path`. One process may write, or any number with\n"
     "concurrent=True; LockedError otherwise. readonly=True reads without waiting for anyone."},
    {"save", ext_filter_save, METH_O,
     "save($self, path, /)\n--\n\n"
     "Write a snapshot to `path`. A file already there is replaced in one step: the path holds\n"
     "the old content or the whole snapshot, never a part."},
    {"load", (PyCFunction)(void (*)(void))ext_filter_load, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     "load($type, path, *, concurrent=False)\n--\n\n"
     "A new filter from a snapshot file. CorruptFilterError unless the whole file verifies."},
    {"flush", ext_filter_flush, METH_NOARGS,
     "flush($self, /)\n--\n\nWrite a file-backed filter through to its file. Does nothing for any other filter."},
    {"from_bytes", (PyCFunction)(void (*)(void))ext_filter_from_bytes, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     "from_bytes($type, /, data, *, concurrent=False)\n--\n\nRebuild a filter from to_bytes() output.\n\n"
     "Raises CorruptFilterError if the data is damaged, truncated or not a snapshot."},
    {"estimate_count", ext_filter_estimate_count, METH_NOARGS,
     "estimate_count($self, /)\n--\n\nAbout how many distinct keys were added, worked out from how full the filter is."},
    {"estimated_fpr", ext_filter_estimated_fpr, METH_NOARGS,
     "estimated_fpr($self, /)\n--\n\nThe false-positive rate the filter has now, worked out from its bits."},
    {"copy", ext_filter_copy, METH_NOARGS,
     "copy($self, /)\n--\n\nA new filter in memory with the same bits and mode, whatever this one lives in."},
    {"__copy__", ext_filter_copy, METH_NOARGS, "__copy__($self, /)\n--\n\nSame as copy()."},
    {"__deepcopy__", ext_filter_copy, METH_O, "__deepcopy__($self, memo, /)\n--\n\nSame as copy()."},
    {"__reduce__", ext_filter_reduce, METH_NOARGS,
     "__reduce__($self, /)\n--\n\nFor pickle: a filter in memory travels as its snapshot. A file-backed one raises TypeError."},
    {NULL, NULL, 0, NULL},
};

static PySequenceMethods ext_filter_as_sequence = {.sq_contains = ext_filter_contains};

#define EXT_KEYS_AND_THREADS                                                                    \
    "Keys are bytes-like objects, str (hashed as UTF-8, so 'abc' and b'abc' are one key)\n"      \
    "and int. capacity: 1 .. 2**40. seed: 0 .. 2**64 - 1.\n\n"                                   \
    "Any number of threads may read while one adds. With concurrent=True any number may\n"       \
    "add at the same moment; without it, adds are done one at a time."

#define EXT_FILTER_TYPE(variable, qualified_name, text)                                              \
    static PyTypeObject variable = {                                                                 \
        PyVarObject_HEAD_INIT(NULL, 0).tp_name = (qualified_name),                                   \
        .tp_doc = (text),                                                                            \
        .tp_basicsize = sizeof(ext_filter),                                                          \
        .tp_flags = Py_TPFLAGS_DEFAULT, /* not a base type: subclasses could not keep the lifetime rules */ \
        .tp_new = ext_filter_new,                                                                    \
        .tp_dealloc = ext_filter_dealloc,                                                            \
        .tp_repr = ext_filter_repr,                                                                  \
        .tp_methods = ext_filter_methods,                                                            \
        .tp_getset = ext_filter_getset,                                                              \
        .tp_as_sequence = &ext_filter_as_sequence,                                                   \
        .tp_as_number = &ext_filter_as_number,                                                       \
    }

EXT_FILTER_TYPE(ext_filter_type, "rodmena_bloomfilter.BloomFilter",
                "BloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)\n--\n\n"
                "Classic Bloom filter: a set that may report a key it never saw (at most about `fpr`\n"
                "of the time once `capacity` keys are in) and never misses a key that was added.\n"
                "fpr: 2**-30 .. 0.5.\n\n" EXT_KEYS_AND_THREADS);

EXT_FILTER_TYPE(ext_blocked_type, "rodmena_bloomfilter.BlockedBloomFilter",
                "BlockedBloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)\n--\n\n"
                "Blocked Bloom filter: all bits of a key are in one 64-byte block, so a lookup reads one\n"
                "cache line. Faster than BloomFilter once the filter outgrows the CPU cache, for more\n"
                "memory at the same rate: about 5 % more at 0.01, 19 % at 1e-4, 88 % at 1e-9.\n"
                "Same methods and guarantees as BloomFilter. fpr: 2**-30 .. 2**-4.\n\n" EXT_KEYS_AND_THREADS);

static int ext_add_type(PyObject *module, const char *name, PyTypeObject *type) {
    if (PyType_Ready(type) < 0) return -1;
    Py_INCREF(type);
    return PyModule_AddObject(module, name, (PyObject *)type);
}

#include "ext/ext_counting.c"
#include "ext/ext_scalable.c"

/* _unpickle(cls, snapshot, concurrent): what a pickled filter names as the way to rebuild it.
 * A pickle chooses the function it calls and its arguments, so this one does one thing: it makes
 * a filter of one of this library's classes from a snapshot, which is validated as any other. */
static PyObject *ext_unpickle(PyObject *module, PyObject *args) {
    PyObject *cls, *snapshot, *concurrent, *out = NULL;
    (void)module;
    if (!PyArg_ParseTuple(args, "OOO:_unpickle", &cls, &snapshot, &concurrent)) return NULL;
    if (cls != (PyObject *)&ext_filter_type && cls != (PyObject *)&ext_blocked_type &&
        cls != (PyObject *)&ext_counting_type && cls != (PyObject *)&ext_scalable_type) {
        PyErr_SetString(PyExc_TypeError, "_unpickle() rebuilds the filter classes of this library only");
        return NULL;
    }
    if (ext_require(concurrent, PyBool_Check(concurrent), "concurrent", "a bool") < 0) return NULL;
    if (cls == (PyObject *)&ext_scalable_type) return ext_scalable_from_bytes(cls, snapshot);
    int with_mode = concurrent == Py_True && cls != (PyObject *)&ext_counting_type; /* Counting has no such mode */
    PyObject *positional = PyTuple_Pack(1, snapshot);
    PyObject *keywords = with_mode ? Py_BuildValue("{s:O}", "concurrent", Py_True) : NULL;
    if (positional != NULL && (keywords != NULL || !with_mode)) out = ext_filter_from_bytes(cls, positional, keywords);
    Py_XDECREF(keywords);
    Py_XDECREF(positional);
    return out;
}

static int ext_filter_register(PyObject *module) {
    if (ext_add_type(module, "BloomFilter", &ext_filter_type) < 0) return -1;
    if (ext_add_type(module, "BlockedBloomFilter", &ext_blocked_type) < 0) return -1;
    ext_counting_fill_methods();
    if (ext_add_type(module, "CountingBloomFilter", &ext_counting_type) < 0) return -1;
    if (ext_add_type(module, "ScalableBloomFilter", &ext_scalable_type) < 0) return -1;
    if (ext_CorruptFilterError == NULL) {
        ext_CorruptFilterError = PyErr_NewExceptionWithDoc(
            "rodmena_bloomfilter.CorruptFilterError",
            "The data is not an intact filter: damaged, truncated, or not one of ours.", PyExc_ValueError, NULL);
        if (ext_CorruptFilterError == NULL) return -1;
    }
    Py_INCREF(ext_CorruptFilterError);
    if (PyModule_AddObject(module, "CorruptFilterError", ext_CorruptFilterError) < 0) return -1;
    return ext_file_register(module);
}
