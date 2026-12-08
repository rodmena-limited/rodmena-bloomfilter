"""Self-tests for the gate tools. Each plants a defect the tool must report (Q3, Q5, method)."""
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys

import pytest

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


def test_red_check_takes_a_group_of_assertion_failures_as_one_and_no_other_group():
    # Hypothesis reports two different failing examples as one ExceptionGroup.
    case = ('<testsuite><testcase classname="tests.test_x" name="test_p"><failure message="{message}">'
            "{text}</failure></testcase></testsuite>")
    message = "ExceptionGroup: Hypothesis found 2 distinct failures. (2 sub-exceptions)"
    two = ("  + Exception Group Traceback (most recent call last):\n  | ExceptionGroup: Hypothesis found 2 distinct "
           "failures. (2 sub-exceptions)\n  +-+---------------- 1 ----------------\n    | Traceback (most recent call "
           "last):\n    |   File &quot;t.py&quot;, line 3, in test_p\n    | AssertionError: assert True is False\n"
           "    +---------------- 2 ----------------\n    | {second}: boom\n")
    good, bad = red_check.classify_junit(case.format(message=message, text=two.format(second="AssertionError")))
    assert (len(good), bad) == (1, []) and good[0][0] == "tests.test_x::test_p"
    for other in ("ZeroDivisionError", "rodmena_bloomfilter.LockedError", "KeyboardInterrupt"):
        good, bad = red_check.classify_junit(case.format(message=message, text=two.format(second=other)))
        assert (good, len(bad)) == ([], 1)
    # a group that names fewer members than it announces is not taken on trust
    good, bad = red_check.classify_junit(case.format(message=message, text="    | AssertionError: assert 1 == 2\n"))
    assert (good, len(bad)) == ([], 1)
    good, bad = red_check.classify_junit(case.format(message="hypothesis.errors.FlakyFailure: Inconsistent", text=""))
    assert (good, len(bad)) == ([], 1)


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


import harness_run  # noqa: E402
import mutate  # noqa: E402

# A harness that keeps a file in the directory it is given: "hang" then never ends, "grow" makes
# the file 2 MiB, anything else leaves it at one byte and exits 0.
FILE_HOLDER = r'''#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int main(int argc, char **argv) {
    char path[4096];
    snprintf(path, sizeof path, "%s/held", getenv("RBF_TEST_TMP"));
    int fd = open(path, O_CREAT | O_WRONLY, 0600);
    if (fd < 0 || write(fd, "x", 1) != 1) return 3;
    puts("holding");
    fflush(stdout);
    if (argc > 1 && argv[1][0] == 'h') for (;;) pause();
    if (argc > 1 && argv[1][0] == 'g') return ftruncate(fd, 2 << 20) != 0 ? 4 : 0;
    return 0;
}
'''


def file_holder(tmp_path):
    if shutil.which("cc") is None:
        pytest.skip("NOT RUN: no C compiler is installed")
    make_tree(tmp_path, {"holder.c": FILE_HOLDER})
    subprocess.run(["cc", "-o", str(tmp_path / "holder"), str(tmp_path / "holder.c")], check=True)
    return tmp_path / "holder"


def test_a_harness_killed_while_it_holds_a_file_leaves_nothing(tmp_path):
    holder, scratch = file_holder(tmp_path), tmp_path / "scratch"
    done = harness_run.run([holder], scratch, env=os.environ)
    assert (done.returncode, done.stdout) == (0, "holding\n")  # it did make its file there: exit 3 if it could not
    assert not scratch.exists()
    with pytest.raises(subprocess.TimeoutExpired) as stopped:
        harness_run.run([holder, "hang"], scratch, env=os.environ, timeout=1)
    assert stopped.value.stdout in ("holding\n", b"holding\n")  # killed with the file open
    assert not scratch.exists()
    (scratch / "left by an earlier run").mkdir(parents=True)
    assert harness_run.run([holder], scratch, env=os.environ).returncode == 0
    assert not scratch.exists()


def test_a_harness_cannot_grow_a_file_past_the_limit(tmp_path):
    holder, scratch = file_holder(tmp_path), tmp_path / "scratch"
    assert harness_run.run([holder, "grow"], scratch, env=os.environ, limit=4 << 20).returncode == 0
    stopped = harness_run.run([holder, "grow"], scratch, env=os.environ, limit=1 << 20)
    assert stopped.returncode == -signal.SIGXFSZ
    assert not scratch.exists()
    assert harness_run.FILE_LIMIT == 1 << 30


