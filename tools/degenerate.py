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
import red_check  # noqa: E402

OUT = ROOT / "out" / "degenerate"
PROBE_LOOP = "for (unsigned i = 0; i < k; i++, x += step)"
BIT_TEST = "if ((words[pos >> 6] & (UINT64_C(1) << (pos & 63))) == 0) return 0;"

# name: (file under src/c, text to replace, replacement, occurrences, tests that must fail)
DEGENERATES = {
    "always-true": ("core/rbf_classic.c", BIT_TEST, BIT_TEST.replace("return 0;", "continue;"), 1,
                    ["test_classic.py::test_membership",
                     "test_fpr.py::test_sampled_false_positives_at_capacity[7]"]),
    "always-false": ("core/rbf_classic.c", BIT_TEST + "\n    }\n    return 1;", BIT_TEST + "\n    }\n    return 0;", 1,
                     ["test_classic.py::test_no_false_negatives_for_ten_thousand_mixed_keys",
                      "test_fpr.py::test_sampled_false_positives_at_capacity[7]"]),
    "one-probe": ("core/rbf_classic.c", PROBE_LOOP, PROBE_LOOP.replace("i < k", "i < 1 && k"), 2,
                  ["test_classic.py::test_bits_equal_the_reference_model_after_every_add",
                   "test_fpr.py::test_rate_computed_from_the_bits_is_within_two_percent_of_target[10]",
                   "test_fpr.py::test_sampled_false_positives_at_capacity[7]"]),
    "seed-ignored": ("core/rbf_hash.c", "XXH3_128bits_withSeed(len ? data : \"\", len, seed)",
                     "XXH3_128bits_withSeed(len ? data : \"\", len, seed * 0)", 2,
                     ["test_classic.py::test_seed_changes_the_bits_and_equal_seeds_agree",
                      "test_snapshot.py::test_snapshot_is_byte_identical_to_the_committed_golden"]),
    "no-probe-mix": ("core/rbf_classic.c", "    x ^= x >> 32;\n    x *= RBF_PROBE_MIX;\n", "", 1,
                     ["test_fpr.py::test_small_filter_at_a_tight_rate_over_two_hundred_seeds",
                      "test_snapshot.py::test_snapshot_is_byte_identical_to_the_committed_golden"]),
    "no-domain-tags": ("core/rbf_hash.c", "h.low64 ^ rbf_tag1[domain], h.high64 ^ rbf_tag2[domain]",
                       "h.low64 ^ rbf_tag1[0] ^ (uint64_t)(domain * 0), h.high64 ^ rbf_tag2[0]", 1,
                       ["test_fpr.py::test_cross_domain_twins_collide_like_unrelated_keys[k=7-int64]",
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
                 ["test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[add_fixed-concurrent]"]),
    "close-does-not-wait": ("ext/ext_filter.c", "while (__atomic_load_n(&self->in_flight, __ATOMIC_SEQ_CST) != 0) "
                            "sched_yield();", "(void)sched_yield;", 1,
                            ["test_threads.py::test_close_returns_only_after_writes_in_flight_have_finished"]),
    "never-pauses": ("ext/ext_object.c", "#define EXT_PAUSE_CHUNKS 256 ", "#define EXT_PAUSE_CHUNKS 0x40000000 ", 1,
                     ["test_threads.py::test_a_signal_interrupts_a_long_update_and_the_keys_before_it_stay",
                      "test_threads.py::test_a_signal_interrupts_a_long_add_fixed[concurrent]",
                      "test_threads.py::test_a_signal_interrupts_a_long_add_fixed[plain]",
                      "test_threads.py::test_other_threads_run_during_a_long_update_over_a_c_iterable"]),
    "checksum-of-moving-bits": ("core/rbf_format.c", "rbf_checksum64(body, (size_t)p->payload_bytes)",
                                "rbf_checksum64(payload, (size_t)p->payload_bytes)", 1,
                                ["test_threads.py::test_a_snapshot_taken_while_keys_are_added_loads_and_holds_what_"
                                 "was_added"]),
    "fixed-ignores-domain": ("ext/ext_fixed.c", "fx->domain = as_int ? RBF_DOMAIN_INT : RBF_DOMAIN_BYTES;",
                             "fx->domain = RBF_DOMAIN_BYTES;", 1,
                             ["test_fixed.py::test_add_fixed_in_the_int_domain_equals_adding_ints[plain]",
                              "test_fixed.py::test_the_int_domain_is_honoured_by_the_readers"]),
}
# Only on a free-threaded interpreter (run this tool with one): there the GIL keeps nobody apart.
FREE_THREADED_ONLY = {
    "no-mutex": ("ext/ext_object.c", "#include <sched.h>\n",
                 "#include <sched.h>\n#undef PyMutex_Lock\n#undef PyMutex_Unlock\n"
                 "#define PyMutex_Lock(m) ((void)(m))\n#define PyMutex_Unlock(m) ((void)(m))\n", 1,
                 ["test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[update-plain]",
                  "test_threads.py::test_four_threads_adding_disjoint_keys_equal_one_thread[add_fixed-plain]"]),
}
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


def run_tests(name, lib, tests):
    """Run the named tests against a build.

    Returns (passed, failed by assertion, everything else) as sets of test names. A test
    counts as passed only if the report says it ran and passed: a test that was not
    collected, was skipped or crashed lands in the third set.
    """
    xml = OUT / name / "junit.xml"
    env = dict(os.environ, PYTHONPATH=str(lib), RBF_SLOW="1")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               f"--basetemp={OUT / name / 'tmp-pytest'}", f"--junitxml={xml}", *[f"tests/{t}" for t in tests]]
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    wanted = {t.split("::")[-1] for t in tests}
    if not xml.exists():
        raise SystemExit(f"{name}: pytest produced no report\n{done.stdout[-1500:]}")
    text = xml.read_text()
    clean = {case.get("name") for case in ET.fromstring(text).iter("testcase") if len(case) == 0}
    red = {test.split("::")[-1] for test, _ in red_check.classify_junit(text)[0]}
    passed, failed = wanted & clean, wanted & red
    return passed, failed, wanted - passed - failed


def main(argv):
    names = argv[1:] or list(DEGENERATES)
    unknown = [n for n in names if n not in DEGENERATES]
    if unknown:
        raise SystemExit(f"unknown degenerate build(s): {unknown}; known: {list(DEGENERATES)}")
    wanted = sorted({t for n in names for t in DEGENERATES[n][4]})
    passed, failed, other = run_tests("control", build("control", None), wanted)
    if len(passed) != len(wanted):
        print(f"degenerate: CONTROL FAILED - on an unbroken build {sorted(failed)} failed "
              f"and {sorted(other)} did not run to a verdict")
        return 1
    print(f"degenerate: control build passes all {len(wanted)} tests used below")
    bad = 0
    for name in names:
        rel, old, new, occurrences, tests = DEGENERATES[name]
        passed, failed, other = run_tests(name, build(name, (rel, old, new, occurrences)), tests)
        ok = len(failed) == len(tests)
        bad += not ok
        print(f"{'DETECTED' if ok else 'MISSED  '} {name}: {len(failed)}/{len(tests)} named tests failed by assertion"
              + (f"; still passing: {sorted(passed)}" if passed else "")
              + (f"; no verdict (not collected, skipped or crashed): {sorted(other)}" if other else ""))
    print(f"degenerate: {len(names) - bad}/{len(names)} broken builds detected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
