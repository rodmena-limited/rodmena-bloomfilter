#!/usr/bin/env python3
"""Degenerate builds: prove that the test suite notices a broken filter.

Each entry below breaks the core in one specific way, builds the extension from
the broken source (in out/degenerate/, the working tree is not touched) and runs
named tests against it through the public API. Every named test must then FAIL
ON AN ASSERTION. The same tests run first against an unbroken build made the
same way, where every one of them must pass - otherwise a failure would say
nothing about the defect.

usage: degenerate.py [name ...]      (no names: all of them)
"""
import os
import pathlib
import shutil
import subprocess
import sys
import sysconfig
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import degenerate_views  # noqa: E402
import red_check  # noqa: E402

OUT = ROOT / "out" / "degenerate"
PROBE_LOOP = "for (unsigned i = 0; i < k; i++, x += step)"
BIT_TEST = "if ((RBF_PROBE_LOAD(words, pos >> 6) & (UINT64_C(1) << (pos & 63))) == 0) return 0;"
PROBE = "core/rbf_probe.c"  # the lookups of every kind: one text for filters and for views
CLASSIC_BODY = " {\n        uint64_t pos = rbf_classic_mix(x, units);\n        " + BIT_TEST
BLOCKED_C = ("730906C3", "34295163", "099F2713", "ABFAA581", "1C1D8621", "6FAF7D23", "4F6F1DC1", "A3383E13")
BLOCKED_C_LINES = "".join(f"#define RBF_BLOCKED_C{i} UINT32_C(0x{c})\n" for i, c in enumerate(BLOCKED_C))
BLOCKED_C_EQUAL = "".join(f"#define RBF_BLOCKED_C{i} UINT32_C(0x{BLOCKED_C[0]})\n" for i in range(8))
BLOCKED_ROUND_UP = "(capacity * bpk_q16 + ((UINT64_C(1) << 25) - 1)) >> 25"

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    "always-true": (PROBE, BIT_TEST, BIT_TEST.replace("return 0;", "continue;"), 1,
                    ["test_classic.py::test_membership",
                     "test_fpr.py::test_sampled_false_positives_at_capacity[7]"]),
    "always-false": (PROBE, BIT_TEST + "\n    }\n    return 1;", BIT_TEST + "\n    }\n    return 0;", 1,
                     ["test_classic.py::test_no_false_negatives_for_ten_thousand_mixed_keys",
                      "test_fpr.py::test_sampled_false_positives_at_capacity[7]"]),
    # One probe where there should be k: once in what add sets, once in what a lookup asks.
    "one-probe-set": ("core/rbf_classic.c", PROBE_LOOP, PROBE_LOOP.replace("i < k", "i < 1 && k"), 2,
                      ["test_classic.py::test_bits_equal_the_reference_model_after_every_add",
                       "test_fpr.py::test_rate_computed_from_the_bits_is_within_two_percent_of_target[10]"]),
    "one-probe-asked": (PROBE, PROBE_LOOP + CLASSIC_BODY, PROBE_LOOP.replace("i < k", "i < 1 && k") + CLASSIC_BODY, 1,
                        ["test_fpr.py::test_sampled_false_positives_at_capacity[7]"]),
    "seed-ignored": ("core/rbf_hash.c", "XXH3_128bits_withSeed(len ? data : \"\", len, seed)",
                     "XXH3_128bits_withSeed(len ? data : \"\", len, seed * 0)", 2,
                     ["test_classic.py::test_seed_changes_the_bits_and_equal_seeds_agree",
                      "test_blocked.py::test_seed_changes_the_bits_and_clear_empties_the_filter",
                      "test_snapshot.py::test_snapshot_is_byte_identical_to_the_committed_golden"]),
    "no-probe-mix": ("core/rbf_classic.c", "    x ^= x >> 32;\n    x *= RBF_PROBE_MIX;\n", "", 1,
                     ["test_fpr.py::test_small_filter_at_a_tight_rate_over_two_hundred_seeds",
                      "test_snapshot.py::test_snapshot_is_byte_identical_to_the_committed_golden"]),
    "no-domain-tags": ("core/rbf_hash.c", "h.low64 ^ rbf_tag1[domain], h.high64 ^ rbf_tag2[domain]",
                       "h.low64 ^ rbf_tag1[0] ^ (uint64_t)(domain * 0), h.high64 ^ rbf_tag2[0]", 1,
                       ["test_fpr.py::test_cross_domain_twins_collide_like_unrelated_keys[k=7-int64]",
                        "test_blocked_fpr.py::test_cross_domain_twins_collide_like_unrelated_keys[s=1-int64]",
                        "test_blocked_fpr.py::test_cross_domain_twins_collide_like_unrelated_keys[s=3-int64]",
                        "test_fpr.py::test_cross_domain_twins_collide_like_unrelated_keys[k=30-big int]"]),
    "size-without-k": ("core/rbf_params.c", " + rbf_classic_k_table[grid - RBF_GRID_MIN];\n    return (bits + 63)",
                       ";\n    return (bits + 63)", 1,
                       ["test_sizing.py::test_every_build_reports_the_golden_size[64@532]"]),
    "undersized-table": ("core/rbf_params.c", "(capacity * bpk_q16 + 65535) / 65536",
                         "(capacity * (bpk_q16 - bpk_q16 / 40) + 65535) / 65536", 1,
                         ["test_fpr.py::test_rate_computed_from_the_bits_is_within_two_percent_of_target[10]",
                          "test_sizing.py::test_every_build_reports_the_golden_size[1000000@319]"]),
    # --- M3: threads and lifetime ---
    "plain-or": ("core/rbf_classic.c", "if ((old & bit) == 0) old = rbf_word_fetch_or(&words[pos >> 6], bit);",
                 "rbf_word_store(&words[pos >> 6], old | bit);", 1,
                 ["test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[add_fixed-concurrent]",
                  "test_files.py::test_four_threads_adding_to_a_file_backed_filter_equal_one_thread[concurrent-classic]"]),
    "close-does-not-wait": ("ext/ext_filter.c", "while (__atomic_load_n(&self->in_flight, __ATOMIC_SEQ_CST) != 0) "
                            "sched_yield();", "(void)sched_yield;", 1,
                            ["test_threads.py::test_close_returns_only_after_writes_in_flight_have_finished"]),
    "never-pauses": ("ext/ext_object.c", "    if (ext_now() < p->due) return 0;\n",
                     "    if (p->due != 0) return 0;\n", 1,
                     ["test_threads.py::test_a_signal_interrupts_a_long_update_and_the_keys_before_it_stay",
                      "test_threads.py::test_a_signal_interrupts_a_long_add_fixed[concurrent]",
                      "test_threads.py::test_a_signal_interrupts_a_long_add_fixed[plain]",
                      "test_threads.py::test_other_threads_run_during_a_long_update_over_a_c_iterable",
                      "test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[update-BloomFilter]"]),
    # The defect found by the heavy gate round: a pause every few milliseconds, whatever the switch interval.
    "pace-ignores-the-switch-interval": ("ext/ext_object.c", "    double ns = 1.5e9 * seconds;\n",
                                         "    double ns = 1.5e9 * (seconds > 0 ? 0.003 : 0.003);\n", 1,
                                         ["test_pacing.py::test_a_long_update_pauses_no_sooner_than_one_and_a_half_"
                                          "switch_intervals",
                                          "test_pacing.py::test_the_pace_stays_within_half_a_millisecond_and_a_tenth_"
                                          "of_a_second"]),
    "pace-of-less-than-one-interval": ("ext/ext_object.c", "    double ns = 1.5e9 * seconds;\n",
                                       "    double ns = 0.9e9 * seconds;\n", 1,
                                       ["test_pacing.py::test_a_long_update_pauses_no_sooner_than_one_and_a_half_"
                                        "switch_intervals"]),
    "pace-counted-from-the-last-pause": ("ext/ext_object.c", "    p->due = ext_now() + p->period;\n    return rc;\n",
                                         "    p->due += p->period;\n    return rc;\n", 1,
                                         ["test_pacing.py::test_with_a_thread_waiting_every_pause_hands_the_gil_over"]),
    "pace-without-upper-limit": ("ext/ext_object.c", "#define EXT_PACE_MAX_NS INT64_C(100000000) ",
                                 "#define EXT_PACE_MAX_NS INT64_C(100000000000) ", 1,
                                 ["test_pacing.py::test_the_pace_stays_within_half_a_millisecond_and_a_tenth_of_a_second"]),
    "pace-without-lower-limit": ("ext/ext_object.c", "#define EXT_PACE_MIN_NS INT64_C(500000) ",
                                 "#define EXT_PACE_MIN_NS INT64_C(1) ", 1,
                                 ["test_pacing.py::test_the_pace_stays_within_half_a_millisecond_and_a_tenth_of_a_second"]),
    "contains-many-never-pauses": ("ext/ext_filter.c",
                                   "        if (!stop && ext_pace(&pacer, &attached) < 0) stop = 1;\n",
                                   "        if (0 && ext_pace(&pacer, &attached) < 0) stop = 1;\n", 1,
                                   ["test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[contains_many-"
                                    "BloomFilter]"]),
    "scalable-update-never-pauses": ("ext/ext_scalable.c",
                                     "        if (!stop && rc == 0 && ext_pace(&pacer, &attached) < 0) break;\n",
                                     "        if (0 && ext_pace(&pacer, &attached) < 0) break;\n", 1,
                                     ["test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[update-"
                                      "ScalableBloomFilter]"]),
    "scalable-contains-many-never-pauses": ("ext/ext_scalable.c",
                                            "        if (!stop && ext_pace(&pacer, &attached) < 0) stop = 1;\n",
                                   "        if (0 && ext_pace(&pacer, &attached) < 0) stop = 1;\n", 1,
                                            ["test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace["
                                             "contains_many-ScalableBloomFilter]"]),
    "scalable-fixed-never-pauses": ("ext/ext_scalable.c",
                                    "        if (done < fx->n && ext_pace(&pacer, &attached) < 0) return -1;\n",
                                    "        if (0 && ext_pace(&pacer, &attached) < 0) return -1;\n", 1,
                                    ["test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[add_fixed-"
                                     "ScalableBloomFilter]",
                                     "test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[count_fixed-"
                                     "ScalableBloomFilter]"]),
    "fixed-never-pauses": ("ext/ext_fixed.c", "        if (done < fx->n && ext_pace(&pacer, &ts) < 0) {",
                           "        if (0 && ext_pace(&pacer, &ts) < 0) {", 1,
                           ["test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[add_fixed-BloomFilter]",
                            "test_pacing.py::test_every_long_call_keeps_pausing_at_that_pace[count_fixed-BloomFilter]"]),
    "checksum-of-moving-bits": ("core/rbf_format.c", "rbf_checksum64(body, (size_t)p->payload_bytes)",
                                "rbf_checksum64(payload, (size_t)p->payload_bytes)", 1,
                                ["test_threads.py::test_a_snapshot_taken_while_keys_are_added_loads_and_holds_what_"
                                 "was_added"]),
    "fixed-ignores-domain": ("ext/ext_fixed.c", "fx->domain = as_int ? RBF_DOMAIN_INT : RBF_DOMAIN_BYTES;",
                             "fx->domain = RBF_DOMAIN_BYTES;", 1,
                             ["test_fixed.py::test_add_fixed_in_the_int_domain_equals_adding_ints[plain]",
                              "test_fixed.py::test_the_int_domain_is_honoured_by_the_readers"]),
    # --- M4: the Blocked filter ---
    "blocked-constants-equal": ("core/rbf_const.h", BLOCKED_C_LINES, BLOCKED_C_EQUAL, 1,
                                ["test_blocked.py::test_bits_and_answers_equal_the_reference_model[scalar-1]",
                                 "test_blocked_fpr.py::test_sampled_false_positives_at_capacity[7]",
                                 "test_blocked_fpr.py::test_sampled_false_positives_at_capacity[13]"]),
    "blocked-skips-a-sector": (PROBE, "for (unsigned j = 0; j < 8; j++) {\n        missing |= rbf_bl",
                               "for (unsigned j = 0; j < 7; j++) {\n        missing |= rbf_bl", 1,
                               # Scalar code only, so only a test that forces the scalar path can see it.
                               ["test_blocked.py::test_membership_equals_the_reference_model_including_false_"
                                "positives[scalar]"]),
    "blocked-avx2-lane-differs": ("core/rbf_blocked_avx2.c", "(int)RBF_BLOCKED_C6, (int)RBF_BLOCKED_C7);",
                                  "(int)RBF_BLOCKED_C6, (int)RBF_BLOCKED_C6);", 1,
                                  ["test_blocked.py::test_bits_and_answers_equal_the_reference_model[avx2-1]",
                                   "test_blocked.py::test_every_way_of_adding_and_of_testing_agrees[avx2-2]",
                                   "test_blocked.py::test_snapshot_is_byte_identical_to_the_committed_golden[avx2]"]),
    "blocked-undersized": ("core/rbf_blocked.c", BLOCKED_ROUND_UP,
                           BLOCKED_ROUND_UP.replace("bpk_q16 +", "(bpk_q16 - bpk_q16 / 40) +"), 1,
                           ["test_blocked.py::test_every_build_reports_the_golden_blocked_size[1000000@319]",
                            "test_blocked_fpr.py::test_rate_computed_from_the_bits_is_within_five_sigma_of_target[10]"]),
    "blocked-plain-or": ("core/rbf_blocked.c", "if ((old & mask) != mask) old = rbf_word_fetch_or(&block[j], mask);",
                         "rbf_word_store(&block[j], old | mask);", 1,
                         ["test_blocked.py::test_four_threads_adding_disjoint_keys_equal_one_thread[add_fixed-"
                          "concurrent]"]),
    "snapshot-kind-unchecked": ("ext/ext_snapshot.c", "} else if (p.kind != ext_kind_of((PyTypeObject *)cls)) {",
                                "} else if (p.kind == 0) {", 1,
                                ["test_blocked.py::test_from_bytes_restores_an_equal_filter_and_refuses_the_other_kind"]),
    # --- M5: file-backed filters ---
    "no-flock": ("core/rbf_storage.c",
                 "if (rbf_sys_flock(fd, lock == RBF_LOCK_SHARED ? (LOCK_SH | LOCK_NB) : (LOCK_EX | LOCK_NB)) == 0) "
                 "return RBF_OK;", "if (fd >= 0 || rbf_sys_flock(fd, 0) == 0) return RBF_OK;", 1,
                 ["test_files.py::test_writers_exclude_each_other_and_readers_never_wait[classic]",
                  "test_files_procs.py::test_the_lock_follows_the_writer_in_another_process[kill-classic]",
                  "test_files_procs.py::test_concurrent_writers_in_other_processes_share_and_keep_an_exclusive_"
                  "writer_out"]),
    # The mapping outlives close() and keeps the file open inside the kernel, so only an explicit unlock frees it.
    "close-keeps-lock": ("core/rbf_storage.c", "        flock(f->fd, LOCK_UN); /*", "        /*", 1,
                         ["test_files.py::test_writers_exclude_each_other_and_readers_never_wait[blocked]",
                          "test_files.py::test_close_and_destruction_release_the_descriptor_and_closed_handles_"
                          "refuse_everything[classic]"]),
    "close-keeps-descriptor": ("core/rbf_storage.c", "        close(f->fd);\n        if (f->prev != NULL)",
                               "        if (f->prev != NULL)", 1,
                               ["test_files.py::test_create_makes_a_complete_live_file[classic]",
                                "test_files.py::test_close_and_destruction_release_the_descriptor_and_closed_"
                                "handles_refuse_everything[blocked]"]),
    "fork-child-keeps-descriptor": ("core/rbf_storage.c", "        close(f->fd);\n        f->fd = -1;\n        f->base",
                                    "        f->fd = -1;\n        f->base", 1,
                                    ["test_files_procs.py::test_a_killed_writer_frees_the_lock_while_its_forked_"
                                     "child_lives[classic]",
                                     "test_files_procs.py::test_a_writer_killed_before_its_forked_child_has_run_frees_the_lock_"
                                     "within_a_second[blocked]"]),
    # A mapping inherited by a child keeps the file open there, and with it the lock.
    "mapping-inherited-by-child": ("core/rbf_storage.c",
                                   "return rbf_sys_madvise(area, f->reserved_bytes, MADV_DONTFORK);",
                                   "return area == NULL ? rbf_sys_madvise(area, 0, 0) : 0;", 1,
                                   ["test_files_procs.py::test_a_killed_writer_frees_the_lock_while_its_forked_"
                                    "child_lives[blocked]",
                                    "test_files_procs.py::test_a_writer_killed_before_its_forked_child_has_run_frees_the_lock_"
                                    "within_a_second[classic]"]),
    "flush-without-msync": ("core/rbf_storage.c", "    return rbf_sys_msync(f->base, f->file_bytes);",
                            "    return f->base == NULL ? rbf_sys_msync(f->base, 0) : 0;", 1,
                            ["test_files.py::test_flush_is_one_msync_and_reports_its_failure",
                             "test_files_procs.py::test_flush_is_an_msync_ms_sync_over_the_whole_file_as_seen_by_"
                             "strace"]),
    "live-file-marked-snapshot": ("core/rbf_storage.c", "rbf_header_encode(p, RBF_FILE_LIVE, header);",
                                  "rbf_header_encode(p, RBF_FILE_SNAPSHOT, header);", 1,
                                  ["test_files.py::test_create_makes_a_complete_live_file[blocked]"]),
    "open-ignores-the-length": ("core/rbf_storage.c",
                                "    if ((uint64_t)st.st_size != RBF_HEADER_BYTES + found.payload_bytes) goto fail;\n",
                                "", 1,
                                ["test_files.py::test_open_rejects_what_is_not_an_intact_live_file_of_the_class"
                                 "[reader-classic]"]),
    "handle-usable-after-fork": ("ext/ext_file.c", "    self->file.fork_flag = &self->closed;", "", 1,
                                 ["test_files_procs.py::test_a_forked_child_cannot_use_the_handle_and_cannot_"
                                  "disturb_the_parent[classic]"]),
    # --- M5: snapshot files ---
    "create-ignores-refused-space": ("core/rbf_storage.c", "    if (rbf_reserve(f->fd, f->file_bytes) != 0) goto fail;",
                                     "    (void)rbf_reserve(f->fd, f->file_bytes);", 1,
                                     ["test_files_procs.py::test_create_fails_cleanly_when_the_kernel_refuses_the_space",
                                      "test_files.py::test_a_failing_system_call_in_create_raises_and_leaves_nothing"
                                      "[fallocate-1-28-OSError]"]),
    # --- M6: hostile input ---
    "reserved-bytes-unchecked": ("core/rbf_format.c", "        if (in[i] != 0) return RBF_E_FIELD;\n",
                                 "        (void)in;\n", 1,
                                 ["test_hostile.py::test_a_sealed_snapshot_with_edited_fields_is_refused_or_is_the_one_encoding[classic]",
                                  "test_hostile.py::test_a_sealed_live_file_with_edited_fields_is_refused_or_is_what_"
                                  "create_writes[blocked]"]),
    "k-field-unchecked": ("core/rbf_format.c", "    if (k_or_s != want.k_or_s) return RBF_E_FIELD;\n", "", 1,
                          ["test_hostile.py::test_a_sealed_snapshot_with_edited_fields_is_refused_or_is_the_one_encoding[classic]",
                           "test_hostile.py::test_a_sealed_live_file_with_edited_fields_is_refused_or_is_what_"
                           "create_writes[blocked]"]),
    "bad-magic-read-as-checksum": ("core/rbf_format.c", "return RBF_E_MAGIC;", "return RBF_E_CHECKSUM;", 1,
                                   ["test_hostile.py::test_bytes_that_were_never_a_filter_are_corrupt_to_every_reader"
                                    "[classic]",
                                    "test_hostile.py::test_an_edited_snapshot_is_refused_for_its_reason_by_from_bytes_"
                                    "and_by_load[blocked]"]),
    "open-leaves-holes": ("core/rbf_storage.c",
                          "    if (!readonly && rbf_sys_fill_holes(f->fd, st.st_size) != 0 && errno != EOPNOTSUPP) "
                          "goto fail;\n",
                          "    if (0 && rbf_sys_fill_holes(f->fd, st.st_size) != 0) goto fail;\n", 1,
                          ["test_hostile.py::test_a_writable_open_gives_a_sparse_file_its_blocks[classic]",
                           "test_hostile.py::test_a_writable_open_gives_a_sparse_file_its_blocks[blocked]",
                           "test_hostile.py::test_a_reservation_that_fails_is_an_oserror_at_open_and_leaves_nothing"]),
    # --- M7: Counting ---
    "counting-remove-unchecked": ("core/rbf_counting.c",
                                  "    if (!rbf_counting_contains(words, units, k, h)) return 0;\n", "", 1,
                                  ["test_counting.py::test_remove_of_a_key_that_is_not_there_changes_nothing",
                                   "test_counting.py::test_counters_go_up_with_add_and_down_with_remove",
                                   "test_counting_model.py::test_counting_filter_equals_the_reference_model"]),
    "counting-wraps-at-fifteen": ("core/rbf_counting.c", "if (count < 15) rbf_word_store(", "rbf_word_store(", 1,
                                  ["test_counting.py::test_a_counter_at_fifteen_stays_at_fifteen",
                                   "test_counting.py::test_no_key_with_an_outstanding_add_is_lost_over_many_adds_and_"
                                   "legal_removes",
                                   "test_counting_model.py::test_counting_filter_equals_the_reference_model"]),
    "counting-lowers-a-saturated-counter": ("core/rbf_counting.c", "if (count >= 1 && count <= 14)",
                                            "if (count >= 1)", 1,
                                            ["test_counting.py::test_a_counter_at_fifteen_stays_at_fifteen",
                                             "test_counting.py::test_no_key_with_an_outstanding_add_is_lost_over_"
                                             "many_adds_and_legal_removes"]),
    "counting-nibbles-in-the-other-order": ("core/rbf_counting.c", "return (unsigned)(pos & 15) * 4;",
                                            "return (unsigned)(15 - (pos & 15)) * 4;", 1,
                                            ["test_counting.py::test_snapshot_is_byte_identical_to_the_committed_"
                                             "golden_and_the_decoder_reads_it",
                                             "test_counting_model.py::test_counting_filter_equals_the_reference_model"]),
    "counting-size-rounded-like-classic": ("core/rbf_counting.c", "return (counters + 15) & ~UINT64_C(15);",
                                           "return (counters + 63) & ~UINT64_C(63);", 1,
                                           ["test_counting.py::test_sizes_worked_by_hand_and_the_arguments_of_the_class",
                                            "test_counting.py::test_every_build_reports_the_size_the_generator_works_"
                                            "out[1000@213]"]),
    # --- M8: Scalable ---
    "scalable-asks-only-the-last-stage": ("core/rbf_scalable.c",
                                          "        if (rbf_stage_contains(&s->stages[i - 1], h)) return 1;\n",
                                          "        return rbf_stage_contains(&s->stages[i - 1], h);\n", 1,
                                          ["test_scalable.py::test_no_key_is_lost_through_many_stages_and_the_rate_"
                                           "holds[classic]",
                                           "test_scalable.py::test_no_key_is_lost_through_many_stages_and_the_rate_"
                                           "holds[blocked]",
                                           "test_scalable_model.py::test_scalable_filter_equals_the_reference_model"]),
    "scalable-grows-a-key-late": ("core/rbf_scalable.c", "if (last->inserted >= last->params.capacity) {",
                                  "if (last->inserted > last->params.capacity) {", 1,
                                  ["test_scalable.py::test_a_new_stage_opens_for_the_key_after_the_last_one_that_fits[classic]",
                                   "test_scalable_model.py::test_scalable_filter_equals_the_reference_model"]),
    "scalable-rate-not-tightened": ("core/rbf_scalable.c", "RBF_STAGE_GRID_STEP * i),", "RBF_STAGE_GRID_STEP * 0 * i),",
                                    1,
                                    ["test_scalable.py::test_a_new_stage_opens_for_the_key_after_the_last_one_that_fits[classic]",
                                     "test_scalable.py::test_snapshot_is_byte_identical_to_the_committed_golden_and_the_"
                                     "decoder_reads_it"]),
    "scalable-capacity-not-doubled": ("core/rbf_scalable.c", ".capacity = outer->capacity << i};",
                                      ".capacity = outer->capacity << (i * 0)};", 1,
                                      ["test_scalable.py::test_a_new_stage_opens_for_the_key_after_the_last_one_that_fits[classic]",
                                       "test_scalable_model.py::test_scalable_filter_equals_the_reference_model"]),
    "scalable-inserts-a-key-it-reports": ("core/rbf_scalable.c", "    if (rbf_scalable_contains(s, h)) return 0;\n",
                                          "", 1,
                                          ["test_scalable.py::test_a_new_stage_opens_for_the_key_after_the_last_one_that_fits[classic]",
                                           "test_scalable_model.py::test_scalable_filter_equals_the_reference_model"]),
    "scalable-counts-taken-on-trust": ("core/rbf_scalable.c",
                                       "        if (inserted > p.capacity || (i + 1 < outer->units && inserted != "
                                       "p.capacity)) return RBF_E_FIELD;\n", "", 1,
                                       ["test_scalable.py::test_stages_that_no_filter_could_have_are_refused_although_"
                                        "every_checksum_is_right"]),
    "scalable-failed-growth-not-reported": ("ext/ext_scalable.c", "            rc = -2;\n", "            rc = 0;\n", 1,
                                            ["test_scalable.py::test_no_memory_for_the_next_stage_is_a_memoryerror_"
                                             "and_changes_nothing",
                                             "test_scalable.py::test_a_filter_that_cannot_grow_any_further_raises_"
                                             "overflowerror_and_keeps_answering"]),
    # --- M9: statistics, set operations, copy and pickle ---
    "blocked-fill-counted-over-blocks": ("core/rbf_stats.c",
                                         "return p->kind == RBF_KIND_BLOCKED ? p->units * 512 : p->units;",
                                         "return p->units;", 1,
                                         ["test_stats.py::test_the_three_numbers_are_the_formulas_of_the_spec_worked_from_the_bits[0.5-blocked]"]),
    "counting-fill-counts-bits": ("core/rbf_stats.c",
                                  "return p->kind == RBF_KIND_COUNTING ? rbf_nonzero_nibbles(words, n) : "
                                  "rbf_popcount_words(words, n);",
                                  "return rbf_popcount_words(words, n) + 0 * rbf_nonzero_nibbles(words, n);", 1,
                                  ["test_stats.py::test_the_three_numbers_are_the_formulas_of_the_spec_worked_from_the_bits[0.5-counting]"]),
    "estimate-of-a-full-filter-unclamped": ("core/rbf_stats.c",
                                            "double x = occupied >= rbf_filter_positions(p) ? m - 1 : "
                                            "(double)occupied;",
                                            "double x = (double)occupied;", 1,
                                            ["test_stats.py::test_a_filter_with_every_position_taken_says_at_least"
                                             "[classic]"]),
    "union-is-an-intersection": ("ext/ext_stats.c", "static PyObject *ext_filter_or(PyObject *left, PyObject *right) "
                                 "{ return ext_setop(left, right, 0); }",
                                 "static PyObject *ext_filter_or(PyObject *left, PyObject *right) "
                                 "{ return ext_setop(left, right, 1); }", 1,
                                 ["test_setops.py::test_union_is_the_filter_of_both_key_sets_and_intersection_is_the_"
                                  "and_of_the_bits[classic]"]),
    "in-place-returns-a-copy": ("ext/ext_stats.c", "    Py_INCREF(left);\n    return left;\n",
                                "    return ext_setop(left, right, intersect);\n", 1,
                                ["test_setops.py::test_in_place_operations_change_the_target_and_return_it[blocked]"]),
    "set-operation-ignores-the-seed": ("ext/ext_stats.c", " || a->params.seed != b->params.seed) {", ") {", 1,
                                       ["test_setops.py::test_filters_that_cannot_be_combined_are_refused_and_nothing_"
                                        "changes[classic]"]),
    "in-place-on-a-concurrent-filter": ("ext/ext_stats.c", "    if (self->concurrent) { /* other writers may be in the "
                                        "middle of a key */\n        return ext_raise(",
                                        "    if (0) {\n        return ext_raise(", 1,
                                        ["test_setops.py::test_filters_that_cannot_be_combined_are_refused_and_nothing_"
                                         "changes[blocked]"]),
    "pickle-drops-the-mode": ("ext/ext_stats.c",
                              "    PyObject *out = ext_reduce_value(op, snapshot, self->concurrent);",
                              "    PyObject *out = ext_reduce_value(op, snapshot, 0);", 1,
                              ["test_copy_pickle.py::test_copy_and_pickle_keep_the_concurrent_mode[classic]"]),
    "copy-drops-the-mode": ("ext/ext_stats.c",
                            "ext_filter_alloc(Py_TYPE(op), &self->params, self->concurrent);",
                            "ext_filter_alloc(Py_TYPE(op), &self->params, 0);", 1,
                            ["test_copy_pickle.py::test_copy_and_pickle_keep_the_concurrent_mode[blocked]"]),
    "scalable-rate-is-the-last-stage's": ("core/rbf_stats.c",
                                          "none *= 1.0 - rbf_filter_estimated_fpr(",
                                          "none = 1.0 - rbf_filter_estimated_fpr(", 1,
                                          ["test_stats.py::test_a_scalable_filter_counts_its_keys_and_combines_the_rates_"
                                           "of_its_stages[classic]"]),
    "readonly-open-waits-for-a-fifo": ("core/rbf_storage.c", "(O_RDONLY | O_CLOEXEC | O_NONBLOCK)",
                                       "(O_RDONLY | O_CLOEXEC)", 1,
                                       ["test_files_procs.py::test_a_fifo_at_the_path_is_refused_and_nobody_waits_for_its_"
                                        "writer"]),
    "save-leaves-temp-file": ("core/rbf_snapfile.c", "    if (made) unlink(temp);\n", "    if (made) (void)temp;\n", 1,
                              ["test_savefile.py::test_a_failing_system_call_in_save_leaves_the_old_snapshot_or_the_"
                               "new_one_whole[write-2-28-OSError-False]"]),
    "save-sums-the-live-bits": ("core/rbf_snapfile.c",
                                "        rbf_checksum_update(&sum, block, n);\n        if (rbf_sys_pw",
                                "        rbf_checksum_update(&sum, (const uint8_t *)words + done, n);\n"
                                "        if (rbf_sys_pw", 1,
                                ["test_savefile.py::test_a_snapshot_saved_while_keys_are_added_loads_and_holds_what_"
                                 "was_added_before[classic]"]),
    "save-skips-fsync": ("core/rbf_snapfile.c", "    if (rbf_sys_fsync(fd) != 0) goto out; /*", "    /*", 1,
                         ["test_savefile.py::test_a_failing_system_call_in_save_leaves_the_old_snapshot_or_the_new_"
                          "one_whole[fsync-2-5-OSError-True]"]),
    "save-replaces-own-file": ("core/rbf_snapfile.c", "if (rbf_same_file(&at_path, &mine)) return RBF_E_OWNFILE;",
                               "if (rbf_same_file(&at_path, &mine)) errno = 0;", 1,
                               ["test_savefile.py::test_a_file_backed_filter_saves_anywhere_but_onto_its_own_file"
                                "[classic]"]),
    "load-skips-payload-check": ("core/rbf_snapfile.c", "rbf_checksum_end(&sum) ? RBF_OK : RBF_E_PAYLOAD;",
                                 "rbf_checksum_end(&sum) ? RBF_OK : RBF_OK;", 1,
                                 ["test_savefile.py::test_load_rejects_what_from_bytes_rejects_and_live_files[blocked]"]),
}
# Only on a free-threaded interpreter (run this tool with one): there the GIL keeps nobody apart.
FREE_THREADED_ONLY = {
    "no-mutex": ("ext/ext_object.c", "#include <sched.h>\n",
                 "#include <sched.h>\n#undef PyMutex_Lock\n#undef PyMutex_Unlock\n"
                 "#define PyMutex_Lock(m) ((void)(m))\n#define PyMutex_Unlock(m) ((void)(m))\n", 1,
                 ["test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[update-plain]",
                  "test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[add_fixed-plain]"]),
    "no-mutex-scalable": ("ext/ext_object.c", "#include <sched.h>\n",
                          "#include <sched.h>\n#undef PyMutex_Lock\n#undef PyMutex_Unlock\n"
                          "#define PyMutex_Lock(m) ((void)(m))\n#define PyMutex_Unlock(m) ((void)(m))\n", 1,
                          ["test_scalable.py::test_four_threads_adding_disjoint_keys_lose_none_and_count_them_all"]),
    "no-mutex-counting": ("ext/ext_object.c", "#include <sched.h>\n",
                          "#include <sched.h>\n#undef PyMutex_Lock\n#undef PyMutex_Unlock\n"
                          "#define PyMutex_Lock(m) ((void)(m))\n#define PyMutex_Unlock(m) ((void)(m))\n", 1,
                          ["test_counting.py::test_four_threads_adding_disjoint_keys_leave_what_one_thread_leaves",
                           "test_counting.py::test_four_threads_adding_and_removing_their_own_keys_leave_an_empty_"
                           "filter"]),
}
DEGENERATES.update(degenerate_views.DEGENERATES)
if sysconfig.get_config_var("Py_GIL_DISABLED"):
    DEGENERATES.update(FREE_THREADED_ONLY)


