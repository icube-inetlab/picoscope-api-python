"""A fake picosdk package, so the suite runs without picosdk or libps2000a.

:class:`FakePicoSDK` takes the place of any real picosdk for one test:
``picosdk`` and ``picosdk.errors`` become plain modules in ``sys.modules``, and
importing ``picosdk.ps2000a`` goes through :meth:`FakePicoSDK.exec_module`,
which raises what the real import would raise or provides :attr:`library`, a
:class:`FakePs2000a` whose connected units are :class:`FakeUnit` objects.
"""

import ctypes
import importlib.abc
import importlib.machinery
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest


class CannotFindPicoSDKError(IOError):
    """Stand-in for ``picosdk.errors.CannotFindPicoSDKError``."""


class CannotOpenPicoSDKError(IOError):
    """Stand-in for ``picosdk.errors.CannotOpenPicoSDKError``."""


# The statuses and info codes the driver uses, with their values in picosdk 1.1
# (picosdk.constants); the picoscope tier checks them against the real SDK.
PICO_STATUS = {
    "PICO_OK": 0x00,
    "PICO_NOT_FOUND": 0x03,
    "PICO_FW_FAIL": 0x04,
    "PICO_NOT_RESPONDING": 0x07,
    "PICO_INVALID_HANDLE": 0x0C,
    "PICO_INVALID_VOLTAGE_RANGE": 0x0F,
    "PICO_INVALID_INFO": 0x29,
    "PICO_INVALID_DIGITAL_PORT": 0x113,
}
PICO_INFO = {
    "PICO_VARIANT_INFO": 0x03,
    "PICO_BATCH_AND_SERIAL": 0x04,
}
# The enum values the stream uses, as in picosdk 1.1 (checked there too).
PS2000A_CHANNEL = {"PS2000A_CHANNEL_A": 0, "PS2000A_CHANNEL_B": 1}
PS2000A_COUPLING = {"PS2000A_AC": 0, "PS2000A_DC": 1}
PS2000A_TIME_UNITS = {"PS2000A_NS": 2}
PS2000A_RATIO_MODE = {"PS2000A_RATIO_MODE_NONE": 0}
PS2000A_DIGITAL_PORT = {"PS2000A_DIGITAL_PORT0": 0x80, "PS2000A_DIGITAL_PORT1": 0x81}
CH_A = PS2000A_CHANNEL["PS2000A_CHANNEL_A"]
CH_B = PS2000A_CHANNEL["PS2000A_CHANNEL_B"]
PORT0 = PS2000A_DIGITAL_PORT["PS2000A_DIGITAL_PORT0"]
PORT1 = PS2000A_DIGITAL_PORT["PS2000A_DIGITAL_PORT1"]

# picosdk's ps2000a.StreamingReadyType: the C callback type of
# ps2000aGetStreamingLatestValues, the arguments converted as the SDK's are.
StreamingReadyType = ctypes.CFUNCTYPE(None, ctypes.c_int16, ctypes.c_int32, ctypes.c_uint32,
                                      ctypes.c_int16, ctypes.c_uint32, ctypes.c_int16,
                                      ctypes.c_int16, ctypes.c_void_p)


@dataclass
class Poll:
    """What one ps2000aGetStreamingLatestValues call does while a unit streams."""

    # New samples handed to the callback; with none, it is not called back.
    samples: int = 0
    # The callback's overflow bit field: bit 0 for CH A, bit 1 for CH B.
    overflow: int = 0
    # What the call returns; a call that fails calls nothing back.
    status: str = "PICO_OK"


@dataclass
class FakeUnit:
    """A connected unit, as the fake SDK reports it."""

    serial: str
    variant: str = "2206BMSO"
    maximum_value: int = 32512
    # What ps2000aOpenUnit, ps2000aGetUnitInfo, ps2000aSetChannel and
    # ps2000aSetDigitalPort return for this unit.
    open_status: str = "PICO_OK"
    info_status: str = "PICO_OK"
    channel_status: str = "PICO_OK"
    port_status: str = "PICO_OK"
    # The interval ps2000aRunStreaming sets, in its time unit; None sets the one
    # asked for.
    interval: int | None = None
    # What each poll of a stream does, in order; polling past the last one fails
    # the test. On CH A the k-th sample streamed reads k (modulo 32768), on PORT0
    # port0_word(k); each block starts where the previous one ended in the
    # rings, crossing their end in one block if a poll's samples do.
    polls: list[Poll] = field(default_factory=list)
    # PORT0's word, 0 to 0xFFFF, at the k-th sample streamed.
    port0_word: Callable[[int], int] = lambda k: 0
    # What the driver set: (enabled, coupling, range, offset) per channel,
    # (enabled, logic level) per digital port, (buffer, length, segment, mode)
    # per channel or port, the ps2000aRunStreaming arguments by name, and
    # whether ps2000aStop was called.
    channels: dict = field(default_factory=dict)
    ports: dict = field(default_factory=dict)
    buffers: dict = field(default_factory=dict)
    streaming: dict | None = None
    stopped: bool = False
    # Samples streamed so far.
    streamed: int = 0


