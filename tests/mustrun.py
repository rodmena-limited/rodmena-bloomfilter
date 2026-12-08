"""The must-run list (SPEC 17 L2): tests a gate run may not skip.

tests/must_run.txt holds one entry per line, `tiers node-id-prefix`, where tiers is a
comma-separated list of the run kinds the entry binds: `wheel` (the suite inside a wheel
container), `dev` (the dev build on the development machine). With RBF_REQUIRE=<tier> set, a
session fails unless every entry of that tier has at least one passed test and none skipped.
A pass count alone cannot show this: 1.0.0 printed "940 passed" in every container with the
Blocked golden test skipped.
"""
import pathlib

LIST = pathlib.Path(__file__).resolve().parent / "must_run.txt"


def entries(text, tier):
    """Node-id prefixes that `tier` must run."""
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        tiers, prefix = line.split(None, 1)
        if tier in tiers.split(","):
            out.append(prefix.strip())
    return out


def problems(required, outcomes):
    """[(prefix, reason)] for every required prefix that did not run clean.

    outcomes: {node id: "passed" | "failed" | "skipped"}.
    """
    found = []
    for prefix in required:
        hits = [o for nodeid, o in outcomes.items()
                if nodeid == prefix or nodeid.startswith((prefix + "[", prefix + "::"))]
        if "skipped" in hits:
            found.append((prefix, f"{hits.count('skipped')} skipped"))
        elif "passed" not in hits:
            found.append((prefix, "not run"))
    return found
