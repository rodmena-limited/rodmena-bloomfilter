/* rodmena_bloomfilter.CountingBloomFilter: the filter object of ext_object.c with 4-bit counters
 * behind it, and remove(). Included by ext_filter.c. Counting has no concurrent mode - a remove
 * cannot be made all-or-nothing across counters without a lock - so adds and removes are always
 * done one at a time: under the filter's mutex, or before CPython 3.13 under the GIL (ext_gate.c). */

static PyObject *ext_counting_remove(PyObject *op, PyObject *key) {
    ext_filter *self = (ext_filter *)op;
    rbf_pair h;
    if (ext_is_closed(self)) return ext_raise_closed(self);
    if (ext_refuse_readonly(self)) return NULL;
    if (ext_key_hash(Py_TYPE(op), key, self->params.seed, &h) < 0) return NULL;
    ext_entry entry = ext_write_enter(self, EXT_MAY_GO);
    if (!entry.how) return ext_raise_closed(self); /* closed while the key was read */
    int removed = rbf_counting_remove(self->words, self->params.units, self->params.k_or_s, h);
    ext_write_leave(self, entry);
    return PyBool_FromLong(removed);
}
