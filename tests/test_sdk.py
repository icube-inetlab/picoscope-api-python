"""The lazy seam to Pico's ps2000a SDK."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from fake_picosdk import hide_picosdk
from picoscope_mso import sdk

# .../<parent>/picoscope_mso/tests/test_sdk.py
PACKAGE_DIR = Path(__file__).resolve().parents[1]


def test_importing_any_module_of_the_package_never_imports_picosdk():
    # A fresh interpreter in which every import of picosdk fails. convert needs
    # numpy, which a host without picosdk may lack as well.
    skipped = {"__init__"} | (set() if importlib.util.find_spec("numpy") else {"convert"})
    modules = sorted(f"picoscope_mso.{path.stem}" for path in PACKAGE_DIR.glob("*.py")
                     if path.stem not in skipped)
    code = (f"import sys; sys.modules['picosdk'] = None; "
            f"sys.path.insert(0, {str(PACKAGE_DIR.parent)!r}); "
            f"import {', '.join(['picoscope_mso', *modules])}")

    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)

    assert "picoscope_mso.sdk" in modules
    assert result.returncode == 0, result.stderr


def test_importing_the_package_never_imports_numpy():
    # Only picoscope_mso.convert needs numpy; the package imports without it.
    code = (f"import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(PACKAGE_DIR.parent)!r}); import picoscope_mso")

    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


class TestLoad:
    def test_returns_the_ps2000a_library_object(self, fake_sdk):
        assert sdk.load() is fake_sdk.library

    def test_loads_the_native_library_once(self, fake_sdk):
        sdk.load()
        sdk.load()

        assert fake_sdk.imports == 1

    def test_reports_a_missing_picosdk_by_name(self, monkeypatch):
        hide_picosdk(monkeypatch)

        with pytest.raises(ModuleNotFoundError) as caught:
            sdk.load()

        assert caught.value.name == "picosdk"

    def test_propagates_a_missing_dependency_of_picosdk(self, fake_sdk):
        fake_sdk.import_error = ModuleNotFoundError("No module named 'numpy'", name="numpy")

        with pytest.raises(ModuleNotFoundError) as caught:
            sdk.load()

        assert caught.value.name == "numpy"

    @pytest.mark.parametrize("error", ["CannotFindPicoSDKError", "CannotOpenPicoSDKError"])
    def test_propagates_native_library_errors_unchanged(self, fake_sdk, error):
        # The application classifies picosdk's own exception classes.
        raised = getattr(fake_sdk.errors, error)("PicoSDK (ps2000a) not found")
        fake_sdk.import_error = raised

        with pytest.raises(type(raised)) as caught:
            sdk.load()

        assert caught.value is raised


class TestCheckLoadable:
    def test_loads_the_native_library_and_returns_nothing(self, fake_sdk):
        assert sdk.check_loadable() is None
        assert fake_sdk.imports == 1

    def test_raises_what_loading_raises(self, fake_sdk):
        raised = fake_sdk.errors.CannotOpenPicoSDKError("PicoSDK (ps2000a) not compatible")
        fake_sdk.import_error = raised

        with pytest.raises(type(raised)) as caught:
            sdk.check_loadable()

        assert caught.value is raised
