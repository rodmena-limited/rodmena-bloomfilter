/* Test hooks: compiled only into dev, coverage and sanitizer builds (RBF_TESTING).
 * A release wheel has none of these; tests/test_wheel.py checks that. */
#ifdef RBF_TESTING

/* A class of the module `self`, for the functions that need one to raise through. */
#define EXT_T_STATE(self) ((const ext_state *)PyModule_GetState(self))
#define EXT_T_TYPE(self) (EXT_T_STATE(self)->types[RBF_KIND_CLASSIC])

/* _t_canonical(key) -> (domain, bytes hashed) */
static PyObject *ext_t_canonical(PyObject *self, PyObject *key) {
    ext_key k;
    if (ext_key_init(EXT_T_TYPE(self), &k, key) < 0) return NULL;
    PyObject *out = Py_BuildValue("(iy#)", (int)k.domain, (const char *)k.data, (Py_ssize_t)k.len);
    ext_key_release(&k);
    return out;
}

/* _t_hash_key(key, seed=0) -> (h1, h2) */
static PyObject *ext_t_hash_key(PyObject *self, PyObject *args) {
    PyObject *key;
    unsigned long long seed = 0;
    rbf_pair pair;
    if (!PyArg_ParseTuple(args, "O|K", &key, &seed)) return NULL;
    if (ext_key_hash(EXT_T_TYPE(self), key, (uint64_t)seed, &pair) < 0) return NULL;
    return Py_BuildValue("(KK)", (unsigned long long)pair.h1, (unsigned long long)pair.h2);
}

/* Names in rbf_sys_id order. */
static const char *const ext_fault_names[RBF_SYS__COUNT] = {
    "alloc", "scratch", "open",  "pread", "write", "fstat",  "stat",    "fallocate",
    "mmap",  "msync",   "flock", "fsync", "link",  "rename", "fstatfs", "madvise",
};

static int ext_t_sys_id(const char *name) {
    for (int id = 0; id < RBF_SYS__COUNT; id++) {
        if (strcmp(name, ext_fault_names[id]) == 0) return id;
    }
    PyErr_Format(PyExc_ValueError, "unknown fault point '%s'", name);
    return -1;
}

/* _t_fault_arm(name, nth, errno=ENOMEM): the nth call of that kind from now fails. */
static PyObject *ext_t_fault_arm(PyObject *self, PyObject *args) {
    (void)self;
    const char *name;
    int nth, err = ENOMEM;
    if (!PyArg_ParseTuple(args, "si|i", &name, &nth, &err)) return NULL;
    int id = ext_t_sys_id(name);
    if (id < 0) return NULL;
    rbf_fault_arm((rbf_sys_id)id, nth, err);
    Py_RETURN_NONE;
}

/* _t_sys_calls(name) -> how many calls of that kind since the last reset */
static PyObject *ext_t_sys_calls(PyObject *self, PyObject *arg) {
    (void)self;
    const char *name = PyUnicode_AsUTF8(arg);
    if (name == NULL) return NULL;
    int id = ext_t_sys_id(name);
    if (id < 0) return NULL;
    return PyLong_FromUnsignedLong(rbf_sys_calls((rbf_sys_id)id));
}

/* _t_sys_max_alloc() -> the largest payload allocation requested since the last reset */
static PyObject *ext_t_sys_max_alloc(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromSize_t(rbf_sys_max_alloc());
}

static PyObject *ext_t_sys_reset_stats(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    rbf_sys_reset_stats();
    Py_RETURN_NONE;
}

static PyObject *ext_t_fault_disarm(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    rbf_fault_disarm();
    Py_RETURN_NONE;
}

/* The bits of a filter, readable even after close(): how tests see what a closed filter holds. */
static PyObject *ext_t_payload(PyObject *self, PyObject *filter) {
    const ext_state *st = EXT_T_STATE(self);
    if (!Py_IS_TYPE(filter, st->types[RBF_KIND_CLASSIC]) && !Py_IS_TYPE(filter, st->types[RBF_KIND_BLOCKED]) &&
        !Py_IS_TYPE(filter, st->types[RBF_KIND_COUNTING])) {
        PyErr_SetString(PyExc_TypeError, "_t_payload() needs a filter");
        return NULL;
    }
    ext_filter *f = (ext_filter *)filter;
    return PyBytes_FromStringAndSize((const char *)f->words, (Py_ssize_t)f->params.payload_bytes);
}

/* Force a code path: "scalar", "avx2" or "auto". False if this CPU cannot run it. */
static PyObject *ext_t_force_impl(PyObject *self, PyObject *name) {
    (void)self;
    const char *text = PyUnicode_AsUTF8(name);
    if (text == NULL) return NULL;
    int want = strcmp(text, "scalar") == 0 ? RBF_IMPL_SCALAR : strcmp(text, "avx2") == 0 ? RBF_IMPL_AVX2 : RBF_IMPL_AUTO;
    if (want == RBF_IMPL_AUTO && strcmp(text, "auto") != 0) {
        PyErr_SetString(PyExc_ValueError, "_t_force_impl() takes 'scalar', 'avx2' or 'auto'");
        return NULL;
    }
    return PyBool_FromLong(rbf_cpu_force(want) == 0);
}

