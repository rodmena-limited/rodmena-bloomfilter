"""Planted defects for add_var / contains_var / count_var (SPEC 17 L15), in the form of
tools/degenerate.py, which runs them."""

VAR, EXT = "core/rbf_var.c", "ext/ext_var.c"
ADDS = "test_var.py::test_add_var_leaves_the_bytes_and_returns_the_count_update_does"
ASKS = "test_var.py::test_contains_var_and_count_var_answer_as_contains_many"
REFUSED = "test_var.py::test_offsets_that_do_not_describe_keys_inside_the_data_are_refused_and_nothing_is_added"
LATE = "test_var.py::test_a_bad_offset_after_three_thousand_good_ones_still_adds_nothing"
FREE = "test_var.py::test_both_buffers_are_free_again_after_a_call_and_after_a_refusal"
DETACH = ("test_var.py::test_more_than_4096_bytes_of_offsets_and_keys_are_worked_through_with_the_thread_state_"
          "released")

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    "var-last-key-left-out": (VAR, "    v->n = count - 1;", "    v->n = count > 1 ? count - 2 : 0;", 1,
                              [f"{ADDS}[4-classic]", f"{ASKS}[8-scalable]"]),
    "var-first-offset-taken-for-zero": (
        VAR, "    uint64_t begin = rbf_var_load(v->offsets, v->width, first);",
        "    uint64_t begin = first == 0 ? 0 : rbf_var_load(v->offsets, v->width, first);", 1,
        ["test_var.py::test_the_first_offset_need_not_be_zero_and_the_last_need_not_be_the_end"]),
    # Checks left to the hashing, which refuses a bad offset only when it comes to it: with other
    # words, and after the keys before it have gone in.
    "var-order-left-to-the-hashing": (VAR, "        if (here < before) return rbf_var_refuse(v, RBF_VAR_ORDER, i);\n",
                                      "", 1, [f"{REFUSED}[decreasing-4-classic]", f"{LATE}[blocked]"]),
    "var-range-left-to-the-hashing": (VAR, "        if (here > data_len) return rbf_var_refuse(v, RBF_VAR_RANGE, i);\n",
                                      "", 1, [f"{REFUSED}[past the end-8-counting]", f"{LATE}[scalable]"]),
    "var-only-the-first-chunk-checked": (VAR, "    for (size_t i = 1; i < count; i++) {\n        uint64_t here",
                                         "    for (size_t i = 1; i < count && i < 256; i++) {\n        uint64_t here",
                                         1, [f"{LATE}[classic]", f"{LATE}[classic-concurrent]"]),
    "var-eight-byte-offsets-read-as-four": (
        VAR, "    memcpy(&wide, offsets + 8 * i, 8);", "    wide = 0;\n    memcpy(&wide, offsets + 8 * i, 4);", 1,
        ["test_var.py::test_a_width_of_eight_reads_eight_bytes_and_other_widths_are_refused"]),
    "var-ragged-offsets-taken": (
        VAR, "    if (offsets_len % width != 0) return rbf_var_refuse(v, RBF_VAR_LENGTH, 0);\n", "", 1,
        [f"{REFUSED}[not whole-4-classic]", f"{REFUSED}[not whole-8-scalable]"]),
    # The caller's buffers stay exported: a bytearray can no longer be resized
    "var-offsets-kept-after-the-call": (
        "ext/ext_fixed.c", "    if (fx->var.width != 0) PyBuffer_Release(&fx->offsets);\n", "", 1, [FREE]),
    "var-buffers-kept-after-a-refusal": (
        EXT, "        fx->var.width = (unsigned)width; /* rbf_var_open left it 0: both buffers are to be released */\n"
        "        ext_fixed_release(fx);\n", "", 1, [FREE]),
    "var-data-kept-when-the-width-is-refused": (
        EXT, "    if (width != 4 && width != 8) return ext_fixed_value_error(type, \"offset_width must be 4 or 8\");\n",
        "", 1, ["test_var.py::test_a_width_of_eight_reads_eight_bytes_and_other_widths_are_refused"]),
    # SPEC 17 L10 for these calls: what counts is offsets and keys together, and the check of the offsets too
    "var-detach-counts-the-keys-only": (
        "ext/ext_fixed.c", "    return (size_t)fx->view.len + (fx->var.width != 0 ? (size_t)fx->offsets.len : 0);",
        "    return (size_t)fx->view.len;", 1, [f"{DETACH}[classic]", f"{DETACH}[scalable]"]),
    "var-offsets-checked-attached": (EXT, "ext_detach_if((size_t)fx->offsets.len > EXT_DETACH_BYTES);",
                                     "ext_detach_if(0);", 1, [f"{DETACH}[blocked]", f"{DETACH}[counting]"]),
}
