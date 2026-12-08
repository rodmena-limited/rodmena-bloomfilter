/* The classes of the module: their method tables, their descriptions, and how the module makes
 * them. Included by _ext.c after everything the tables name.
 *
 * Each class is created when the module is (PyType_FromModuleAndSpec) and kept in the module's
 * state (SPEC 17 L13). The tables, slot lists and specs below are const: with the pointers they
 * hold they are read-only once the library is loaded, which tools/check_globals.py checks on the
 * built file. The classes cannot be subclassed (a subclass could not keep the lifetime rules) and
 * cannot be given new attributes, as in 1.0.0. */

#define EXT_U64_FIELD(name) ((void *)offsetof(ext_filter, params.name))

static const PyGetSetDef ext_filter_getset[] = {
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

#include "ext/ext_counting.c"
#include "ext/ext_scalable.c"
#include "ext/ext_view.c"

static const PyMethodDef ext_filter_methods[] = {
#define EXT_DOC_ADD_FIXED                                                                               \
    "add_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"                                    \
    "Add many keys of `itemsize` bytes laid end to end in one buffer; returns how many were new.\n\n"   \
    "domain='bytes': each item is a bytes key. domain='int': each item is a little-endian int64\n"      \
    "(itemsize 8), the same key as that int. Over more than 4096 bytes of keys the call lets other\n"   \
    "threads run (on a filter without concurrent=True: from CPython 3.13 on)."
#define EXT_DOC_CREATE                                                              \
    "create($type, path, capacity, fpr=0.01, *, seed=0, concurrent=False)\n--\n\n" \
    "A new filter kept in a file at `path` (which must not exist). Other processes can open it."
#define EXT_DOC_OPEN                                                                     \
    "open($type, path, *, readonly=False, concurrent=False)\n--\n\n"                    \
    "The filter kept in the file at `path`. One process may write, or any number with\n" \
    "concurrent=True; LockedError otherwise. readonly=True reads without waiting for anyone."
#define EXT_DOC_LOAD                                       \
    "load($type, path, *, concurrent=False)\n--\n\n"      \
    "A new filter from a snapshot file. CorruptFilterError unless the whole file verifies."
#define EXT_DOC_FROM_BYTES                                                                              \
    "from_bytes($type, /, data, *, concurrent=False)\n--\n\nRebuild a filter from to_bytes() output.\n\n" \
    "Raises CorruptFilterError if the data is damaged, truncated or not a snapshot."
#include "ext/ext_filter_methods.inc"
#undef EXT_DOC_ADD_FIXED
#undef EXT_DOC_CREATE
#undef EXT_DOC_OPEN
#undef EXT_DOC_LOAD
#undef EXT_DOC_FROM_BYTES
    {NULL, NULL, 0, NULL},
};

/* Counting has no concurrent mode: the same methods with the texts that mention it replaced, and remove(). */
static const PyMethodDef ext_counting_methods[] = {
#define EXT_DOC_ADD_FIXED                                                                               \
    "add_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"                                    \
    "Add many keys of `itemsize` bytes laid end to end in one buffer; returns how many were new.\n\n"   \
    "domain='bytes': each item is a bytes key. domain='int': each item is a little-endian int64\n"      \
    "(itemsize 8), the same key as that int."
#define EXT_DOC_CREATE                                            \
    "create($type, path, capacity, fpr=0.01, *, seed=0)\n--\n\n" \
    "A new filter kept in a file at `path` (which must not exist). Other processes can open it."
#define EXT_DOC_OPEN                                                                             \
    "open($type, path, *, readonly=False)\n--\n\n"                                              \
    "The filter kept in the file at `path`. One process may write; LockedError otherwise.\n"     \
    "readonly=True reads without waiting for anyone."
#define EXT_DOC_LOAD                 \
    "load($type, path)\n--\n\n"     \
    "A new filter from a snapshot file. CorruptFilterError unless the whole file verifies."
#define EXT_DOC_FROM_BYTES                                                           \
    "from_bytes($type, /, data)\n--\n\nRebuild a filter from to_bytes() output.\n\n" \
    "Raises CorruptFilterError if the data is damaged, truncated or not a snapshot."
#include "ext/ext_filter_methods.inc"
#undef EXT_DOC_ADD_FIXED
#undef EXT_DOC_CREATE
#undef EXT_DOC_OPEN
#undef EXT_DOC_LOAD
#undef EXT_DOC_FROM_BYTES
    {"remove", ext_counting_remove, METH_O,
     "remove($self, key, /)\n--\n\nTake out a key that was added.\n\n"
     "Returns False, and changes nothing, if the key is definitely not in the filter. Only remove\n"
     "keys you added: removing one that was never added (a false positive) takes counts away from\n"
     "other keys, which can then be reported absent."},
    {NULL, NULL, 0, NULL},
};

#define EXT_KEYS_AND_THREADS                                                                    \
    "Keys are bytes-like objects, str (hashed as UTF-8, so 'abc' and b'abc' are one key)\n"      \
    "and int. capacity: 1 .. 2**40. seed: 0 .. 2**64 - 1.\n\n"                                   \
    "Any number of threads may read while one adds. With concurrent=True any number may\n"       \
    "add at the same moment; without it, adds are done one at a time."

/* The slots every one of the three classes has, after its description. */
#define EXT_FILTER_SLOTS(methods)                                                   \
    {Py_tp_new, ext_filter_new}, {Py_tp_dealloc, ext_filter_dealloc}, {Py_tp_repr, ext_filter_repr}, \
        {Py_tp_methods, (void *)(methods)}, {Py_tp_getset, (void *)ext_filter_getset},            \
        {Py_sq_contains, ext_filter_contains}

/* | & |= &=: Classic and Blocked. Counters cannot be combined. */
#define EXT_SETOP_SLOTS                                                                             \
    {Py_nb_or, ext_filter_or}, {Py_nb_and, ext_filter_and}, {Py_nb_inplace_or, ext_filter_ior}, \
        {Py_nb_inplace_and, ext_filter_iand}

static const PyType_Slot ext_classic_slots[] = {
    {Py_tp_doc, (void *)"BloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)\n--\n\n"
                        "Classic Bloom filter: a set that may report a key it never saw (at most about `fpr`\n"
                        "of the time once `capacity` keys are in) and never misses a key that was added.\n"
                        "fpr: 2**-30 .. 0.5.\n\n" EXT_KEYS_AND_THREADS},
    EXT_FILTER_SLOTS(ext_filter_methods),
    EXT_SETOP_SLOTS,
    {0, NULL},
};

static const PyType_Slot ext_blocked_slots[] = {
    {Py_tp_doc,
     (void *)"BlockedBloomFilter(capacity, fpr=0.01, *, seed=0, concurrent=False)\n--\n\n"
             "Blocked Bloom filter: all bits of a key are in one 64-byte block, so a lookup reads one\n"
             "cache line. Faster than BloomFilter once the filter outgrows the CPU cache, for more\n"
             "memory at the same rate: about 5 % more at 0.01, 19 % at 1e-4, 88 % at 1e-9.\n"
             "Same methods and guarantees as BloomFilter. fpr: 2**-30 .. 2**-4.\n\n" EXT_KEYS_AND_THREADS},
    EXT_FILTER_SLOTS(ext_filter_methods),
    EXT_SETOP_SLOTS,
    {0, NULL},
};

static const PyType_Slot ext_counting_slots[] = {
    {Py_tp_doc,
     (void *)"CountingBloomFilter(capacity, fpr=0.01, *, seed=0)\n--\n\n"
             "Counting Bloom filter: a BloomFilter whose keys can be removed again. Each position is a\n"
             "4-bit counter, so it takes four times the memory of BloomFilter at the same rate.\n"
             "A counter that reaches 15 stays there (it no longer knows how many keys share it): keys\n"
             "are never lost, but such a position is not freed by remove(). fpr: 2**-30 .. 0.5.\n\n"
             "Keys are bytes-like objects, str (hashed as UTF-8, so 'abc' and b'abc' are one key)\n"
             "and int. capacity: 1 .. 2**40. seed: 0 .. 2**64 - 1.\n\n"
             "Any number of threads may read while one adds or removes; adds and removes are done\n"
             "one at a time. There is no concurrent mode."},
    EXT_FILTER_SLOTS(ext_counting_methods),
    {0, NULL},
};

/* Not a base type, and its attributes cannot be replaced: what a class written in C was in 1.0.0. */
#define EXT_TYPE_FLAGS (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_IMMUTABLETYPE)

static const struct {
    const char *name; /* in the module */
    PyType_Spec spec;
} ext_specs[RBF_KIND_SCALABLE + 1] = {
    [RBF_KIND_CLASSIC] = {"BloomFilter",
                          {"rodmena_bloomfilter.BloomFilter", sizeof(ext_filter), 0, EXT_TYPE_FLAGS,
                           (PyType_Slot *)ext_classic_slots}},
    [RBF_KIND_BLOCKED] = {"BlockedBloomFilter",
                          {"rodmena_bloomfilter.BlockedBloomFilter", sizeof(ext_filter), 0, EXT_TYPE_FLAGS,
                           (PyType_Slot *)ext_blocked_slots}},
    [RBF_KIND_COUNTING] = {"CountingBloomFilter",
                           {"rodmena_bloomfilter.CountingBloomFilter", sizeof(ext_filter), 0, EXT_TYPE_FLAGS,
                            (PyType_Slot *)ext_counting_slots}},
    [RBF_KIND_SCALABLE] = {"ScalableBloomFilter",
                           {"rodmena_bloomfilter.ScalableBloomFilter", sizeof(ext_scalable), 0, EXT_TYPE_FLAGS,
                            (PyType_Slot *)ext_scalable_slots}},
};

/* A class of the module, made from `spec` and kept in *slot (which owns a reference). 0 or -1. */
static int ext_add_type(PyObject *module, PyTypeObject **slot, const char *name, const PyType_Spec *spec) {
    *slot = (PyTypeObject *)PyType_FromModuleAndSpec(module, (PyType_Spec *)spec, NULL); /* the spec is only read */
    if (*slot == NULL) return -1;
    Py_INCREF(*slot);
    if (PyModule_AddObject(module, name, (PyObject *)*slot) < 0) {
        Py_DECREF(*slot);
        return -1;
    }
    return 0;
}

/* _unpickle(cls, snapshot, concurrent): what a pickled filter names as the way to rebuild it.
 * A pickle chooses the function it calls and its arguments, so this one does one thing: it makes
 * a filter of one of this library's classes from a snapshot, which is validated as any other. */
static PyObject *ext_unpickle(PyObject *module, PyObject *args) {
    const ext_state *st = (const ext_state *)PyModule_GetState(module);
    PyObject *cls, *snapshot, *concurrent, *out = NULL;
    if (!PyArg_ParseTuple(args, "OOO:_unpickle", &cls, &snapshot, &concurrent)) return NULL;
    int kind = RBF_KIND_CLASSIC;
    while (kind <= RBF_KIND_SCALABLE && cls != (PyObject *)st->types[kind]) kind++;
    if (kind > RBF_KIND_SCALABLE) {
        return ext_raise_st(st, RBF_E_TYPE, "_unpickle() rebuilds the filter classes of this library only");
    }
    if (ext_require((PyTypeObject *)cls, concurrent, PyBool_Check(concurrent), "concurrent", "a bool") < 0) return NULL;
    if (kind == RBF_KIND_SCALABLE) return ext_scalable_from_bytes(cls, snapshot);
    int with_mode = concurrent == Py_True && kind != RBF_KIND_COUNTING; /* Counting has no such mode */
    PyObject *positional = PyTuple_Pack(1, snapshot);
    PyObject *keywords = with_mode ? Py_BuildValue("{s:O}", "concurrent", Py_True) : NULL;
    if (positional != NULL && (keywords != NULL || !with_mode)) out = ext_filter_from_bytes(cls, positional, keywords);
    Py_XDECREF(keywords);
    Py_XDECREF(positional);
    return out;
}

static int ext_module_register(PyObject *module, ext_state *st) {
    if (ext_error_register(module, st) < 0) return -1;
    for (int kind = RBF_KIND_CLASSIC; kind <= RBF_KIND_SCALABLE; kind++) {
        if (ext_add_type(module, &st->types[kind], ext_specs[kind].name, &ext_specs[kind].spec) < 0) return -1;
    }
    return ext_add_type(module, &st->view_type, "FilterView", &ext_view_spec);
}

static int ext_state_traverse(PyObject *module, visitproc visit, void *arg) {
    ext_state *st = (ext_state *)PyModule_GetState(module);
    for (int kind = RBF_KIND_CLASSIC; kind <= RBF_KIND_SCALABLE; kind++) Py_VISIT(st->types[kind]);
    Py_VISIT(st->view_type);
    Py_VISIT(st->corrupt);
    Py_VISIT(st->locked);
    Py_VISIT(st->buffer);
    Py_VISIT(st->state);
    Py_VISIT(st->readonly);
    return 0;
}

static int ext_state_clear(PyObject *module) {
    ext_state *st = (ext_state *)PyModule_GetState(module);
    for (int kind = RBF_KIND_CLASSIC; kind <= RBF_KIND_SCALABLE; kind++) Py_CLEAR(st->types[kind]);
    Py_CLEAR(st->view_type);
    Py_CLEAR(st->corrupt);
    Py_CLEAR(st->locked);
    Py_CLEAR(st->buffer);
    Py_CLEAR(st->state);
    Py_CLEAR(st->readonly);
    return 0;
}

static void ext_state_free(void *module) { (void)ext_state_clear((PyObject *)module); }