def _set(pointer, value) -> None:
    """Write ``value`` where a ``ctypes.byref`` argument points."""
    pointer._obj.value = value


class FakePs2000a:
    """Stand-in for picosdk's ps2000a library object, over the units in :attr:`units`.

    It implements the calls the driver makes, with their C signatures: results
    are written through the pointers the caller passes, and the streaming
    callback is called through :data:`StreamingReadyType`. A unit no handle holds
    open is listed and can be opened; :attr:`open_units` maps each handle in use
    to its unit, so a test can check that every unit was closed.
    """

    PICO_STATUS = PICO_STATUS
    PICO_STATUS_LOOKUP = {value: name for name, value in PICO_STATUS.items()}
    PICO_INFO = PICO_INFO
    PS2000A_CHANNEL = PS2000A_CHANNEL
    PS2000A_COUPLING = PS2000A_COUPLING
    PS2000A_TIME_UNITS = PS2000A_TIME_UNITS
    PS2000A_RATIO_MODE = PS2000A_RATIO_MODE
    PS2000A_DIGITAL_PORT = PS2000A_DIGITAL_PORT
    StreamingReadyType = StreamingReadyType

    def __init__(self) -> None:
        self.units: list[FakeUnit] = []
        # What ps2000aEnumerateUnits returns when a unit is listed.
        self.enumerate_status = "PICO_OK"
        self.open_units: dict[int, FakeUnit] = {}
        self._handles = 0

    def _free_units(self) -> list[FakeUnit]:
        return [unit for unit in self.units if unit not in self.open_units.values()]

    def ps2000aEnumerateUnits(self, count, serials, serial_length) -> int:
        units = self._free_units()
        if not units:
            return PICO_STATUS["PICO_NOT_FOUND"]
        text = ",".join(unit.serial for unit in units).encode("ascii")
        serials.value = text
        _set(count, len(units))
        _set(serial_length, len(text))
        return PICO_STATUS[self.enumerate_status]

    def ps2000aOpenUnit(self, handle, serial: bytes) -> int:
        unit = next((unit for unit in self._free_units()
                     if unit.serial.encode("ascii") == serial), None)
        if unit is None:
            _set(handle, 0)
            return PICO_STATUS["PICO_NOT_FOUND"]
        if unit.open_status != "PICO_OK":
            _set(handle, -1)
            return PICO_STATUS[unit.open_status]
        self._handles += 1
        self.open_units[self._handles] = unit
        _set(handle, self._handles)
        return PICO_STATUS["PICO_OK"]

    def ps2000aGetUnitInfo(self, handle: int, string, length: int, required, info: int) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        if unit.info_status != "PICO_OK":
            return PICO_STATUS[unit.info_status]
        text = {PICO_INFO["PICO_VARIANT_INFO"]: unit.variant,
                PICO_INFO["PICO_BATCH_AND_SERIAL"]: unit.serial}[info].encode("ascii")
        string.value = text
        _set(required, len(text) + 1)
        return PICO_STATUS["PICO_OK"]

    def ps2000aMaximumValue(self, handle: int, value) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        _set(value, unit.maximum_value)
        return PICO_STATUS["PICO_OK"]

    def ps2000aSetChannel(self, handle: int, channel: int, enabled: int, coupling: int,
                          range_: int, offset: float) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        if unit.channel_status != "PICO_OK":
            return PICO_STATUS[unit.channel_status]
        unit.channels[channel] = (enabled, coupling, range_, offset)
        return PICO_STATUS["PICO_OK"]

    def ps2000aSetDigitalPort(self, handle: int, port: int, enabled: int,
                              logic_level: int) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        if unit.port_status != "PICO_OK":
            return PICO_STATUS[unit.port_status]
        unit.ports[port] = (enabled, logic_level)
        return PICO_STATUS["PICO_OK"]

    def ps2000aSetDataBuffer(self, handle: int, channel_or_port: int, buffer, length: int,
                             segment: int, mode: int) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        unit.buffers[channel_or_port] = (buffer, length, segment, mode)
        return PICO_STATUS["PICO_OK"]

    def ps2000aRunStreaming(self, handle: int, interval, time_units: int, pre_trigger: int,
                            post_trigger: int, auto_stop: int, ratio: int, ratio_mode: int,
                            overview_length: int) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        unit.streaming = {"interval": interval._obj.value, "time_units": time_units,
                          "pre_trigger": pre_trigger, "post_trigger": post_trigger,
                          "auto_stop": auto_stop, "ratio": ratio, "ratio_mode": ratio_mode,
                          "overview_length": overview_length}
        if unit.interval is not None:
            _set(interval, unit.interval)
        return PICO_STATUS["PICO_OK"]

    def ps2000aGetStreamingLatestValues(self, handle: int, callback, parameter) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        assert unit.streaming is not None and not unit.stopped, "polled a unit not streaming"
        assert unit.polls, "polled past the test's script"
        poll = unit.polls.pop(0)
        if poll.status != "PICO_OK":
            return PICO_STATUS[poll.status]
        if poll.samples:
            ring, length = unit.buffers[CH_A][:2]
            start = unit.streamed % length
            port0 = unit.buffers[PORT0][0] if PORT0 in unit.buffers else None
            for k in range(unit.streamed, unit.streamed + poll.samples):
                ring[k % length] = k % 32_768
                if port0 is not None:
                    # Stored as the int16 the SDK writes.
                    port0[k % length] = ctypes.c_int16(unit.port0_word(k)).value
            unit.streamed += poll.samples
            callback(handle, poll.samples, start, poll.overflow, 0, 0, 0, parameter)
        return PICO_STATUS["PICO_OK"]

    def ps2000aStop(self, handle: int) -> int:
        unit = self.open_units.get(handle)
        if unit is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        unit.stopped = True
        return PICO_STATUS["PICO_OK"]

    def ps2000aCloseUnit(self, handle: int) -> int:
        if self.open_units.pop(handle, None) is None:
            return PICO_STATUS["PICO_INVALID_HANDLE"]
        return PICO_STATUS["PICO_OK"]


