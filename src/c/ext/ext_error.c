/* What the module keeps between calls, and the one place its exceptions are raised from.
 *
 * State (SPEC 17 L13). The classes and the exception types belong to the module object, not to
 * the process: they are created when the module is, kept in its state and reached through the
 * class of the object a method was called on. Nothing here is a writable global.
 *
 * Errors (SPEC 17 L7, L8). Every exception the library raises names one member of rbf_status:
 * the name starts the message ("RBF_E_CLOSED: filter is closed") and is the exception's
 * `status` attribute. Which exception class a status gets is written next to the status itself,
 * in RBF_STATUS_LIST (core/rbf_filter.h). Two exceptions keep CPython's own message and carry
 * only the attribute: OSError, whose text is "[Errno n] ...: 'path'", and UnicodeEncodeError.
 * What CPython raises while it parses arguments, runs a caller's iterator or a signal handler
 * is not ours and passes through as it is. */

typedef struct {
    PyTypeObject *types[RBF_KIND_SCALABLE + 1]; /* the filter classes, by RBF_KIND_*; [0] is unused */
    PyTypeObject *view_type;                    /* FilterView */
    PyObject *corrupt;                          /* CorruptFilterError(ValueError) */
    PyObject *locked;                           /* LockedError(OSError) */
    PyObject *buffer;                           /* BufferContractError(BufferError, TypeError) */
    PyObject *state;                            /* FilterStateError(ValueError, RuntimeError) */
    PyObject *readonly;                         /* ReadOnlyError(FilterStateError) */
} ext_state;

static struct PyModuleDef ext_def; /* _ext.c */

/* The state behind one of this module's classes. */
static inline ext_state *ext_state_of(PyTypeObject *type) { return (ext_state *)PyType_GetModuleState(type); }

/* The same for a type that may be anybody's: NULL, and no exception, if it is not ours. */
static ext_state *ext_state_if_ours(PyTypeObject *type) {
    if (!PyType_HasFeature(type, Py_TPFLAGS_HEAPTYPE)) return NULL;
    PyObject *module = ((PyHeapTypeObject *)type)->ht_module;
    if (module == NULL || PyModule_GetDef(module) != &ext_def) return NULL;
    return (ext_state *)PyModule_GetState(module);
}

typedef enum {
    EXT_X_NONE,
    EXT_X_VALUE,    /* ValueError: corrupt or invalid data, argument values */
    EXT_X_TYPE,     /* TypeError */
    EXT_X_OVERFLOW, /* OverflowError: a limit */
    EXT_X_MEMORY,   /* MemoryError */
    EXT_X_OS,       /* OSError, or the subclass CPython picks for the errno */
    EXT_X_UNICODE,  /* UnicodeEncodeError */
    EXT_X_CORRUPT,
    EXT_X_LOCKED,
    EXT_X_BUFFER,
    EXT_X_STATE,
    EXT_X_READONLY,
} ext_xclass;

static const uint8_t ext_status_class[RBF_STATUS__COUNT] = {
#define EXT_STATUS_CLASS(name, cls) EXT_X_##cls,
    RBF_STATUS_LIST(EXT_STATUS_CLASS)
#undef EXT_STATUS_CLASS
};

/* The exception class of a status (borrowed). */
static PyObject *ext_class_of(const ext_state *st, rbf_status status) {
    switch ((ext_xclass)ext_status_class[status]) {
    case EXT_X_TYPE:
        return PyExc_TypeError;
    case EXT_X_OVERFLOW:
        return PyExc_OverflowError;
    case EXT_X_MEMORY:
        return PyExc_MemoryError;
    case EXT_X_OS:
        return PyExc_OSError;
    case EXT_X_UNICODE:
        return PyExc_UnicodeEncodeError;
    case EXT_X_CORRUPT:
        return st->corrupt;
    case EXT_X_LOCKED:
        return st->locked;
    case EXT_X_BUFFER:
        return st->buffer;
    case EXT_X_STATE:
        return st->state;
    case EXT_X_READONLY:
        return st->readonly;
    default:
        return PyExc_ValueError;
    }
}

/* Gives the exception object its `status`. 0, or -1 with another exception set. */
static int ext_set_status(PyObject *exc, rbf_status status) {
    PyObject *name = PyUnicode_FromString(rbf_status_name(status));
    int rc = name == NULL ? -1 : PyObject_SetAttrString(exc, "status", name);
    Py_XDECREF(name);
    return rc;
}

/* Sets "<status name>: <text>" as an exception of the status's class. If memory for it cannot be
 * had, the MemoryError CPython set stays instead: an exception is pending either way. */
static void ext_raise_v(const ext_state *st, rbf_status status, const char *format, va_list va) {
    PyObject *cls = ext_class_of(st, status);
    PyObject *text = PyUnicode_FromFormatV(format, va);
    PyObject *message = text == NULL ? NULL : PyUnicode_FromFormat("%s: %U", rbf_status_name(status), text);
    PyObject *exc = message == NULL ? NULL : PyObject_CallOneArg(cls, message);
    if (exc != NULL && ext_set_status(exc, status) == 0) PyErr_SetObject(cls, exc);
    Py_XDECREF(exc);
    Py_XDECREF(message);
    Py_XDECREF(text);
}

