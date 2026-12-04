import pathlib
import sysconfig

import pytest

import rodmena_bloomfilter

PKG_FILE = pathlib.Path(rodmena_bloomfilter.__file__).resolve()
SITE_DIRS = {pathlib.Path(sysconfig.get_paths()[k]).resolve() for k in ("purelib", "platlib")}
FROM_WHEEL = any(d in PKG_FILE.parents for d in SITE_DIRS)


def pytest_report_header(config):
    return f"rodmena_bloomfilter from {'installed wheel' if FROM_WHEEL else 'source tree'}: {PKG_FILE}"


def pytest_collection_modifyitems(config, items):
    skip = pytest.mark.skip(reason="NOT RUN: needs the package imported from an installed wheel")
    for item in items:
        if "wheel" in item.keywords and not FROM_WHEEL:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def from_wheel():
    return FROM_WHEEL
