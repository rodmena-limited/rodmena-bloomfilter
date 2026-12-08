"""Planted defects for what the lake kernel's contract asks to be shown: no call that leaves the
process (SPEC 17 L14), the canonical hash bytes (L3) and the differential test (L17). In the form
of tools/degenerate.py, which runs them."""

PURE = "test_purity.py::test_the_in_memory_api_of_every_class_makes_no_call_that_leaves_the_process"
GOLDEN = "test_canonical.py::test_the_bytes_of_a_type_give_the_fixtures_snapshot_through_every_way_in"
WIDENED = "test_canonical.py::test_a_filter_built_for_a_four_byte_column_answers_once_the_column_is_eight_bytes_wide"
MODEL = "test_differential.py::test_twelve_thousand_random_cases_agree_with_the_model_and_are_counted"

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    # L14: a call of the in-memory API that looks at the file system
    "copy-looks-at-the-file-system": (
        "ext/ext_stats.c", "    ext_copy_payload(self, (uint8_t *)out->words);",
        "    (void)access(\"/rbf-planted\", F_OK);\n    ext_copy_payload(self, (uint8_t *)out->words);", 1, [PURE]),
    # L3: the 8 bytes of a column value taken for an integer key, which is hashed in a domain of its own
    "eight-byte-items-hashed-as-integers": (
        "ext/ext_fixed.c", "fx->domain = as_int ? RBF_DOMAIN_INT : RBF_DOMAIN_BYTES;",
        "fx->domain = as_int || itemsize == 8 ? RBF_DOMAIN_INT : RBF_DOMAIN_BYTES;", 1,
        [f"{GOLDEN}[INT32-classic]", f"{GOLDEN}[FLOAT64-blocked]", f"{WIDENED}[UINT32-classic]", MODEL]),
    # L3, L17: every item of one byte hashed as the first one of its buffer
    "one-byte-items-all-hashed-as-the-first": (
        "core/rbf_hash.c", "out[i] = rbf_hash_key_here(data + i * itemsize, itemsize, seed, domain);",
        "out[i] = rbf_hash_key_here(data + (itemsize == 1 ? 0 : i * itemsize), itemsize, seed, domain);", 1,
        [f"{GOLDEN}[BOOL-classic]", f"{GOLDEN}[BOOL-blocked]", MODEL]),
    # L3, L17: an empty key in a column hashed under another seed
    "empty-key-of-a-column-hashed-apart": (
        "core/rbf_var.c", "out[i] = rbf_hash_key(v->data + begin, (size_t)(end - begin), seed, RBF_DOMAIN_BYTES);",
        "out[i] = rbf_hash_key(v->data + begin, (size_t)(end - begin), seed + (end == begin), RBF_DOMAIN_BYTES);", 1,
        [f"{GOLDEN}[STRING-classic]", f"{GOLDEN}[BINARY-blocked]", MODEL]),
    # L17: the last probe of a Classic filter with 20 or more left out, which only the wide rates have
    "classic-last-probe-of-many-left-out": (
        "core/rbf_classic.c", "    for (unsigned i = 0; i < k; i++, x += step) {",
        "    for (unsigned i = 0; i < (k >= 20 ? k - 1 : k); i++, x += step) {", 2, [MODEL]),
}
