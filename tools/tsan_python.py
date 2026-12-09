#!/usr/bin/env python3
"""A free-threaded CPython built with ThreadSanitizer, and the extension run under it (SPEC 17 L11).

    tsan_python.py build              fetch CPython, build it with clang -fsanitize=thread into out/tsan/
                                      (or into $RBF_TSAN_DIR; ten minutes or more, once)
    tsan_python.py ext                build the extension for it (RBF_BUILD=tsan) into out/tsan/ext
    tsan_python.py run SCRIPT [ARG..] run a script under it and count the sanitizer's reports
    tsan_python.py control            two planted races must each be reported, or a clean run means nothing

The interpreter is CPython's own free-threaded build with --with-thread-sanitizer; the only
suppressions are the file CPython ships for itself (Tools/tsan/suppressions_free_threading.txt).
`run` exits 0 only if the script did and the sanitizer wrote no report.

What ThreadSanitizer cannot see here, and what does see it instead:
  - a lock that is missing where every access is atomic: two writers then lose each other's bits
    without a data race in the sanitizer's sense. tools/gate4.py compares the bytes.
  - the AVX2 code of the Blocked filter: clang does not instrument 256-bit loads and stores.
"""
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = pathlib.Path(os.environ.get("RBF_TSAN_DIR") or ROOT / "out" / "tsan")  # about 1.5 GB once built
VERSION = "3.14.10"
URL = f"https://www.python.org/ftp/python/{VERSION}/Python-{VERSION}.tar.xz"
SOURCE = OUT / f"Python-{VERSION}"
PYTHON = OUT / "install" / "bin" / "python3"
EXT = OUT / "ext"
LOGS = OUT / "logs"
SUPPRESSIONS = SOURCE / "Tools" / "tsan" / "suppressions_free_threading.txt"

# name: (file under src/c, text to replace, replacement, script that makes two threads meet there)
CONTROLS = {
    # clear() as 1.0.0 had it: one memset under readers that load the same words
    "clear-by-memset": (
        "ext/ext_filter.c",
        "    rbf_words_zero(self->words, (size_t)(self->params.payload_bytes / 8)); /* readers may be loading them */",
        "    memset(self->words, 0, (size_t)self->params.payload_bytes);",
        "f = rbf.BloomFilter(200_000)\n"
        "run(lambda: [f.clear() for _ in range(300)],\n"
        "    lambda: [f.count_fixed(block, 8, domain='int') for _ in range(60)])"),
    # to_bytes() of a concurrent filter as 1.0.0 had it: one memcpy under writers that OR into the same words
    "snapshot-by-memcpy": (
        "ext/ext_object.c",
        "static inline int ext_is_shared(const ext_filter *self) { return self->concurrent || self->file_backed; }",
        "static inline int ext_is_shared(const ext_filter *self) { return 0 && self->concurrent; }",
        "f = rbf.BloomFilter(200_000, concurrent=True)\n"
        "run(lambda: [f.to_bytes() for _ in range(60)],\n"
        "    lambda: [f.add_fixed(block, 8, domain='int') for _ in range(60)])"),
}
CONTROL_PRELUDE = """
import array, threading
import rodmena_bloomfilter as rbf
block = array.array("q", range(50_000)).tobytes()


def run(*jobs):
    gate = threading.Barrier(len(jobs))
    threads = [threading.Thread(target=lambda job=job: (gate.wait(), job())) for job in jobs]
    [t.start() for t in threads]
    [t.join() for t in threads]


"""


def sh(command, cwd, env=None, log=None):
    """Run a command; its output goes to `log` (a path) or to ours. Stops this tool if it fails."""
    if log:
        with open(log, "w") as out:
            done = subprocess.run(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, check=False)
    else:
        done = subprocess.run(command, cwd=cwd, env=env, check=False)
    if done.returncode != 0:
        if log:         # on a CI node the log is gone with the container
            print(f"the last 40 lines of {log}:", file=sys.stderr)
            tail = pathlib.Path(log).read_text(errors="replace").splitlines()[-40:]
            print("\n".join(tail), file=sys.stderr, flush=True)
        raise SystemExit(f"{' '.join(map(str, command))}: exit {done.returncode}" + (f" (see {log})" if log else ""))


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    archive = OUT / URL.rsplit("/", 1)[1]
    if not archive.exists():
        print(f"fetching {URL}", flush=True)
        with urllib.request.urlopen(URL, timeout=120) as response, open(archive, "wb") as fh:  # https, a fixed address
            shutil.copyfileobj(response, fh)
    print(f"{archive.name}: sha256 {hashlib.sha256(archive.read_bytes()).hexdigest()}", flush=True)
    if not SOURCE.exists():
        with tarfile.open(archive) as tar:
            tar.extractall(OUT, filter="data")
    env = dict(os.environ, CC="clang", CXX="clang++", TMPDIR=str(OUT))
    sh(["./configure", "--disable-gil", "--with-thread-sanitizer", f"--prefix={OUT / 'install'}",
        "--with-ensurepip=install"], SOURCE, env, OUT / "configure.log")
    sh(["make", f"-j{os.cpu_count() or 2}"], SOURCE, env, OUT / "make.log")
    sh(["make", "install"], SOURCE, env, OUT / "install.log")
    sh([PYTHON, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "setuptools"], ROOT, tsan_env(None),
       OUT / "pip.log")
    sh([PYTHON, "-c", "import sys, sysconfig; print(sys.version); "
        "assert sysconfig.get_config_var('Py_GIL_DISABLED') == 1 and "
        "'-fsanitize=thread' in sysconfig.get_config_var('CONFIG_ARGS') + sysconfig.get_config_var('CFLAGS')"],
       ROOT, tsan_env(None))


