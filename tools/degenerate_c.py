#!/usr/bin/env python3
"""Planted defects that only the C harness can see (tools/degenerate.py covers the ones a
Python test sees). Each entry breaks one line of the core in a copy under out/degenerate-c/,
builds the C harness from that copy and runs the named tests: they must FAIL (exit 1, by failed
checks - a crash does not count). The working tree is not touched.

usage: degenerate_c.py [name ...]      (no names: all of them)
"""
import pathlib
import shutil
import subprocess
import sys

import harness_run

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "degenerate-c"
STORAGE = "core/rbf_storage.c"
FORK_WAITS = ("        while (__atomic_load_n(&rbf_registry.inside[place * RBF_FORK_PLACE_WORDS], "
              "__ATOMIC_SEQ_CST) != 0) sched_yield();\n")

VIEW, SCALABLE = "core/rbf_view.c", "core/rbf_scalable.c"

# name: (file under src/c, text to replace, replacement, filter for the tests to run, environment)
DEFECTS = {
    # --- SPEC 17 L15: the offsets of the *_var calls ---
    "var-hash-lets-an-offset-one-past-the-end": (
        "core/rbf_var.c", "        if (end < begin || end > v->data_len) return RBF_E_OFFSETS;",
        "        if (end < begin || end > v->data_len + 1) return RBF_E_OFFSETS;", "changed_after_the_check", {}),
    "var-hash-starts-one-offset-late": (
        "core/rbf_var.c", "    uint64_t begin = rbf_var_load(v->offsets, v->width, first);",
        "    uint64_t begin = rbf_var_load(v->offsets, v->width, first + 1);", "the_offsets_describe", {}),
    "var-open-names-the-offset-before": (
        "core/rbf_var.c", "        if (here < before) return rbf_var_refuse(v, RBF_VAR_ORDER, i);",
        "        if (here < before) return rbf_var_refuse(v, RBF_VAR_ORDER, i - 1);", "refused_with_the_place", {}),
    "var-open-takes-a-ragged-length": (
        "core/rbf_var.c", "    if (offsets_len % width != 0) return rbf_var_refuse(v, RBF_VAR_LENGTH, 0);\n", "",
        "refused_with_the_place", {}),
    "var-open-takes-a-first-offset-past-the-keys": (
        "core/rbf_var.c", "    if (before > data_len) return rbf_var_refuse(v, RBF_VAR_RANGE, 0);\n", "",
        "refused_with_the_place", {}),
    # --- SPEC 17 L11, L18: the fork count, word-wise copies, the guard of a save ---
    "fork-not-counted": (STORAGE, "    __atomic_fetch_add(&rbf_registry.epoch, 1, __ATOMIC_SEQ_CST);\n", "",
                         "fork_count", {}),
    "fork-counted-in-the-parent": (
        STORAGE, "static void rbf_registry_in_parent(void) {\n",
        "static void rbf_registry_in_parent(void) {\n"
        "    __atomic_fetch_add(&rbf_registry.epoch, 1, __ATOMIC_SEQ_CST);\n", "fork_count", {}),
    # --- SPEC 17 L21: no fork while a thread is inside a hold ---
    "fork-does-not-wait-for-a-hold": (STORAGE, FORK_WAITS, "        (void)place;\n", "inside_a_hold", {}),
    "fork-does-not-wait-between-two-changes": (STORAGE, FORK_WAITS, "        (void)place;\n",
                                               "inside_one_hold", {}),
    "hold-begins-during-a-fork": (
        STORAGE, "        if (__atomic_load_n(&rbf_registry.forking, __ATOMIC_SEQ_CST) == 0) return inside;\n",
        "        if (inside != NULL) return inside;\n", "inside_one_hold", {}),
    "fork-stays-under-way-in-the-parent": (
        STORAGE, "    __atomic_fetch_sub(&rbf_registry.forking, 1, __ATOMIC_SEQ_CST);\n}", "}", "inside_a_hold", {}),
    "words-copied-one-short": ("core/rbf_atomic.h", "    for (size_t i = 0; i < n; i++) {\n        uint64_t word",
                               "    for (size_t i = 0; i + 1 < n; i++) {\n        uint64_t word", "words_are_copied",
                               {}),
    "words-zeroed-one-too-many": (
        "core/rbf_atomic.h", "    for (size_t i = 0; i < n; i++) rbf_word_store(&words[i], 0);",
        "    for (size_t i = 0; i <= n; i++) rbf_word_store(&words[i], 0);", "words_are_copied", {}),
    "shared-snapshot-copies-half": ("core/rbf_format.c",
                                    "rbf_words_copy(out + RBF_HEADER_BYTES, words, (size_t)(p->payload_bytes / 8));",
                                    "rbf_words_copy(out + RBF_HEADER_BYTES, words, (size_t)(p->payload_bytes / 16));",
                                    "copied_word_by_word", {}),
    "guard-held-while-the-block-is-written": (
        "core/rbf_snapfile.c",
        "        if (guard != NULL) guard->leave(guard->owner);\n        rbf_checksum_update(&sum, block, n);\n"
        "        if (rbf_sys_pwrite_full(fd, block, n, (off_t)(RBF_HEADER_BYTES + done)) != 0) goto out;\n",
        "        rbf_checksum_update(&sum, block, n);\n"
        "        if (rbf_sys_pwrite_full(fd, block, n, (off_t)(RBF_HEADER_BYTES + done)) != 0) goto out;\n"
        "        if (guard != NULL) guard->leave(guard->owner);\n", "guarded_save", {}),
    "guard-entered-once-for-the-whole-payload": (
        "core/rbf_snapfile.c", "        if (guard != NULL) guard->enter(guard->owner);\n",
        "        if (guard != NULL && done == 0) guard->enter(guard->owner);\n", "guarded_save", {}),
    "clear-wipes-the-first-stage-only": (
        SCALABLE, "    for (uint32_t i = 0; i < count; i++) {\n        rbf_words_zero(",
        "    for (uint32_t i = 0; i < count && i < 1; i++) {\n        rbf_words_zero(", "taken_into_use_again", {}),
    # --- SPEC 17 L4, L5: views, and counts read once ---
    "view-stage-bits-misplaced": (VIEW, "stage->bits = payload + at + 8 + RBF_HEADER_BYTES;",
                                  "stage->bits = payload + at + 8;", "view_of_a_scalable", {}),
    "view-accepts-damaged-stages": (VIEW, "        status = rbf_scalable_check(&outer, payload);\n",
                                    "", "view_refuses_damaged_stages", {}),
    "view-not-cleared-before-it-is-filled": (VIEW, "    memset(v, 0, sizeof *v);\n", "", "view_refuses_what_a_copy",
                                             {}),
    "lookups-take-the-scalar-path-only": (
        "core/rbf_probe.c", "    if (rbf_cpu_impl() == RBF_IMPL_AVX2) {\n        return RBF_PROBE_NAME(",
        "    if (rbf_cpu_impl() == RBF_IMPL_SCALAR) {\n        return RBF_PROBE_NAME(", "takes_the_avx2_path", {}),
    "stage-count-read-again": (SCALABLE, "stage->inserted = seen != NULL ? seen[i] : rbf_get64(payload);",
                               "stage->inserted = seen == NULL ? seen[i] : rbf_get64(payload);",
                               "stage_count_changed", {}),
    "stage-count-not-handed-on": (SCALABLE, "        if (seen != NULL) seen[i] = inserted;\n",
                                  "        if (seen != NULL) seen[i] = p.capacity;\n", "stage_count_changed", {}),
    "header-read-again-after-its-copy": ("core/rbf_format.c", "rbf_header_decode_own(own, &decoded, &file_type);",
                                         "rbf_header_decode_own(data, &decoded, &file_type);", "header_rewritten", {}),
    "blocked-constants-equal": ("core/rbf_const.h", "#define RBF_BLOCKED_C1 UINT32_C(0x34295163)",
                                "#define RBF_BLOCKED_C1 UINT32_C(0x730906C3)", "half_block", {"RBF_STATS": "1"}),
    "temp-file-left-behind": (STORAGE, "    if (named) unlink(temp);\n", "    if (named) (void)temp;\n",
                              "every_failing_system_call_of_create", {}),
    "linked-file-left-behind": (STORAGE, "    if (linked) unlink(path);\n", "    if (linked) (void)path;\n",
                                "every_failing_system_call_of_create", {}),
    "errno-lost-in-cleanup": (STORAGE, "    rbf_file_init(f);\n    errno = saved;\n}",
                              "    rbf_file_init(f);\n    errno = saved * 0;\n}", "every_failing_system_call", {}),
    "registry-keeps-old-head": (STORAGE, "        if (rbf_registry.head == f) rbf_registry.head = f->next;\n", "",
                                "registry_is_right", {}),
    "registry-drops-the-tail": (STORAGE, "        if (f->prev != NULL) f->prev->next = f->next;\n",
                                "        if (f->prev != NULL) f->prev->next = NULL;\n", "registry_is_right", {}),
    "registry-keeps-back-link": (STORAGE, "        if (f->next != NULL) f->next->prev = f->prev;\n", "",
                                 "registry_is_right", {}),
    "no-guard-page": (STORAGE, "rbf_sys_mmap(NULL, mapped + page, PROT_NONE,",
                      "rbf_sys_mmap(NULL, mapped + page, PROT_READ,", "mapping_ends", {}),
    "stale-path-accepted": (STORAGE, "at_path.st_ino != st.st_ino", "at_path.st_ino == 0", "path_replaced", {}),
    "nfs-allowed": (STORAGE, "    if (fs_type == RBF_NFS_SUPER_MAGIC) return RBF_E_NFS;\n", "", "nfs", {}),
    "reader-asks-to-reserve": (STORAGE, "if (!readonly && rbf_sys_fill_holes(f->fd, st.st_size) != 0 && errno",
                               "if (rbf_sys_fill_holes(f->fd, st.st_size) != 0 && !readonly && errno", "sparse", {}),
    "no-fallocate-fails-the-open": (STORAGE, "rbf_sys_fill_holes(f->fd, st.st_size) != 0 && errno != EOPNOTSUPP)",
                                    "rbf_sys_fill_holes(f->fd, st.st_size) != 0)", "reservation", {}),
    "reservation-not-asked-again": ("core/rbf_sysfile.c",
                                    "        rc = RBF_GLITCHED(RBF_SYS_FALLOCATE, fallocate(fd, 0, 0, bytes));\n"
                                    "    } while (rc != 0 && errno == EINTR);",
                                    "        rc = RBF_GLITCHED(RBF_SYS_FALLOCATE, fallocate(fd, 0, 0, bytes));\n"
                                    "    } while (0);", "reservation", {}),
    "snapshot-file-length-unchecked": ("core/rbf_snapfile.c",
                                       "    if ((uint64_t)st.st_size != rbf_snapshot_bytes(&found)) goto fail;\n", "",
                                       "terabytes", {}),
    "fork-child-keeps-descriptor": (STORAGE, "        close(f->fd);\n        f->fd = -1;\n        f->base",
                                    "        f->fd = -1;\n        f->base", "killed_writer", {}),
    # A writer that shows readers a word without bits it already had (for about a microsecond).
    "writer-shows-a-cleared-word": ("core/rbf_classic.c",
                                    "        rbf_word_store(&words[pos >> 6], old | bit);\n    }\n"
                                    "    return missing != 0;",
                                    "        rbf_word_store(&words[pos >> 6], 0);\n"
                                    "        for (volatile int spin = 0; spin < 300; spin++) {}\n"
                                    "        rbf_word_store(&words[pos >> 6], old | bit);\n    }\n"
                                    "    return missing != 0;",
                                    "readers_never_miss_a_key_added_by_a_single", {}),
    # The batch path of large filters (prefetch for writing): a batch that leaves its last key out.
    "large-batch-add-skips-a-key": ("core/rbf_classic.c", "size_t end = n - done < ahead ? n : done + ahead;\n"
                                    "        if (ahead < n) rbf_classic_prefetch_for_write(",
                                    "size_t end = n - done < ahead ? n : done + ahead - 1;\n"
                                    "        if (ahead < n) rbf_classic_prefetch_for_write(",
                                    "larger_than_the_cache", {}),
    "large-blocked-batch-counts-twice": ("core/rbf_blocked.c",
                                         "        added += rbf_blocked_add_run(words, nblocks, s, pairs + done,",
                                         "        added += 2 * rbf_blocked_add_run(words, nblocks, s, pairs + done,",
                                         "larger_than_the_cache", {}),
    "mapping-inherited-by-child": (STORAGE, "return rbf_sys_madvise(area, f->reserved_bytes, MADV_DONTFORK);",
                                   "return area == NULL ? rbf_sys_madvise(area, 0, 0) : 0;", "forked_child", {}),
}


