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
