#!/usr/bin/env python3
"""Fuzz the decoders (H7) and show that the fuzzing can find something (H8).

usage: fuzz.py run [--seconds N] [--min-inputs N] [--keep]
       fuzz.py control [name ...]         (no names: every planted defect)
       fuzz.py control --one-per-harness  (the first planted defect of each harness: five)

run      builds the three harnesses of tests/fuzz/fuzz_decode.c (raw, sealed, fields), the one of
         tests/fuzz/fuzz_view.c (view) and the one of tests/fuzz/fuzz_var.c (var) and runs each for
         N seconds on a working copy of the corpus: the generated seeds, tests/fuzz/regressions/
         and the committed corpus tests/fuzz/corpus/<harness>/. It passes only if libFuzzer exits
         0, no artifact was written, at least the floor of inputs was executed (--min-inputs, or
         FLOOR_PER_SECOND of the harness times N) and the harness reports that its accepting side
         was reached (a snapshot, a live image and a Scalable snapshot; for view: a view, and one
         over a Scalable snapshot; for var: offsets accepted, and offsets changed afterwards both
         refused and hashed): a run that reached nothing proves nothing.
         --keep: after a clean run, the inputs that reach code the committed corpus does not are
         added to tests/fuzz/corpus/<harness>/ (libFuzzer -merge=1). Commit them: the next run
         starts from what this one learned.
control  breaks one line of a copy of the core under out/fuzz/planted/, builds the named harness
         from the copy and runs it: the defect must be reported within its budget, with the kind
         of report named here. The working tree is not touched.

`make fuzz-pr` is control --one-per-harness, then run --seconds 60. `make fuzz-nightly` is the same
control, then run --seconds 3600 --keep.
"""
import argparse
import pathlib
import re
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "fuzz"
REGRESSIONS = ROOT / "tests" / "fuzz" / "regressions"
CORPUS = ROOT / "tests" / "fuzz" / "corpus"          # committed, one directory a harness, grown by run --keep
HARNESSES = ("raw", "sealed", "fields", "view", "var")
RECIPE_FED = ("fields", "view")  # read a recipe (fz_build), not an image
# Inputs a second a harness must at least execute for its run to count. A quarter of what the five
# together did on four loaded cores of the development machine (FLOOR_MEASURED), so that a slower
# host passes and a harness that stalls does not.
FLOOR_MEASURED = {"raw": 1980, "sealed": 1940, "fields": 730, "view": 1420, "var": 35900}    # 8 December 2026
FLOOR_PER_SECOND = {name: rate // 4 for name, rate in FLOOR_MEASURED.items()}
VAR = "core/rbf_var.c"
FORMAT, SNAPFILE = "core/rbf_format.c", "core/rbf_snapfile.c"
# A read outside the image (near: a red zone; far: unmapped memory), and an index outside a table.
WILD_READ = r"AddressSanitizer: (heap-buffer-overflow|SEGV)"
TABLE_OVERRUN = r"runtime error: index -?\d+ out of bounds|AddressSanitizer: global-buffer-overflow"

# name: (file under src/c, text to break, replacement, harness that must find it, report expected, seconds)
PLANTED = {
    "snapshot-length-not-compared": (
        FORMAT, "    if (len != rbf_snapshot_bytes(&decoded)) return RBF_E_LENGTH;\n", "", "raw",
        WILD_READ, 60),
    "grid-bound-removed": (
        FORMAT, "if (grid < RBF_GRID_MIN || grid > RBF_GRID_USER_MAX) return RBF_E_FIELD;",
        "if (grid < RBF_GRID_MIN) return RBF_E_FIELD;", "sealed", TABLE_OVERRUN, 60),
    "grid-lower-bound-off-by-one": (                 # one value of 65,536 in a two-byte field behind the checksum
        FORMAT, "if (grid < RBF_GRID_MIN || grid > RBF_GRID_USER_MAX) return RBF_E_FIELD;",
        "if (grid + 1 < RBF_GRID_MIN || grid > RBF_GRID_USER_MAX) return RBF_E_FIELD;", "fields", TABLE_OVERRUN, 60),
    "units-not-compared": (
        FORMAT, "if (units != want.units || rbf_get64(in + 40) != want.payload_bytes)",
        "if (rbf_get64(in + 40) != want.payload_bytes)", "sealed", r"ORACLE", 60),
    "reserved-not-checked": (
        FORMAT, "        if (in[i] != 0) return RBF_E_FIELD;\n", "        (void)in;\n", "sealed", r"ORACLE", 60),
    "blocked-rate-bound-removed": (                  # a Blocked header with a rate Blocked does not take
        "core/rbf_params.c", "        if (p->grid < RBF_BLOCKED_GRID_MIN) return 0;", "", "fields", TABLE_OVERRUN, 60),
    "classic-probe-past-the-end": (                  # a valid filter whose probes leave it by up to 64 bits
        "core/rbf_classic.c", "    return rbf_mulhi(x, units);", "    return rbf_mulhi(x, units + 64);", "fields",
        r"AddressSanitizer: heap-buffer-overflow", 60),
    "counting-reads-the-wrong-word": (               # a valid Counting filter read at twice the word index
        "core/rbf_probe.c", "if (((RBF_PROBE_LOAD(words, pos >> 4) >> rbf_counter_shift(pos)) & 15) == 0) return 0;",
        "if (((RBF_PROBE_LOAD(words, pos >> 3) >> rbf_counter_shift(pos)) & 15) == 0) return 0;", "fields",
        r"AddressSanitizer: heap-buffer-overflow", 60),
    "view-stage-found-in-the-wrong-place": (         # a view whose later stages are looked for 8 bytes early
        "core/rbf_view.c", "at += 8 + rbf_snapshot_bytes(&stage->params);", "at += rbf_snapshot_bytes(&stage->params);",
        "view", r"ORACLE", 60),
    "view-reads-the-word-after": (                   # a view whose every word is the next one: the last is not ours
        "core/rbf_view.c", "memcpy(&word, bytes + 8 * index, sizeof word);",
        "memcpy(&word, bytes + 8 * index + 8, sizeof word);", "view", r"ORACLE|AddressSanitizer: heap-buffer-overflow",
        60),
    "view-trusts-the-buffer-for-its-size": (         # a view that reads its size from the caller's header again
        "core/rbf_view.c",
        "    if (v->count == 0) return (int)rbf_filter_contains_pairs_view(&v->params, v->payload, &h, 1, NULL);",
        "    if (v->count == 0) {\n        rbf_params now = v->params;\n        memcpy(&now.units, v->payload - 96, 8);"
        "\n        return (int)rbf_filter_contains_pairs_view(&now, v->payload, &h, 1, NULL);\n    }",
        "view", r"AddressSanitizer: (heap-buffer-overflow|SEGV)", 60),
    "scalable-count-not-checked": (                  # a Scalable snapshot whose stage counts are taken on trust
        "core/rbf_scalable.c",
        "        if (inserted > p.capacity || (i + 1 < outer->units && inserted != p.capacity)) return RBF_E_FIELD;\n",
        "", "fields", r"ORACLE", 60),
    "scalable-stage-checksum-not-checked": (
        "core/rbf_scalable.c",
        "        if (rbf_get64(bits + bytes) != rbf_checksum64(bits, bytes)) return RBF_E_PAYLOAD;\n", "", "sealed",
        r"ORACLE", 60),
    "var-order-not-checked": (                       # offsets that go back are taken for keys of 2^64 bytes
        VAR, "        if (here < before) return rbf_var_refuse(v, RBF_VAR_ORDER, i);\n", "", "var", r"ORACLE", 60),
    "var-hash-trusts-the-offsets": (                 # offsets changed after the check are followed where they lead
        VAR, "        if (end < begin || end > v->data_len) return RBF_E_OFFSETS;\n", "", "var",
        r"ORACLE|AddressSanitizer: (heap-buffer-overflow|SEGV|negative-size-param)", 60),
    "var-eight-byte-offsets-read-as-four": (
        VAR, "    memcpy(&wide, offsets + 8 * i, 8);", "    wide = 0;\n    memcpy(&wide, offsets + 8 * i, 4);", "var",
        r"ORACLE", 60),
    "descriptor-kept-on-refusal": (
        SNAPFILE, "    saved = errno;\n    close(s->fd);\n    s->fd = -1;", "    saved = errno;\n    s->fd = -1;",
        "raw", r"ORACLE", 60),
}


def sh(command, **kw):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False, **kw)


