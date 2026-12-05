"""Run a C test harness so that it can neither leave files behind nor fill the disk.

A harness that is killed (a timeout, a sanitizer report, a failed allocation) removes nothing, and
a broken build can ask for a file of any size: a mutant that got a size wrong once left 9 GiB in
the system's temporary directory. So the runners give each run a directory of its own under out/
and remove it however the run ends, and the kernel stops the harness at FILE_LIMIT bytes a file.
"""
import pathlib
import shutil
import subprocess
import sys

FILE_LIMIT = 1 << 30
# Python ignores SIGXFSZ and what is ignored stays ignored across exec: put the default back, so that
# the harness is stopped instead of being told EFBIG and carrying on.
_LAUNCH = ("import os, resource, signal, sys; resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[1]),) * 2); "
           "signal.signal(signal.SIGXFSZ, signal.SIG_DFL); os.execv(sys.argv[2], sys.argv[2:])")


def run(command, scratch, *, env, timeout=None, cwd=None, limit=FILE_LIMIT):
    """subprocess.run(command) with its output captured as text. The harness is told to keep its
    files in `scratch` (RBF_TEST_TMP): emptied before the run, gone after it. A file grown past
    `limit` bytes ends the harness with SIGXFSZ. Raises subprocess.TimeoutExpired as run() does."""
    scratch = pathlib.Path(scratch)
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    try:
        return subprocess.run([sys.executable, "-c", _LAUNCH, str(limit), *map(str, command)], capture_output=True,
                              text=True, timeout=timeout, cwd=cwd, env=dict(env, RBF_TEST_TMP=str(scratch)),
                              check=False)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
