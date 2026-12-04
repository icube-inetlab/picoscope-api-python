"""Pytest configuration for the PicoScope MSO driver's own test suite.

Two tiers, mirroring the parent project's convention:

* default       : pure software, runs anywhere; a fake picosdk stands in for
                  Pico's SDK, which need not be installed.
* ``picoscope`` : needs Pico's SDK (picosdk and libps2000a), and for most tests a
                  PicoScope 2000A MSO over USB; enabled with ``--run-picoscope``.

The driver is imported the way the application imports it (``import
picoscope_mso``), so the directory *containing* this package must be on
``sys.path``, and the package directory must be called ``picoscope_mso``: the
submodule mount in the application, or a clone made with
``git clone <url> picoscope_mso``. When the suite runs from inside the package
that directory is not on the path yet, hence the bootstrap below.
"""

import sys
from pathlib import Path

import pytest

from fake_picosdk import FakePicoSDK

# .../<parent>/picoscope_mso/tests/conftest.py -> add <parent> so "import
# picoscope_mso" resolves to the driver package this test suite lives in.
_PACKAGE_PARENT = str(Path(__file__).resolve().parents[2])
if _PACKAGE_PARENT not in sys.path:
    sys.path.insert(0, _PACKAGE_PARENT)


@pytest.fixture
def fake_sdk(monkeypatch):
    """A fake picosdk in place of any real one (see ``fake_picosdk``)."""
    fake = FakePicoSDK()
    fake.install(monkeypatch)
    yield fake
    fake.uninstall()


def pytest_addoption(parser):
    try:
        parser.addoption(
            "--run-picoscope",
            action="store_true",
            default=False,
            help="run tests that require Pico's ps2000a SDK and a PicoScope MSO over USB",
        )
    except ValueError:
        # An outer conftest (the parent project's) already registered the flag;
        # collecting both suites in one run must not fail on the duplicate.
        pass


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-picoscope"):
        return
    skip = pytest.mark.skip(reason="needs --run-picoscope (opt-in tier 'picoscope')")
    for item in items:
        # Markers only: node names such as picoscope_mso also land in item.keywords.
        if item.get_closest_marker("picoscope") is not None:
            item.add_marker(skip)
