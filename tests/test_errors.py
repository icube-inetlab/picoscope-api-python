"""The driver's error types."""

import pickle

import pytest

from picoscope_mso import (
    PicoScopeError,
    PicoStatusError,
    SampleIntervalError,
    UnsupportedModelError,
)


class TestUnsupportedModelError:
    def test_is_a_driver_error(self):
        assert issubclass(UnsupportedModelError, PicoScopeError)

    def test_names_the_variant_and_the_serial(self):
        error = UnsupportedModelError("2204A", "JO123/0042")

        assert (error.variant, error.serial) == ("2204A", "JO123/0042")
        assert str(error) == "unsupported PicoScope variant '2204A' (serial JO123/0042)"

    def test_survives_pickling(self):
        # Detection runs in a helper process, which sends its error to the parent.
        error = pickle.loads(pickle.dumps(UnsupportedModelError("2204A", "JO123/0042")))

        assert type(error) is UnsupportedModelError
        assert (error.variant, error.serial) == ("2204A", "JO123/0042")
        assert str(error) == "unsupported PicoScope variant '2204A' (serial JO123/0042)"


class TestPicoStatusError:
    def test_is_a_driver_error(self):
        assert issubclass(PicoStatusError, PicoScopeError)

    @pytest.mark.parametrize(("serial", "text"), [
        ("13033/0024", "ps2000aOpenUnit returned PICO_FW_FAIL (serial 13033/0024)"),
        (None, "ps2000aOpenUnit returned PICO_FW_FAIL"),
    ])
    def test_names_the_call_the_status_and_the_unit(self, serial, text):
        error = PicoStatusError("ps2000aOpenUnit", "PICO_FW_FAIL", serial)

        assert (error.call, error.status, error.serial) == ("ps2000aOpenUnit", "PICO_FW_FAIL", serial)
        assert str(error) == text

    def test_survives_pickling(self):
        error = pickle.loads(pickle.dumps(PicoStatusError("ps2000aOpenUnit", "PICO_FW_FAIL", "13033/0024")))

        assert type(error) is PicoStatusError
        assert (error.call, error.status, error.serial) == ("ps2000aOpenUnit", "PICO_FW_FAIL", "13033/0024")


class TestSampleIntervalError:
    def test_is_a_driver_error(self):
        assert issubclass(SampleIntervalError, PicoScopeError)

    def test_names_both_intervals_and_the_unit(self):
        error = SampleIntervalError(10_000, 10_240, "13033/0024")

        assert (error.requested_ns, error.actual_ns, error.serial) == (10_000, 10_240, "13033/0024")
        assert str(error) == "unit 13033/0024 streams one sample every 10240 ns, not every 10000 ns"

    def test_survives_pickling(self):
        # The reader process may hand its error to another process.
        error = pickle.loads(pickle.dumps(SampleIntervalError(10_000, 10_240, "13033/0024")))

        assert type(error) is SampleIntervalError
        assert (error.requested_ns, error.actual_ns, error.serial) == (10_000, 10_240, "13033/0024")
