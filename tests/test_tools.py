"""Self-tests for the gate tools. Each plants a defect the tool must report (Q3, Q5, method)."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import assert_density  # noqa: E402
import check_lines  # noqa: E402
import red_check  # noqa: E402


def make_tree(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


def test_line_cap_reports_only_the_oversized_hand_written_file(tmp_path):
    root = make_tree(tmp_path, {
        "src/c/core/ok.c": "x\n" * 500,
        "src/c/core/big.c": "x\n" * 501,
        "src/c/vendor/xxhash.h": "x\n" * 9000,
        "src/c/gen/tables.h": "x\n" * 9000,
        "tests/fixtures/vectors.py": "x\n" * 9000,
        "tools/long.py": "x\n" * 700,
    })
    assert check_lines.offenders(root) == [("src/c/core/big.c", 501), ("tools/long.py", 700)]


def test_line_cap_exit_status_is_nonzero_only_with_an_offender(tmp_path):
    clean = make_tree(tmp_path / "a", {"src/a.py": "x\n" * 10})
    dirty = make_tree(tmp_path / "b", {"src/a.py": "x\n" * 501})
    assert check_lines.main(["", str(clean)]) == 0
    assert check_lines.main(["", str(dirty)]) == 1


def test_this_repository_is_within_the_line_cap():
    assert check_lines.offenders(ROOT) == []


PY_TESTS = '''
import pytest
def test_two_real():
    assert 1 + 1 == 2
    with pytest.raises(ValueError):
        int("x")
def test_vacuous():
    assert True
    assert 1
def test_nothing():
    pass
def helper():
    assert 3 == 3
'''


def test_density_counts_value_assertions_and_ignores_vacuous_ones():
    assert assert_density.python_counts(PY_TESTS) == {
        "test_two_real": 2, "test_vacuous": 0, "test_nothing": 0,
    }


C_TESTS = '''
TEST(real_checks) { CHECK(p != NULL); CHECK_EQ(a, 3); }
TEST(vacuous) { CHECK(1); CHECK( true ); }
TEST(mixed) { CHECK(1); CHECK_EQ(x, y); }
'''


def test_density_counts_c_checks_and_ignores_vacuous_ones():
    assert assert_density.c_counts(C_TESTS) == {"real_checks": 2, "vacuous": 0, "mixed": 1}


def test_density_gate_fails_a_suite_of_empty_tests(tmp_path):
    weak = make_tree(tmp_path / "weak", {"tests/test_a.py": "def test_a():\n    pass\n"})
    strong = make_tree(tmp_path / "strong", {"tests/test_a.py": "def test_a():\n    assert 2 > 1\n"})
    assert assert_density.main(["", str(weak)]) == 1
    assert assert_density.main(["", str(strong)]) == 0


def test_this_repository_meets_the_density_threshold():
    counts = assert_density.collect(ROOT)
    assert [k for k, n in counts.items() if n == 0] == []
    assert assert_density.density(counts) >= assert_density.THRESHOLD


JUNIT = '''<testsuites><testsuite>
<testcase classname="t" name="by_assert"><failure message="assert 0 == 1">x</failure></testcase>
<testcase classname="t" name="by_assertion_error"><failure message="AssertionError: assert 'a' == 'b'">x</failure></testcase>
<testcase classname="t" name="by_keyerror"><failure message="KeyError: 'testing'">x</failure></testcase>
<testcase classname="t" name="by_import"><error message="collection failure">ImportError</error></testcase>
<testcase classname="t" name="passing"/>
</testsuite></testsuites>'''


def test_red_check_accepts_assertions_and_rejects_other_failures():
    good, bad = red_check.classify_junit(JUNIT)
    assert [n for n, _ in good] == ["t::by_assert", "t::by_assertion_error"]
    assert sorted(n for n, _ in bad) == ["t::by_import", "t::by_keyerror"]


def test_red_check_exit_status(tmp_path):
    only_assert = tmp_path / "a.xml"
    only_assert.write_text(JUNIT.replace(
        '<testcase classname="t" name="by_keyerror"><failure message="KeyError: \'testing\'">x</failure></testcase>', ""
    ).replace('<testcase classname="t" name="by_import"><error message="collection failure">ImportError</error></testcase>', ""))
    mixed = tmp_path / "b.xml"
    mixed.write_text(JUNIT)
    all_green = tmp_path / "c.xml"
    all_green.write_text('<testsuites><testsuite><testcase classname="t" name="p"/></testsuite></testsuites>')
    assert red_check.main(["", str(only_assert)]) == 0
    assert red_check.main(["", str(mixed)]) == 1
    assert red_check.main(["", str(all_green)]) == 1   # nothing red is not red evidence


def test_red_check_reads_c_harness_output_and_rejects_crashes():
    log = "FAIL tests/c/test_sys.c:41: rbf_sys_max_alloc() == 0 (got 99)\nok   other\n"
    assert red_check.classify_c(log) == ([("tests/c/test_sys.c:41", "rbf_sys_max_alloc() == 0 (got 99)")], [])
    good, bad = red_check.classify_c("Segmentation fault (core dumped)\n")
    assert good == [] and [b[0] for b in bad] == ["crash", "crash"]


import coverage_report  # noqa: E402


def gcov_doc(path, lines):
    """lines: {line_number: (count, [branch counts])}"""
    return {"files": [{"file": path, "lines": [
        {"line_number": n, "count": c, "branches": [{"count": b} for b in brs]}
        for n, (c, brs) in lines.items()]}]}


def test_coverage_merges_runs_and_excludes_vendor_gen_and_neon():
    docs = [
        gcov_doc("/r/src/c/core/a.c", {1: (1, [1, 0]), 2: (0, []), 3: (0, [])}),
        gcov_doc("/r/src/c/core/a.c", {1: (0, [0, 0]), 2: (5, []), 3: (0, [])}),   # second run
        gcov_doc("/r/src/c/ext/_ext.c", {10: (2, []), 11: (0, [])}),
        gcov_doc("/r/src/c/vendor/xxhash.h", {1: (0, [])}),
        gcov_doc("/r/src/c/gen/tables.h", {1: (0, [])}),
        gcov_doc("/r/src/c/core/rbf_blocked_neon.c", {1: (0, [])}),
        gcov_doc("/usr/include/stdlib.h", {1: (0, [])}),
    ]
    agg = coverage_report.aggregate(docs)
    assert sorted(agg) == ["src/c/core/a.c", "src/c/ext/_ext.c"]
    assert agg["src/c/core/a.c"]["lines"] == {1: 1, 2: 5, 3: 0}
    s = coverage_report.summarise(agg)
    assert (s["core"]["lines_hit"], s["core"]["lines"]) == (2, 3)
    assert (s["core"]["branches_hit"], s["core"]["branches"]) == (1, 2)
    assert (s["ext"]["lines_hit"], s["ext"]["lines"]) == (1, 2)
    assert coverage_report.uncovered(agg) == {"src/c/core/a.c": [3], "src/c/ext/_ext.c": [11]}


def test_coverage_gate_fails_below_threshold_and_when_a_group_is_missing():
    full = coverage_report.summarise(coverage_report.aggregate([
        gcov_doc("/r/src/c/core/a.c", {1: (1, [1, 1])}), gcov_doc("/r/src/c/ext/_ext.c", {1: (1, [])})]))
    assert coverage_report.failures(full, 95, 85, 90) == []
    low = coverage_report.summarise(coverage_report.aggregate([
        gcov_doc("/r/src/c/core/a.c", {1: (1, [1, 0]), 2: (0, [])}),
        gcov_doc("/r/src/c/ext/_ext.c", {1: (1, [])})]))
    assert coverage_report.failures(low, 95, 85, 90) == [
        "core line coverage 50.0% < 95%", "core branch coverage 50.0% < 85%"]
    core_only = coverage_report.summarise(
        coverage_report.aggregate([gcov_doc("/r/src/c/core/a.c", {1: (1, [])})]))
    assert coverage_report.failures(core_only, 95, 85, 90) == ["ext: no coverage data at all"]


def test_coverage_reset_removes_only_gcda_files(tmp_path):
    make_tree(tmp_path, {"a/x.gcda": "", "a/b/y.gcda": "", "a/x.gcno": "", "a/keep.c": ""})
    assert coverage_report.reset([tmp_path / "a", tmp_path / "missing"]) == 2
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == ["keep.c", "x.gcno"]