def fresh(path):
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def build_commands():
    """The commands `make` would run for the harnesses, by name."""
    out = {}
    for name in HARNESSES:
        dry = sh(["make", "-n", "-B", f"out/fuzz/fuzz_{name}"])
        lines = [line for line in dry.stdout.splitlines() if "tests/fuzz/fuzz_" in line]
        if dry.returncode != 0 or len(lines) != 1:
            raise SystemExit(f"cannot read the build command of fuzz_{name} from make\n{dry.stderr[-800:]}")
        out[name] = lines[0]
    return out


def recipes():
    """Seeds for the fields harness, which reads a recipe and not an image (see fz_build): one of
    16 bytes for each kind, file type and way of sizing, with a single edit that changes nothing
    (the version, set to 1). Short seeds keep the search on the recipe: with the 136-byte images
    of the other harnesses as seeds, most mutations fell on what the harness reads as payload, and
    a planted off-by-one behind a two-byte field was missed in one 60 s run of two."""
    edit = bytes([0, 0]) + (1).to_bytes(8, "little")
    for flags in range(32):  # bit 0: Blocked stages (Scalable), 1: live file, 2: sizes as declared, 3-4: kind
        yield bytes([flags, 0x40, 0x01, 0x10, 0x00, 1]) + edit
    for flags in (24, 25):   # Scalable filters with all 24 keys in: several stages
        yield bytes([flags, 0x40, 0x01, 0x00, 0x00, 24])


