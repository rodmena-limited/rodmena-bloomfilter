#!/usr/bin/env python3
"""SPEC 17 L13: a release build of the extension keeps no writable global of its own.

Reads the ELF file with readelf and lists every data symbol that lives in a writable section
(.data, .bss, .tdata, .tbss and their sub-sections). `nm` cannot do this: it prints the same
letter for a table that is read-only after relocation as for one that is written at run time.
Symbols in .data.rel.ro are read-only once the library is loaded and are not counted.

Exit status: 0 if every such symbol is on the allow-list, 1 otherwise, 2 if the file cannot be
judged - it has no symbol table (a stripped file would pass with nothing to look at) or readelf
could not read it.

usage: check_globals.py FILE.so [--list]
"""
import re
import subprocess
import sys

WRITABLE = (".data", ".bss", ".tdata", ".tbss")
READ_ONLY_AFTER_LOAD = (".data.rel.ro",)

# What a release build may keep, and why.
ALLOWED = {
    "ext_def": "the module definition: CPython writes its reference count and index into it",
    "rbf_registry": "file API: the open descriptors, so that a forked child can give them up",
    "rbf_temp_counter": "file API: makes the names of temporary files differ within one process",
}
# Put there by the compiler and the C runtime, not by this library.
TOOLCHAIN = re.compile(r"^(__cpu_model|__cpu_features2?|completed\.\d+|__dso_handle|__TMC_END__|__bss_start|_edata|_end"
                       r"|__data_start|data_start|dtor_idx\.\d+|object\.\d+|__JCR_END__|__JCR_LIST__"
                       r"|__EH_FRAME_BEGIN__|__frame_dummy_init_array_entry|__do_global_dtors_aux_fini_array_entry"
                       r"|__llvm_.*|__asan_.*|__ubsan_.*)$")


class Unreadable(Exception):
    """The file cannot be judged."""


def readelf(*args):
    done = subprocess.run(["readelf", "-W", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise Unreadable(done.stderr.strip() or "readelf failed")
    return done.stdout


def sections(path):
    """{section index: name}"""
    found = {}
    for line in readelf("-S", path).splitlines():
        match = re.match(r"\s*\[\s*(\d+)\]\s+(\S+)\s", line)
        if match:
            found[int(match.group(1))] = match.group(2)
    if not found:
        raise Unreadable("no section headers")
    return found


def is_writable(section):
    if section.startswith(READ_ONLY_AFTER_LOAD):
        return False
    return any(section == name or section.startswith(name + ".") for name in WRITABLE)


def writable_symbols(path):
    """[(name, section, size)] for every data symbol in a writable section, from .symtab."""
    names = sections(path)
    if ".symtab" not in names.values():
        raise Unreadable("no symbol table (.symtab): the file is stripped, so nothing can be shown")
    table = readelf("-s", path)
    start = table.find("Symbol table '.symtab'")
    found = []
    for line in table[start:].splitlines():
        # Num: Value Size Type Bind Vis Ndx Name
        match = re.match(r"\s*\d+:\s+[0-9a-f]+\s+(\d+|0x[0-9a-f]+)\s+(\w+)\s+\w+\s+\w+\s+(\d+)\s+(\S+)", line)
        if not match:
            continue
        size, kind, index, name = match.groups()
        section = names.get(int(index), "?")
        if kind in ("OBJECT", "TLS") and is_writable(section):
            found.append((name, section, int(size, 0)))
    return found


def offenders(path):
    return [entry for entry in writable_symbols(path)
            if entry[0] not in ALLOWED and not TOOLCHAIN.match(entry[0])]


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    path = argv[1]
    try:
        every = writable_symbols(path)
        bad = offenders(path)
    except Unreadable as error:
        print(f"globals: CANNOT JUDGE {path}: {error}")
        return 2
    if "--list" in argv:
        for name, section, size in sorted(every):
            mark = "ok " if (name, section, size) not in bad else "BAD"
            print(f"  {mark} {section:14} {size:6}  {name}")
    for name, section, size in bad:
        print(f"WRITABLE GLOBAL: {name} ({size} bytes in {section})")
    print(f"globals: {len(every)} writable data symbol(s), {len(bad)} outside the allow-list: {path}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
