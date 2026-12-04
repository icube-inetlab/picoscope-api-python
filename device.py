"""Finding, identifying and streaming PicoScope 2000A MSO units over the ps2000a API.

Every function loads the SDK through :func:`picoscope_mso.sdk.load` and opens a
unit by serial. Discovery (:func:`enumerate_units`, :func:`identify`,
:func:`discover`) returns plain data and closes the unit before it returns,
error included, so it can run in a helper process and send its result, or its
error, back to a parent that must not load the SDK itself. :func:`open_stream`
keeps the unit open, streaming CH A and the digital PORT0, for as long as a
``with`` block lasts; :func:`digital_line` reads one line out of PORT0's words.

A call that returns a status other than ``PICO_OK`` raises
:class:`PicoStatusError`, naming the call and the status.
"""

import ctypes
import logging
import time
from array import array
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from . import sdk
from .errors import PicoStatusError, SampleIntervalError
from .models import PS2000A_RANGES_MV, ModelSpec, identify_model

# The interval between two samples, in nanoseconds: 100 000 samples per second,
# the rate the monitoring application expects (its ADR 0013). The unit is asked
# for it in nanoseconds and must set exactly that.
SAMPLE_INTERVAL_NS = 10_000
# Length of the buffers the SDK streams CH A and PORT0 into, in samples: one
# second. The SDK fills them as rings and hands the new samples over about every
# 50 ms.
RING_SAMPLES = 100_000
# PORT0's logic threshold, in ps2000aSetDigitalPort's units, where -32767 to
# 32767 span -5 V to +5 V: 9000 is about 1.37 V, between the low and high levels
# of 3.3 V logic. The first PicoScope acquisition (see the README) validated it.
PORT0_THRESHOLD = 9_000
# Lines of PORT0: D0 to D7, bits 0 to 7 of each of its words.
PORT0_LINES = 8
# Pause after a poll that brought no new samples.
POLL_INTERVAL_S = 0.01
# Bit of the streaming callback's overflow field that reports CH A over range.
_CH_A_OVER_RANGE = 0x01
_SAMPLE_BYTES = ctypes.sizeof(ctypes.c_int16)

logger = logging.getLogger(__name__)

# Room for one string the SDK writes: the comma-separated serials of
# ps2000aEnumerateUnits (about 11 characters per unit) or a ps2000aGetUnitInfo
# string (at most about 40).
_STRING_LENGTH = 256


@dataclass(frozen=True)
class UnitIdentity:
    """A unit as identifying it reports it."""

    serial: str
    # The unit's PICO_VARIANT_INFO string, e.g. "2206BMSO".
    variant: str
    model: ModelSpec
    # ps2000aMaximumValue: the ADC count of a full-scale reading, the scale of
    # every conversion to volts.
    maximum_value: int


def enumerate_units() -> list[str]:
    """Return the serial of every connected unit no process holds open.

    A unit another process has open is not listed: with no other unit, the SDK
    reports ``PICO_NOT_FOUND``, as when none is connected.
    """
    ps = sdk.load()
    count = ctypes.c_int16()
    serials = ctypes.create_string_buffer(_STRING_LENGTH)
    length = ctypes.c_int16(len(serials))
    status = ps.ps2000aEnumerateUnits(ctypes.byref(count), serials, ctypes.byref(length))
    if status == ps.PICO_STATUS["PICO_NOT_FOUND"]:
        return []
    _check(ps, "ps2000aEnumerateUnits", status)
    return [serial for serial in serials.value.decode("ascii").split(",") if serial]


def identify(serial: str) -> UnitIdentity:
    """Open unit ``serial``, read its variant and ``MaximumValue``, close it.

    Raises:
        PicoStatusError: an SDK call failed.
        UnsupportedModelError: the variant is not in the model table.
    """
    ps = sdk.load()
    handle = _open(ps, serial)
    try:
        return _identity(ps, handle, serial)
    finally:
        # Its status is not checked: the unit has been read, and a failure here
        # would hide the one that brought us here, if any.
        ps.ps2000aCloseUnit(handle)


def discover() -> list[UnitIdentity]:
    """Identify every unit :func:`enumerate_units` lists, one after the other."""
    return [identify(serial) for serial in enumerate_units()]


@dataclass(frozen=True)
class Samples:
    """What one :meth:`Stream.read` returns: CH A and PORT0, sample for sample.

    Both arrays have the same length, and ``ch_a[i]`` and ``port0[i]`` are the
    same sample of the stream. It pickles, for a reader process to hand on.
    """

    # CH A in ADC counts, int16.
    ch_a: array
    # PORT0's words, uint16: bit n is line Dn's level, for D0 to D7 (see
    # digital_line).
    port0: array


