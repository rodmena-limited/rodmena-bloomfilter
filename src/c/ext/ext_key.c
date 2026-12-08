/* Key canonicalisation (SPEC 3.1): a Python object becomes (domain, bytes hashed).
 *
 *   bytes-like   C-contiguous buffer of one-byte items, used in place     BYTES
 *   str          its UTF-8 encoding (so "abc" and b"abc" are one key)     BYTES
 *   int          in [-2^63, 2^63): 8 little-endian bytes                  INT
 *                otherwise: minimal signed little-endian (>= 9 bytes)     BIGINT
 *
 * A buffer is read as its raw bytes whatever its item type is: array('i', [1]) is the key of its
 * four bytes. Anything else is a TypeError. Nothing here may run under a filter's lock: it calls
 * back into Python (buffer exporters, int.to_bytes).
 *
 * `type` in every function: the class of the object the call was made on, which is how an error
 * finds the module's exception classes (ext_error.c). */

#define EXT_KEY_STACK 512
#define EXT_BAD_BUFFER "buffer keys must be C-contiguous"

typedef struct {
    const uint8_t *data;
    size_t len;
    rbf_domain domain;
    int has_view;
    Py_buffer view;  /* held while `data` points into an exporter */
    PyObject *owned; /* bytes object from int.to_bytes */
    uint8_t *heap;   /* encoded text that did not fit `stack` */
    uint8_t stack[EXT_KEY_STACK];
} ext_key;

static void ext_key_release(ext_key *k) {
    if (k->has_view) PyBuffer_Release(&k->view);
    Py_XDECREF(k->owned);
    if (k->heap != NULL) rbf_scratch_free(k->heap);
    k->has_view = 0;
    k->owned = NULL;
    k->heap = NULL;
}

static int ext_surrogate_error(PyObject *text, Py_ssize_t pos) {
    PyObject *exc = PyObject_CallFunction(PyExc_UnicodeEncodeError, "sOnns", "utf-8", text, pos, pos + 1,
                                          "surrogates not allowed");
    if (exc != NULL && ext_set_status(exc, RBF_E_ENCODING) == 0) PyErr_SetObject(PyExc_UnicodeEncodeError, exc);
    Py_XDECREF(exc);
    return -1;
}

/* Our own encoder: PyUnicode_AsUTF8AndSize would cache a second copy of every
 * non-ASCII key inside the str object, which is a write to a shared object. */
static int ext_key_from_str(PyTypeObject *type, ext_key *k, PyObject *text) {
#if PY_VERSION_HEX < 0x030C0000
    if (PyUnicode_READY(text) < 0) return -1;
#endif
    Py_ssize_t n = PyUnicode_GET_LENGTH(text);
    k->domain = RBF_DOMAIN_BYTES;
    if (PyUnicode_IS_ASCII(text)) { /* ASCII is its own UTF-8: read in place */
        k->data = PyUnicode_1BYTE_DATA(text);
        k->len = (size_t)n;
        return 0;
    }
    int kind = PyUnicode_KIND(text);
    const void *src = PyUnicode_DATA(text);
    size_t worst = (size_t)n * (kind == PyUnicode_1BYTE_KIND ? 2 : kind == PyUnicode_2BYTE_KIND ? 3 : 4);
    uint8_t *out = k->stack;
    if (worst > EXT_KEY_STACK) {
        out = k->heap = rbf_scratch_alloc(worst);
        if (out == NULL) {
            ext_raise_nomem(type);
            return -1;
        }
    }
    uint8_t *p = out;
    for (Py_ssize_t i = 0; i < n; i++) {
        Py_UCS4 c = PyUnicode_READ(kind, src, i);
        if (c < 0x80) {
            *p++ = (uint8_t)c;
        } else if (c < 0x800) {
            *p++ = (uint8_t)(0xC0 | (c >> 6));
            *p++ = (uint8_t)(0x80 | (c & 0x3F));
        } else if (c < 0x10000) {
            if (c >= 0xD800 && c <= 0xDFFF) return ext_surrogate_error(text, i);
            *p++ = (uint8_t)(0xE0 | (c >> 12));
            *p++ = (uint8_t)(0x80 | ((c >> 6) & 0x3F));
            *p++ = (uint8_t)(0x80 | (c & 0x3F));
        } else {
            *p++ = (uint8_t)(0xF0 | (c >> 18));
            *p++ = (uint8_t)(0x80 | ((c >> 12) & 0x3F));
            *p++ = (uint8_t)(0x80 | ((c >> 6) & 0x3F));
            *p++ = (uint8_t)(0x80 | (c & 0x3F));
        }
    }
    k->data = out;
    k->len = (size_t)(p - out);
    return 0;
}

/* An int outside int64: int.to_bytes(n, "little", signed=True) with the minimal n.
 * The unbound int methods are called, so a subclass cannot change the key. */
