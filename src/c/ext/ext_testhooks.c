/* Test hooks: compiled only into dev, coverage and sanitizer builds (RBF_TESTING).
 * A release wheel has none of these; tests/test_wheel.py checks that. */
#ifdef RBF_TESTING

/* _t_canonical(key) -> (domain, bytes hashed) */
static PyObject *ext_t_canonical(PyObject *self, PyObject *key) {
    (void)self;
    ext_key k;
    if (ext_key_init(&k, key) < 0) return NULL;
    PyObject *out = Py_BuildValue("(iy#)", (int)k.domain, (const char *)k.data, (Py_ssize_t)k.len);
    ext_key_release(&k);
    return out;
}

/* _t_hash_key(key, seed=0) -> (h1, h2) */
static PyObject *ext_t_hash_key(PyObject *self, PyObject *args) {
    (void)self;
    PyObject *key;
    unsigned long long seed = 0;
    rbf_pair pair;
    if (!PyArg_ParseTuple(args, "O|K", &key, &seed)) return NULL;
    if (ext_key_hash(key, (uint64_t)seed, &pair) < 0) return NULL;
    return Py_BuildValue("(KK)", (unsigned long long)pair.h1, (unsigned long long)pair.h2);
}

/* Names in rbf_sys_id order. */
static const char *const ext_fault_names[RBF_SYS__COUNT] = {
    "alloc", "scratch", "open",  "pread", "write", "fstat",  "stat",    "fallocate",
    "mmap",  "msync",   "flock", "fsync", "link",  "rename", "fstatfs", "madvise",
};

/* _t_fault_arm(name, nth, errno=ENOMEM): the nth call of that kind from now fails. */
static PyObject *ext_t_fault_arm(PyObject *self, PyObject *args) {
    (void)self;
    const char *name;
    int nth, err = ENOMEM;
    if (!PyArg_ParseTuple(args, "si|i", &name, &nth, &err)) return NULL;
    for (int id = 0; id < RBF_SYS__COUNT; id++) {
        if (strcmp(name, ext_fault_names[id]) == 0) {
            rbf_fault_arm((rbf_sys_id)id, nth, err);
            Py_RETURN_NONE;
        }
    }
    PyErr_Format(PyExc_ValueError, "unknown fault point '%s'", name);
    return NULL;
}

static PyObject *ext_t_fault_disarm(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    rbf_fault_disarm();
    Py_RETURN_NONE;
}

#define EXT_TEST_METHODS                                                 \
    {"_t_canonical", ext_t_canonical, METH_O, "test hook"},              \
    {"_t_hash_key", ext_t_hash_key, METH_VARARGS, "test hook"},          \
    {"_t_fault_arm", ext_t_fault_arm, METH_VARARGS, "test hook"},        \
    {"_t_fault_disarm", ext_t_fault_disarm, METH_NOARGS, "test hook"},
#else
#define EXT_TEST_METHODS
#endif