class _PicoSDKBlocker(importlib.abc.MetaPathFinder):
    """Fails every picosdk import the way an uninstalled package does."""

    def find_spec(self, fullname, path, target=None):
        if fullname.partition(".")[0] == "picosdk":
            raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
        return None


def hide_picosdk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make picosdk look uninstalled for one test, even where it is installed."""
    for name in [name for name in sys.modules if name.partition(".")[0] == "picosdk"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [_PicoSDKBlocker(), *sys.meta_path])


class FakePicoSDK(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """A picosdk whose ps2000a import loads :attr:`library` or raises :attr:`import_error`."""

    MODULE = "picosdk.ps2000a"

    def __init__(self) -> None:
        self.library = FakePs2000a()
        self.errors = types.ModuleType("picosdk.errors")
        self.errors.CannotFindPicoSDKError = CannotFindPicoSDKError
        self.errors.CannotOpenPicoSDKError = CannotOpenPicoSDKError
        # What importing picosdk.ps2000a raises instead of loading; None loads.
        self.import_error: Exception | None = None
        # How many times picosdk.ps2000a ran, i.e. libps2000a was loaded.
        self.imports = 0

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace picosdk until ``monkeypatch`` is undone; see :meth:`uninstall`."""
        hide_picosdk(monkeypatch)
        package = types.ModuleType("picosdk")
        package.__path__ = []
        monkeypatch.setitem(sys.modules, "picosdk", package)
        monkeypatch.setitem(sys.modules, "picosdk.errors", self.errors)
        monkeypatch.setattr(sys, "meta_path", [self, *sys.meta_path])

    def uninstall(self) -> None:
        """Drop the fake ps2000a module, which the import added outside ``monkeypatch``."""
        sys.modules.pop(self.MODULE, None)

    def find_spec(self, fullname, path, target=None):
        if fullname != self.MODULE:
            return None
        return importlib.machinery.ModuleSpec(fullname, self)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        self.imports += 1
        if self.import_error is not None:
            raise self.import_error
        module.ps2000a = self.library
