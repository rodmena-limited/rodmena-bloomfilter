"""Planted defects for FilterView (SPEC 17 L4-L6), in the form of tools/degenerate.py, which runs them."""

HEADER_TEST = "test_view.py::test_a_header_rewritten_after_it_was_read_changes_nothing"
ALIGNED = "test_view.py::test_a_view_answers_as_the_filter_that_wrote_the_snapshot_at_every_alignment"

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    # L5: the decoder works on the caller's bytes again, after the caller had time to change them
    "header-decoded-in-place": ("core/rbf_format.c", "rbf_header_decode_own(own, &decoded, &file_type);",
                                "rbf_header_decode_own(data, &decoded, &file_type);", 1,
                                [f"{HEADER_TEST}[classic]", f"{HEADER_TEST}[scalable]"]),
    # L6: close() gives the buffer back while a lookup of another thread may be reading it
    "view-released-at-close": ("ext/ext_view.c",
                               "    __atomic_store_n(&((ext_view *)op)->closed, 1, __ATOMIC_SEQ_CST);\n"
                               "    Py_RETURN_NONE;", "    (void)ext_view_clear(op);\n    Py_RETURN_NONE;", 1,
                               ["test_view.py::test_the_buffer_stays_exported_until_the_view_is_destroyed[classic]",
                                "test_view.py::test_the_buffer_stays_exported_until_the_view_is_destroyed[scalable]"]),
    # L5: a refused snapshot keeps the caller's buffer exported for good
    "view-keeps-a-refused-buffer": ("ext/ext_view.c", "        Py_DECREF(self); /* releases the buffer: a refused",
                                    "        /* releases the buffer: a refused", 1,
                                    ["test_view.py::test_what_from_bytes_refuses_a_view_refuses_in_the_same_words_and_"
                                     "holds_no_buffer[classic]",
                                     "test_view.py::test_damage_inside_a_stage_is_reported_as_the_scalable_class_"
                                     "reports_it"]),
    "view-closed-in-name-only": ("ext/ext_view.c", "    if (ext_view_is_closed(self)) {\n"
                                 "        ext_view_raise_closed(self);\n        return -1;\n    }\n", "", 1,
                                 ["test_view.py::test_a_closed_view_refuses_lookups_and_keeps_its_parameters[blocked]"]),
    # L4: the words of a view are read one byte further on
    "view-word-one-byte-on": ("core/rbf_view.c", "memcpy(&word, bytes + 8 * index, sizeof word);",
                              "memcpy(&word, bytes + 8 * index + 1, sizeof word);", 1,
                              [f"{ALIGNED}[3-classic]", f"{ALIGNED}[0-counting]"]),
    "view-oldest-stage-not-asked": ("core/rbf_view.c", "for (uint32_t i = v->count; i > 0; i--) {",
                                    "for (uint32_t i = v->count; i > 1; i--) {", 1,
                                    [f"{ALIGNED}[0-scalable]", f"{ALIGNED}[5-scalable-blocked]"]),
    # L4: zero-copy is only claimed - the view is given a filter's own lookups... of a block one further on
    "view-avx2-block-misplaced": ("core/rbf_probe.c", "RBF_PROBE_AT(words, 8 * rbf_mulhi(pairs[i].h1, nblocks));",
                                  "RBF_PROBE_AT(words, 8 * rbf_mulhi(pairs[i].h1 >> 1, nblocks));", 1,
                                  [f"{ALIGNED}[1-blocked]",
                                   "test_blocked.py::test_membership_equals_the_reference_model_including_false_"
                                   "positives[avx2]"]),
}
