#!/usr/bin/env python3
"""Q5: no hand-written source file may exceed 500 lines.

Vendored, generated and fixture files are exempt. Exit status 1 on any offender.
"""
import pathlib
import sys

LIMIT = 500
SUFFIXES = {".c", ".h", ".inc", ".py", ".pyi", ".sh"}
SCAN_DIRS = ("src", "tests", "tools", "bench")
EXEMPT_PARTS = ("src/c/vendor/", "src/c/gen/", "tests/fixtures/")


def offenders(root, limit=LIMIT):
    """Return [(relative_path, line_count)] for files over the limit."""
    root = pathlib.Path(root)
    paths = [root / "setup.py"] if (root / "setup.py").exists() else []
    for d in SCAN_DIRS:
        if (root / d).is_dir():
            paths += [p for p in (root / d).rglob("*") if p.is_file() and p.suffix in SUFFIXES]
    found = []
    for p in sorted(paths):
        rel = p.relative_to(root).as_posix()
        if any(part in rel for part in EXEMPT_PARTS) or "/." in "/" + rel:
            continue
        n = len(p.read_text(errors="replace").splitlines())
        if n > limit:
            found.append((rel, n))
    return found


def main(argv):
    root = argv[1] if len(argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
    bad = offenders(root)
    for rel, n in bad:
        print(f"OVER LIMIT: {rel}: {n} lines (limit {LIMIT})")
    print(f"line cap: {len(bad)} file(s) over {LIMIT} lines")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
