"""Scheme-1 constants (SPEC 3.3, 5): frozen values, their derivation, the vetting rule."""
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import derive_constants  # noqa: E402

HEADER = ROOT / "src" / "c" / "core" / "rbf_const.h"
# The frozen values, written out: SPEC 5 is the authority, this is its copy.
BLOCKED_C = (0x730906C3, 0x34295163, 0x099F2713, 0xABFAA581,
             0x1C1D8621, 0x6FAF7D23, 0x4F6F1DC1, 0xA3383E13)
TAGS = {
    "TAG1_BYTES": 0xE4C6620D617E5ED2, "TAG2_BYTES": 0x10B43F819D034B02,
    "TAG1_INT": 0xD0BBFD3DE305DFC0, "TAG2_INT": 0xF2114CBCE335062B,
    "TAG1_BIGINT": 0x50C1A8C3B447FAB3, "TAG2_BIGINT": 0x81B0E410A8381C76,
}


def header_constants():
    found = re.findall(r"#define RBF_(\w+)\s+UINT(?:32|64)_C\(0x([0-9A-Fa-f]+)\)", HEADER.read_text())
    return {name: int(value, 16) for name, value in found}


@pytest.fixture(scope="module")
def vetter(tmp_path_factory):
    if shutil.which("gcc") is None:
        pytest.skip("NOT RUN: gcc is not installed")
    return derive_constants.build_vetter(tmp_path_factory.mktemp("vet"))


def test_header_holds_the_frozen_blocked_constants():
    h = header_constants()
    assert tuple(h[f"BLOCKED_C{j}"] for j in range(8)) == BLOCKED_C


def test_header_holds_the_frozen_domain_tags_and_probe_mix():
    h = header_constants()
    assert {k: h[k] for k in TAGS} == TAGS
    assert h["PROBE_MIX"] == 0x9E3779B97F4A7C15
    assert len(h) == 15            # nothing else is defined there


def test_constants_are_read_off_the_published_sha256_recipe():
    assert derive_constants.blocked_candidates(1) == BLOCKED_C
    assert derive_constants.domain_tags() == tuple(TAGS.values())
    assert derive_constants.stream("abc", 1, "Q") == [0x5F36EFCE86F68877]  # sha256("abc:0")[:8]


def test_blocked_constants_are_odd_and_distinct():
    assert all(c % 2 == 1 for c in BLOCKED_C)
    assert len(set(BLOCKED_C)) == 8


def test_frozen_constants_pass_the_vetting_rule_at_the_fast_widths(vetter):
    assert derive_constants.failures(vetter, BLOCKED_C, widths=(20, 26)) == []


def test_attempt_zero_is_rejected_so_attempt_one_is_the_first_to_pass(vetter):
    bad = derive_constants.failures(vetter, derive_constants.blocked_candidates(0), widths=(20, 26))
    assert bad == ["C[4..7] w=20: triples V 14.911713 > 4.0", "C[4..7] w=26: triples V 1.000262 > 0.05"]


@pytest.mark.parametrize("name,half,pairs,triples", [
    ("all equal", (0x730906C3,) * 4, 63.0, 4095.0),
    ("1, 3, 5, 7", (1, 3, 5, 7), 20.333333, 672.568909),
    ("C, 3C, 5C, 7C", tuple((0x730906C3 * k) & 0xFFFFFFFF for k in (1, 3, 5, 7)), 20.333333, 672.568909),
])
def test_vetting_statistic_reports_known_bad_sets(vetter, name, half, pairs, triples):
    v = derive_constants.vet(vetter, 20, half)
    assert v == {"pairs": pairs, "triples": triples}
    assert len(derive_constants.failures(vetter, half + half, widths=(20,))) == 4


def test_vetting_rejects_an_even_constant(vetter):
    bad = derive_constants.failures(vetter, (BLOCKED_C[0] + 1, *BLOCKED_C[1:]), widths=())
    assert bad == ["C[0] = 0x730906c4 is even"]


@pytest.mark.slow
def test_frozen_constants_pass_the_vetting_rule_at_width_32(vetter):
    assert derive_constants.failures(vetter, BLOCKED_C, widths=(32,)) == []
    v = derive_constants.vet(vetter, 32, (1, 3, 5, 7))          # the rule can fail at this width
    assert v["pairs"] > 20 and v["triples"] > 600


def test_vetting_result_does_not_depend_on_the_thread_count(vetter):
    outputs = set()
    for threads in ("1", "3", "8"):
        env = dict(os.environ, VET_THREADS=threads)
        outputs.add(subprocess.run([str(vetter), "20", "1", "3", "5", "7"], capture_output=True, text=True,
                                   env=env, check=True).stdout)
    assert outputs == {"pairs=20.333333 triples=672.568909\n"}
