#!/usr/bin/env python3
"""Red-evidence checker for the TDD loop.

A test counts as red only if it FAILED ON AN ASSERTION. Import errors,
attribute errors, collection errors and crashes are rejected: they show that
something is missing, not that the test can detect wrong behaviour.

usage: red_check.py junit.xml   (pytest --junitxml output)
       red_check.py --c log     (C harness output)
Exit 0 when at least one test is red and every red test is red by assertion.
"""
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

ASSERTION_PREFIXES = ("assert ", "AssertionError", "Failed: DID NOT RAISE")


def classify_junit(xml_text):
    """Return (red_by_assertion, wrong_reason) lists of (test, message)."""
    good, bad = [], []
    for case in ET.fromstring(xml_text).iter("testcase"):
        name = f"{case.get('classname')}::{case.get('name')}"
        for err in case.findall("error"):
            bad.append((name, "error: " + (err.get("message") or "")[:120]))
        for fail in case.findall("failure"):
            msg = (fail.get("message") or "").strip()
            (good if msg.startswith(ASSERTION_PREFIXES) else bad).append((name, msg[:120]))
    return good, bad


_C_FAIL = re.compile(r"^FAIL (\S+:\d+): (.*)$", re.MULTILINE)
_C_CRASH = re.compile(r"Segmentation fault|Aborted|core dumped|AddressSanitizer|runtime error:")


def classify_c(log_text):
    good = [(m.group(1), m.group(2)[:120]) for m in _C_FAIL.finditer(log_text)]
    bad = [("crash", m.group(0)) for m in _C_CRASH.finditer(log_text)]
    return good, bad


def main(argv):
    if len(argv) == 3 and argv[1] == "--c":
        good, bad = classify_c(pathlib.Path(argv[2]).read_text())
    elif len(argv) == 2:
        good, bad = classify_junit(pathlib.Path(argv[1]).read_text())
    else:
        print(__doc__)
        return 2
    for name, msg in bad:
        print(f"RED FOR THE WRONG REASON: {name}: {msg}")
    print(f"red check: {len(good)} red by assertion, {len(bad)} red for the wrong reason")
    return 0 if good and not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