def build(name, patch):
    """Build the extension with `patch` applied; returns the directory to put on PYTHONPATH."""
    base = OUT / name
    if base.exists():
        shutil.rmtree(base)
    overlay = base / "overlay"
    if patch is not None:
        rel, old, new, occurrences = patch
        text = (ROOT / "src" / "c" / rel).read_text()
        if text.count(old) != occurrences:
            raise SystemExit(f"{name}: expected {occurrences} occurrence(s) of the text to break in {rel}, "
                             f"found {text.count(old)} - the source changed, update this tool")
        (overlay / rel).parent.mkdir(parents=True)
        (overlay / rel).write_text(text.replace(old, new))
    overlay.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, RBF_BUILD="dev", RBF_OVERLAY=str(overlay))
    command = [sys.executable, "setup.py", "-q", "build_ext", "--force", "--build-lib", str(base / "lib"),
               "--build-temp", str(base / "tmp")]
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"{name}: build failed\n{done.stderr[-2000:]}")
    for source in (ROOT / "src" / "rodmena_bloomfilter").glob("*.py"):
        shutil.copy(source, base / "lib" / "rodmena_bloomfilter" / source.name)
    return base / "lib"


def test_id(classname, name):
    """junit's ("tests.test_x", "test_y[z]") as this tool writes tests: "test_x.py::test_y[z]"."""
    return f"{classname.rsplit('.', 1)[-1]}.py::{name}"