/* Raises `status` for a call on an object or class of ours (`type`). Always returns NULL. */
static PyObject *ext_raise(PyTypeObject *type, rbf_status status, const char *format, ...) {
    va_list va;
    va_start(va, format);
    ext_raise_v(ext_state_of(type), status, format, va);
    va_end(va);
    return NULL;
}

/* The same where the state is at hand and no class is (module functions). */
static PyObject *ext_raise_st(const ext_state *st, rbf_status status, const char *format, ...) {
    va_list va;
    va_start(va, format);
    ext_raise_v(st, status, format, va);
    va_end(va);
    return NULL;
}

static PyObject *ext_raise_nomem(PyTypeObject *type) { return ext_raise(type, RBF_E_NOMEM, "out of memory"); }

/* An OSError for a system call that failed with `code`: OSError(code, text[, path]), of the class
 * of `status` or the subclass CPython picks for the errno, with `status` set. A failed allocation
 * is a MemoryError, as everywhere. `path`: bytes from PyUnicode_FSConverter, or NULL. Returns NULL. */
static PyObject *ext_raise_os(PyTypeObject *type, rbf_status status, int code, const char *text, PyObject *path) {
    if (status == RBF_E_OS && code == ENOMEM) return ext_raise_nomem(type);
    PyObject *cls = ext_class_of(ext_state_of(type), status);
    PyObject *name = path == NULL ? NULL : PyUnicode_DecodeFSDefault(PyBytes_AS_STRING(path));
    PyObject *exc = NULL;
    if (path == NULL) {
        exc = PyObject_CallFunction(cls, "is", code, text);
    } else if (name != NULL) {
        exc = PyObject_CallFunction(cls, "isO", code, text, name);
    }
    if (exc != NULL && ext_set_status(exc, status) == 0) PyErr_SetObject((PyObject *)Py_TYPE(exc), exc);
    Py_XDECREF(exc);
    Py_XDECREF(name);
    return NULL;
}

/* The caller's buffer, read as raw bytes whatever its own item type is, held until the caller
 * releases it. 0, or -1 with an exception set: RBF_E_TYPE for an object that has no buffer,
 * RBF_E_BUFFER for one that is not C-contiguous. `what`: the message, with one %s for the type. */
static int ext_get_buffer(PyTypeObject *type, PyObject *obj, Py_buffer *view, const char *what) {
    if (!PyObject_CheckBuffer(obj)) {
        ext_raise(type, RBF_E_TYPE, what, Py_TYPE(obj)->tp_name);
        return -1;
    }
    if (PyObject_GetBuffer(obj, view, PyBUF_SIMPLE) == 0) return 0;
    if (PyErr_ExceptionMatches(PyExc_BufferError)) {
        PyErr_Clear();
        ext_raise(type, RBF_E_BUFFER, what, Py_TYPE(obj)->tp_name);
    }
    return -1;
}

/* A new exception class in the module and in *slot (which owns a reference). 0 or -1. */
static int ext_add_exception(PyObject *module, PyObject **slot, const char *name, const char *doc, PyObject *bases) {
    char qualified[96];
    snprintf(qualified, sizeof qualified, "rodmena_bloomfilter.%s", name);
    *slot = bases == NULL ? NULL : PyErr_NewExceptionWithDoc(qualified, doc, bases, NULL);
    Py_XDECREF(bases);
    if (*slot == NULL) return -1;
    Py_INCREF(*slot);
    if (PyModule_AddObject(module, name, *slot) < 0) {
        Py_DECREF(*slot);
        return -1;
    }
    return 0;
}

static int ext_error_register(PyObject *module, ext_state *st) {
    if (ext_add_exception(module, &st->corrupt, "CorruptFilterError",
                          "The data is not an intact filter: damaged, truncated, or not one of ours.",
                          PyTuple_Pack(1, PyExc_ValueError)) < 0) {
        return -1;
    }
    if (ext_add_exception(module, &st->locked, "LockedError", "Another writer has the filter's file open.",
                          PyTuple_Pack(1, PyExc_OSError)) < 0) {
        return -1;
    }
    if (ext_add_exception(module, &st->buffer, "BufferContractError",
                          "A buffer that cannot be read in place: it is not C-contiguous.\n\n"
                          "Both a BufferError and a TypeError.",
                          PyTuple_Pack(2, PyExc_BufferError, PyExc_TypeError)) < 0) {
        return -1;
    }
    if (ext_add_exception(module, &st->state, "FilterStateError",
                          "The filter is not in a state that allows the call: closed, left behind by a fork,\n"
                          "or in a mode that does not have the operation.\n\n"
                          "Both a ValueError and a RuntimeError.",
                          PyTuple_Pack(2, PyExc_ValueError, PyExc_RuntimeError)) < 0) {
        return -1;
    }
    return ext_add_exception(module, &st->readonly, "ReadOnlyError",
                             "The filter was opened with readonly=True, or is a FilterView.",
                             PyTuple_Pack(1, st->state));
}
