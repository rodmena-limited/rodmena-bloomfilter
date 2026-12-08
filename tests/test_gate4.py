"""The scenarios of tools/gate4.py, each for a second or two (SPEC 17 L11).

The gate itself runs them for ten seconds with sixteen threads, on CPython 3.13, on 3.14t and
under ThreadSanitizer (tools/gate4.py, tools/tsan_python.py). Here they are part of the suite so
that a change which breaks one is seen at once, and so that the planted defects of
tools/degenerate.py have something to fail: a filter whose writers are not kept apart ends up
with other bytes than the one a single thread makes.
"""
import importlib.util
from pathlib import Path

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter

spec = importlib.util.spec_from_file_location("gate4", Path(__file__).parent.parent / "tools" / "gate4.py")
gate4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate4)

WRITERS = {"classic": (BloomFilter, False), "classic-concurrent": (BloomFilter, True),
           "blocked": (BlockedBloomFilter, False), "blocked-concurrent": (BlockedBloomFilter, True),
           "counting": (CountingBloomFilter, False)}


@pytest.fixture(autouse=True)
def scratch(tmp_path, monkeypatch):
    monkeypatch.setenv("RBF_GATE4_TMP", str(tmp_path))


@pytest.mark.parametrize("name", list(WRITERS))
def test_sixteen_threads_leave_the_bytes_one_thread_would(name):
    cls, concurrent = WRITERS[name]
    out = gate4.writers_scenario(cls, concurrent, seconds=2.0, threads=16)
    assert out["errors"] == []
    assert out["hung"] == 0
    assert out["rounds"] >= 1
    assert out["differ"] == 0, f"{out['differ']} of {out['rounds']} rounds ended with other bytes"
    assert out["absent"] == 0 and out["reads"] > 0
    assert out["bad_snapshots"] == 0 and out["snapshots"] > 0
    assert out["ok"] is True


@pytest.mark.parametrize("kind", ["classic", "blocked"])
def test_a_scalable_filter_under_sixteen_threads_holds_every_key_and_counts_every_add(kind):
    out = gate4.scalable_scenario(seconds=2.0, threads=16, kind=kind)
    assert out["errors"] == []
    assert out["hung"] == 0
    assert out["keys"] > 0 and out["stages"] > 1
    assert out["absent"] == 0 and out["reads"] > 0
    assert out["miscounted"] == 0
    assert out["bad_snapshots"] == 0 and out["snapshots"] > 0
    assert out["ok"] is True


def test_sixteen_threads_get_from_shared_views_what_one_thread_gets():
    out = gate4.views_scenario(seconds=1.0, threads=16)
    assert out["errors"] == []
    assert (out["wrong"], out["hung"]) == (0, 0)
    assert out["calls"] >= 16
    assert out["ok"] is True


CHURN = {"classic": (BloomFilter, False), "classic-concurrent": (BloomFilter, True),
         "blocked": (BlockedBloomFilter, False), "counting": (CountingBloomFilter, False),
         "scalable": (ScalableBloomFilter, False)}


@pytest.mark.parametrize("name", list(CHURN))
def test_every_operation_at_once_raises_nothing_but_the_documented_refusals(name):
    cls, concurrent = CHURN[name]
    out = gate4.churn_scenario(cls, concurrent, seconds=1.5, threads=16)
    assert out["errors"] == []
    assert out["hung"] == 0
    assert out["after_close"] >= 20 * 15 and out["still_open"] == 0
    assert out["ok"] is True


def test_the_gate_fails_when_a_scenario_did_nothing():
    """A run too short to finish a round is a failure, not a pass with nothing behind it."""
    out = gate4.writers_scenario(BloomFilter, False, seconds=0.0, threads=16)
    assert out["rounds"] == 0
    assert out["ok"] is False