def run_tests(name, lib, tests):
    """Run the named tests against a build.

    Returns (passed, failed by assertion, everything else) as sets of "file.py::name". A test
    counts as passed only if the report says it ran and passed: a test that was not
    collected, was skipped or crashed lands in the third set. The file is part of the
    identity: test_threads.py and test_blocked.py hold tests of the same name.
    """
    xml = OUT / name / "junit.xml"
    env = dict(os.environ, PYTHONPATH=str(lib), RBF_SLOW="1")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               f"--basetemp={OUT / name / 'tmp-pytest'}", f"--junitxml={xml}", *[f"tests/{t}" for t in tests]]
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    wanted = set(tests)
    if not xml.exists():
        raise SystemExit(f"{name}: pytest produced no report\n{done.stdout[-1500:]}")
    text = xml.read_text()
    clean = {test_id(case.get("classname"), case.get("name")) for case in ET.fromstring(text).iter("testcase")
             if len(case) == 0}
    red = {test_id(*test.split("::", 1)) for test, _ in red_check.classify_junit(text)[0]}
    passed, failed = wanted & clean, wanted & red
    return passed, failed, wanted - passed - failed


def main(argv):
    names = argv[1:] or list(DEGENERATES)
    unknown = [n for n in names if n not in DEGENERATES]
    if unknown:
        raise SystemExit(f"unknown degenerate build(s): {unknown}; known: {list(DEGENERATES)}")
    wanted = sorted({t for n in names for t in DEGENERATES[n][4]})
    passed, failed, other = run_tests("control", build("control", None), wanted)
    if passed != set(wanted):
        print(f"degenerate: CONTROL FAILED - on an unbroken build {sorted(failed)} failed "
              f"and {sorted(other)} did not run to a verdict")
        return 1
    print(f"degenerate: control build passes all {len(wanted)} tests used below")
    bad = 0
    for name in names:
        rel, old, new, occurrences, tests = DEGENERATES[name]
        passed, failed, other = run_tests(name, build(name, (rel, old, new, occurrences)), tests)
        ok = failed == set(tests)
        bad += not ok
        print(f"{'DETECTED' if ok else 'MISSED  '} {name}: {len(failed)}/{len(tests)} named tests failed by assertion"
              + (f"; still passing: {sorted(passed)}" if passed else "")
              + (f"; no verdict (not collected, skipped or crashed): {sorted(other)}" if other else ""))
    print(f"degenerate: {len(names) - bad}/{len(names)} broken builds detected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
