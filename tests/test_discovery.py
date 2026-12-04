"""Finding and identifying units, against the fake SDK (and a real unit in the picoscope tier)."""

import pickle

import pytest

import fake_picosdk
from fake_picosdk import FakeUnit
from picoscope_mso import (
    PicoStatusError,
    UnitIdentity,
    UnsupportedModelError,
    discover,
    enumerate_units,
    identify,
    models,
    sdk,
)

SPEC_2206B = models.MODELS["2206BMSO"]


@pytest.fixture
def units(fake_sdk):
    """The fake SDK's connected units, initially none; the test appends them."""
    return fake_sdk.library.units


@pytest.fixture
def open_units(fake_sdk):
    """The units the fake SDK holds open, by handle; empty once every unit is closed."""
    return fake_sdk.library.open_units


class TestEnumerateUnits:
    def test_lists_no_serial_without_a_unit(self, units):
        assert enumerate_units() == []

    def test_lists_the_serial_of_each_unit(self, units):
        units += [FakeUnit("13033/0024"), FakeUnit("JO123/0042")]

        assert enumerate_units() == ["13033/0024", "JO123/0042"]

    def test_opens_no_unit(self, units, open_units):
        units.append(FakeUnit("13033/0024"))

        enumerate_units()

        assert open_units == {}

    def test_reports_a_failed_enumeration(self, units, fake_sdk):
        units.append(FakeUnit("13033/0024"))
        fake_sdk.library.enumerate_status = "PICO_NOT_RESPONDING"

        with pytest.raises(PicoStatusError) as caught:
            enumerate_units()

        assert (caught.value.call, caught.value.status, caught.value.serial) == (
            "ps2000aEnumerateUnits", "PICO_NOT_RESPONDING", None)


class TestIdentify:
    def test_reports_the_variant_model_and_maximum_value(self, units, open_units):
        units.append(FakeUnit("13033/0024", variant="2206BMSO", maximum_value=32512))

        assert identify("13033/0024") == UnitIdentity(
            serial="13033/0024", variant="2206BMSO", model=SPEC_2206B, maximum_value=32512)
        assert open_units == {}

    def test_opens_the_unit_it_names(self, units):
        units += [FakeUnit("AAAA/0001", maximum_value=100), FakeUnit("BBBB/0002", maximum_value=200)]

        assert identify("BBBB/0002").maximum_value == 200

    # An unknown variant, and a ps2000a unit without digital ports.
    @pytest.mark.parametrize("variant", ["9999XMSO", "2206B"])
    def test_refuses_a_variant_not_in_the_table_and_closes_the_unit(self, units, open_units,
                                                                     variant):
        units.append(FakeUnit("13033/0024", variant=variant))

        with pytest.raises(UnsupportedModelError) as caught:
            identify("13033/0024")

        assert (caught.value.variant, caught.value.serial) == (variant, "13033/0024")
        assert open_units == {}

    @pytest.mark.parametrize("status", ["PICO_FW_FAIL", "PICO_NOT_RESPONDING"])
    def test_reports_a_failed_open(self, units, open_units, status):
        units.append(FakeUnit("13033/0024", open_status=status))

        with pytest.raises(PicoStatusError) as caught:
            identify("13033/0024")

        assert (caught.value.call, caught.value.status, caught.value.serial) == (
            "ps2000aOpenUnit", status, "13033/0024")
        assert open_units == {}

    def test_reports_a_unit_gone_before_its_open(self, units):
        with pytest.raises(PicoStatusError) as caught:
            identify("13033/0024")

        assert (caught.value.call, caught.value.status) == ("ps2000aOpenUnit", "PICO_NOT_FOUND")

    def test_closes_the_unit_when_a_call_fails_after_its_open(self, units, open_units):
        units.append(FakeUnit("13033/0024", info_status="PICO_INVALID_INFO"))

        with pytest.raises(PicoStatusError) as caught:
            identify("13033/0024")

        assert (caught.value.call, caught.value.status) == ("ps2000aGetUnitInfo", "PICO_INVALID_INFO")
        assert open_units == {}

    def test_its_result_survives_pickling(self, units):
        # It is sent from a helper process to the parent.
        units.append(FakeUnit("13033/0024"))
        identity = identify("13033/0024")

        assert pickle.loads(pickle.dumps(identity)) == identity


class TestDiscover:
    def test_finds_nothing_without_a_unit(self, units):
        assert discover() == []

    def test_identifies_one_unit(self, units, open_units):
        units.append(FakeUnit("13033/0024"))

        assert [identity.serial for identity in discover()] == ["13033/0024"]
        assert open_units == {}

    def test_identifies_each_of_two_units(self, units, open_units):
        units += [FakeUnit("AAAA/0001", maximum_value=100), FakeUnit("BBBB/0002", maximum_value=200)]

        assert [(identity.serial, identity.maximum_value) for identity in discover()] == [
            ("AAAA/0001", 100), ("BBBB/0002", 200)]
        assert open_units == {}

    @pytest.mark.parametrize(("second", "error"), [
        (FakeUnit("BBBB/0002", variant="2206B"), UnsupportedModelError),
        (FakeUnit("BBBB/0002", open_status="PICO_FW_FAIL"), PicoStatusError),
    ], ids=["unsupported", "open-failure"])
    def test_fails_on_any_unit_it_cannot_identify(self, units, open_units, second, error):
        units += [FakeUnit("AAAA/0001"), second]

        with pytest.raises(error) as caught:
            discover()

        assert caught.value.serial == "BBBB/0002"
        assert open_units == {}


@pytest.mark.picoscope
def test_the_fake_statuses_and_info_codes_are_the_sdks():
    ps = sdk.load()

    assert {name: ps.PICO_STATUS[name] for name in fake_picosdk.PICO_STATUS} == fake_picosdk.PICO_STATUS
    assert {name: ps.PICO_INFO[name] for name in fake_picosdk.PICO_INFO} == fake_picosdk.PICO_INFO


@pytest.mark.picoscope
def test_discovers_the_connected_units():
    # Needs at least one supported unit over USB, which no other process holds.
    identities = discover()

    assert identities, "no unit found"
    assert [identity.serial for identity in identities] == enumerate_units()
    for identity in identities:
        assert models.MODELS[identity.variant] == identity.model
        assert identity.maximum_value > 0
