"""The PicoScope models this driver supports.

One code path serves every supported model over the ps2000a API. A unit
identifies itself with its ``PICO_VARIANT_INFO`` string, which
:func:`identify_model` maps to a :class:`ModelSpec`; the user never selects a
model.

Each entry of ``MODELS`` (the variant string, the channels, ports, input ranges
and analog-offset support) is recorded from a real unit on the bench, not copied
from data sheets; a model without an entry has its units refused with
:class:`UnsupportedModelError`. The PicoScope 2205 MSO gets its entry once a
unit is on the bench.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from .errors import UnsupportedModelError

# Full-scale input ranges of the ps2000a API, in millivolts, in the order of
# picosdk's PS2000A_RANGE enum: a range's index here is its enum value.
PS2000A_RANGES_MV: tuple[int, ...] = (
    10, 20, 50, 100, 200, 500, 1_000, 2_000, 5_000, 10_000, 20_000, 50_000,
)


@dataclass(frozen=True)
class ModelSpec:
    """What one PicoScope model offers, as far as this driver uses it."""

    # Display name, e.g. "PicoScope 2205 MSO".
    name: str
    analog_channels: int
    # Ports of eight digital lines: PORT0 is D0..D7, PORT1 is D8..D15.
    digital_ports: int
    # The model's full-scale ranges, in millivolts, each one of PS2000A_RANGES_MV.
    input_ranges_mv: tuple[int, ...]
    # Whether SetChannel accepts a nonzero analog offset.
    analog_offset: bool

    def __post_init__(self) -> None:
        if self.analog_channels < 1:
            raise ValueError(f"{self.name}: CH A carries the measurement, "
                             "so a model needs an analog channel")
        if self.digital_ports < 1:
            raise ValueError(f"{self.name}: PORT0 carries the timing lines, "
                             "so a model needs a digital port")
        unknown = sorted(set(self.input_ranges_mv) - set(PS2000A_RANGES_MV))
        if not self.input_ranges_mv or unknown:
            raise ValueError(f"{self.name}: input ranges must be ps2000a ranges, got "
                             f"{self.input_ranges_mv!r} (not in the API: {unknown})")


# PICO_VARIANT_INFO string -> model; see the module docstring.
MODELS: Mapping[str, ModelSpec] = {
    # Recorded from unit 13033/0024 (driver 2.2.158, firmware
    # 1.3.3.0 / 1.0.57.0): ps2000aGetChannelInformation lists the ranges of CH A
    # and CH B and refuses CH C, ps2000aSetDigitalPort accepts PORT0 and PORT1
    # and refuses PORT2, and ps2000aGetAnalogueOffset reports +/-0.25 V to +/-20 V
    # depending on the range.
    "2206BMSO": ModelSpec(
        name="PicoScope 2206B MSO",
        analog_channels=2,
        digital_ports=2,
        input_ranges_mv=(20, 50, 100, 200, 500, 1_000, 2_000, 5_000, 10_000, 20_000),
        analog_offset=True,
    ),
}


def identify_model(variant: str, serial: str) -> ModelSpec:
    """Return the model a unit's variant string names.

    A variant missing from ``MODELS`` raises :class:`UnsupportedModelError`
    naming ``variant`` and ``serial``. That covers a ps2000a unit without digital
    ports too, since :class:`ModelSpec` refuses such a model.
    """
    try:
        return MODELS[variant]
    except KeyError:
        raise UnsupportedModelError(variant, serial) from None
