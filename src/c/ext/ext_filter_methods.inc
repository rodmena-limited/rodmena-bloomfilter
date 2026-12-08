/* The methods the three filter classes share: BloomFilter, BlockedBloomFilter and
 * CountingBloomFilter. ext_module.c includes this once per table, with the five texts that
 * mention `concurrent` defined as EXT_DOC_* for the class in question. A table written out at
 * compile time is read-only data; one filled in when the module loads would be a global. */
    {"add", ext_filter_add, METH_O,
     "add($self, key, /)\n--\n\nAdd a key (bytes-like, str or int).\n\n"
     "Returns True if the key was definitely not in the filter before, False if it may have been."},
    {"update", ext_filter_update, METH_O,
     "update($self, keys, /)\n--\n\nAdd every key of an iterable.\n\n"
     "Returns how many were definitely new. If a key raises, the keys before it have been added."},
    {"contains_many", ext_filter_contains_many, METH_O,
     "contains_many($self, keys, /)\n--\n\nTest every key of an iterable; returns a list of bool, one per key."},
    {"clear", ext_filter_clear, METH_NOARGS, "clear($self, /)\n--\n\nRemove every key."},
    {"to_bytes", ext_filter_to_bytes, METH_NOARGS,
     "to_bytes($self, /)\n--\n\nA checksummed snapshot of the filter: header, bits, checksum.\n\n"
     "The checksums detect damage; they are not a signature. Load only snapshots you trust."},
    {"close", ext_filter_close, METH_NOARGS,
     "close($self, /)\n--\n\nStop using the filter: every later call raises ValueError.\n\n"
     "Returns once no write is in flight. The parameters stay readable; closing twice is harmless."},
    {"add_fixed", (PyCFunction)(void (*)(void))ext_filter_add_fixed, METH_VARARGS | METH_KEYWORDS,
     EXT_DOC_ADD_FIXED},
    {"contains_fixed", (PyCFunction)(void (*)(void))ext_filter_contains_fixed, METH_VARARGS | METH_KEYWORDS,
     "contains_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "Test many fixed-size keys; returns bytes, one per key: 1 if it may be present, 0 if it is not."},
    {"count_fixed", (PyCFunction)(void (*)(void))ext_filter_count_fixed, METH_VARARGS | METH_KEYWORDS,
     "count_fixed($self, /, data, itemsize, *, domain='bytes')\n--\n\n"
     "How many of the fixed-size keys may be present."},
    {"add_var", (PyCFunction)(void (*)(void))ext_filter_add_var, METH_VARARGS | METH_KEYWORDS, EXT_DOC_ADD_VAR},
    {"contains_var", (PyCFunction)(void (*)(void))ext_filter_contains_var, METH_VARARGS | METH_KEYWORDS,
     EXT_DOC_CONTAINS_VAR},
    {"count_var", (PyCFunction)(void (*)(void))ext_filter_count_var, METH_VARARGS | METH_KEYWORDS, EXT_DOC_COUNT_VAR},
    {"create", (PyCFunction)(void (*)(void))ext_filter_create, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     EXT_DOC_CREATE},
    {"open", (PyCFunction)(void (*)(void))ext_filter_open, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     EXT_DOC_OPEN},
    {"save", ext_filter_save, METH_O,
     "save($self, path, /)\n--\n\n"
     "Write a snapshot to `path`. A file already there is replaced in one step: the path holds\n"
     "the old content or the whole snapshot, never a part."},
    {"load", (PyCFunction)(void (*)(void))ext_filter_load, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     EXT_DOC_LOAD},
    {"flush", ext_filter_flush, METH_NOARGS,
     "flush($self, /)\n--\n\nWrite a file-backed filter through to its file. Does nothing for any other filter."},
    {"from_bytes", (PyCFunction)(void (*)(void))ext_filter_from_bytes, METH_VARARGS | METH_KEYWORDS | METH_CLASS,
     EXT_DOC_FROM_BYTES},
    {"estimate_count", ext_filter_estimate_count, METH_NOARGS,
     "estimate_count($self, /)\n--\n\nAbout how many distinct keys were added, worked out from how full the filter is."},
    {"estimated_fpr", ext_filter_estimated_fpr, METH_NOARGS,
     "estimated_fpr($self, /)\n--\n\nThe false-positive rate the filter has now, worked out from its bits."},
    {"copy", ext_filter_copy, METH_NOARGS,
     "copy($self, /)\n--\n\nA new filter in memory with the same bits and mode, whatever this one lives in."},
    {"__copy__", ext_filter_copy, METH_NOARGS, "__copy__($self, /)\n--\n\nSame as copy()."},
    {"__deepcopy__", ext_filter_copy, METH_O, "__deepcopy__($self, memo, /)\n--\n\nSame as copy()."},
    {"__reduce__", ext_filter_reduce, METH_NOARGS,
     "__reduce__($self, /)\n--\n\nFor pickle: a filter in memory travels as its snapshot. A file-backed one raises TypeError."},