def tsan_env(log_stem, lib=None):
    """The environment of a run under the sanitizer. Reports go to files `log_stem`.<pid>, or to
    stderr without one; either way the run goes on after a report, so that all of them are seen."""
    options = [f"suppressions={SUPPRESSIONS}", "halt_on_error=0", "exitcode=0", "history_size=7"]
    if log_stem:
        options.append(f"log_path={log_stem}")
    env = dict(os.environ, TSAN_OPTIONS=" ".join(options), PYTHON_GIL="0", TMPDIR=str(OUT))
    if lib:
        env["PYTHONPATH"] = str(lib)
    return env


def build_ext(lib, overlay=None):
    """Build the extension with the sanitized interpreter into `lib`; returns `lib`."""
    if not PYTHON.exists():
        raise SystemExit(f"{PYTHON} is missing: run `tsan_python.py build` first")
    if lib.exists():
        shutil.rmtree(lib)
    env = dict(tsan_env(None), RBF_BUILD="tsan", CC="clang")
    if overlay:
        env["RBF_OVERLAY"] = str(overlay)
    sh([PYTHON, "setup.py", "-q", "build_ext", "--build-lib", lib, "--build-temp", f"{lib}-tmp", "--force"], ROOT, env,
       f"{lib}-build.log")
    package = lib / "rodmena_bloomfilter"
    for source in (ROOT / "src" / "rodmena_bloomfilter").glob("*.py"):
        shutil.copy(source, package / source.name)
    return lib


def reports(stem):
    """(number of reports, the first one) in the log files of a run."""
    texts = [p.read_text(errors="replace") for p in sorted(LOGS.glob(f"{stem}.*"))]
    count = sum(t.count("WARNING: ThreadSanitizer") for t in texts)
    first = next((t[t.index("WARNING: ThreadSanitizer"):][:3000] for t in texts if "WARNING: ThreadSanitizer" in t), "")
    return count, first


def run_under(stem, lib, command):
    """Run `command` (after the interpreter) under the sanitizer. Returns (exit status, reports, first report)."""
    LOGS.mkdir(parents=True, exist_ok=True)
    for old in LOGS.glob(f"{stem}.*"):
        old.unlink()
    done = subprocess.run([PYTHON, *command], cwd=ROOT, env=tsan_env(LOGS / stem, lib), check=False)
    return (done.returncode, *reports(stem))


def run(command):
    status, count, first = run_under("run", EXT, command)
    print(f"tsan: exit {status}, {count} report(s) from ThreadSanitizer", flush=True)
    if count:
        print(first)
    return 0 if status == 0 and count == 0 else 1


def control():
    """Each planted race must be reported, and the same script on the unbroken build must not be."""
    missed = []
    for name, (rel, old, new, body) in CONTROLS.items():
        text = (ROOT / "src" / "c" / rel).read_text()
        if text.count(old) != 1:
            raise SystemExit(f"{name}: the text to replace occurs {text.count(old)} times in {rel}")
        overlay = OUT / "control" / name / "overlay"
        (overlay / rel).parent.mkdir(parents=True, exist_ok=True)
        (overlay / rel).write_text(text.replace(old, new))
        broken = build_ext(OUT / "control" / name / "lib", overlay)
        script = CONTROL_PRELUDE + body
        _, planted, first = run_under(f"control-{name}", broken, ["-c", script])
        _, clean, _ = run_under(f"control-{name}-clean", EXT, ["-c", script])
        ours = "rbf_" in first or "ext_" in first
        verdict = "DETECTED" if planted > 0 and ours and clean == 0 else "MISSED  "
        print(f"{verdict} {name}: {planted} report(s) on the broken build, {clean} on the unbroken one", flush=True)
        if verdict != "DETECTED":
            missed.append(name)
    print(f"tsan-control: {len(CONTROLS) - len(missed)}/{len(CONTROLS)} planted races reported", flush=True)
    return 1 if missed else 0


def main(argv):
    if argv[:1] == ["build"]:
        build()
        return 0
    if argv[:1] == ["ext"]:
        build_ext(EXT)
        return 0
    if argv[:1] == ["run"] and len(argv) > 1:
        return run(argv[1:])
    if argv[:1] == ["control"]:
        return control()
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
