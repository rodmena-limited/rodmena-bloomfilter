/* rodmena_bloomfilter.BloomFilter (Classic) and BlockedBloomFilter: one object and one set of
 * methods; the core picks the algorithm by the kind in the parameters. The object itself, its
 * lifetime and the rules for writers are in ext_object.c. */
#include "ext/ext_object.c"

static int ext_require(PyTypeObject *type, PyObject *obj, int ok, const char *name, const char *wanted) {
    if (!ok) ext_raise(type, RBF_E_TYPE, "%s must be %s, not %.200s", name, wanted, Py_TYPE(obj)->tp_name);
    return ok ? 0 : -1;
}

/* PyArg_ParseTupleAndKeywords for a call whose last keyword is `concurrent`. A class that has no
 * such mode (Counting) does not take the keyword at all: its name and its "O" are left out. */
static int ext_parse(uint8_t kind, PyObject *args, PyObject *kwargs, const char *format, char *const *names_in, ...) {
    char **names = (char **)names_in; /* the parser's parameter is not const before 3.13; it writes nothing */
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
    va_start(va, names_in);
    int ok = PyArg_VaParseTupleAndKeywords(args, kwargs, format, names, va);
    va_end(va);
    return ok;
}

/* The `concurrent` argument: absent means False; anything but a bool is refused. */
static int ext_concurrent_arg(PyTypeObject *type, PyObject *obj, int *concurrent) {
    *concurrent = obj == Py_True;
    return obj == NULL ? 0 : ext_require(type, obj, PyBool_Check(obj), "concurrent", "a bool");
}

/* A bool argument that may be absent (then false); anything but a bool is refused. */
static int ext_bool_arg(PyTypeObject *type, PyObject *obj, const char *name, int *value) {
    *value = obj == Py_True;
    return obj == NULL ? 0 : ext_require(type, obj, PyBool_Check(obj), name, "a bool");
}

/* capacity, fpr and seed as the constructor and create() take them -> *p. Everything is
 * checked here, before anything is allocated or created (C13). */
static int ext_sizing_args(PyTypeObject *type, uint8_t kind, const char *capacity_name, PyObject *capacity_obj,
                           PyObject *fpr_obj, PyObject *seed_obj, rbf_params *p) {
    if (ext_require(type, capacity_obj, PyLong_Check(capacity_obj), capacity_name, "an int") < 0) return -1;
    if (fpr_obj != NULL && ext_require(type, fpr_obj, PyFloat_Check(fpr_obj), "fpr", "a float") < 0) return -1;
    if (seed_obj != NULL && ext_require(type, seed_obj, PyLong_Check(seed_obj), "seed", "an int") < 0) return -1;
    int overflow = 0;
    long long capacity = PyLong_AsLongLongAndOverflow(capacity_obj, &overflow); /* cannot fail for an int */
    double fpr = fpr_obj != NULL ? PyFloat_AS_DOUBLE(fpr_obj) : 0.01;
    switch (rbf_params_init(p, kind, overflow != 0 || capacity < 0 ? 0 : (uint64_t)capacity, fpr, 0)) {
    case RBF_OK:
        break;
    case RBF_E_CAPACITY:
        ext_raise(type, RBF_E_CAPACITY, "%s must be between 1 and 2**40", capacity_name);
        return -1;
    default:
        ext_raise(type, RBF_E_FPR, "%s", ext_classes[kind].fpr_range);
        return -1;
    }
    if (seed_obj != NULL) {
        p->seed = PyLong_AsUnsignedLongLong(seed_obj);
        if (p->seed == (uint64_t)-1 && PyErr_Occurred()) { /* negative, or 2**64 and above */
            PyErr_Clear();
            ext_raise(type, RBF_E_ARG, "seed must be between 0 and 2**64 - 1");
            return -1;
        }
    }
    return 0;
}

static PyObject *ext_filter_new(PyTypeObject *type, PyObject *args, PyObject *kwargs) {
    static char *const names[] = {"capacity", "fpr", "seed", "concurrent", NULL};
    PyObject *capacity_obj, *fpr_obj = NULL, *seed_obj = NULL, *concurrent_obj = NULL;
    const uint8_t kind = ext_kind_of(type);
    rbf_params p;
    int concurrent;
    if (!ext_parse(kind, args, kwargs, ext_classes[kind].new_format, names, &capacity_obj, &fpr_obj, &seed_obj,
                   &concurrent_obj)) {
        return NULL;
    }
    if (ext_sizing_args(type, kind, "capacity", capacity_obj, fpr_obj, seed_obj, &p) < 0) return NULL;
    if (ext_concurrent_arg(type, concurrent_obj, &concurrent) < 0) return NULL;
    return (PyObject *)ext_filter_alloc(type, &p, concurrent);
}

