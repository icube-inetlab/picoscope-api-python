"""ADC counts to volts."""

from array import array

import pytest

numpy = pytest.importorskip("numpy", reason="convert needs numpy (the picoscope extra)")

from picoscope_mso import PS2000A_RANGES_MV  # noqa: E402
from picoscope_mso.convert import adc_to_volts  # noqa: E402

# MaximumValue of the 2206B MSO (ADR 0013, addendum A2).
MAXIMUM = 32512


@pytest.mark.parametrize("range_mv", PS2000A_RANGES_MV)
def test_maximum_value_reads_full_scale_on_every_range(range_mv):
    volts = adc_to_volts([MAXIMUM, 0, -MAXIMUM], range_mv, MAXIMUM)

    assert volts.tolist() == [range_mv / 1_000, 0.0, -range_mv / 1_000]


@pytest.mark.parametrize(("counts", "range_mv", "maximum"), [
    (1, 5_000, MAXIMUM), (-1, 20, MAXIMUM), (12_345, 2_000, MAXIMUM), (-3_992, 20_000, MAXIMUM),
    (4_277, 20_000, MAXIMUM), (7, 50, 32_767), (-32_768, 50_000, 32_512),
])
def test_rounds_once_the_exact_quotient(counts, range_mv, maximum):
    # Python's int / int is the exact quotient correctly rounded: one rounding.
    assert adc_to_volts([counts], range_mv, maximum)[0] == counts * range_mv / (1_000 * maximum)


def test_does_not_overflow_int16_counts():
    # 32767 * 20000 overflows int16 and int32 arithmetic alike.
    volts = adc_to_volts(array("h", [32_767, -32_768]), 20_000, MAXIMUM)

    assert volts.tolist() == [32_767 * 20 / MAXIMUM, -32_768 * 20 / MAXIMUM]


@pytest.mark.parametrize("counts", [
    array("h", [-2, 0, 3]), [-2, 0, 3], numpy.array([-2, 0, 3], dtype=numpy.int16),
], ids=["stream-read", "list", "ndarray"])
def test_returns_float64_volts_one_per_count(counts):
    volts = adc_to_volts(counts, 5_000, MAXIMUM)

    assert volts.dtype == numpy.float64
    assert volts.tolist() == [-2 * 5 / MAXIMUM, 0.0, 3 * 5 / MAXIMUM]


def test_converts_nothing_to_nothing():
    assert adc_to_volts(array("h"), 5_000, MAXIMUM).shape == (0,)


@pytest.mark.parametrize("range_mv", [0, 25, 5, 100_000])
def test_refuses_a_range_outside_the_api(range_mv):
    with pytest.raises(ValueError, match=f"{range_mv} mV is not a ps2000a range"):
        adc_to_volts([1], range_mv, MAXIMUM)


@pytest.mark.parametrize("maximum", [0, -32512])
def test_refuses_a_maximum_value_that_is_not_positive(maximum):
    with pytest.raises(ValueError, match="MaximumValue must be positive"):
        adc_to_volts([1], 5_000, maximum)