class Stream:
    """CH A and PORT0 of a unit :func:`open_stream` is streaming; :meth:`read` returns them.

    The SDK writes the samples of each into its own ring buffer and, on each
    poll, calls back with where the new ones start and how many there are, the
    same for both rings; the callback copies them out of both before the SDK can
    overwrite them.
    """

    def __init__(self, ps: Any, handle: int, identity: UnitIdentity, range_mv: int) -> None:
        self.identity = identity
        # The CH A range: a sample of identity.maximum_value counts reads
        # +range_mv millivolts.
        self.range_mv = range_mv
        # Callbacks that reported CH A over range. The first one is logged as a
        # warning, and the count when the stream stops.
        self.over_range_blocks = 0
        self._ps = ps
        self._handle = handle
        self._ch_a_ring = (ctypes.c_int16 * RING_SAMPLES)()
        # The SDK writes PORT0's words as int16, like analog samples.
        self._port0_ring = (ctypes.c_int16 * RING_SAMPLES)()
        # Samples copied out of the rings that read() has not returned yet.
        self._ch_a = array("h")
        self._port0 = array("H")
        # Kept referenced for as long as the SDK may call it.
        self._callback = ps.StreamingReadyType(self._ready)

    def read(self) -> Samples:
        """Return the CH A and PORT0 samples that arrived since the last read.

        Polls the SDK until at least one sample has arrived, which takes up to
        about 50 ms. Each read continues exactly where the previous one ended.

        Raises:
            PicoStatusError: polling the SDK failed.
        """
        while not self._ch_a:
            _check(self._ps, "ps2000aGetStreamingLatestValues",
                   self._ps.ps2000aGetStreamingLatestValues(self._handle, self._callback, None),
                   self.identity.serial)
            if not self._ch_a:
                time.sleep(POLL_INTERVAL_S)
        samples = Samples(self._ch_a, self._port0)
        self._ch_a, self._port0 = array("h"), array("H")
        return samples

    def _start(self) -> None:
        """Set up CH A, PORT0 and their rings, start streaming, check the interval set.

        CH B and PORT1, which every 2000A MSO has, are disabled.
        """
        ps, serial = self._ps, self.identity.serial
        ch_a = ps.PS2000A_CHANNEL["PS2000A_CHANNEL_A"]
        port0 = ps.PS2000A_DIGITAL_PORT["PS2000A_DIGITAL_PORT0"]
        dc = ps.PS2000A_COUPLING["PS2000A_DC"]
        range_ = PS2000A_RANGES_MV.index(self.range_mv)
        no_down_sampling = ps.PS2000A_RATIO_MODE["PS2000A_RATIO_MODE_NONE"]
        _check(ps, "ps2000aSetChannel",
               ps.ps2000aSetChannel(self._handle, ch_a, 1, dc, range_, 0.0), serial)
        # A disabled channel's coupling and range do not matter; CH A's are valid.
        _check(ps, "ps2000aSetChannel",
               ps.ps2000aSetChannel(self._handle, ps.PS2000A_CHANNEL["PS2000A_CHANNEL_B"], 0, dc,
                                    range_, 0.0),
               serial)
        _check(ps, "ps2000aSetDigitalPort",
               ps.ps2000aSetDigitalPort(self._handle, port0, 1, PORT0_THRESHOLD), serial)
        _check(ps, "ps2000aSetDigitalPort",
               ps.ps2000aSetDigitalPort(self._handle,
                                        ps.PS2000A_DIGITAL_PORT["PS2000A_DIGITAL_PORT1"], 0, 0),
               serial)
        for source, ring in ((ch_a, self._ch_a_ring), (port0, self._port0_ring)):
            _check(ps, "ps2000aSetDataBuffer",
                   ps.ps2000aSetDataBuffer(self._handle, source, ring, len(ring), 0,
                                           no_down_sampling),
                   serial)
        interval = ctypes.c_uint32(SAMPLE_INTERVAL_NS)
        # No trigger, so no pre-trigger samples; no auto-stop, so it streams until
        # ps2000aStop; a down-sampling ratio of 1, so every sample.
        _check(ps, "ps2000aRunStreaming",
               ps.ps2000aRunStreaming(self._handle, ctypes.byref(interval),
                                      ps.PS2000A_TIME_UNITS["PS2000A_NS"], 0,
                                      len(self._ch_a_ring), 0, 1, no_down_sampling,
                                      len(self._ch_a_ring)),
               serial)
        if interval.value != SAMPLE_INTERVAL_NS:
            raise SampleIntervalError(SAMPLE_INTERVAL_NS, interval.value, serial)

    def _ready(self, handle: int, samples: int, start: int, overflow: int, trigger_at: int,
               triggered: int, auto_stop: int, parameter: int | None) -> None:
        """ps2000aStreamingReady: copy ``samples`` new samples out of both rings from ``start``."""
        _copy_from_ring(self._ch_a_ring, start, samples, self._ch_a)
        _copy_from_ring(self._port0_ring, start, samples, self._port0)
        if overflow & _CH_A_OVER_RANGE:
            if not self.over_range_blocks:
                logger.warning(f"PicoScope {self.identity.serial}: CH A is over its "
                               f"+/-{self.range_mv} mV range; clipped samples read full scale")
            self.over_range_blocks += 1