def harness_command():
    """The command `make out/test_core` would run."""
    out = subprocess.run(["make", "-n", "-B", "out/test_core"], cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.strip().splitlines()[-1]


def run(name, command):
    rel, old, new, tests, env = DEFECTS[name]
    base = OUT / name
    if base.exists():
        shutil.rmtree(base)
    shutil.copytree(ROOT / "src" / "c", base / "c")
    text = (base / "c" / rel).read_text()
    if text.count(old) != 1:
        raise SystemExit(f"{name}: expected 1 occurrence of the text to break in {rel}, found {text.count(old)} "
                         "- the source changed, update this tool")
    (base / "c" / rel).write_text(text.replace(old, new))
    build = command.replace("-Isrc/c", f"-I{base / 'c'}").replace("-o out/test_core", f"-o {base / 'test_core'}")
    built = subprocess.run(build, shell=True, cwd=ROOT, capture_output=True, text=True, check=False)
    if built.returncode != 0:
        raise SystemExit(f"{name}: build failed\n{built.stderr[-1500:]}")
    done = harness_run.run([base / "test_core", tests], base / "tmp", cwd=ROOT, timeout=900,
                           env={"PATH": "/usr/bin:/bin", **env})
    last = (done.stdout.strip().splitlines() or ["(no output)"])[-1]
    detected = done.returncode == 1 and " 0 failures" not in last
    print(f"{'DETECTED' if detected else 'MISSED  '} {name}: exit {done.returncode}; {last}")
    return detected


def main(argv):
    names = argv[1:] or list(DEFECTS)
    unknown = [n for n in names if n not in DEFECTS]
    if unknown:
        raise SystemExit(f"unknown defect(s): {unknown}; known: {list(DEFECTS)}")
    command = harness_command()
    sound = subprocess.run(["make", "-s", "out/test_core"], cwd=ROOT, capture_output=True, text=True, check=False)
    if sound.returncode != 0:
        raise SystemExit(f"the unbroken harness does not build\n{sound.stderr[-1500:]}")
    for tests, env in sorted({(DEFECTS[n][3], tuple(DEFECTS[n][4].items())) for n in names}):
        clean = harness_run.run([ROOT / "out" / "test_core", tests], OUT / "tmp-control", cwd=ROOT, timeout=900,
                                env={"PATH": "/usr/bin:/bin", **dict(env)})
        if clean.returncode != 0 or " 0 failures" not in clean.stdout or clean.stdout.startswith("0 tests"):
            print(f"degenerate-c: CONTROL FAILED - the unbroken harness does not pass '{tests}'")
            return 1
    missed = [n for n in names if not run(n, command)]
    print(f"degenerate-c: {len(names) - len(missed)}/{len(names)} broken builds detected")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
