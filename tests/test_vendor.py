"""Vendored xxHash: pinned bytes, independent known answers, nothing exported."""
import hashlib
import importlib.util
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
VENDOR = ROOT / "src" / "c" / "vendor"
XXHASH_SHA256 = "17973c0dc49d9854ca26caa191f0e12f7a424b68858d9a78de3860d959d85e4b"   # upstream v0.8.3


def test_vendored_header_is_the_pinned_upstream_file():
    data = (VENDOR / "xxhash.h").read_bytes()
    assert hashlib.sha256(data).hexdigest() == XXHASH_SHA256
    version = dict(re.findall(r"#define XXH_VERSION_(MAJOR|MINOR|RELEASE)\s+(\d+)", data.decode()))
    assert version == {"MAJOR": "0", "MINOR": "8", "RELEASE": "3"}


def test_vendor_readme_records_the_same_version_and_checksum():
    readme = (VENDOR / "README.md").read_text()
    assert XXHASH_SHA256 in readme and "v0.8.3" in readme


def test_known_answer_fixture_is_what_the_independent_build_produces():
    if importlib.util.find_spec("xxhash") is None:
        pytest.skip("NOT RUN: the PyPI xxhash package is not installed")
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_xxh_vectors.py"), "--check"],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "committed files match the generator" in r.stdout


def test_known_answer_fixture_covers_every_xxh3_length_class():
    header = (ROOT / "tests" / "c" / "xxh_vectors.h").read_text()
    lengths = sorted({int(n) for n in re.findall(r"^    \{\s*(\d+), UINT64_C", header, re.MULTILINE)})
    assert len(lengths) == 38 and lengths[0] == 0 and lengths[-1] == 10000
    for low, high in ((1, 3), (4, 8), (9, 16), (17, 128), (129, 240), (241, 1024), (1025, 10000)):
        assert any(low <= n <= high for n in lengths)
    assert {16, 17, 128, 129, 240, 241} <= set(lengths)             # both sides of each boundary