static PyObject *ext_filter_add(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    size_t added = 0;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (ext_refuse_readonly(self)) return NULL;
    if (ext_key_hash(Py_TYPE(op), key, self->params.seed, &h) < 0) return NULL;
    if (!ext_apply(self, &h, 1, EXT_MAY_GO, &added)) return ext_raise_closed(self); /* closed while the key was read */
    return PyBool_FromLong(added != 0);
}

static int ext_filter_contains(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    if (ext_is_closed(self)) {
        ext_raise_closed(self);
        return -1;
    }
    if (ext_key_hash(Py_TYPE(op), key, self->params.seed, &h) < 0) return -1;
    return (int)rbf_filter_contains_pairs(&self->params, self->words, &h, 1, NULL);
}

/* An iterator over `keys`. One str or bytes object is refused: iterating it would
 * silently add its characters or byte values instead of the key the caller meant. */
static PyObject *ext_keys_iter(PyTypeObject *type, PyObject *keys, const char *method) {
    if (PyUnicode_Check(keys) || PyBytes_Check(keys) || PyByteArray_Check(keys) || PyMemoryView_Check(keys)) {
        return ext_raise(type, RBF_E_TYPE, "%s() takes an iterable of keys, not one key (%.200s); use a list", method,
                         Py_TYPE(keys)->tp_name);
    }
    return PyObject_GetIter(keys);
}

/* Hash up to EXT_CHUNK keys. Returns how many; sets *stop when the iterator is exhausted
 * or something raised (the caller tells the two apart with PyErr_Occurred()). */
static int ext_hash_chunk(PyTypeObject *type, PyObject *it, uint64_t seed, rbf_pair *out, int *stop) {
    int n = 0;
    while (n < EXT_CHUNK) {
        PyObject *key = PyIter_Next(it);
        if (key == NULL) {
            *stop = 1;
            break;
        }
        int rc = ext_key_hash(type, key, seed, &out[n]);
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
    PyObject *it = ext_keys_iter(Py_TYPE(op), keys, "update");
    if (it == NULL) return NULL;
    while (!stop) {
        /* Keys hashed before a failure are still added: update() stops at the bad key. */
        int n = ext_hash_chunk(Py_TYPE(op), it, self->params.seed, pairs, &stop);
        if (n > 0 && !ext_apply(self, pairs, (size_t)n, EXT_MAY_GO, &added)) {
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
    PyObject *it = ext_keys_iter(Py_TYPE(op), keys, "contains_many");
    if (it == NULL) return NULL;
    PyObject *out = PyList_New(0);
    while (out != NULL && !stop) {
        int n = ext_hash_chunk(Py_TYPE(op), it, self->params.seed, pairs, &stop);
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
        return ext_raise(Py_TYPE(op), RBF_E_MODE, "clear() is not available on a concurrent filter");
    }
    ext_entry entry = ext_write_enter(self, EXT_STAYS);
    if (!entry.how) return ext_raise_closed(self);
    rbf_words_zero(self->words, (size_t)(self->params.payload_bytes / 8)); /* readers may be loading them */
    ext_write_leave(self, entry);
    Py_RETURN_NONE;
}

/* Stops the filter: sets the closed flag and returns once no write is in flight. After
 * that no method changes or reads the bits. The memory stays until the object goes. */
static PyObject *ext_filter_close(PyObject *op, PyObject *noargs) {
    ext_filter *self = (ext_filter *)op;
    (void)noargs;
    uint32_t open_ = 0;
    ext_turn turn = ext_copy_begin(self); /* non-concurrent: wait for the writer that holds the mutex */
    /* Only an open filter becomes closed: one that died in a fork stays what it is. */
    __atomic_compare_exchange_n(&self->closed, &open_, 1, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    ext_copy_end(self, turn);
    if (__atomic_load_n(&self->gate.in_flight, __ATOMIC_SEQ_CST) != 0) {
        Py_BEGIN_ALLOW_THREADS /* a writer in flight finishes at most one chunk of 256 keys */
        while (__atomic_load_n(&self->gate.in_flight, __ATOMIC_SEQ_CST) != 0) sched_yield();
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
#include "ext/ext_var.c"
#include "ext/ext_snapshot.c"
#include "ext/ext_file.c"
#include "ext/ext_stats.c"