def var_seeds():
    """Seeds for the var harness (see tests/fuzz/fuzz_var.c): keys of a few lengths behind offsets of
    both widths, written as steps and as they come, with and without offsets changed afterwards."""
    for flags in range(32):
        width, raw, steps = 8 if flags & 1 else 4, flags & 16, (0, 3, 0, 5, 8, 1)
        ends = [sum(steps[:i + 1]) for i in range(len(steps))]
        offsets = b"".join(end.to_bytes(width, "little") for end in ends) if raw else bytes(steps)
        yield bytes([flags, len(steps), flags >> 2 & 3]) + offsets + bytes(range(65, 65 + ends[-1] + 4))


def corpus(directory, harness):
    """A working corpus: the generated seeds, the committed regression inputs and the committed corpus."""
    fresh(directory)
    if harness == "var":
        for n, seed in enumerate(var_seeds()):
            (directory / f"offsets-{n:02d}").write_bytes(seed)
    elif harness in RECIPE_FED:
        for n, recipe in enumerate(recipes()):  # view: a byte in front says where the image lies
            (directory / f"recipe-{n:02d}").write_bytes((bytes([n % 8]) if harness == "view" else b"") + recipe)
    else:
        seeded = sh([str(OUT / "seeds"), str(directory)])
        if seeded.returncode != 0 or not any(directory.iterdir()):
            raise SystemExit(f"the seed corpus could not be written\n{seeded.stderr[-800:]}")
    if REGRESSIONS.is_dir():
        for item in sorted(REGRESSIONS.iterdir()):
            shutil.copy(item, directory / f"regression-{item.name}")
    if (CORPUS / harness).is_dir():
        for item in sorted(CORPUS.joinpath(harness).iterdir()):
            shutil.copy(item, directory / f"kept-{item.name}")
    return directory


