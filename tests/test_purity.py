"""The in-memory API touches nothing outside the process (SPEC 17 L14).

A process that only makes filters, adds to them, asks them, takes snapshots in memory and reads
them back is run under strace. Between two markers it may make memory calls and nothing else: no
file, no socket, no child process, no thread. A file the interpreter itself reads there would
have to be allowed by its exact path in INTERPRETER_FILES; on CPython 3.10, 3.13 and 3.14t on
Linux there is none, and the list is empty. Three controls show the check can fail: a save() to
a file, a socket and a thread each make it report.

The file API (create, open, save, load, flush) does file I/O: that is what it is for, and it is
not part of the in-memory subset.

The second half reads the extension's imported symbols: it must not link against a socket call
or anything that starts a thread or a process.
"""
import os
import re
import shutil
import subprocess
import sys
import sysconfig

import pytest

import rodmena_bloomfilter
from rodmena_bloomfilter import _ext

STRACE = shutil.which("strace")
BEGIN, END = "/rbf-purity-begin", "/rbf-purity-end"
PRELUDE = """
import array, os, pickle, socket, struct, threading
from rodmena_bloomfilter import (BlockedBloomFilter, BloomFilter, CountingBloomFilter, FilterView,
                                 ScalableBloomFilter)
block = array.array("q", range(20_000)).tobytes()            # 160,000 bytes: the *_fixed calls detach
values = [b"k%d" % i for i in range(3000)]
ends = [0]
for value in values:
    ends.append(ends[-1] + len(value))
offsets, data = struct.pack(f"<{len(ends)}I", *ends), b"".join(values)
path = @PATH@


def marker(name):
    try:
        os.stat(name)
    except OSError:
        pass


def in_memory():
    for make in (lambda: BloomFilter(2_000_000), lambda: BloomFilter(50_000, concurrent=True),
                 lambda: BlockedBloomFilter(2_000_000), lambda: BlockedBloomFilter(50_000, concurrent=True),
                 lambda: CountingBloomFilter(500_000), lambda: ScalableBloomFilter(1000)):
        f = make()
        f.add(b"a"), f.add("b"), f.add(3), f.add(b"x" * 10_000), f.update(values)
        assert b"a" in f and all(f.contains_many(values))
        f.add_fixed(block, 8, domain="int"), f.contains_fixed(block, 8, domain="int"), f.count_fixed(block, 8)
        f.add_var(offsets, data), f.contains_var(offsets, data), f.count_var(offsets, data)
        snapshot = f.to_bytes()
        g, h, i = type(f).from_bytes(snapshot), f.copy(), pickle.loads(pickle.dumps(f))
        view = FilterView(snapshot)
        assert b"a" in view and view.count_fixed(block, 8, domain="int") == 20_000
        view.contains_many(values), view.contains_var(offsets, data), view.count_var(offsets, data), view.close()
        f.estimate_count(), f.estimated_fpr(), repr(f), f.capacity, f.size_in_bytes
        if isinstance(f, CountingBloomFilter):
            f.remove(b"a")
        if isinstance(f, (BloomFilter, BlockedBloomFilter)) and not f.concurrent:
            f |= g
            f &= g
            (f | g), (f & g)
        if not getattr(f, "concurrent", False):
            f.clear()
        for each in (f, g, h, i):
            each.close()
    return "done"


marker(@BEGIN@)
"""
ENDING = f"\nmarker({END!r})\n"

# Calls that stay inside the process: memory, time, and waiting on its own locks.
INSIDE = {"mmap", "munmap", "mremap", "brk", "madvise", "mprotect", "futex", "sched_yield", "clock_gettime",
          "rt_sigprocmask", "rt_sigaction", "getpid", "gettid"}
# Files the interpreter itself reads there, by exact path: none on the interpreters this was run on.
INTERPRETER_FILES = frozenset()
ON_ITS_FILES = {"read", "pread64", "fstat", "newfstatat", "lseek", "close"}
LINE = re.compile(r"^\d+\s+(?P<name>\w+)\((?P<args>.*?)(?:\)\s+= (?P<result>\S+).*|<unfinished \.\.\.>)$")


def traced(body, tmp_path):
    """The system calls between the two markers of a process that runs PRELUDE, `body` and ENDING:
    (name, arguments, result) each. Skips where strace cannot trace."""
    if STRACE is None:
        pytest.skip("NOT RUN: strace is not installed")
    log = tmp_path / "trace.log"
    prelude = PRELUDE.replace("@PATH@", repr(str(tmp_path / "saved.rbf"))).replace("@BEGIN@", repr(BEGIN))
    script = prelude + body + ENDING
    done = subprocess.run([STRACE, "-f", "-qq", "-o", str(log), sys.executable, "-c", script], capture_output=True,
                          text=True, timeout=600, check=False)
    if not log.exists() or "ptrace" in done.stderr or "Operation not permitted" in done.stderr:
        pytest.skip(f"NOT RUN: strace may not trace here ({done.stderr.strip()[:80]})")
    assert done.returncode == 0, done.stderr[-2000:]
    lines = log.read_text(errors="replace").splitlines()
    begin = [n for n, line in enumerate(lines) if BEGIN in line]
    end = [n for n, line in enumerate(lines) if END in line]
    assert len(begin) == 1 and len(end) == 1 and begin[0] < end[0], "the markers are not in the trace"
    calls = []
    for line in lines[begin[0] + 1:end[0]]:
        if "resumed>" in line or line.split(None, 1)[1].startswith(("---", "+++")):
            continue                                         # the second half of a call, a signal, an exit
        match = LINE.match(line)
        assert match, f"a line of the trace was not understood: {line!r}"
        calls.append((match["name"], match["args"], match["result"]))
    return calls


