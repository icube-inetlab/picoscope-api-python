"""The model table and model identification."""

import dataclasses

import pytest

from picoscope_mso import (
    PS2000A_RANGES_MV,
    ModelSpec,
    UnsupportedModelError,
    identify_model,
    models,
    sdk,
)

# A made-up model; the real entries come from the bench.
SPEC = ModelSpec(
    name="Test MSO",
    analog_channels=2,
    digital_ports=2,
    input_ranges_mv=(50, 5_000, 20_000),
    analog_offset=False,
)


def test_ranges_follow_the_ps2000a_enum_order():
    # PS2000A_10MV = 0 ... PS2000A_50V = 11; the picoscope tier checks the SDK.
    assert PS2000A_RANGES_MV == (
        10, 20, 50, 100, 200, 500, 1_000, 2_000, 5_000, 10_000, 20_000, 50_000)


@pytest.mark.picoscope
def test_ranges_match_the_sdk_enum():
    ps = sdk.load()
    names = [f"PS2000A_{mv}MV" if mv < 1_000 else f"PS2000A_{mv // 1_000}V"
             for mv in PS2000A_RANGES_MV]

    assert [ps.PS2000A_RANGE[name] for name in names] == list(range(len(names)))
    assert ps.PS2000A_RANGE["PS2000A_MAX_RANGES"] == len(names)


class TestIdentifyModel:
    @pytest.fixture
    def table(self, monkeypatch):
        other = dataclasses.replace(SPEC, name="Other MSO")
        monkeypatch.setattr(models, "MODELS", {"TEST MSO": SPEC, "OTHER MSO": other})

    @pytest.mark.usefixtures("table")
    def test_returns_the_model_of_the_variant(self):
        assert identify_model("TEST MSO", "JO123/0042") is SPEC
        assert identify_model("OTHER MSO", "JO123/0042").name == "Other MSO"

    @pytest.mark.usefixtures("table")
    @pytest.mark.parametrize("variant", ["UNKNOWN", "TEST", "TEST MSO ", "test mso", ""])
    def test_refuses_a_variant_not_in_the_table(self, variant):
        with pytest.raises(UnsupportedModelError) as caught:
            identify_model(variant, "JO123/0042")

        assert (caught.value.variant, caught.value.serial) == (variant, "JO123/0042")

    def test_the_shipped_table_refuses_an_unknown_variant(self):
        with pytest.raises(UnsupportedModelError):
            identify_model("NOT A PICOSCOPE", "JO123/0042")

    def test_the_shipped_table_knows_the_2206b_mso(self):
        # As recorded from a unit on the bench (ADR 0013, addendum A2).
        assert identify_model("2206BMSO", "13033/0024") == ModelSpec(
            name="PicoScope 2206B MSO",
            analog_channels=2,
            digital_ports=2,
            input_ranges_mv=(20, 50, 100, 200, 500, 1_000, 2_000, 5_000, 10_000, 20_000),
            analog_offset=True,
        )


class TestModelSpec:
    def test_accepts_every_api_range(self):
        spec = dataclasses.replace(SPEC, input_ranges_mv=PS2000A_RANGES_MV)

        assert spec.input_ranges_mv == PS2000A_RANGES_MV

    @pytest.mark.parametrize("ranges", [(), (25,), (5_000, 100_000), (5,)])
    def test_refuses_ranges_outside_the_api(self, ranges):
        with pytest.raises(ValueError, match="Test MSO: input ranges"):
            dataclasses.replace(SPEC, input_ranges_mv=ranges)

    def test_refuses_a_model_without_digital_ports(self):
        with pytest.raises(ValueError, match="Test MSO: PORT0"):
            dataclasses.replace(SPEC, digital_ports=0)

    def test_refuses_a_model_without_analog_channels(self):
        with pytest.raises(ValueError, match="Test MSO: CH A"):
            dataclasses.replace(SPEC, analog_channels=0)