def keep(name, working):
    """Add to the committed corpus of a harness what `working` reaches and it does not. Returns
    (files added, files there now); raises SystemExit if libFuzzer's merge fails."""
    kept = CORPUS / name
    kept.mkdir(parents=True, exist_ok=True)
    before = {path.name for path in kept.iterdir()}
    merged = sh([str(OUT / f"fuzz_{name}"), "-merge=1", f"-max_len={MAX_LEN[name]}", str(kept), str(working)])
    if merged.returncode != 0:
        raise SystemExit(f"{name}: the corpus could not be merged\n{merged.stderr[-1500:]}")
    after = {path.name for path in kept.iterdir()}
    return len(after - before), len(after)


# The longest input each harness is given. A recipe is 6 bytes and up to three edits of 10: what
# follows only fills the payload, which is the other two harnesses' business, and every byte of it
# is a byte the search spends away from the fields.
MAX_LEN = {"raw": 4096, "sealed": 4096, "fields": 64, "view": 65, "var": 512}


def start(binary, directory, seconds, artifacts, log):
    harness = binary.name.split("_", 1)[1]
    command = [str(binary), str(directory), f"-max_total_time={seconds}", "-timeout=5", f"-max_len={MAX_LEN[harness]}",
               "-print_final_stats=1", f"-artifact_prefix={artifacts}/"]
    return subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=open(log, "w"))


def stats(text):
    """(inputs executed, snapshots accepted, live images accepted) from a harness log; 0 where absent.
    For the view harness: (inputs executed, views accepted, views over Scalable snapshots)."""
    ran = re.search(r"stat::number_of_executed_units:\s+(\d+)", text)
    seen = (re.search(r"fuzz: \d+ inputs, (\d+) snapshots accepted, (\d+) live images accepted", text)
            or re.search(r"fuzz: \d+ inputs, (\d+) views accepted, (\d+) of them over Scalable snapshots", text)
            or re.search(r"fuzz: \d+ inputs, (\d+) sets of offsets accepted, (\d+) changed sets refused", text))
    return (int(ran.group(1)) if ran else 0, *(map(int, seen.groups()) if seen else (0, 0)))


def judge_run(name, code, text, artifacts, min_inputs):
    """Why a clean-looking run does not count, or None if it does."""
    inputs, snapshots, lives = stats(text)
    scalable = re.search(r"fuzz: (\d+) of the snapshots were Scalable", text)
    if code != 0:
        return f"libFuzzer exited {code}"
    if artifacts:
        return f"artifacts written: {artifacts}"
    if inputs < min_inputs:
        return f"only {inputs} inputs executed (need {min_inputs})"
    if name == "view":
        if snapshots < 1 or lives < 1:
            return f"{snapshots} views accepted, {lives} over Scalable snapshots: the accepting side was not reached"
        return None
    if name == "var":
        hashed = re.search(r"fuzz: (\d+) changed sets were hashed", text)
        if snapshots < 1 or lives < 1 or not hashed or int(hashed.group(1)) < 1:
            return (f"{snapshots} sets of offsets accepted, {lives} changed sets refused, "
                    f"{hashed.group(1) if hashed else 0} hashed: a side of the offsets' checks was not reached")
        return None
    if snapshots < 1 or lives < 1:
        return f"{snapshots} snapshots and {lives} live images accepted: the decoders' accepting side was not reached"
    if not scalable or int(scalable.group(1)) < 1:
        return "no Scalable snapshot had its stages accepted: that decoder's accepting side was not reached"
    return None


def floor(name, seconds, min_inputs):
    """The inputs a harness must execute in a run of `seconds`."""
    return FLOOR_PER_SECOND[name] * seconds if min_inputs is None else min_inputs


