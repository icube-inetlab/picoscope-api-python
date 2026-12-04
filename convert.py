"""ADC counts to volts, vectorized with numpy.

A ps2000a sample is a signed ADC count scaled to its channel's range: the unit's
``MaximumValue`` (32512 on the 2206B MSO) reads the range's positive full scale,
and its negative the negative full scale. On the +/-``range_mv`` range, a sample
of ``counts`` therefore reads ``counts * range_mv / (1000 * MaximumValue)`` volts.

numpy is the one dependency here that the rest of the package does not import,
so ``import picoscope_mso`` leaves this module out: import
``picoscope_mso.convert``. Once a DC reference has validated it on the bench, its
arithmetic is frozen by a golden master (ADR 0013 of the monitoring application).
"""

from collections.abc import Buffer, Sequence

import numpy

from .models import PS2000A_RANGES_MV


def adc_to_volts(counts: Buffer | Sequence[int], range_mv: int,
                 maximum_value: int) -> numpy.ndarray:
    """Return ``counts``, ADC counts on the +/-``range_mv`` range, in volts.

    ``counts`` is any buffer or sequence of counts, such as what
    :meth:`picoscope_mso.Stream.read` returns, and ``maximum_value`` the unit's
    ``MaximumValue``. The counts become float64 before any arithmetic, so their
    product with the range is exact and the one division its only rounding.

    Raises:
        ValueError: ``range_mv`` is not a ps2000a range, or ``maximum_value`` is
            not positive.
    """
    if range_mv not in PS2000A_RANGES_MV:
        raise ValueError(f"+/-{range_mv} mV is not a ps2000a range")
    if maximum_value <= 0:
        raise ValueError(f"MaximumValue must be positive, got {maximum_value}")
    return numpy.asarray(counts, dtype=numpy.float64) * range_mv / (1_000 * maximum_value)