def outside(calls, allowed=INTERPRETER_FILES):
    """The calls that reach outside the process, as 'name(arguments)'. A file in `allowed` may be
    opened for reading, read and closed."""
    found, its_files = [], set()
    for name, args, result in calls:
        if name == "mmap" and "MAP_ANONYMOUS" not in args:
            found.append(f"{name}({args})")                  # a file mapped
        elif name in INSIDE:
            continue
        elif name in ("open", "openat") and any(f'"{path}"' in args for path in allowed):
            if "O_RDONLY" not in args:
                found.append(f"{name}({args})")
            elif result is not None and result.isdigit():
                its_files.add(result)
        elif name in ON_ITS_FILES and args.split(",", 1)[0] in its_files:
            if name == "close":
                its_files.discard(args.split(",", 1)[0])
        else:
            found.append(f"{name}({args})")
    return found


def test_the_in_memory_api_of_every_class_makes_no_call_that_leaves_the_process(tmp_path):
    calls = traced("assert in_memory() == 'done'", tmp_path)
    assert outside(calls) == []
    # the trace is of the work: filters of 2.4 MiB were asked for from the system between the markers
    big = [args for name, args, _ in calls if name == "mmap" and re.match(r"NULL, (\d+),", args)
           and int(re.match(r"NULL, (\d+),", args)[1]) >= 2_000_000]
    assert len(big) >= 4, calls[:20]
    assert not [name for name, _, _ in calls if name in ("clone", "clone3", "fork", "vfork", "execve")]


CONTROLS = {
    "a file is written": ("f = BloomFilter(1000)\nf.add(b'a')\nf.save(path)", r"^pwrite64\(\d+, "),
    "a socket is opened": ("socket.socket(socket.AF_INET, socket.SOCK_DGRAM).close()", r"^socket\("),
    "a thread is started": ("t = threading.Thread(target=in_memory)\nt.start()\nt.join()", r"^clone3?\("),
}


@pytest.mark.parametrize("name", list(CONTROLS))
def test_the_check_reports_what_it_is_there_to_report(name, tmp_path):
    body, expected = CONTROLS[name]
    found = outside(traced(body, tmp_path))
    assert any(re.search(expected, call) for call in found), found


def test_a_file_of_the_interpreters_own_is_allowed_by_its_exact_path_and_only_for_reading():
    own = [("openat", 'AT_FDCWD, "/proc/self/status", O_RDONLY|O_CLOEXEC', "3"), ("read", "3, \"Name\", 4096", "20"),
           ("close", "3", "0")]
    allowed = {"/proc/self/status"}
    assert outside(own, allowed) == []
    assert len(outside(own)) == 3                                    # and nothing is allowed that is not listed
    assert outside([("openat", 'AT_FDCWD, "/proc/self/statusx", O_RDONLY', "3")], allowed) != []
    assert outside([("openat", 'AT_FDCWD, "/proc/self/status", O_WRONLY', "3")], allowed) != []
    assert outside([*own, ("read", '3, "", 10', "0")], allowed) == ['read(3, "", 10)']    # 3 is another file by now
    assert outside([("read", "4, \"\", 10", "0")]) != [] and outside([("write", "1, \"x\", 1", "1")]) != []
    assert outside([("mmap", "NULL, 4096, PROT_READ, MAP_PRIVATE, 3, 0", "0x7f")]) != []
    assert outside([("mmap", "NULL, 4096, PROT_READ|PROT_WRITE, MAP_PRIVATE|MAP_ANONYMOUS, -1, 0", "0x7f")]) == []
    assert outside([("connect", "3, {sa_family=AF_INET}, 16", "0")]) != [] and outside([("clone3", "{}", "9")]) != []


# What an extension that keeps to itself does not link against: sockets, name lookups, threads, processes.
FORBIDDEN = re.compile(r"^(socket|socketpair|connect|bind|listen|accept4?|send|sendto|sendmsg|recv|recvfrom|recvmsg|"
                       r"getaddrinfo|gethostbyname.*|pthread_create|clone3?|fork|vfork|posix_spawnp?|exec[lv]p?e?|"
                       r"system|popen|dlopen)$")


def imported(path):
    """The names a shared object imports. None if readelf cannot be run."""
    if shutil.which("readelf") is None:
        return None
    done = subprocess.run(["readelf", "-W", "--dyn-syms", str(path)], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return {fields[7].split("@")[0] for fields in map(str.split, done.stdout.splitlines())
            if len(fields) >= 8 and fields[6] == "UND"}


def test_the_extension_imports_no_socket_and_nothing_that_starts_a_thread_or_a_process():
    names = imported(_ext.__file__)
    if names is None:
        pytest.skip("NOT RUN: readelf is not installed")
    assert len(names) > 20 and "PyModuleDef_Init" in names and names & {"mmap", "mmap64"}
    assert sorted(name for name in names if FORBIDDEN.match(name)) == []
    # The check sees such imports where they are: in the interpreter, whose socket and subprocess
    # modules are files of their own, or part of its library, or of the program itself.
    library = os.path.join(sysconfig.get_config_var("LIBDIR") or "", sysconfig.get_config_var("INSTSONAME") or "-")
    files = [os.path.realpath(sys.executable), library,
             *(getattr(__import__(module), "__file__", None) for module in ("_socket", "_posixsubprocess"))]
    seen = set()
    for file in files:
        if file and os.path.isfile(file):
            seen |= {name for name in imported(file) if FORBIDDEN.match(name)}
    assert {"socket", "pthread_create"} <= seen and seen & {"fork", "vfork", "execve", "execv"}, (files, seen)
    assert os.path.dirname(_ext.__file__) == os.path.dirname(rodmena_bloomfilter.__file__)