def run(seconds, min_inputs, keeping=False):
    built = sh(["make", "-s", *(f"out/fuzz/fuzz_{name}" for name in HARNESSES), "out/fuzz/seeds"])
    if built.returncode != 0:
        raise SystemExit(f"the fuzz harnesses do not build\n{built.stderr[-1500:]}")
    jobs = {}
    for name in HARNESSES:
        artifacts = fresh(OUT / f"artifacts-{name}")
        log = OUT / f"{name}.log"
        process = start(OUT / f"fuzz_{name}", corpus(OUT / f"corpus-{name}", name), seconds, artifacts, log)
        jobs[name] = (process, artifacts, log)
    failed = False
    for name, (process, artifacts, log) in jobs.items():
        code = process.wait()
        text = log.read_text(errors="replace")
        why = judge_run(name, code, text, sorted(p.name for p in artifacts.iterdir()), floor(name, seconds, min_inputs))
        inputs, snapshots, lives = stats(text)
        reached = (f"{snapshots} views accepted, {lives} of them over Scalable snapshots" if name == "view"
                   else f"{snapshots} sets of offsets accepted, {lives} changed sets refused" if name == "var"
                   else f"{snapshots} snapshots and {lives} live images accepted")
        print(f"{'FAILED' if why else 'clean '} {name}: {inputs} inputs in {seconds} s, {reached}"
              + (f" - {why}; see {log.relative_to(ROOT)}" if why else ""))
        failed = failed or why is not None
    print(f"fuzz: {'FINDINGS' if failed else 'nothing reported'} ({seconds} s per harness)")
    if keeping and not failed:
        for name in HARNESSES:
            added, total = keep(name, OUT / f"corpus-{name}")
            print(f"kept {name}: {added} new input(s), {total} in {(CORPUS / name).relative_to(ROOT)}")
    return 1 if failed else 0


def one_per_harness():
    """The first planted defect of each harness, in the order of HARNESSES."""
    return [next(name for name, entry in PLANTED.items() if entry[3] == harness) for harness in HARNESSES]


def control(name, commands):
    rel, old, new, harness, expected, seconds = PLANTED[name]
    base = fresh(OUT / "planted" / name)
    shutil.copytree(ROOT / "src" / "c", base / "c")
    text = (base / "c" / rel).read_text()
    if text.count(old) != 1:
        raise SystemExit(f"{name}: expected 1 occurrence of the text to break in {rel}, found {text.count(old)} "
                         "- the source changed, update this tool")
    (base / "c" / rel).write_text(text.replace(old, new))
    binary = base / f"fuzz_{harness}"
    build = commands[harness].replace("-Isrc/c", f"-I{base / 'c'}")
    build = build.replace(f"-o out/fuzz/fuzz_{harness}", f"-o {binary}")
    built = sh(build, shell=True)
    if built.returncode != 0:
        raise SystemExit(f"{name}: build failed\n{built.stderr[-1500:]}")
    artifacts, log, began = fresh(base / "artifacts"), base / "fuzz.log", time.monotonic()
    code = start(binary, corpus(base / "corpus", harness), seconds, artifacts, log).wait()
    took, text = time.monotonic() - began, log.read_text(errors="replace")
    report = re.search(expected, text)
    detected = code != 0 and report is not None and any(artifacts.iterdir())
    what = report.group(0) if report else "no report of the expected kind"
    print(f"{'DETECTED' if detected else 'MISSED  '} {name} by {harness}: {what} after {took:.0f} s "
          f"(budget {seconds} s, exit {code})")
    return detected


def main(argv):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    one = sub.add_parser("run")
    one.add_argument("--seconds", type=int, default=120)
    one.add_argument("--min-inputs", type=int, default=None)
    one.add_argument("--keep", action="store_true")
    two = sub.add_parser("control")
    two.add_argument("names", nargs="*")
    two.add_argument("--one-per-harness", action="store_true")
    a = ap.parse_args(argv[1:])
    if a.mode == "run":
        return run(a.seconds, a.min_inputs, a.keep)
    if a.one_per_harness and a.names:
        raise SystemExit("control: give names or --one-per-harness, not both")
    names = one_per_harness() if a.one_per_harness else a.names or list(PLANTED)
    unknown = [n for n in names if n not in PLANTED]
    if unknown:
        raise SystemExit(f"unknown defect(s): {unknown}; known: {list(PLANTED)}")
    built = sh(["make", "-s", "out/fuzz/seeds"])
    if built.returncode != 0:
        raise SystemExit(f"the seed writer does not build\n{built.stderr[-1500:]}")
    commands = build_commands()
    missed = [n for n in names if not control(n, commands)]
    print(f"fuzz-control: {len(names) - len(missed)}/{len(names)} planted defects found")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
