"""The must-run list can fail a run (SPEC 17 L2)."""
import os
import pathlib
import subprocess
import sys
import sysconfig

import mustrun
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIST = "wheel,dev tests/a.py::test_one\nwheel tests/b.py::test_two  # a comment\n\n# nothing\ndev tests/c.py\n"


def test_entries_are_selected_by_tier():
    assert mustrun.entries(LIST, "wheel") == ["tests/a.py::test_one", "tests/b.py::test_two"]
    assert mustrun.entries(LIST, "dev") == ["tests/a.py::test_one", "tests/c.py"]
    assert mustrun.entries(LIST, "full") == []


def test_an_entry_can_bind_only_the_interpreters_that_can_run_its_test():
    """The heavy round of 8 December failed on CPython 3.10, 3.14t and 3.15t with every test passed:
    seven tests of the GIL's cover were on the list for every dev build and can run only where a
    GIL and a mutex meet."""
    listing = "dev tests/a.py\ndev@gil-covers tests/b.py\nwheel,dev@gil-covers tests/c.py\n"
    assert mustrun.entries(listing, "dev", holds={"gil-covers"}) == ["tests/a.py", "tests/b.py", "tests/c.py"]
    assert mustrun.entries(listing, "dev", holds=set()) == ["tests/a.py"]
    assert mustrun.entries(listing, "wheel", holds=set()) == ["tests/c.py"]
    with pytest.raises(ValueError, match="gil-cover "):
        mustrun.entries("dev@gil-cover tests/a.py\n", "dev", holds=set())      # a misspelt one would bind nobody
    # what this interpreter is: from how it was built, and nothing the extension under test says
    covered = sys.version_info >= (3, 13) and not sysconfig.get_config_var("Py_GIL_DISABLED")
    assert mustrun.conditions() == ({"gil-covers"} if covered else set())
    here = mustrun.entries(mustrun.LIST.read_text(), "dev")
    cover = "tests/test_gil_cover.py::"
    assert (cover + "test_a_bulk_add_goes_on_under_the_gil_once_another_thread_writes_to_the_filter" in here) == covered
    assert len([e for e in here if e.startswith(cover)]) == (10 if covered else 2)
    # the two that every dev build runs stay bound everywhere
    assert cover + "test_every_thread_that_takes_the_mutex_without_the_thread_state_has_said_so" in here
    everywhere = mustrun.entries(mustrun.LIST.read_text(), "dev", holds=set())
    assert len([e for e in everywhere if e.startswith(cover)]) == 2
    assert len(mustrun.entries(mustrun.LIST.read_text(), "dev", holds={"gil-covers"})) == len(everywhere) + 8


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
