"""C1: contents and linkage of the installed wheel. Runs only against an installed wheel."""
import importlib.metadata
import os
import pathlib
import platform
import re
import subprocess
import sys

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import _ext

pytestmark = pytest.mark.wheel

ALLOWED_GLIBC = {"libc.so.6", "libm.so.6", "libpthread.so.0"}


def dist_files():
    return [str(f) for f in importlib.metadata.files("rodmena-bloomfilter")]


def test_wheel_ships_no_c_sources():
    leaked = [f for f in dist_files() if f.endswith((".c", ".h", ".inc"))]
    assert leaked == []


def test_wheel_ships_exactly_the_expected_package_files():
    pkg = sorted(
        pathlib.PurePosixPath(f).name for f in dist_files() if f.startswith("rodmena_bloomfilter/")
        and "__pycache__" not in f
    )
    so = [f for f in pkg if f.startswith("_ext.") and f.endswith(".so")]
    assert len(so) == 1
    assert [f for f in pkg if f not in so] == ["__init__.py", "__init__.pyi", "_version.py", "py.typed"]


def test_installed_version_matches_package_version():
    assert importlib.metadata.version("rodmena-bloomfilter") == rodmena_bloomfilter.__version__


def test_no_runtime_dependencies_declared():
    assert importlib.metadata.requires("rodmena-bloomfilter") in (None, [])


def needed_libs(path):
    """DT_NEEDED entries of an ELF file, via readelf."""
    out = subprocess.run(["readelf", "-d", path], capture_output=True, text=True, check=True).stdout
    assert "Dynamic section" in out, "readelf produced no dynamic section"
    return set(re.findall(r"\(NEEDED\)\s+Shared library: \[(.+?)\]", out))


def test_needed_parser_sees_libc_in_the_interpreter():
    # Positive control: the parser must report a known dependency, or an empty
    # result for the extension would mean nothing.
    assert any(n.startswith("libc.") for n in needed_libs(os.path.realpath(sys.executable)))


def test_extension_links_only_allowed_libraries():
    needed = needed_libs(_ext.__file__)
    if platform.libc_ver()[0] == "glibc":
        assert needed - ALLOWED_GLIBC == set()
    else:
        assert [n for n in needed if not n.startswith("libc.musl-")] == []
