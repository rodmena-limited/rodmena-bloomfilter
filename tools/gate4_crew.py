"""The threads of a scenario of tools/gate4.py: started together, waited for, and noted if they stay.

A scenario runs with a switch interval of 0.5 ms, ten times the usual hand-overs between threads.
A crew started inside another crew's thread can end after it, so the interval that was usual is
put back by the last crew to end.
"""
import gc
import sys
import threading
import time

SWITCH = 0.0005     # the interpreter's switch interval while a crew is at work
STUCK = []          # the threads that outlived their deadline, and where they were (Crew.run, take_stuck)
AT_WORK, AT_WORK_LOCK = [], threading.Lock()    # the interval each crew at work found, the first one's at 0


class Crew:
    """Threads that start together; what they raise and whether they stopped in time is kept."""

    def __init__(self):
        self.threads, self.errors, self.barrier = [], [], None

    def add(self, job, *args):
        name = getattr(job, "__name__", "job")
        self.threads.append(threading.Thread(target=self._run, args=(job, args), daemon=True, name=name))

    def _run(self, job, args):
        try:
            self.barrier.wait(60)
            job(*args)
        except BaseException as exc:  # reported by the scenario, in its own thread
            self.errors.append(f"{type(exc).__name__}: {exc}")

    def run(self, deadline, grace):
        """Start every thread and wait for them. Returns how many were still running `grace`
        seconds after the deadline, and notes for each the calls it was in."""
        self.barrier = threading.Barrier(len(self.threads))
        with AT_WORK_LOCK:  # a crew inside another's thread can end after it: the last one puts the interval back
            AT_WORK.append(sys.getswitchinterval())
            sys.setswitchinterval(SWITCH)
        try:
            for t in self.threads:
                t.start()
            for t in self.threads:
                t.join(max(0.0, deadline + grace - time.monotonic()))
        finally:
            with AT_WORK_LOCK:
                usual = AT_WORK.pop()  # of the last crew to end this is the first one's: what was usual
                if not AT_WORK:
                    sys.setswitchinterval(usual)
        alive = [t for t in self.threads if t.is_alive()]
        STUCK.extend(noted(alive))
        return len(alive)


def noted(threads):
    """For each thread 'job: innermost call:line < its caller ...', six calls at most.

    No collection begins in here. CPython 3.11 makes the frame object of a caller when f_back is
    first read, and holds a pointer into the other thread's stack while it allocates. A collection
    begun by that allocation runs finalizers; one that gives up the GIL lets the thread return and
    end, and the getter then reads memory that has been given back. sys._current_frames allocates
    under a lock that an ending thread needs, which the same collection turns into a deadlock."""
    collecting, notes = gc.isenabled(), []
    gc.disable()
    try:
        frames = sys._current_frames()
        for t in threads:
            frame, calls = frames.get(t.ident), []
            while frame is not None and len(calls) < 6:
                calls.append(f"{frame.f_code.co_name}:{frame.f_lineno}")
                frame = frame.f_back
            notes.append(f"{t.name}: " + " < ".join(calls))
    finally:
        if collecting:
            gc.enable()
    return notes


def take_stuck():
    """The threads noted by Crew.run since the last call (noted)."""
    taken = STUCK[:]
    STUCK.clear()
    return taken
