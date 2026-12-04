#!/usr/bin/env python3
"""Q3: test functions must average >= 0.5 value assertions each.

Python tests are walked with ast; C tests are counted with a regular
expression over the harness macros. An assertion that cannot fail
(`assert True`, `assert 1`, `CHECK(1)`) does not count.
"""
import ast
import pathlib
import re
import sys

THRESHOLD = 0.5


def _is_value_assert(node):
    if isinstance(node, ast.Assert):
        return not isinstance(node.test, ast.Constant)
    if isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            call = item.context_expr
            if isinstance(call, ast.Call) and getattr(call.func, "attr", "") in {"raises", "warns"}:
                return True
    return False


def python_counts(source):
    """Return {test_name: assertion_count} for one Python test file."""
    out = {}
    for fn in ast.walk(ast.parse(source)):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith("test_"):
            out[fn.name] = sum(1 for n in ast.walk(fn) if _is_value_assert(n))
    return out


_C_TEST = re.compile(r"^TEST\((\w+)\)", re.MULTILINE)
_C_CHECK = re.compile(r"\bCHECK(?:_EQ)?\(")
_C_VACUOUS = re.compile(r"\bCHECK\(\s*(?:1|true)\s*\)")


def c_counts(source):
    """Return {test_name: check_count} for one C test file."""
    out = {}
    marks = [(m.start(), m.group(1)) for m in _C_TEST.finditer(source)]
    for i, (pos, name) in enumerate(marks):
        body = source[pos:marks[i + 1][0] if i + 1 < len(marks) else len(source)]
        out[name] = len(_C_CHECK.findall(body)) - len(_C_VACUOUS.findall(body))
    return out


def collect(root):
    root = pathlib.Path(root)
    counts = {}
    for p in sorted((root / "tests").rglob("test_*.py")):
        for name, n in python_counts(p.read_text()).items():
            counts[f"{p.relative_to(root)}::{name}"] = n
    for p in sorted((root / "tests" / "c").glob("test_*.c")):
        for name, n in c_counts(p.read_text()).items():
            counts[f"{p.relative_to(root)}::{name}"] = n
    return counts


def density(counts):
    return sum(counts.values()) / len(counts) if counts else 0.0


def main(argv):
    root = argv[1] if len(argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
    counts = collect(root)
    empty = sorted(k for k, n in counts.items() if n == 0)
    d = density(counts)
    for k in empty:
        print(f"NO ASSERTION: {k}")
    print(f"assertion density: {d:.2f} over {len(counts)} tests "
          f"({sum(counts.values())} assertions, {len(empty)} tests with none); threshold {THRESHOLD}")
    return 1 if (d < THRESHOLD or empty) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