C_SNIPPET = '''#include <a + b>
static int f(int a, int b) {   /* a == b in a comment */
    const char *s = "x && y";   // c <= d
    if (a == b && a <= 10) return a + b;
    x->y <<= 2; p++;
    return 0x1F + 7u + 1.5;
}
'''


def test_mutation_sites_skip_comments_strings_preprocessor_and_untouchable_tokens():
    assert [(no, orig, repl) for no, _, orig, repl in mutate.sites(C_SNIPPET)] == [
        (4, "==", "!="), (4, "&&", "||"), (4, "<=", "<"), (4, "10", "11"), (4, " + ", " - "),
        (5, "2", "3"), (5, "++", "--"),
        (6, " + ", " - "), (6, "7", "8"), (6, " + ", " - "),
    ]


def test_mutation_apply_changes_exactly_one_token():
    site = mutate.sites(C_SNIPPET)[0]
    mutated = mutate.apply(C_SNIPPET, site)
    assert mutated.splitlines()[3] == "    if (a != b && a <= 10) return a + b;"
    assert [a for a, b in zip(C_SNIPPET.splitlines(), mutated.splitlines(), strict=False) if a != b] == [
        "    if (a == b && a <= 10) return a + b;"]


def mini_project(tmp_path):
    """A core with one tested function and one untested function."""
    if shutil.which("clang") is None:
        pytest.skip("NOT RUN: clang (with sanitizer runtimes) is not installed")
    make_tree(tmp_path, {
        "src/c/core/a.c": "static int add(int a, int b) { return a + b; }\n"
                          "static int is_seven(int a) { return a == 7; }\n"
                          "#ifdef NEVER_DEFINED\n"
                          "static int dead(int a) { return a + 2; }\n"
                          "#endif\n"
                          "static int past_end(void) { int v[4] = {0}; int s = 0;\n"
                          "    for (int i = 0; i < 4; i++) s += v[i];\n"
                          "    return s; }\n",
        "src/c/core/skip_neon.c": "static int n(int a) { return a + 1; }\n",
        "tests/c/test_main.c": '#include "core/a.c"\n'
                               "int main(void) { (void)is_seven; (void)past_end();\n"
                               "    return add(2, 3) == 5 ? 0 : 1; }\n",
    })
    cfg = mutate.Config(root=tmp_path)
    cfg.flags = ["-std=gnu11", "-O0", "-w", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    return cfg


def test_mutation_runner_kills_the_tested_line_and_reports_the_untested_survivor(tmp_path):
    cfg = mini_project(tmp_path)
    all_sites = cfg.all_sites()
    # The NEON file is not a mutation target; columns are incidental.
    described = [(no, orig.strip(), repl.strip()) for _, no, _, orig, repl in all_sites]
    assert described == [
        (1, "+", "-"),                      # exercised and checked
        (2, "==", "!="), (2, "7", "8"),     # never checked
        (4, "+", "-"), (4, "2", "3"),       # inside a preprocessor branch that is not compiled
        (6, "4", "5"), (6, "0", "1"), (6, "0", "1"),
        (7, "0", "1"), (7, "<", "<="), (7, "4", "5"), (7, "++", "--"), (7, "+=", "-="),
    ]
    results = mutate.run(cfg, all_sites, jobs=2)
    verdicts = dict(zip(described, (results[mutate.mutant_id(m)] for m in all_sites), strict=False))
    assert sorted(p.name for p in cfg.work.glob("tmp*")) == []  # each run's own directory went with the run
    assert verdicts[(1, "+", "-")] == "killed"
    assert verdicts[(2, "==", "!=")] == "survived"
    assert verdicts[(4, "+", "-")] == "identical" and verdicts[(4, "2", "3")] == "identical"
    assert verdicts[(7, "<", "<=")] == "killed"       # reads past the array: caught by ASan only
    assert verdicts[(7, "++", "--")] in ("killed", "timeout")


def test_mutation_score_and_gate():
    results = {"a": "killed", "b": "killed", "c": "timeout", "d": "survived", "e": "compile-fail"}
    s = mutate.score(results, equivalents={})
    assert (s["killed"], s["timeout"], s["survived"], s["compile-fail"]) == (2, 1, 1, 1)
    assert mutate.score({"a": "killed", "z": "identical"}, {})["rate"] == 1.0   # identical: not counted
    assert s["rate"] == 0.75 and s["unjustified_survivors"] == ["d"]
    assert mutate.verdict(s) == ["kill rate 0.750 < 0.8"]
    justified = mutate.score(results, equivalents={"d": "cannot change behaviour because ..."})
    assert justified["rate"] == 1.0 and justified["equivalent"] == 1
    assert mutate.verdict(justified) == ["equivalent mutants 25.0% > 10% cap"]
    ok = mutate.score({**{str(i): "killed" for i in range(19)}, "x": "survived"}, {})
    assert ok["rate"] == 0.95 and mutate.verdict(ok) == []


def test_mutation_refuses_to_run_when_the_unmutated_harness_fails(tmp_path):
    cfg = mini_project(tmp_path)
    cfg.test_main.write_text('#include "core/a.c"\nint main(void) { (void)is_seven; (void)add; return 1; }\n')
    with pytest.raises(SystemExit, match="unmutated harness fails"):
        mutate.run(cfg, cfg.all_sites(), jobs=1)


def test_every_planted_defect_still_finds_its_place_in_the_source():
    """A defect whose target text has changed would stop `make degenerate` (full tier) late.
    This is the same check, at commit time. It went unnoticed once: M3 rewrote lines that three
    M2 entries replace."""
    sys.path.insert(0, str(ROOT / "tools"))
    import degenerate
    entries = {**degenerate.DEGENERATES, **degenerate.WITH_A_MUTEX, **degenerate.FREE_THREADED_ONLY,
               **degenerate.WITH_BOTH}
    found = {name: (ROOT / "src" / "c" / rel).read_text().count(old) for name, (rel, old, _, _, _) in entries.items()}
    assert found == {name: entry[3] for name, entry in entries.items()}
    assert len(entries) >= 20 and all(entry[1] != entry[2] and entry[4] for entry in entries.values())
    import degenerate_c
    found = {name: (ROOT / "src" / "c" / rel).read_text().count(old) for name, (rel, old, *_) in degenerate_c.DEFECTS.items()}
    assert found == dict.fromkeys(degenerate_c.DEFECTS, 1) and len(found) >= 11


def test_every_justified_equivalent_mutant_still_names_a_mutation_site():
    """The justifications are keyed by file, line and column. An edit above such a line moves it,
    and the entry then excuses nothing - or, worse, some other mutant that lands on its old place."""
    sys.path.insert(0, str(ROOT / "tools"))
    import mutate
    equivalents, stale = mutate.load_equivalents(ROOT / "tools" / "mutation_equivalents.json")
    assert stale == []
    sites = {mutate.mutant_id((rel, *site)) for rel in {key.split(":")[0] for key in equivalents}
             for site in mutate.sites((ROOT / "src" / "c" / rel).read_text())}
    assert sorted(set(equivalents) - sites) == []
    assert len(equivalents) >= 20 and all(len(reason) > 40 for reason in equivalents.values())


def test_a_justification_stops_counting_when_its_source_line_changes(tmp_path):
    import json
    sys.path.insert(0, str(ROOT / "tools"))
    import mutate
    line = (ROOT / "src" / "c" / "core" / "rbf_classic.c").read_text().split("\n")[8].strip()
    assert len(line) > 40
    entries = {"core/rbf_classic.c:9:1:a->b": {"line": line, "why": "the line is as recorded"},
               "core/rbf_classic.c:11:1:a->b": {"line": line, "why": "recorded for the line above"},
               "core/rbf_classic.c:99999:1:a->b": {"line": line, "why": "past the end of the file"}}
    (tmp_path / "eq.json").write_text(json.dumps(entries))
    assert mutate.load_equivalents(tmp_path / "eq.json") == (
        {"core/rbf_classic.c:9:1:a->b": "the line is as recorded"},
        ["core/rbf_classic.c:11:1:a->b", "core/rbf_classic.c:99999:1:a->b"])
    assert mutate.load_equivalents(tmp_path / "none.json") == ({}, [])


def test_a_fuzz_run_counts_only_if_it_ran_enough_and_reached_the_accepting_side():
    """A fuzzer that exits 0 has found nothing - also when it executed nothing."""
    import fuzz
    log = ("stat::number_of_executed_units: 250000\nstat::peak_rss_mb: 80\n"
           "fuzz: 250000 inputs, 12 snapshots accepted, 7 live images accepted\n"
           "fuzz: 3 of the snapshots were Scalable filters whose stages were accepted\n")
    assert fuzz.stats(log) == (250000, 12, 7)
    assert fuzz.stats("") == (0, 0, 0)
    assert fuzz.judge_run("raw", 0, log, [], 100000) is None
    assert fuzz.judge_run("raw", 77, log, [], 100000) == "libFuzzer exited 77"
    assert fuzz.judge_run("raw", 0, log, ["crash-1f"], 100000) == "artifacts written: ['crash-1f']"
    assert fuzz.judge_run("raw", 0, log, [], 250001) == "only 250000 inputs executed (need 250001)"
    for unreached in (log.replace("12 snapshots", "0 snapshots"), log.replace("7 live", "0 live")):
        assert fuzz.judge_run("raw", 0, unreached, [], 100000).endswith("accepting side was not reached")
    assert fuzz.judge_run("raw", 0, "", [], 1) == "only 0 inputs executed (need 1)"
    for none in (log.replace("fuzz: 3 of", "fuzz: 0 of"), log.split("fuzz: 3 of")[0]):
        assert fuzz.judge_run("raw", 0, none, [], 100000).startswith("no Scalable snapshot had its stages accepted")


def test_a_fuzz_run_over_offsets_counts_only_if_every_side_of_their_checks_was_reached():
    import fuzz
    log = ("stat::number_of_executed_units: 90000\n"
           "fuzz: 90000 inputs, 5 sets of offsets accepted, 2 changed sets refused\n"
           "fuzz: 3 changed sets were hashed\n")
    assert fuzz.stats(log) == (90000, 5, 2)
    assert fuzz.judge_run("var", 0, log, [], 1000) is None
    assert fuzz.judge_run("var", 0, log, [], 90001) == "only 90000 inputs executed (need 90001)"
    for unreached in (log.replace("5 sets", "0 sets"), log.replace("2 changed sets refused", "0 changed sets refused"),
                      log.replace("fuzz: 3 changed", "fuzz: 0 changed"), log.split("fuzz: 3 changed")[0]):
        assert fuzz.judge_run("var", 0, unreached, [], 1000).endswith("a side of the offsets' checks was not reached")
    seeds = list(fuzz.var_seeds())
    assert len(seeds) == len(set(seeds)) == 32 and {seed[0] & 1 for seed in seeds} == {0, 1}


def test_a_fuzz_run_starts_from_the_committed_corpus_and_has_a_floor_for_every_harness(tmp_path):
    import fuzz
    assert set(fuzz.FLOOR_PER_SECOND) == set(fuzz.HARNESSES) and min(fuzz.FLOOR_PER_SECOND.values()) >= 100
    assert fuzz.floor("fields", 60, None) == 60 * fuzz.FLOOR_PER_SECOND["fields"] == 10920
    assert fuzz.floor("fields", 60, 5) == 5                              # --min-inputs replaces the floor
    kept = {name: sorted(path.name for path in (fuzz.CORPUS / name).iterdir()) for name in fuzz.HARNESSES}
    assert min(len(names) for names in kept.values()) >= 40
    assert all(re.fullmatch(r"[0-9a-f]{40}", name) for names in kept.values() for name in names)
    assert max(path.stat().st_size for name in kept for path in (fuzz.CORPUS / name).iterdir()) <= 4096
    for name in ("var", "fields"):                                       # the two whose seeds need no built tool
        working = sorted(path.name for path in fuzz.corpus(tmp_path / name, name).iterdir())
        assert [n for n in working if n.startswith("kept-")] == [f"kept-{n}" for n in kept[name]]
        assert len([n for n in working if not n.startswith("kept-")]) >= 32
    # the input that showed the var harness asking too much of a column without keys stays in its corpus
    assert "ab7c468e9c11f0cd784a3115b44492be8dd10bcb" in kept["var"]
    assert fuzz.one_per_harness() == ["snapshot-length-not-compared", "grid-bound-removed",
                                      "grid-lower-bound-off-by-one", "view-stage-found-in-the-wrong-place",
                                      "var-order-not-checked"]
    assert [fuzz.PLANTED[name][3] for name in fuzz.one_per_harness()] == list(fuzz.HARNESSES)


def test_every_planted_fuzz_defect_still_names_one_place_in_the_source():
    import fuzz
    found = {name: (ROOT / "src" / "c" / rel).read_text().count(old) for name, (rel, old, *_) in fuzz.PLANTED.items()}
    assert found == dict.fromkeys(fuzz.PLANTED, 1) and len(found) >= 11
    assert {harness for _, _, _, harness, _, _ in fuzz.PLANTED.values()} == set(fuzz.HARNESSES)
    assert all(0 < seconds <= 60 for *_, seconds in fuzz.PLANTED.values())
