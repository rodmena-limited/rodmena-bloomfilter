"""A forked child and the filters it inherits (SPEC 17 L18, S8).

fork() copies the process as it stands at one instant and gives the child one thread. A filter
that another thread was writing at that instant arrives with its lock taken or its writer
counted, and the thread that would undo either does not exist in the child. The child must
still be able to use and close such a filter. In 1.0.0 close() of a concurrent filter never
returned there.

Each case runs in a process of its own: two threads write without a pause, the main thread
forks, and every child adds a key, takes a snapshot and closes the filter with an alarm set -
beginning with a different one of the three from child to child. A child that hangs is killed by
the alarm, which its parent sees.
"""
import subprocess
import sys

import pytest

SCRIPT = r"""
import array, os, signal, sys, threading, time
import rodmena_bloomfilter as rbf

cls, concurrent, forks = getattr(rbf, sys.argv[1]), sys.argv[2] == "concurrent", int(sys.argv[3])
KEYS = 2_000_000
if cls is rbf.ScalableBloomFilter:
    f = cls(KEYS // 64, 0.01)                         # grows while it is written
else:
    f = cls(KEYS, 0.01, **({"concurrent": True} if concurrent else {}))
block = array.array("q", range(KEYS)).tobytes()       # 16 MB: one add_fixed call is thousands of write sections
stop = []


def write():
    while not stop:
        f.add_fixed(block, 8, domain="int")


writers = [threading.Thread(target=write) for _ in range(2)]
for w in writers:
    w.start()
while f.count_fixed(block[:8], 8, domain="int") == 0:  # the writers are at work
    pass
bad = []
for i in range(forks):
    pid = os.fork()
    if pid == 0:
        signal.alarm(30)                               # a child that hangs dies of SIGALRM
        code = 3
        try:
            if i % 3 == 1:                             # each of the three as the first thing the child does
                f.close()
                os._exit(0 if f.closed else 3)
            if i % 3 == 2:
                cls.from_bytes(f.to_bytes())
            f.add(b"added in the child")
            f.add_fixed(block[:80_000], 8, domain="int")   # more than 4096 bytes: from 3.13 under the filter's mutex
            held = b"added in the child" in f and f.count_fixed(block[:8], 8, domain="int") == 1
            again = cls.from_bytes(f.to_bytes())
            held = held and b"added in the child" in again
            if i == 0:                                 # a child of the child gets a filter this one has used
                grandchild = os.fork()
                if grandchild == 0:
                    signal.alarm(30)
                    f.add(b"and in its child")
                    f.close()
                    os._exit(0)
                held = held and os.waitpid(grandchild, 0)[1] == 0
            f.close()
            code = 0 if held and f.closed else 3
        finally:
            os._exit(code)
    status = os.waitpid(pid, 0)[1]
    if status != 0:
        bad.append(status)
        break
    time.sleep(0.003)
stop.append(True)
for w in writers:
    w.join()
whole = f.count_fixed(block, 8, domain="int") == KEYS and b"added in the child" not in f
print(f"children={i + 1} failed={bad} parent_whole={whole}")
"""

CASES = [("BloomFilter", "concurrent"), ("BloomFilter", "plain"), ("BlockedBloomFilter", "concurrent"),
         ("BlockedBloomFilter", "plain"), ("CountingBloomFilter", "plain"), ("ScalableBloomFilter", "plain")]


@pytest.mark.parametrize(("cls", "mode"), CASES, ids=[f"{c}-{m}" for c, m in CASES])
def test_a_child_forked_while_other_threads_write_can_add_snapshot_and_close(cls, mode):
    done = subprocess.run([sys.executable, "-W", "ignore::DeprecationWarning", "-c", SCRIPT, cls, mode, "25"],
                          capture_output=True, text=True, timeout=600, check=False)
    assert done.stdout.strip() == "children=25 failed=[] parent_whole=True", done.stdout + done.stderr[-2000:]
    assert done.returncode == 0


# A Scalable filter keeps a count of the keys in each stage beside the stage's bits. A fork that
# lands between the two changes of one add, or half-way through a clear, would hand the child a
# filter that no sequence of calls produces (SPEC 17 L21). Pipeline 8826 of the house CI met one
# in one child of 25 with the script above: its snapshot was refused.
#
# One thread adds the same keys in the same order, again and again, and clears the filter after
# each round. Whatever instant a fork takes, the child's filter must then be the filter that a
# first part of those keys gives: the child reads from its snapshot how many keys are counted,
# adds keys in order to a new filter until as many are counted there, and compares the bytes.
SCALABLE = r"""
import array, os, signal, sys, threading, time
import rodmena_bloomfilter as rbf

forks = int(sys.argv[1])
KEYS, STEP, FIRST = 102_400, 1024, 20_000             # three stages by the end of a round
BLOCK = memoryview(array.array("q", range(KEYS)).tobytes())
f = rbf.ScalableBloomFilter(FIRST, 0.01, seed=11)
stop = []


def write():
    # One call for all the keys: it runs for milliseconds without the thread state, so a fork
    # finds it at work. After a short call the thread would be waiting for the GIL, which the
    # forking thread holds, and nothing would be half done.
    while not stop:
        f.add_fixed(BLOCK, 8, domain="int")
        f.clear()


def counted(snapshot):
    # the keys counted in the stages: a count of 8 bytes before each stage's own snapshot
    at, count = 128, 0
    while at < len(snapshot) - 8:
        count += int.from_bytes(snapshot[at:at + 8], "little")
        at += 8 + 128 + int.from_bytes(snapshot[at + 48:at + 56], "little") + 8
    return count


def rebuilt(want):
    g, have, at = rbf.ScalableBloomFilter(FIRST, 0.01, seed=11), 0, 0
    while want - have >= STEP and at < KEYS:
        have += g.add_fixed(BLOCK[at * 8:(at + STEP) * 8], 8, domain="int")
        at += STEP
    while have < want and at < KEYS:
        have += g.add_fixed(BLOCK[at * 8:at * 8 + 8], 8, domain="int")
        at += 1
    return g.to_bytes()


writer = threading.Thread(target=write)
writer.start()
time.sleep(0.05)
seen = {"whole": 0, "refused": 0, "differs": 0, "other": 0}
for i in range(forks):
    pid = os.fork()
    if pid == 0:
        signal.alarm(60)
        code = 3
        try:
            snapshot = f.to_bytes()
            rbf.ScalableBloomFilter.from_bytes(snapshot)
            code = 0 if rebuilt(counted(snapshot)) == snapshot else 5
            f.add(b"added in the child")
            f.close()
        except rbf.CorruptFilterError:
            code = 4
        finally:
            os._exit(code)
    status = os.waitpid(pid, 0)[1]
    seen[{0: "whole", 4 << 8: "refused", 5 << 8: "differs"}.get(status, "other")] += 1
    time.sleep(0.003)
stop.append(True)
writer.join()
stages = rbf.ScalableBloomFilter.from_bytes(rebuilt(KEYS)).num_stages    # what a round goes through
print(f"children={forks} {seen} stages={stages}")
"""


def test_a_child_forked_while_a_scalable_filter_is_changed_gets_a_filter_that_its_keys_give():
    done = subprocess.run([sys.executable, "-W", "ignore::DeprecationWarning", "-c", SCALABLE, "40"],
                          capture_output=True, text=True, timeout=600, check=False)
    want = "children=40 {'whole': 40, 'refused': 0, 'differs': 0, 'other': 0} stages=3"
    assert done.stdout.strip() == want, done.stdout + done.stderr[-2000:]
    assert done.returncode == 0