/* _t_fs_type(n): pretend every file system has statfs type n (0: ask the kernel). */
static PyObject *ext_t_fs_type(PyObject *self, PyObject *arg) {
    (void)self;
    long type = PyLong_AsLong(arg);
    if (type == -1 && PyErr_Occurred()) return NULL;
    rbf_storage_test_fs_type(type);
    Py_RETURN_NONE;
}

/* _t_scalable_exhaust(filter): fill the last stage's count and make the next stage too large to
 * exist, so that the next new key finds a filter that cannot grow. Only add and `in` make sense after. */
static PyObject *ext_t_scalable_exhaust(PyObject *self, PyObject *filter) {
    if (!Py_IS_TYPE(filter, EXT_T_STATE(self)->types[RBF_KIND_SCALABLE])) {
        PyErr_SetString(PyExc_TypeError, "_t_scalable_exhaust() needs a ScalableBloomFilter");
        return NULL;
    }
    rbf_scalable *s = &((ext_scalable *)filter)->core;
    rbf_stage *last = &s->stages[s->count - 1];
    last->inserted = last->params.capacity;
    s->params.capacity = RBF_CAPACITY_MAX;
    Py_RETURN_NONE;
}

/* _t_pauses() -> how many times long calls have paused since the module was loaded */
static PyObject *ext_t_pauses(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromUnsignedLong(__atomic_load_n(&ext_pauses, __ATOMIC_RELAXED));
}

/* _t_detaches() -> how many times a call has given up the thread state for a long input */
static PyObject *ext_t_detaches(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromUnsignedLong(__atomic_load_n(&ext_detaches, __ATOMIC_RELAXED));
}

/* _t_attached_locks() -> how many write sections of the calling thread that came with the thread
 * state have needed a filter's mutex */
static PyObject *ext_t_attached_locks(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromUnsignedLong(__atomic_load_n(&ext_attached_locks, __ATOMIC_RELAXED));
}

/* _t_stepped_out() -> how many of those gave up the thread state to wait for the mutex */
static PyObject *ext_t_stepped_out(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromUnsignedLong(__atomic_load_n(&ext_stepped_out, __ATOMIC_RELAXED));
}

/* _t_called_back() -> how many times a bulk add has taken the GIL back because a writer knocked */
static PyObject *ext_t_called_back(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromUnsignedLong(__atomic_load_n(&ext_called_back, __ATOMIC_RELAXED));
}

/* _t_unannounced() -> how many threads have taken a filter's mutex without the GIL unannounced */
static PyObject *ext_t_unannounced(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return PyLong_FromUnsignedLong(__atomic_load_n(&ext_unannounced, __ATOMIC_RELAXED));
}

/* _t_scribble_header(on): while on, the snapshot decoder's caller finds bytes 8-119 of its
 * header overwritten the moment the decoder has taken its copy (SPEC 17 L5). The buffer has to
 * be a writable one. */
static void ext_t_scribble(const uint8_t *data) { memset((uint8_t *)(uintptr_t)data + 8, 0xFF, 112); }

static PyObject *ext_t_scribble_header(PyObject *self, PyObject *on) {
    (void)self;
    int truth = PyObject_IsTrue(on);
    if (truth < 0) return NULL;
    rbf_test_after_header_copy = truth ? ext_t_scribble : NULL;
    Py_RETURN_NONE;
}

#define EXT_TEST_METHODS                                                 \
    {"_t_pauses", ext_t_pauses, METH_NOARGS, "test hook"},             \
    {"_t_detaches", ext_t_detaches, METH_NOARGS, "test hook"},         \
    {"_t_attached_locks", ext_t_attached_locks, METH_NOARGS, "test hook"}, \
    {"_t_stepped_out", ext_t_stepped_out, METH_NOARGS, "test hook"},   \
    {"_t_called_back", ext_t_called_back, METH_NOARGS, "test hook"},   \
    {"_t_unannounced", ext_t_unannounced, METH_NOARGS, "test hook"},   \
    {"_t_canonical", ext_t_canonical, METH_O, "test hook"},              \
    {"_t_hash_key", ext_t_hash_key, METH_VARARGS, "test hook"},          \
    {"_t_fault_arm", ext_t_fault_arm, METH_VARARGS, "test hook"},        \
    {"_t_fault_disarm", ext_t_fault_disarm, METH_NOARGS, "test hook"},      \
    {"_t_sys_calls", ext_t_sys_calls, METH_O, "test hook"},                 \
    {"_t_sys_max_alloc", ext_t_sys_max_alloc, METH_NOARGS, "test hook"},    \
    {"_t_sys_reset_stats", ext_t_sys_reset_stats, METH_NOARGS, "test hook"}, \
    {"_t_payload", ext_t_payload, METH_O, "test hook"}, \
    {"_t_force_impl", ext_t_force_impl, METH_O, "test hook"}, \
    {"_t_fs_type", ext_t_fs_type, METH_O, "test hook"}, \
    {"_t_scalable_exhaust", ext_t_scalable_exhaust, METH_O, "test hook"}, \
    {"_t_scribble_header", ext_t_scribble_header, METH_O, "test hook"},
#else
#define EXT_TEST_METHODS
#endif
