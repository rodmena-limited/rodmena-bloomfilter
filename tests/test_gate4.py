"""The scenarios of tools/gate4.py, each for a second or two (SPEC 17 L11).

The gate itself runs them for ten seconds with sixteen threads, on CPython 3.13, on 3.14t and
under ThreadSanitizer (tools/gate4.py, tools/tsan_python.py). Here they are part of the suite so
that a change which breaks one is seen at once, and so that the planted defects of
tools/degenerate.py have something to fail: a filter whose writers are not kept apart ends up
with other bytes than the one a single thread makes.
"""
import importlib.util
import sys
import threading
import time
from pathlib import Path

import pytest

from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, CountingBloomFilter, ScalableBloomFilter

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))     # gate4 imports gate4_crew from there
spec = importlib.util.spec_from_file_location("gate4", Path(__file__).parent.parent / "tools" / "gate4.py")
gate4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate4)

USUAL = sys.getswitchinterval()        # read before any test has run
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
    assert out["errors"] == [], out
    assert out["hung"] == 0, out
    assert out["rounds"] >= 1, out
    assert out["differ"] == 0, f"{out['differ']} of {out['rounds']} rounds ended with other bytes"
    assert out["absent"] == 0 and out["reads"] > 0, out
    assert out["bad_snapshots"] == 0 and out["snapshots"] > 0, out
    assert out["ok"] is True, out


@pytest.mark.parametrize("kind", ["classic", "blocked"])
def test_a_scalable_filter_under_sixteen_threads_holds_every_key_and_counts_every_add(kind):
    out = gate4.scalable_scenario(seconds=2.0, threads=16, kind=kind)
    assert out["errors"] == [], out
    assert out["hung"] == 0, out
    assert out["keys"] > 0 and out["stages"] > 1, out
    assert out["absent"] == 0 and out["reads"] > 0, out
    assert out["miscounted"] == 0, out
    assert out["bad_snapshots"] == 0 and out["snapshots"] > 0, out
    assert out["ok"] is True, out


def test_sixteen_threads_get_from_shared_views_what_one_thread_gets():
    out = gate4.views_scenario(seconds=1.0, threads=16)
    assert out["errors"] == [], out
    assert (out["wrong"], out["hung"]) == (0, 0), out
    assert out["calls"] >= 16, out
    assert out["ok"] is True, out


CHURN = {"classic": (BloomFilter, False), "classic-concurrent": (BloomFilter, True),
         "blocked": (BlockedBloomFilter, False), "counting": (CountingBloomFilter, False),
         "scalable": (ScalableBloomFilter, False)}


@pytest.mark.parametrize("name", list(CHURN))
def test_every_operation_at_once_raises_nothing_but_the_documented_refusals(name):
    cls, concurrent = CHURN[name]
    out = gate4.churn_scenario(cls, concurrent, seconds=1.5, threads=16)
    assert out["errors"] == [], out
    assert out["hung"] == 0, out
    assert out["after_close"] >= 20 * 15 and out["still_open"] == 0, out
    assert out["ok"] is True, out


def test_the_gate_fails_when_a_scenario_did_nothing():
    """A run too short to finish a round is a failure, not a pass with nothing behind it."""
    out = gate4.writers_scenario(BloomFilter, False, seconds=0.0, threads=16)
    assert out["rounds"] == 0, out
    assert out["ok"] is False, out


def test_a_thread_that_outlives_its_deadline_is_named_with_the_place_it_is_at():
    """A scenario that reports a hung thread says which one and where: the count alone, from a
    machine nobody can look at afterwards, told nothing (pipeline 8833 of the house CI)."""
    import threading
    import time
    release = threading.Event()

    def sleeper():
        release.wait(20)

    crew = gate4.Crew()
    crew.add(sleeper)
    crew.add(lambda: None)
    assert gate4.take_stuck() == []
    assert crew.run(time.monotonic(), grace=0.3) == 1
    stuck = gate4.take_stuck()
    release.set()
    assert len(stuck) == 1 and stuck[0].startswith("sleeper: "), stuck
    assert "sleeper:" in stuck[0].split(": ", 1)[1] and "wait" in stuck[0], stuck    # its function and what it waits in
    assert gate4.take_stuck() == []                                                   # taken once
    out = gate4.views_scenario(seconds=0.2, threads=4)
    assert out["stuck"] == [] and out["ok"] is True, out


