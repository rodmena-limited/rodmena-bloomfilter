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


def exported_symbols(path):
    """Names of the defined dynamic symbols of an ELF file, via readelf."""
    out = subprocess.run(["readelf", "-W", "--dyn-syms", path], capture_output=True, text=True, check=True).stdout
    names = set()
    for line in out.splitlines():
        fields = line.split()
        # Num: Value Size Type Bind Vis Ndx Name   (Ndx is UND for imports)
        if len(fields) < 8 or not fields[0].rstrip(":").isdigit():
            continue
        if fields[6] != "UND" and fields[4] in ("GLOBAL", "WEAK"):
            names.add(fields[7].split("@")[0])
    return names


def test_symbol_parser_sees_exports_in_the_c_library():
    # Positive control: a shared library that certainly exports functions.
    is_libc = re.compile(r"/(libc\.so\.6|libc-[\d.]+\.so|ld-musl-[^/]+\.so\.1|libc\.musl-[^/]+\.so\.1)$")
    libc = next(p for p in pathlib.Path("/proc/self/maps").read_text().split() if is_libc.search(p))
    assert {"malloc", "free"} <= exported_symbols(libc)


def test_extension_exports_only_its_init_function():
    # The vendored xxHash and every core function are internal (C1, vendor/README).
    # _init / _fini are the C runtime's own entry points; the musl toolchain exports them
    # from every shared object. Nothing of ours or of xxHash may appear.
    exported = exported_symbols(_ext.__file__)
    assert exported - {"_init", "_fini"} == {"PyInit__ext"}
    assert [name for name in exported if name.lower().startswith(("xxh", "rbf_", "ext_"))] == []


def test_release_wheel_has_no_private_test_functions():
    assert [name for name in dir(_ext) if name.startswith("_t_")] == []
    # The complete surface of the extension in a release build. A new public name is added here
    # on purpose, in the commit that introduces it; anything else appearing is a leak.
    assert [name for name in dir(_ext) if not name.startswith("__")] == [
        "BlockedBloomFilter", "BloomFilter", "BufferContractError", "CorruptFilterError", "CountingBloomFilter",
        "FilterStateError", "FilterView", "LockedError", "ReadOnlyError", "ScalableBloomFilter", "WIRE_VERSION",
        "_unpickle",
        "build_info"]
