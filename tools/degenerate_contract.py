"""Planted defects for what the lake kernel's contract asks to be shown: no call that leaves the
process (SPEC 17 L14). In the form of tools/degenerate.py, which runs them."""

PURE = "test_purity.py::test_the_in_memory_api_of_every_class_makes_no_call_that_leaves_the_process"

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    # L14: a call of the in-memory API that looks at the file system
    "copy-looks-at-the-file-system": (
        "ext/ext_stats.c", "    ext_copy_payload(self, (uint8_t *)out->words);",
        "    (void)access(\"/rbf-planted\", F_OK);\n    ext_copy_payload(self, (uint8_t *)out->words);", 1, [PURE]),
}
