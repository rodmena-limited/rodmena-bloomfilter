"""The must-run list can fail a run (SPEC 17 L2)."""
import os
import pathlib
import subprocess
import sys

import mustrun

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIST = "wheel,dev tests/a.py::test_one\nwheel tests/b.py::test_two  # a comment\n\n# nothing\ndev tests/c.py\n"


def test_entries_are_selected_by_tier():
    assert mustrun.entries(LIST, "wheel") == ["tests/a.py::test_one", "tests/b.py::test_two"]
    assert mustrun.entries(LIST, "dev") == ["tests/a.py::test_one", "tests/c.py"]
    assert mustrun.entries(LIST, "full") == []


def test_a_passed_entry_is_no_problem_and_a_skipped_or_absent_one_is():
    required = ["tests/a.py::test_one", "tests/b.py::test_two", "tests/c.py"]
    assert mustrun.problems(required, {"tests/a.py::test_one[x]": "passed", "tests/b.py::test_two": "passed",
                                       "tests/c.py::test_any": "passed"}) == []
    assert mustrun.problems(required, {"tests/a.py::test_one[x]": "passed", "tests/a.py::test_one[y]": "skipped",
                                       "tests/b.py::test_two": "failed"}) == [
        ("tests/a.py::test_one", "1 skipped"), ("tests/b.py::test_two", "not run"), ("tests/c.py", "not run")]
    # a longer name that merely starts the same way is another test
    assert mustrun.problems(["tests/a.py::test_one"], {"tests/a.py::test_one_more": "passed"}) == [
        ("tests/a.py::test_one", "not run")]


def test_the_committed_list_names_tests_that_exist():
    names = {p.name: p.read_text() for p in (ROOT / "tests").glob("test_*.py")}
    for tier in ("wheel", "dev"):
        for prefix in mustrun.entries(mustrun.LIST.read_text(), tier):
            path, _, function = prefix.partition("::")
            assert pathlib.PurePosixPath(path).name in names, prefix
            assert not function or f"def {function}(" in names[pathlib.PurePosixPath(path).name], prefix
    assert len(mustrun.entries(mustrun.LIST.read_text(), "wheel")) >= 6


def run_pytest(tmp_path, required, *args):
    listing = tmp_path / "must.txt"
    listing.write_text(required)
    env = dict(os.environ, RBF_REQUIRE="dev", RBF_REQUIRE_LIST=str(listing))
    return subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
                          cwd=ROOT, env=env, capture_output=True, text=True, check=False)


def test_a_session_that_deselects_a_required_test_fails(tmp_path):
    required = "dev tests/test_golden.py::test_snapshot_equals_the_committed_fixture\n"
    done = run_pytest(tmp_path, required, "tests/test_golden.py", "-k", "another_seed")
    assert done.returncode != 0
    assert "REQUIRED TEST NOT RUN" in done.stdout and "test_snapshot_equals_the_committed_fixture" in done.stdout
    assert " passed" in done.stdout and " failed" not in done.stdout       # nothing else was wrong with the run


def test_a_session_that_runs_every_required_test_passes(tmp_path):
    required = "dev tests/test_golden.py::test_snapshot_equals_the_committed_fixture\n"
    done = run_pytest(tmp_path, required, "tests/test_golden.py")
    assert done.returncode == 0, done.stdout
    assert "REQUIRED TEST NOT RUN" not in done.stdout
