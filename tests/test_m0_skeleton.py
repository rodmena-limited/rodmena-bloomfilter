"""M0 walking skeleton. Requirements: C1 (stdlib-only import), SPEC section 3 (scheme id)."""
import pathlib
import subprocess
import sys

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import _ext

PKG_DIR = pathlib.Path(rodmena_bloomfilter.__file__).resolve().parent


def cpuinfo_has_avx2():
    """Independent oracle: the kernel's report, not the extension's."""
    for line in pathlib.Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("flags"):
            return "avx2" in line.split(":", 1)[1].split()
    raise AssertionError("no flags line in /proc/cpuinfo")


def test_version_is_the_declared_one():
    assert rodmena_bloomfilter.__version__ == "1.0.0.dev0"


def test_build_info_reports_scheme_one():
    assert _ext.build_info()["scheme"] == 1


def test_build_info_simd_matches_kernel_cpu_flags():
    assert _ext.build_info()["simd"] == ("avx2" if cpuinfo_has_avx2() else "scalar")


def test_release_wheel_has_no_test_hooks_and_dev_build_has_them(from_wheel):
    assert _ext.build_info()["testing"] is (not from_wheel)


def test_build_info_has_exactly_the_documented_keys():
    assert sorted(_ext.build_info()) == ["scheme", "simd", "testing"]


needs_stdlib_names = pytest.mark.skipif(
    sys.version_info < (3, 10), reason="NOT RUN: sys.stdlib_module_names needs 3.10"
)


def third_party_modules_added_by(statement):
    """Top-level non-stdlib modules that `statement` adds to sys.modules in a clean interpreter."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); before = set(sys.modules);"
        f"{statement};"
        "added = {m.split('.')[0] for m in set(sys.modules) - before};"
        "print(','.join(sorted(added - set(sys.stdlib_module_names))))"
    )
    return subprocess.run(
        [sys.executable, "-I", "-c", code, str(PKG_DIR.parent)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


@needs_stdlib_names
def test_import_pulls_in_only_the_standard_library():
    # C1: nothing outside the standard library is imported by the package.
    assert third_party_modules_added_by("import rodmena_bloomfilter") == "rodmena_bloomfilter"


@needs_stdlib_names
def test_stdlib_only_check_detects_a_third_party_import():
    # Positive control: the check above must be able to fail.
    found = third_party_modules_added_by("import rodmena_bloomfilter, _pytest").split(",")
    assert "_pytest" in found and "rodmena_bloomfilter" in found
