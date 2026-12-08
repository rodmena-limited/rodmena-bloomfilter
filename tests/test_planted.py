"""Positive controls for the Q4 tools: each tool must report a planted defect.

A sanitizer, analyzer or valgrind run that reports nothing on the real code is
evidence only if the same tool is shown to report something here.
"""
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

PLANTED = pathlib.Path(__file__).resolve().parent / "planted"


def need(tool):
    if shutil.which(tool) is None:
        pytest.skip(f"NOT RUN: {tool} is not installed")


def build_and_run(tmp_path, source, flags, compiler="clang"):
    need(compiler)
    binary = tmp_path / "planted.bin"
    subprocess.run([compiler, "-O0", "-g", *flags, str(PLANTED / source), "-o", str(binary), "-lpthread"],
                   check=True, capture_output=True)
    return subprocess.run([str(binary)], capture_output=True, text=True, check=False)


def test_asan_reports_the_planted_heap_overflow(tmp_path):
    r = build_and_run(tmp_path, "heap_overflow.c", ["-fsanitize=address"])
    assert r.returncode != 0 and "heap-buffer-overflow" in r.stderr


def test_planted_heap_overflow_is_silent_without_asan(tmp_path):
    # The control itself: without the tool the defect goes unnoticed.
    r = build_and_run(tmp_path, "heap_overflow.c", [])
    assert r.returncode == 0 and r.stderr == ""


def test_ubsan_reports_the_planted_signed_overflow(tmp_path):
    r = build_and_run(tmp_path, "signed_overflow.c", ["-fsanitize=undefined", "-fno-sanitize-recover=all"])
    assert r.returncode != 0 and "signed integer overflow" in r.stderr


def test_tsan_reports_the_planted_data_race(tmp_path):
    r = build_and_run(tmp_path, "data_race.c", ["-fsanitize=thread"])
    assert r.returncode != 0 and "data race" in r.stderr


def test_valgrind_reports_the_planted_leak(tmp_path):
    need("valgrind")
    need("gcc")
    binary = tmp_path / "leak.bin"
    subprocess.run(["gcc", "-O0", "-g", str(PLANTED / "leak.c"), "-o", str(binary)], check=True)
    r = subprocess.run(["valgrind", "-q", "--leak-check=full", "--error-exitcode=9", str(binary)],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 9 and "definitely lost" in r.stderr


def test_static_analyzer_reports_the_planted_null_dereference():
    need("clang")
    r = subprocess.run(["clang", "--analyze", "-Xclang", "-analyzer-output=text", str(PLANTED / "null_deref.c")],
                       capture_output=True, text=True, check=False)
    assert "Dereference of null pointer" in r.stderr


def test_clang_tidy_reports_the_planted_null_dereference():
    need("clang-tidy")
    r = subprocess.run(["clang-tidy", "--quiet", str(PLANTED / "null_deref.c"), "--"],
                       capture_output=True, text=True, cwd=PLANTED.parent.parent, check=False)
    assert r.returncode != 0 and "clang-analyzer-core.NullDereference" in r.stdout


def run_stubtest(package_parent, package):
    if importlib.util.find_spec("mypy") is None:
        pytest.skip("NOT RUN: mypy (stubtest) is not installed")
    # PYTHONPATH lets stubtest import the module; MYPYPATH lets mypy find its stub.
    env = dict(os.environ, PYTHONPATH=str(package_parent), MYPYPATH=str(package_parent),
               MYPY_CACHE_DIR=str(package_parent / ".mypy_cache"))
    return subprocess.run([sys.executable, "-m", "mypy.stubtest", package], capture_output=True, text=True,
                          env=env, check=False)


def write_package(tmp_path, runtime, stub):
    pkg = tmp_path / "planted_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(runtime)
    (pkg / "__init__.pyi").write_text(stub)
    return tmp_path


def test_stubtest_reports_a_planted_stub_that_disagrees_with_the_module(tmp_path):
    parent = write_package(tmp_path, "def real(a, b=2):\n    return a\n",
                           "def real(a: int) -> int: ...\ndef ghost(a: int) -> int: ...\n")
    r = run_stubtest(parent, "planted_pkg")
    assert r.returncode == 1
    assert "planted_pkg.ghost is not present at runtime" in r.stdout
    assert 'planted_pkg.real is inconsistent, stub does not have parameter "b"' in r.stdout


def test_stubtest_accepts_a_matching_stub(tmp_path):
    parent = write_package(tmp_path, "def real(a, b=2):\n    return a\n", "def real(a: int, b: int = 2) -> int: ...\n")
    r = run_stubtest(parent, "planted_pkg")
    assert r.returncode == 0 and "Success: no issues found" in r.stdout


ROOT = PLANTED.parent.parent
NULL_DEREF = """
static int zz_planted(int flag) {
    int value = 7;
    int *q = flag ? &value : NULL;
    return *q;
}
"""


def run_analyze(overlay=None):
    for tool in ("make", "clang", "clang-tidy"):
        need(tool)
    cmd = ["make", "-s", "analyze"] + ([f"OVERLAY=-I{overlay}"] if overlay else [])
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, check=False)


@pytest.mark.slow
@pytest.mark.parametrize("source", ["core/rbf_cpu.c", "ext/ext_key.c"])
def test_make_analyze_reports_a_defect_planted_in_an_included_source_file(tmp_path, source):
    # The code base is one translation unit of #included .c files. An analyzer run that only
    # looks at the main file sees none of it and reports nothing: this is the control for that.
    planted = tmp_path / source
    planted.parent.mkdir(parents=True)
    planted.write_text((ROOT / "src" / "c" / source).read_text() + NULL_DEREF)
    r = run_analyze(overlay=tmp_path)
    assert r.returncode != 0
    assert "Dereference of null pointer" in r.stdout + r.stderr
    assert f"{source}:" in r.stdout + r.stderr


@pytest.mark.slow
def test_make_analyze_passes_on_the_real_sources():
    r = run_analyze()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "report nothing (core and binding)" in r.stdout


@pytest.mark.slow
def test_the_fuzzers_find_every_planted_decoder_defect():
    # H8: three fuzzers that report nothing on the real decoders are evidence only if they report
    # a broken one. Each defect is built into a copy of the core and must be found in 60 s.
    need("clang")
    probe = subprocess.run(["clang", "-print-file-name=libclang_rt.fuzzer.a"], capture_output=True, text=True,
                           check=False)
    if not pathlib.Path(probe.stdout.strip()).is_file():
        pytest.skip("NOT RUN: clang has no libFuzzer runtime here")
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "fuzz.py"), "control"], capture_output=True, text=True,
                       cwd=ROOT, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    # 11 until 1.1.0, which added the harnesses for a view and for the offsets of the *_var calls
    assert r.stdout.count("DETECTED") == 17 and "MISSED" not in r.stdout
    assert "fuzz-control: 17/17 planted defects found" in r.stdout
