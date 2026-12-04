"""PicoScope 2000A MSO driver, importable as ``picoscope_mso`` from the directory above it.

Importing the package never loads Pico's SDK, so it imports where picosdk or
the native libps2000a is missing; :func:`picoscope_mso.sdk.load` loads it.
"""

from .device import (
    Samples,
    Stream,
    UnitIdentity,
    digital_line,
    discover,
    enumerate_units,
    identify,
    open_stream,
)
from .errors import PicoScopeError, PicoStatusError, SampleIntervalError, UnsupportedModelError
from .models import PS2000A_RANGES_MV, ModelSpec, identify_model

__all__ = [
    "PS2000A_RANGES_MV",
    "ModelSpec",
    "PicoScopeError",
    "PicoStatusError",
    "SampleIntervalError",
    "Samples",
    "Stream",
    "UnitIdentity",
    "UnsupportedModelError",
    "digital_line",
    "discover",
    "enumerate_units",
    "identify",
    "identify_model",
    "open_stream",
]
