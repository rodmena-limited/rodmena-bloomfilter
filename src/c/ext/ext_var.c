/* add_var / contains_var / count_var of every filter class and of FilterView (SPEC 17 L15): many
 * keys of different lengths in one buffer, as an Arrow binary or string column holds its values.
 * `data` has the keys end to end; `offsets` has n + 1 unsigned little-endian integers of 4 or 8
 * bytes, and key i is data[offsets[i]:offsets[i + 1]], a bytes key. No Python object is made per
 * key. The offsets are checked in full before a key is added (core/rbf_var.c), and the loops are
 * those of the *_fixed methods (ext_fixed.c). Included by ext_filter.c. */

#define EXT_DOC_VAR_LAYOUT                                                                             \
    "`data` holds the keys end to end and `offsets` holds n + 1 unsigned little-endian integers of\n" \
    "`offset_width` (4 or 8) bytes: key i is data[offsets[i]:offsets[i + 1]], a bytes key. This is\n"  \
    "how an Arrow binary or string column is laid out. ValueError, with nothing added or tested,\n"    \
    "if the offsets are not a whole number of integers, are empty, decrease or pass len(data)."
#define EXT_DOC_ADD_VAR                                                         \
    "add_var($self, /, offsets, data, *, offset_width=4)\n--\n\n"              \
    "Add many keys of different lengths from one buffer; returns how many were new.\n\n" EXT_DOC_VAR_LAYOUT
#define EXT_DOC_CONTAINS_VAR                                                                               \
    "contains_var($self, /, offsets, data, *, offset_width=4)\n--\n\n"                                    \
    "Test many keys of different lengths; returns bytes, one per key: 1 if it may be present, 0 if\n"     \
    "it is not.\n\n" EXT_DOC_VAR_LAYOUT
#define EXT_DOC_COUNT_VAR                                                 \
    "count_var($self, /, offsets, data, *, offset_width=4)\n--\n\n"      \
    "How many of the keys of different lengths may be present.\n\n" EXT_DOC_VAR_LAYOUT

/* ext_fixed_parse or ext_var_parse: what turns a batch method's arguments into its keys. */
typedef int (*ext_batch_parse)(PyTypeObject *type, uint32_t closed, PyObject *args, PyObject *kwargs,
                               const char *format, ext_fixed *fx);

static void ext_var_refused(PyTypeObject *type, const ext_fixed *fx, int width) {
    switch (fx->var.fault) {
    case RBF_VAR_LENGTH:
        ext_raise(type, RBF_E_OFFSETS, "offsets length %zd is not a multiple of offset_width %d", fx->offsets.len, width);
        break;
    case RBF_VAR_EMPTY:
        ext_raise(type, RBF_E_OFFSETS, "offsets is empty: n keys need n + 1 offsets");
        break;
    case RBF_VAR_ORDER:
        ext_raise(type, RBF_E_OFFSETS, "offsets[%zu] is smaller than offsets[%zu]", fx->var.at, fx->var.at - 1);
        break;
    default:
        ext_raise(type, RBF_E_OFFSETS, "offsets[%zu] is past the end of data (%zd bytes)", fx->var.at, fx->view.len);
    }
}

/* Parses (offsets, data, *, offset_width=4). 0 on success: the caller calls ext_fixed_release.
 * closed: as for ext_fixed_parse. */
static int ext_var_parse(PyTypeObject *type, uint32_t closed, PyObject *args, PyObject *kwargs, const char *format,
                         ext_fixed *fx) {
    static char *const names[] = {"offsets", "data", "offset_width", NULL};
    PyObject *offsets, *data;
    int width = 4;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, format, (char **)names, &offsets, &data, &width)) return -1;
    if (closed != 0) {
        ext_closed_error(type, closed);
        return -1;
    }
    if (width != 4 && width != 8) return ext_fixed_value_error(type, "offset_width must be 4 or 8");
    if (ext_get_buffer(type, offsets, &fx->offsets, "offsets must be a C-contiguous buffer, not %.200s") < 0) return -1;
    if (ext_get_buffer(type, data, &fx->view, "data must be a C-contiguous buffer, not %.200s") < 0) {
        PyBuffer_Release(&fx->offsets);
        return -1;
    }
    /* Both buffers are pinned now. A long list of offsets is checked with the thread state released. */
    PyThreadState *ts = ext_detach_if((size_t)fx->offsets.len > EXT_DETACH_BYTES);
    rbf_status status = rbf_var_open(&fx->var, fx->offsets.buf, (size_t)fx->offsets.len, (unsigned)width,
                                     fx->view.buf, (size_t)fx->view.len);
    ext_attach(ts);
    if (status != RBF_OK) {
        ext_var_refused(type, fx, width);
        fx->var.width = (unsigned)width; /* rbf_var_open left it 0: both buffers are to be released */
        ext_fixed_release(fx);
        return -1;
    }
    fx->itemsize = 0;
    fx->n = fx->var.n;
    fx->domain = RBF_DOMAIN_BYTES;
    return 0;
}

/* The three methods of the Classic, Blocked and Counting classes. */
static PyObject *ext_filter_var(PyObject *op, PyObject *args, PyObject *kwargs, const char *format, int writing,
                                int want_flags) {
    ext_filter *self = (ext_filter *)op;
    ext_fixed fx;
    PyObject *out = NULL;
    if (ext_var_parse(Py_TYPE(op), ext_closed_state(self), args, kwargs, format, &fx) < 0) return NULL;
    if (writing && ext_refuse_readonly(self)) {
        ext_fixed_release(&fx);
        return NULL;
    }
    if (want_flags) {
        out = PyBytes_FromStringAndSize(NULL, (Py_ssize_t)fx.n);
        if (out != NULL && ext_fixed_run(self, &fx, 0, (uint8_t *)PyBytes_AS_STRING(out)) < 0) Py_CLEAR(out);
    } else {
        Py_ssize_t count = ext_fixed_run(self, &fx, writing, NULL);
        if (count >= 0) out = PyLong_FromSsize_t(count);
    }
    ext_fixed_release(&fx);
    return out;
}

static PyObject *ext_filter_add_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_filter_var(op, args, kwargs, "OO|$i:add_var", 1, 0);
}

static PyObject *ext_filter_contains_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_filter_var(op, args, kwargs, "OO|$i:contains_var", 0, 1);
}

static PyObject *ext_filter_count_var(PyObject *op, PyObject *args, PyObject *kwargs) {
    return ext_filter_var(op, args, kwargs, "OO|$i:count_var", 0, 0);
}
