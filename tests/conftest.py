import os
import pathlib
import sys
import sysconfig

import pytest

import rodmena_bloomfilter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mustrun

PKG_FILE = pathlib.Path(rodmena_bloomfilter.__file__).resolve()
SITE_DIRS = {pathlib.Path(sysconfig.get_paths()[k]).resolve() for k in ("purelib", "platlib")}
FROM_WHEEL = any(d in PKG_FILE.parents for d in SITE_DIRS)


def pytest_report_header(config):
    return f"rodmena_bloomfilter from {'installed wheel' if FROM_WHEEL else 'source tree'}: {PKG_FILE}"


def pytest_collection_modifyitems(config, items):
    skip = pytest.mark.skip(reason="NOT RUN: needs the package imported from an installed wheel")
    slow = pytest.mark.skip(reason="NOT RUN: slow test (set RBF_SLOW=1; part of the full tier)")
    run_slow = os.environ.get("RBF_SLOW") == "1"
    for item in items:
        if "wheel" in item.keywords and not FROM_WHEEL:
            item.add_marker(skip)
        if "slow" in item.keywords and not run_slow:
            item.add_marker(slow)


@pytest.fixture(scope="session")
def from_wheel():
    return FROM_WHEEL


# --- the must-run list (tests/mustrun.py) ---------------------------------------------------------

REQUIRE = os.environ.get("RBF_REQUIRE", "")
OUTCOMES = {}


def pytest_runtest_logreport(report):
    if report.skipped:
        OUTCOMES[report.nodeid] = "skipped"
    elif report.failed:
        OUTCOMES[report.nodeid] = "failed"
    elif report.when == "call" and OUTCOMES.get(report.nodeid) is None:
        OUTCOMES[report.nodeid] = "passed"


def required_problems():
    listing = pathlib.Path(os.environ.get("RBF_REQUIRE_LIST", mustrun.LIST))
    return mustrun.problems(mustrun.entries(listing.read_text(), REQUIRE), OUTCOMES)


def pytest_terminal_summary(terminalreporter):
    if not REQUIRE:
        return
    bad = required_problems()
    for prefix, reason in bad:
        terminalreporter.write_line(f"REQUIRED TEST NOT RUN ({reason}): {prefix}", red=True)
    terminalreporter.write_line(f"must-run list, tier {REQUIRE}: {len(bad)} problem(s)")


def pytest_sessionfinish(session, exitstatus):
    if REQUIRE and required_problems() and session.exitstatus == 0:
        session.exitstatus = 1
