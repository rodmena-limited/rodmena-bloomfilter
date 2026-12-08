/* rodmena_bloomfilter._ext: CPython binding. The core is included as source
 * so the whole extension is one translation unit. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include "core/core_unity.c"

#ifdef RBF_TESTING
#define EXT_TESTING Py_True
#else
#define EXT_TESTING Py_False
#endif

#include "ext/ext_error.c"
#include "ext/ext_gate.c"
#include "ext/ext_key.c"
#include "ext/ext_filter.c"
#include "ext/ext_module.c"
#include "ext/ext_testhooks.c"

static PyObject *ext_build_info(PyObject *self, PyObject *noargs) {
    (void)self;
    (void)noargs;
    return Py_BuildValue("{s:i,s:s,s:O}", "scheme", RBF_SCHEME_ID, "simd", rbf_cpu_impl_name(),
                         "testing", EXT_TESTING);
}

static const PyMethodDef ext_methods[] = {
    {"build_info", ext_build_info, METH_NOARGS,
     "build_info() -> dict\n\nScheme id, active SIMD path and whether test hooks are compiled in."},
    {"_unpickle", ext_unpickle, METH_VARARGS,
     "_unpickle(cls, snapshot, concurrent, /)\n--\n\nWhat a pickled filter names to be rebuilt with. Not for direct use."},
    EXT_TEST_METHODS
    {NULL, NULL, 0, NULL},
};

static int ext_exec(PyObject *module) {
    /* The version of the snapshot layout: bytes 8-9 of every header (REQ-SYS-011 of the lake kernel). */
    if (PyModule_AddIntConstant(module, "WIRE_VERSION", RBF_FORMAT_VERSION) < 0) return -1;
    ext_state *st = (ext_state *)PyModule_GetState(module);
    if (ext_module_register(module, st) < 0) return -1;
    /* Forks are counted from here on: what a child inherits of a filter's gate is void (ext_gate.c). */
    if (rbf_fork_watch() != 0) {
        ext_raise_st(st, RBF_E_NOMEM, "out of memory");
        return -1;
    }
    return 0;
}

static const PyModuleDef_Slot ext_slots[] = {
    {Py_mod_exec, ext_exec},
#if PY_VERSION_HEX >= 0x030C0000
    /* The file API's registry of open descriptors belongs to the process, not to an interpreter. */
    {Py_mod_multiple_interpreters, Py_MOD_MULTIPLE_INTERPRETERS_NOT_SUPPORTED},
#endif
#if PY_VERSION_HEX >= 0x030D0000
    /* Free-threaded builds: no GIL is needed. Writers of one filter are kept apart by its
     * mutex or by atomic ORs (ext_gate.c); readers use atomic loads; nothing else is shared. */
    {Py_mod_gil, Py_MOD_GIL_NOT_USED},
#endif
    {0, NULL},
};

/* The one object CPython itself writes to (its reference count and module index). The classes and
 * exception types are in the module's state, ext_state (ext_error.c). */
static struct PyModuleDef ext_def = {
    PyModuleDef_HEAD_INIT,
    .m_name = "rodmena_bloomfilter._ext",
    .m_doc = "C core of rodmena_bloomfilter.",
    .m_size = sizeof(ext_state),
    .m_methods = (PyMethodDef *)ext_methods, /* CPython only reads the tables */
    .m_slots = (PyModuleDef_Slot *)ext_slots,
    .m_traverse = ext_state_traverse,
    .m_clear = ext_state_clear,
    .m_free = ext_state_free,
};

PyMODINIT_FUNC PyInit__ext(void) { return PyModuleDef_Init(&ext_def); }
