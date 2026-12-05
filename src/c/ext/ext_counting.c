/* rodmena_bloomfilter.CountingBloomFilter: the filter object of ext_object.c with 4-bit counters
 * behind it, and remove(). Included by ext_filter.c. Counting has no concurrent mode - a remove
 * cannot be made all-or-nothing across counters without a lock - so adds and removes are always
 * done one at a time: under the GIL, or the filter's mutex on a free-threaded build. */

static PyObject *ext_counting_remove(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (ext_refuse_readonly(self)) return NULL;
    if (ext_key_hash(key, self->params.seed, &h) < 0) return NULL;
    if (!ext_write_enter(self, 0)) return ext_raise_closed(self); /* closed while the key was read */
    int removed = rbf_counting_remove(self->words, self->params.units, self->params.k_or_s, h);
    ext_write_leave(self, 0);
    return PyBool_FromLong(removed);
}

/* The methods of the other classes, with the texts that mention `concurrent` replaced, and remove(). */
static const struct {
    const char *name, *doc;
} ext_counting_docs[] = {
    {"create", "create($type, path, capacity, fpr=0.01, *, seed=0)\n--\n\n"
               "A new filter kept in a file at `path` (which must not exist). Other processes can open it."},
    {"open", "open($type, path, *, readonly=False)\n--\n\n"
             "The filter kept in the file at `path`. One process may write; LockedError otherwise.\n"
             "readonly=True reads without waiting for anyone."},
    {"load", "load($type, path)\n--\n\n"
             "A new filter from a snapshot file. CorruptFilterError unless the whole file verifies."},
    {"from_bytes", "from_bytes($type, /, data)\n--\n\nRebuild a filter from to_bytes() output.\n\n"
                   "Raises CorruptFilterError if the data is damaged, truncated or not a snapshot."},
    {"add_fixed", "add_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
                  "Add many keys of `itemsize` bytes laid end to end in one buffer; returns how many were new.\n\n"
                  "domain='bytes': each item is a bytes key. domain='int': each item is a little-endian int64\n"
                  "(itemsize 8), the same key as that int."},
};

static PyMethodDef ext_counting_methods[sizeof ext_filter_methods / sizeof ext_filter_methods[0] + 1];

static void ext_counting_fill_methods(void) {
    size_t n = 0;
    for (const PyMethodDef *method = ext_filter_methods; method->ml_name != NULL; method++, n++) {
        ext_counting_methods[n] = *method;
        for (size_t i = 0; i < sizeof ext_counting_docs / sizeof ext_counting_docs[0]; i++) {
            if (strcmp(method->ml_name, ext_counting_docs[i].name) == 0) ext_counting_methods[n].ml_doc = ext_counting_docs[i].doc;
        }
    }
    ext_counting_methods[n] = (PyMethodDef){
        "remove", ext_counting_remove, METH_O,
        "remove($self, key, /)\n--\n\nTake out a key that was added.\n\n"
        "Returns False, and changes nothing, if the key is definitely not in the filter. Only remove\n"
        "keys you added: removing one that was never added (a false positive) takes counts away from\n"
        "other keys, which can then be reported absent."};
}

static PyTypeObject ext_counting_type = {
    PyVarObject_HEAD_INIT(NULL, 0).tp_name = "rodmena_bloomfilter.CountingBloomFilter",
    .tp_doc = "CountingBloomFilter(capacity, fpr=0.01, *, seed=0)\n--\n\n"
              "Counting Bloom filter: a BloomFilter whose keys can be removed again. Each position is a\n"
              "4-bit counter, so it takes four times the memory of BloomFilter at the same rate.\n"
              "A counter that reaches 15 stays there (it no longer knows how many keys share it): keys\n"
              "are never lost, but such a position is not freed by remove(). fpr: 2**-30 .. 0.5.\n\n"
              "Keys are bytes-like objects, str (hashed as UTF-8, so 'abc' and b'abc' are one key)\n"
              "and int. capacity: 1 .. 2**40. seed: 0 .. 2**64 - 1.\n\n"
              "Any number of threads may read while one adds or removes; adds and removes are done\n"
              "one at a time. There is no concurrent mode.",
    .tp_basicsize = sizeof(ext_filter),
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_new = ext_filter_new,
    .tp_dealloc = ext_filter_dealloc,
    .tp_repr = ext_filter_repr,
    .tp_methods = ext_counting_methods,
    .tp_getset = ext_filter_getset,
    .tp_as_sequence = &ext_filter_as_sequence,
};
