"""Helpers for the file-backed filter tests. None of them uses the library."""
import fcntl
import gc
import os
import subprocess
import sys
import textwrap


def read(path):
    """The file's bytes, or b"" if there is no such file (so a missing file fails an assert)."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


def open_fds():
    """How many descriptors this process has open. Garbage is collected first: a handle left in a
    reference cycle by an earlier test (a traceback holds its frame) would otherwise be closed
    at some later moment of the collector's choosing, and change the count under a test."""
    gc.collect()
    return len(os.listdir("/proc/self/fd"))


def unlocked(path):
    """True if no process holds a lock on the file (asked through a descriptor of our own)."""
    assert os.path.exists(path), f"no file at {path}"
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


PRELUDE = """
import array, os, signal, sys, time
from rodmena_bloomfilter import BlockedBloomFilter, BloomFilter, LockedError, ReadOnlyError
CLASSES = {"BloomFilter": BloomFilter, "BlockedBloomFilter": BlockedBloomFilter}
def ints(start, n):
    return array.array("q", range(start, start + n)).tobytes()
"""


def spawn(script, *args):
    """Start another Python process running `script` (after PRELUDE) with pipes on stdin/stdout."""
    return subprocess.Popen([sys.executable, "-c", PRELUDE + textwrap.dedent(script), *map(str, args)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def run(script, *args, timeout=120):
    """Run a script to its end: (exit code, stdout, stderr). One that does not end in time is
    killed and reported with "timeout" for its exit code, so the caller's assert fails on it."""
    child = spawn(script, *args)
    try:
        out, err = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        child.kill()
        out, err = child.communicate()
        return "timeout", out.strip(), err.strip()
    return child.returncode, out.strip(), err.strip()