static int ext_key_from_big_int(ext_key *k, PyObject *number) {
    PyObject *int_type = (PyObject *)&PyLong_Type;
    PyObject *bits = PyObject_CallMethod(int_type, "bit_length", "O", number);
    if (bits == NULL) return -1;
    size_t nbits = PyLong_AsSize_t(bits); /* of |number| */
    Py_DECREF(bits);
    if (nbits == (size_t)-1 && PyErr_Occurred()) return -1;
    Py_ssize_t n = (Py_ssize_t)(nbits / 8 + 1); /* always enough; at most one byte too many */

    PyObject *to_bytes = PyObject_GetAttrString(int_type, "to_bytes");
    PyObject *args = Py_BuildValue("(Ons)", number, n, "little");
    PyObject *kwargs = Py_BuildValue("{s:O}", "signed", Py_True);
    if (to_bytes != NULL && args != NULL && kwargs != NULL) k->owned = PyObject_Call(to_bytes, args, kwargs);
    Py_XDECREF(to_bytes);
    Py_XDECREF(args);
    Py_XDECREF(kwargs);
    if (k->owned == NULL) return -1;

    const uint8_t *b = (const uint8_t *)PyBytes_AS_STRING(k->owned);
    /* A negative power of two needs one byte less than its magnitude suggests:
     * drop a top byte that only repeats the sign. */
    uint8_t top = b[n - 1], below = b[n - 2];
    if ((top == 0x00 && (below & 0x80) == 0) || (top == 0xFF && (below & 0x80) != 0)) n--;
    k->data = b;
    k->len = (size_t)n;
    k->domain = RBF_DOMAIN_BIGINT;
    return 0;
}

static int ext_key_from_int(ext_key *k, PyObject *number) {
    int overflow = 0;
    long long v = PyLong_AsLongLongAndOverflow(number, &overflow);
    if (overflow != 0) return ext_key_from_big_int(k, number);
    if (v == -1 && PyErr_Occurred()) return -1;
    memcpy(k->stack, &v, sizeof v); /* little-endian host: the object bytes are the canonical bytes */
    k->data = k->stack;
    k->len = sizeof v;
    k->domain = RBF_DOMAIN_INT;
    return 0;
}

static int ext_key_from_buffer(PyTypeObject *type, ext_key *k, PyObject *obj) {
    if (!PyObject_CheckBuffer(obj)) {
        ext_raise(type, RBF_E_TYPE, "unsupported key type: %.200s (use bytes-like, str or int)", Py_TYPE(obj)->tp_name);
        return -1;
    }
    if (PyObject_GetBuffer(obj, &k->view, PyBUF_SIMPLE) < 0) {
        if (PyErr_ExceptionMatches(PyExc_BufferError)) {
            PyErr_Clear();
            ext_raise(type, RBF_E_BUFFER, EXT_BAD_BUFFER);
        }
        return -1;
    }
    k->has_view = 1;
    k->data = k->view.buf;
    k->len = (size_t)k->view.len;
    k->domain = RBF_DOMAIN_BYTES;
    return 0;
}

/* 0 on success: the caller must call ext_key_release() when done with k->data.
 * -1 with an exception set: nothing is left to release. */
static int ext_key_init(PyTypeObject *type, ext_key *k, PyObject *obj) {
    int rc;
    k->has_view = 0;
    k->owned = NULL;
    k->heap = NULL;
    if (PyBytes_CheckExact(obj)) {
        k->data = (const uint8_t *)PyBytes_AS_STRING(obj);
        k->len = (size_t)PyBytes_GET_SIZE(obj);
        k->domain = RBF_DOMAIN_BYTES;
        return 0;
    }
    if (PyUnicode_Check(obj)) {
        rc = ext_key_from_str(type, k, obj);
    } else if (PyLong_Check(obj)) {
        rc = ext_key_from_int(k, obj);
    } else {
        rc = ext_key_from_buffer(type, k, obj);
    }
    if (rc < 0) ext_key_release(k);
    return rc;
}

/* A key of more than EXT_DETACH_BYTES is hashed with the thread state released (SPEC 17 L10).
 * Its bytes cannot move or change meanwhile: they are in a buffer this call holds exported, in
 * memory of the call's own, or in an immutable object (bytes, ASCII str) that the reference
 * taken here keeps. Out of line: one key in a million is this long, and the others should not
 * pay for the registers this saves. */
__attribute__((noinline, cold)) static rbf_pair ext_key_hash_long(const ext_key *k, PyObject *obj, uint64_t seed) {
    Py_INCREF(obj);
    PyThreadState *ts = ext_detach();
    rbf_pair h = rbf_hash_key(k->data, k->len, seed, k->domain);
    PyEval_RestoreThread(ts);
    Py_DECREF(obj);
    return h;
}

/* (h1, h2) of a key for a filter seed. 0 on success, -1 with an exception set. */
static int ext_key_hash(PyTypeObject *type, PyObject *obj, uint64_t seed, rbf_pair *out) {
    ext_key k;
    if (ext_key_init(type, &k, obj) < 0) return -1;
    if (__builtin_expect(k.len > EXT_DETACH_BYTES, 0)) {
        *out = ext_key_hash_long(&k, obj, seed);
    } else {
        *out = rbf_hash_key(k.data, k.len, seed, k.domain);
    }
    ext_key_release(&k);
    return 0;
}
