"""Errors raised by the PicoScope MSO driver.

They carry what the driver knows (variant, serial, the SDK's status); the
consuming application maps them onto its own error codes. Each class passes
its constructor arguments to ``Exception`` so an instance survives pickling:
detection runs in a helper process that returns its result, or its error, to
the parent.
"""


class PicoScopeError(Exception):
    """Base class of the errors this driver raises."""


class UnsupportedModelError(PicoScopeError):
    """The unit identifies as a variant missing from the model table."""

    def __init__(self, variant: str, serial: str) -> None:
        super().__init__(variant, serial)
        self.variant = variant
        self.serial = serial

    def __str__(self) -> str:
        return f"unsupported PicoScope variant {self.variant!r} (serial {self.serial})"


class PicoStatusError(PicoScopeError):
    """An SDK call returned a status other than ``PICO_OK``.

    ``call`` is the SDK function (``ps2000aOpenUnit``...), ``status`` the name of
    the status it returned (``PICO_NOT_FOUND``...), ``serial`` the unit's serial,
    None for a call that names no unit.
    """

    def __init__(self, call: str, status: str, serial: str | None = None) -> None:
        super().__init__(call, status, serial)
        self.call = call
        self.status = status
        self.serial = serial

    def __str__(self) -> str:
        unit = "" if self.serial is None else f" (serial {self.serial})"
        return f"{self.call} returned {self.status}{unit}"


class SampleIntervalError(PicoScopeError):
    """The unit streams at an interval other than the one requested.

    ``ps2000aRunStreaming`` returns the interval it actually set; any other value
    than ``requested_ns`` would put every sample at the wrong time. Both are in
    nanoseconds; ``serial`` is the unit's serial.
    """

    def __init__(self, requested_ns: int, actual_ns: int, serial: str) -> None:
        super().__init__(requested_ns, actual_ns, serial)
        self.requested_ns = requested_ns
        self.actual_ns = actual_ns
        self.serial = serial

    def __str__(self) -> str:
        return (f"unit {self.serial} streams one sample every {self.actual_ns} ns, "
                f"not every {self.requested_ns} ns")
