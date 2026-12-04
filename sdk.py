"""Lazy access to Pico's ps2000a SDK.

The SDK comes in two parts: picosdk, Pico's Python wrappers, and libps2000a,
Pico's native library, which picosdk loads when ``picosdk.ps2000a`` is imported.
Nothing imports them until :func:`load` is called, so this package imports, and
its default test tier runs, where they are missing.
"""

import importlib
from typing import Any

# picosdk's module for the ps2000a API; importing it loads libps2000a.
SDK_MODULE = "picosdk.ps2000a"


def load() -> Any:
    """Return picosdk's ps2000a library object, importing it on first use.

    The object holds the API's functions (``ps2000aOpenUnit``...) and enums
    (``PS2000A_RANGE``...). Later calls return the same object: the import
    system caches the module, so libps2000a is loaded once per process.

    Failures propagate unchanged, so the caller can tell them apart:

    - ``ModuleNotFoundError``: picosdk, or a module it needs such as numpy, is
      not installed; its ``name`` says which;
    - ``picosdk.errors.CannotFindPicoSDKError``: libps2000a is not on the
      library search path;
    - ``picosdk.errors.CannotOpenPicoSDKError``: libps2000a was found but cannot
      be loaded, e.g. it was built for another architecture.
    """
    return importlib.import_module(SDK_MODULE).ps2000a


def check_loadable() -> None:
    """Load the SDK, as :func:`load` does, and return nothing.

    For a helper process that only tells its parent whether the SDK loads: the
    library object cannot be pickled back. Raises what :func:`load` raises.
    """
    load()