def _copy_from_ring(ring: ctypes.Array, start: int, samples: int, out: array) -> None:
    """Append ``samples`` samples of ``ring`` to ``out``, from ``start`` on, past its end too."""
    length = len(ring)
    end = start + samples
    ring_bytes = memoryview(ring).cast("B")
    out.frombytes(ring_bytes[start * _SAMPLE_BYTES:min(end, length) * _SAMPLE_BYTES])
    if end > length:
        # They go on at the start of the ring.
        out.frombytes(ring_bytes[:(end - length) * _SAMPLE_BYTES])


def digital_line(port0: Sequence[int], line: int) -> list[int]:
    """Return line D``line``'s level, 0 or 1, in each of PORT0's words ``port0``.

    ``port0`` is what :attr:`Samples.port0` holds; the other bits of each word
    are ignored.

    Raises:
        ValueError: ``line`` is not one of PORT0's lines, 0 to 7.
    """
    if not 0 <= line < PORT0_LINES:
        raise ValueError(f"PORT0 has lines D0 to D{PORT0_LINES - 1}, not D{line}")
    return [(word >> line) & 1 for word in port0]


@contextmanager
def open_stream(serial: str, range_mv: int) -> Iterator[Stream]:
    """Stream CH A and PORT0 of unit ``serial`` for as long as the ``with`` block lasts.

    On entry: open the unit, identify it, and check that ``range_mv`` is one of
    its model's ranges; set CH A to DC coupling on that range, with no analog
    offset, and disable CH B; enable PORT0 at a logic threshold of about 1.37 V
    (:data:`PORT0_THRESHOLD`), and disable PORT1; start streaming CH A and PORT0
    at one sample every 10 us, with no trigger and no down-sampling. On exit,
    error included: stop streaming and close the unit.

    Raises:
        PicoStatusError: an SDK call failed.
        UnsupportedModelError: the variant is not in the model table.
        ValueError: ``range_mv`` is not one of the model's ranges.
        SampleIntervalError: the unit does not stream at exactly 10 us.
    """
    ps = sdk.load()
    handle = _open(ps, serial)
    try:
        identity = _identity(ps, handle, serial)
        if range_mv not in identity.model.input_ranges_mv:
            raise ValueError(f"{identity.model.name} has no +/-{range_mv} mV range; its ranges "
                             f"(mV): {', '.join(map(str, identity.model.input_ranges_mv))}")
        stream = Stream(ps, handle, identity, range_mv)
        try:
            stream._start()
            yield stream
        finally:
            # Neither this status nor CloseUnit's is checked, as in identify: a
            # failure here would hide the one that brought us here, if any.
            ps.ps2000aStop(handle)
            if stream.over_range_blocks:
                logger.warning(f"PicoScope {serial}: CH A was over range in "
                               f"{stream.over_range_blocks} blocks of this stream")
    finally:
        ps.ps2000aCloseUnit(handle)


def _open(ps: Any, serial: str) -> int:
    """Open unit ``serial`` and return its handle."""
    handle = ctypes.c_int16()
    _check(ps, "ps2000aOpenUnit", ps.ps2000aOpenUnit(ctypes.byref(handle), serial.encode("ascii")),
           serial)
    return handle.value


def _identity(ps: Any, handle: int, serial: str) -> UnitIdentity:
    """Read the variant and ``MaximumValue`` of the open unit ``handle``."""
    variant = ctypes.create_string_buffer(_STRING_LENGTH)
    required = ctypes.c_int16()
    _check(ps, "ps2000aGetUnitInfo",
           ps.ps2000aGetUnitInfo(handle, variant, len(variant), ctypes.byref(required),
                                 ps.PICO_INFO["PICO_VARIANT_INFO"]),
           serial)
    maximum = ctypes.c_int16()
    _check(ps, "ps2000aMaximumValue", ps.ps2000aMaximumValue(handle, ctypes.byref(maximum)), serial)
    name = variant.value.decode("ascii")
    return UnitIdentity(serial=serial, variant=name, model=identify_model(name, serial),
                        maximum_value=maximum.value)


def _check(ps: Any, call: str, status: int, serial: str | None = None) -> None:
    """Raise :class:`PicoStatusError` unless ``status`` is ``PICO_OK``."""
    if status != ps.PICO_STATUS["PICO_OK"]:
        name = ps.PICO_STATUS_LOOKUP.get(status, f"0x{status:08X}")
        raise PicoStatusError(call, name, serial)
