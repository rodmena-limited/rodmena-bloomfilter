"""The pipeline of the house CI, .rodmena/ci.yml, still names things that exist.

The file cannot be run from here: the CI builds a repository once an operator has enabled it. What
can go wrong unseen from this side is checked instead: a job that calls a Makefile target or a tool
that has been renamed, a key the CI refuses, a job that would publish, a workflow for another CI.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEXT = (ROOT / ".rodmena" / "ci.yml").read_text()
LINES = [line for line in TEXT.splitlines() if line.strip() and not line.lstrip().startswith("#")]
RUNS = [line.split("run:", 1)[1].strip() for line in LINES if line.lstrip().startswith("run:")]
MAKEFILE = (ROOT / "Makefile").read_text()


def test_every_step_calls_a_target_or_a_tool_that_is_there():
    assert len(RUNS) == 32
    targets = {target for run in RUNS if "ci_tools" not in run for target in re.findall(r"\bmake ([a-z0-9-]+)", run)}
    assert targets == {"test-c", "test-py", "gates", "gate4", "sanitize", "fuzz-pr", "fuzz-nightly", "tsan-py"}
    defined = set(re.findall(r"^([a-z0-9-]+):", MAKEFILE, flags=re.MULTILINE))
    assert targets <= defined, targets - defined
    scripts = {script for run in RUNS for script in re.findall(r"\btools/[\w.]+", run)}
    assert scripts == {"tools/ci_tools.sh", "tools/tsan_python.py", "tools/wheel_test.sh"}
    assert all((ROOT / script).is_file() for script in scripts)
    # what a job installs before it calls make, and the interpreter make then uses
    assert all(run.startswith("sh tools/ci_tools.sh ") for run in RUNS if "ci_tools" in run)
    assert sum(run == "sh tools/ci_tools.sh --venv" for run in RUNS) == TEXT.count("    image: ") == 7
    assert re.search(r"^PY +\?= \.venv/bin/python$", MAKEFILE, flags=re.MULTILINE)
    # The must-run list binds a run to the tier it can satisfy: the tests of an installed wheel are
    # skipped on a dev build, so RBF_REQUIRE=wheel goes with the script that installs a wheel, and
    # with nothing else (pipeline 8821 failed two jobs on this).
    required = [run for run in RUNS if "RBF_REQUIRE" in run]
    assert required == ['RBF_REQUIRE=wheel tools/wheel_test.sh "$(command -v python3)"'] * 3


def test_the_file_keeps_to_what_the_ci_takes_and_publishes_nothing():
    assert LINES[0] == "version: 1"
    jobs = re.findall(r"^  ([\w-]+):$", TEXT, flags=re.MULTILINE)
    assert jobs == ["suite-312", "suite-313", "suite-314", "sanitize", "fuzz-pr", "fuzz-nightly", "tsan-nightly"]
    keys = {match.group(1) for line in LINES if (match := re.match(r"\s*-?\s*([A-Za-z_]+):(\s|$)", line))} - set(jobs)
    assert keys <= {"version", "concurrency", "group", "cancel_in_progress", "schedules", "jobs", "name", "image",
                    "timeout_minutes", "resources", "steps", "run", "when", "artifacts",
                    "artifacts_when"}, keys
    # The log of a failed run on the installed wheel is kept: the step prints only its first lines,
    # and pipeline 8833 lost the rest of a failure that happens once in many runs.
    kept = re.findall(r"^    artifacts_when: on_failure\n    artifacts:\n      - (out/wheels/pytest-cp3\d+\.log)$",
                      TEXT, flags=re.MULTILINE)
    assert kept == [f"out/wheels/pytest-cp3{minor}.log" for minor in (12, 13, 14)]
    assert not re.search(r"^\s*(if|uses|runs-on|strategy|with|branches|secrets):", TEXT, flags=re.MULTILINE)
    assert not re.search(r"twine|upload|publish_docs|git push|pypi", "\n".join(RUNS), flags=re.IGNORECASE)
    assert TEXT.count("containers.rodmena.co.uk/rodmena/ci-python:") == 7 and "rodmenalimited/" not in TEXT
    nightly = re.findall(r"^  ([\w-]+):\n    name: .+\n    image: .+\n    when: \{events: \[schedule\]\}", TEXT,
                         flags=re.MULTILINE)
    assert nightly == ["fuzz-nightly", "tsan-nightly"] and not re.search(r"^schedules:", TEXT, flags=re.MULTILINE)
    # A job without `when` runs on every event, the schedule too. The other five say when they run,
    # and `rerun` is among it, or a pipeline started by hand would skip them.
    by_push = re.findall(r"^  ([\w-]+):\n    name: .+\n    image: .+\n    when: \{events: \[(.+)\]\}", TEXT,
                         flags=re.MULTILINE)[:5]
    assert {events for _, events in by_push} == {"push, pull_request, rerun"}
    by_push = [job for job, _ in by_push]
    assert by_push == ["suite-312", "suite-313", "suite-314", "sanitize", "fuzz-pr"]
    # limits of the largest node (6.0 CPU, 8192 MB), and the corpus a nightly run leaves for a person to commit
    assert max(map(int, re.findall(r"cpu: (\d+)", TEXT))) <= 6
    assert max(map(int, re.findall(r"memory_mb: (\d+)", TEXT))) <= 8192
    assert "      - tests/fuzz/corpus\n" in TEXT


def test_the_sanitizer_target_finds_the_runtime_under_either_packaging():
    # clang's shared ASan runtime is libclang_rt.asan.so in a directory per target (Fedora, RHEL)
    # and libclang_rt.asan-x86_64.so in lib/linux (Debian, which the CI images are). Asked for a
    # name it does not have, clang prints the name back, and a preload of that loads nothing:
    # pipeline 8826 lost its sanitizer job to it.
    recipe = MAKEFILE.split("\nsanitize:\n", 1)[1].split("\n\n", 1)[0]
    assert "LD_PRELOAD=$$($(CC_CLANG) -print-file-name" not in recipe
    assert "tools/asan_runtime.sh $(CC_CLANG)" in recipe and "no shared ASan runtime" in recipe
    script = (ROOT / "tools" / "asan_runtime.sh").read_text()
    assert "libclang_rt.asan.so" in script and 'libclang_rt.asan-$(uname -m).so' in script
    assert "/*) echo" in script                     # only a path that clang resolved is taken


def test_there_is_no_workflow_for_another_ci():
    assert not (ROOT / ".github" / "workflows").exists()
    assert sorted(path.name for path in (ROOT / ".rodmena").iterdir()) == ["ci.yml"]


def test_a_step_of_the_tsan_build_that_fails_shows_the_end_of_its_log(tmp_path, capsys):
    """The nightly job of 9 December ended with 'configure: exit 1 (see .../configure.log)', and the log
    was in a container that no longer existed (pipeline 8954, job 44530)."""
    import sys

    import pytest
    sys.path.insert(0, str(ROOT / "tools"))
    import tsan_python
    log = tmp_path / "configure.log"
    noisy = ("for i in range(60): print('checking for thing', i)\n"
             "print('configure: error: cannot run C compiled programs')\n")
    with pytest.raises(SystemExit) as stopped:
        tsan_python.sh([sys.executable, "-c", noisy + "raise SystemExit(77)"], tmp_path, log=log)
    assert "exit 77" in str(stopped.value) and str(log) in str(stopped.value)
    shown = capsys.readouterr().err.splitlines()
    assert shown[-1] == "configure: error: cannot run C compiled programs"
    assert len(shown) == 41 and shown[0] == f"the last 40 lines of {log}:" and "checking for thing 59" in shown
    tsan_python.sh([sys.executable, "-c", noisy], tmp_path, log=log)         # a step that works says nothing
    assert capsys.readouterr().err == "" and len(log.read_text().splitlines()) == 61
