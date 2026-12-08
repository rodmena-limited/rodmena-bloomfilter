"""The must-run list (SPEC 17 L2): tests a gate run may not skip.

tests/must_run.txt holds one entry per line, `tiers node-id-prefix`, where tiers is a
comma-separated list of the run kinds the entry binds: `wheel` (the suite inside a wheel
container), `dev` (the dev build on the development machine). With RBF_REQUIRE=<tier> set, a
session fails unless every entry of that tier has at least one passed test and none skipped.
A pass count alone cannot show this: 1.0.0 printed "940 passed" in every container with the
Blocked golden test skipped.

A tier can carry a condition, `dev@gil-covers`: the entry binds that tier only on an interpreter
for which the condition holds. The conditions are read from how the interpreter was built and
never from the extension under test, which is what the list is there to check.
"""
import pathlib
import sys
import sysconfig

LIST = pathlib.Path(__file__).resolve().parent / "must_run.txt"
CONDITIONS = ("gil-covers",)      # CPython 3.13 or later built with a GIL: the GIL covers a default filter's writers


def conditions():
    """The conditions that hold for the interpreter running this."""
    gil = not sysconfig.get_config_var("Py_GIL_DISABLED")
    return {"gil-covers"} if gil and sys.version_info >= (3, 13) else set()


def entries(text, tier, holds=None):
    """Node-id prefixes that `tier` must run on an interpreter for which `holds` holds (default: this one)."""
    holds = conditions() if holds is None else holds
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        tiers, prefix = line.split(None, 1)
        for bound in tiers.split(","):
            name, _, condition = bound.partition("@")
            if condition and condition not in CONDITIONS:
                raise ValueError(f"must-run list: unknown condition '{condition} ' in '{line}'")
            if name == tier and (not condition or condition in holds):
                out.append(prefix.strip())
                break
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