def test_a_round_whose_writers_outlive_the_deadline_says_how_far_they_got(monkeypatch, capfd):
    """Slow writers and stopped writers both count as hung. The keys written at the deadline and
    two seconds later tell them apart. The pieces finished do not: a piece of the Counting round
    ends with up to 16,384 removes, and on the house CI two seconds passed without one being
    finished by writers that were at work (pipelines 8846, 8850 and 8855). A failed scenario
    prints its whole result: pytest shows the first 240 characters of a value in an assertion
    (pipeline 8840)."""
    import json
    import time
    real = gate4.add_range

    def slow(f, method, start, n):
        time.sleep(0.05)
        return real(f, method, start, n)

    monkeypatch.setattr(gate4, "add_range", slow)
    monkeypatch.setattr(gate4, "GRACE", -3.5)       # a round of 2 s then ends half a second after it began
    out = gate4.writers_scenario(CountingBloomFilter, False, seconds=2.0, threads=16)
    assert out["hung"] >= 1 and out["ok"] is False, out
    assert any(line.startswith("writer: ") for line in out["stuck"]), out
    first, later = out["pieces"]
    assert 0 <= first <= later, out
    first, later = out["written"]
    assert 0 <= first < later, out                  # these writers were slow, and say so
    printed = [line for line in capfd.readouterr().err.splitlines() if line.startswith("gate4: ")]
    assert len(printed) == 1
    shown = json.loads(printed[0][7:])              # the threads still running count on after it
    assert (shown["pieces"], shown["written"], shown["stuck"], shown["hung"]) == (
        out["pieces"], out["written"], out["stuck"], out["hung"])
    monkeypatch.setattr(gate4, "GRACE", 30)
    assert gate4.views_scenario(seconds=0.2, threads=4)["ok"] is True
    assert "gate4: " not in capfd.readouterr().err  # a scenario that passed prints nothing



def crews_at_work():
    return [t for t in threading.enumerate() if t.daemon]


def wait_for_the_crews():
    deadline = time.monotonic() + 120
    while crews_at_work() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert crews_at_work() == []


def test_a_round_that_outlives_its_deadline_leaves_the_switch_interval_as_it_found_it(monkeypatch, capfd):
    """A scenario runs with a switch interval of 0.5 ms. A round of writers is a crew started by a
    thread of another crew, and each crew put back the interval it had found. When the outer crew
    gave up at the deadline it put back the usual 5 ms. The round ended later and put back the
    0.5 ms it had found, for every test that came after. In the heavy round of 8 December a pacing
    test then measured an update against Python code that changed threads ten times as often."""
    wait_for_the_crews()                            # the test above leaves writers at work
    assert sys.getswitchinterval() == USUAL
    real = gate4.add_range

    def slow(f, method, start, n):
        time.sleep(0.05)
        return real(f, method, start, n)

    monkeypatch.setattr(gate4, "add_range", slow)
    monkeypatch.setattr(gate4, "GRACE", -3.5)
    out = gate4.writers_scenario(CountingBloomFilter, False, seconds=2.0, threads=16)
    assert out["hung"] >= 1, out
    assert crews_at_work() != []                    # the round goes on after its scenario has answered
    wait_for_the_crews()
    assert sys.getswitchinterval() == USUAL
    capfd.readouterr()


HELD = r'''
import gc, importlib.util, sys, threading
sys.path.insert(0, sys.argv[1])
import gate4_crew


class Garbage:
    """A cycle whose finalizer lets the held thread return and waits until it has ended."""
    def __init__(self, go, thread):
        self.me, self.go, self.thread = self, go, thread

    def __del__(self):
        self.go.set()
        self.thread.join()


def leaf(go, there):
    there.set()
    go.wait()


def middle(go, there):
    leaf(go, there)


def outer(go, there):
    middle(go, there)


for after in range(24, 0, -1):           # the collection begins at a later allocation first
    go, there = threading.Event(), threading.Event()
    held = threading.Thread(target=outer, args=(go, there), name="held", daemon=True)
    held.start()
    there.wait()
    gc.disable()
    gc.collect()
    Garbage(go, held)
    crew = [held]
    gc.enable()
    gc.set_threshold(after)
    notes = gate4_crew.noted(crew)
    gc.set_threshold(700)
    go.set()
    held.join()
    print(after, notes[0], flush=True)
'''


def test_the_note_of_a_stuck_thread_is_taken_with_no_collection_under_way():
    """CPython 3.11 makes the frame object of a caller when f_back is first read. A collection that
    begins in that allocation runs finalizers, a finalizer can give up the GIL, and the thread whose
    frames are being read can then return and end. The getter goes on with memory that is gone. The
    suite died of it once, in the musllinux container for CPython 3.11 on 8 December (SPEC 17, W14).
    Here a finalizer does exactly that, with the collection begun at each allocation in turn.
    Without the guard CPython 3.11 dies of a segmentation fault. The other versions pass with or
    without it: 3.10 has every frame object already, and from 3.12 on a collection waits for the
    next instruction."""
    import re
    import subprocess
    tools = str(Path(__file__).parent.parent / "tools")
    done = subprocess.run([sys.executable, "-c", HELD, tools], capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, f"exit {done.returncode}: {done.stderr[-600:]}"
    notes = done.stdout.splitlines()
    assert len(notes) == 24
    whole = [n for n in notes if re.search(r"held: .*leaf:\d+ < middle:\d+ < outer:\d+", n)]
    assert len(whole) == 24, notes
