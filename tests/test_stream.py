"""Streaming CH A and PORT0, against the fake SDK (and a real unit in the picoscope tier)."""

import logging
import pickle
import time
from array import array

import pytest

import fake_picosdk
from fake_picosdk import CH_A, CH_B, PORT0, PORT1, FakeUnit, Poll
from picoscope_mso import (
    PicoStatusError,
    SampleIntervalError,
    Samples,
    UnitIdentity,
    UnsupportedModelError,
    device,
    digital_line,
    discover,
    models,
    open_stream,
    sdk,
)

SERIAL = "13033/0024"
# The fake's ring is this short, so a few polls go around it.
RING = 8
# Block sizes that go around such a ring many times: blocks that end at its end,
# cross it, fill it whole, and single samples; 73 samples in all.
SIZES = [3, 8, 1, 7, 5, 8, 2, 6, 4, 8, 8, 1, 2, 3, 7]


@pytest.fixture
def unit(fake_sdk, monkeypatch):
    """One connected 2206B MSO, streaming into a ring of RING samples, polled with no pause."""
    monkeypatch.setattr(device, "RING_SAMPLES", RING)
    monkeypatch.setattr(device, "POLL_INTERVAL_S", 0)
    unit = FakeUnit(SERIAL)
    fake_sdk.library.units.append(unit)
    return unit


@pytest.fixture
def open_units(fake_sdk):
    """The units the fake SDK holds open, by handle; empty once every unit is closed."""
    return fake_sdk.library.open_units


def streamed(start: int, stop: int) -> array:
    """The fake's CH A samples from the start-th streamed to the one before the stop-th."""
    return array("h", range(start, stop))


def read_all(stream, reads: int) -> Samples:
    """``reads`` reads of ``stream``, joined."""
    ch_a, port0 = array("h"), array("H")
    for _ in range(reads):
        samples = stream.read()
        ch_a += samples.ch_a
        port0 += samples.port0
    return Samples(ch_a, port0)


def rising_edges(levels: list[int]) -> int:
    return sum(1 for before, after in zip(levels, levels[1:]) if (before, after) == (0, 1))


class TestConfiguration:
    @pytest.mark.parametrize(("range_mv", "enum"), [(20, 1), (5_000, 8), (20_000, 10)])
    def test_sets_ch_a_to_dc_on_the_range_with_no_offset_and_disables_ch_b(self, unit,
                                                                           range_mv, enum):
        with open_stream(SERIAL, range_mv):
            pass

        # enabled, PS2000A_DC, the PS2000A_RANGE value, no analog offset; CH B
        # disabled, the rest of its settings CH A's.
        assert unit.channels == {CH_A: (1, 1, enum, 0.0), CH_B: (0, 1, enum, 0.0)}

    def test_enables_port0_at_the_logic_threshold_and_disables_port1(self, unit):
        with open_stream(SERIAL, 5_000):
            pass

        # 9000 is about 1.37 V (ADR 0013 of the monitoring application, 2.5).
        assert unit.ports == {PORT0: (1, 9_000), PORT1: (0, 0)}

    def test_streams_every_sample_at_10_us_into_the_rings_until_stopped(self, unit):
        with open_stream(SERIAL, 5_000):
            pass

        assert {source: settings[1:] for source, settings in unit.buffers.items()} == {
            CH_A: (RING, 0, 0), PORT0: (RING, 0, 0)}
        assert unit.buffers[CH_A][0] is not unit.buffers[PORT0][0]
        assert unit.streaming == {"interval": 10_000, "time_units": 2, "pre_trigger": 0,
                                  "post_trigger": RING, "auto_stop": 0, "ratio": 1,
                                  "ratio_mode": 0, "overview_length": RING}

    def test_reports_the_unit_and_the_range(self, unit):
        with open_stream(SERIAL, 5_000) as stream:
            assert stream.identity == UnitIdentity(serial=SERIAL, variant="2206BMSO",
                                                   model=models.MODELS["2206BMSO"],
                                                   maximum_value=32512)
            assert stream.range_mv == 5_000

    # 10 mV and 50 V are ps2000a ranges the 2206B MSO refuses; 25 mV is no range.
    @pytest.mark.parametrize("range_mv", [10, 50_000, 25])
    def test_refuses_a_range_the_model_lacks_and_closes_the_unit(self, unit, open_units, range_mv):
        with pytest.raises(ValueError, match=f"PicoScope 2206B MSO has no \\+/-{range_mv} mV range"):
            with open_stream(SERIAL, range_mv):
                pass

        assert (unit.channels, unit.ports) == ({}, {})
        assert open_units == {}

    def test_refuses_an_unsupported_variant_and_closes_the_unit(self, unit, open_units):
        unit.variant = "9999XMSO"

        with pytest.raises(UnsupportedModelError):
            with open_stream(SERIAL, 5_000):
                pass

        assert unit.streaming is None
        assert open_units == {}

    def test_reports_a_failed_configuration_and_closes_the_unit(self, unit, open_units):
        unit.channel_status = "PICO_INVALID_VOLTAGE_RANGE"

        with pytest.raises(PicoStatusError) as caught:
            with open_stream(SERIAL, 5_000):
                pass

        assert (caught.value.call, caught.value.status, caught.value.serial) == (
            "ps2000aSetChannel", "PICO_INVALID_VOLTAGE_RANGE", SERIAL)
        assert unit.streaming is None
        assert open_units == {}

    def test_reports_a_failed_port_configuration_and_closes_the_unit(self, unit, open_units):
        unit.port_status = "PICO_INVALID_DIGITAL_PORT"

        with pytest.raises(PicoStatusError) as caught:
            with open_stream(SERIAL, 5_000):
                pass

        assert (caught.value.call, caught.value.status, caught.value.serial) == (
            "ps2000aSetDigitalPort", "PICO_INVALID_DIGITAL_PORT", SERIAL)
        assert unit.streaming is None
        assert open_units == {}


class TestInterval:
    # Close to 10 us, but not exactly: every timestamp would drift.
    @pytest.mark.parametrize("actual_ns", [9_984, 10_016, 10_240, 20_000])
    def test_refuses_any_other_interval_and_stops_the_unit(self, unit, open_units, actual_ns):
        unit.interval = actual_ns

        with pytest.raises(SampleIntervalError) as caught:
            with open_stream(SERIAL, 5_000):
                pass

        assert (caught.value.requested_ns, caught.value.actual_ns, caught.value.serial) == (
            10_000, actual_ns, SERIAL)
        assert unit.stopped
        assert open_units == {}

    def test_accepts_exactly_10_us(self, unit):
        unit.interval = 10_000

        with open_stream(SERIAL, 5_000):
            pass

        assert unit.stopped


class TestRead:
    def test_returns_each_block_as_it_arrives(self, unit):
        unit.polls = [Poll(3), Poll(2)]

        with open_stream(SERIAL, 5_000) as stream:
            assert stream.read().ch_a == streamed(0, 3)
            assert stream.read().ch_a == streamed(3, 5)

    def test_polls_until_a_block_arrives_pausing_between_polls(self, unit, monkeypatch):
        pauses = []
        monkeypatch.setattr(device.time, "sleep", pauses.append)
        unit.polls = [Poll(), Poll(), Poll(4)]

        with open_stream(SERIAL, 5_000) as stream:
            assert stream.read().ch_a == streamed(0, 4)

        assert unit.polls == []
        assert pauses == [device.POLL_INTERVAL_S] * 2

    def test_returns_int16_counts_and_uint16_words_that_survive_pickling(self, unit):
        # The reader process sends each read to the collector process.
        unit.port0_word = lambda k: 0xFF00 + k
        unit.polls = [Poll(5)]

        with open_stream(SERIAL, 5_000) as stream:
            samples = stream.read()

        assert type(samples) is Samples
        assert [(type(a), a.typecode) for a in (samples.ch_a, samples.port0)] == [
            (array, "h"), (array, "H")]
        assert pickle.loads(pickle.dumps(samples)) == Samples(
            streamed(0, 5), array("H", range(0xFF00, 0xFF05)))

    def test_reports_a_failed_poll_then_stops_and_closes_the_unit(self, unit, open_units):
        unit.polls = [Poll(2), Poll(status="PICO_NOT_RESPONDING")]

        with pytest.raises(PicoStatusError) as caught:
            with open_stream(SERIAL, 5_000) as stream:
                stream.read()
                stream.read()

        assert (caught.value.call, caught.value.status, caught.value.serial) == (
            "ps2000aGetStreamingLatestValues", "PICO_NOT_RESPONDING", SERIAL)
        assert unit.stopped
        assert open_units == {}


class TestRing:
    def test_continues_at_the_start_of_the_ring(self, unit):
        # The second block ends at the end of the ring, the third starts at 0, as
        # the SDK hands them over (ADR 0013, addendum A3).
        unit.polls = [Poll(5), Poll(3), Poll(4)]

        with open_stream(SERIAL, 5_000) as stream:
            assert [stream.read().ch_a for _ in range(3)] == [
                streamed(0, 5), streamed(5, 8), streamed(8, 12)]

    def test_copies_a_block_that_crosses_the_end_of_the_ring(self, unit):
        unit.polls = [Poll(6), Poll(5)]

        with open_stream(SERIAL, 5_000) as stream:
            stream.read()
            assert stream.read().ch_a == streamed(6, 11)

    def test_goes_around_the_ring_many_times_without_a_gap(self, unit):
        unit.polls = [Poll(size) for size in SIZES]

        with open_stream(SERIAL, 5_000) as stream:
            samples = read_all(stream, len(SIZES))

        assert samples.ch_a == streamed(0, sum(SIZES))


def word(k: int) -> int:
    """A PORT0 word that tells the k-th sample from its neighbours, every bit used."""
    return (k * 0x9E37 + 0x5A) & 0xFFFF


class TestAlignment:
    def test_each_read_holds_as_many_port0_words_as_ch_a_samples(self, unit):
        unit.polls = [Poll(size) for size in SIZES]

        with open_stream(SERIAL, 5_000) as stream:
            lengths = [(len(s.ch_a), len(s.port0)) for s in (stream.read() for _ in SIZES)]

        assert lengths == [(size, size) for size in SIZES]

    def test_port0_words_stay_with_their_ch_a_samples_around_the_ring(self, unit):
        # CH A's k-th sample reads k, so the word beside it must be word(k).
        unit.port0_word = word
        unit.polls = [Poll(size) for size in SIZES]

        with open_stream(SERIAL, 5_000) as stream:
            samples = read_all(stream, len(SIZES))

        assert samples.port0 == array("H", map(word, samples.ch_a))
        assert samples.ch_a == streamed(0, sum(SIZES))


class TestPort0:
    @pytest.mark.parametrize(("d0", "d1"), [(0, 0), (1, 0), (0, 1), (1, 1)])
    def test_reads_static_d0_d1_levels_whatever_the_other_lines_do(self, unit, d0, d1):
        # D2 to D7 and the upper byte change at every sample.
        unit.port0_word = lambda k: (word(k) & ~0b11) | d1 << 1 | d0
        unit.polls = [Poll(size) for size in SIZES]

        with open_stream(SERIAL, 5_000) as stream:
            port0 = read_all(stream, len(SIZES)).port0

        assert (digital_line(port0, 0), digital_line(port0, 1)) == (
            [d0] * sum(SIZES), [d1] * sum(SIZES))

    def test_counts_every_edge_across_reads_and_around_the_ring(self, unit):
        # D0: high 3 samples of 7; D1: high 5 of 11; samples 0 to 72.
        d0 = [int(k % 7 < 3) for k in range(sum(SIZES))]
        d1 = [int(k % 11 >= 6) for k in range(sum(SIZES))]
        unit.port0_word = lambda k: 0xFC | d1[k] << 1 | d0[k]
        unit.polls = [Poll(size) for size in SIZES]

        with open_stream(SERIAL, 5_000) as stream:
            port0 = read_all(stream, len(SIZES)).port0

        assert (digital_line(port0, 0), digital_line(port0, 1)) == (d0, d1)
        # Rising edges at 7, 14, ..., 70, and at 6, 17, ..., 72.
        assert (rising_edges(digital_line(port0, 0)), rising_edges(digital_line(port0, 1))) == (
            10, 7)

    def test_words_with_the_top_bit_set_read_unsigned(self, unit):
        # The SDK writes the words as int16.
        unit.port0_word = lambda k: 0x8003
        unit.polls = [Poll(2)]

        with open_stream(SERIAL, 5_000) as stream:
            assert stream.read().port0 == array("H", [0x8003, 0x8003])


class TestDigitalLine:
    @pytest.mark.parametrize("line", range(8))
    def test_returns_the_level_of_one_line_in_each_word(self, line):
        words = array("H", [1 << line, 0xFFFF ^ (1 << line), 0xFFFF, 0])

        assert digital_line(words, line) == [1, 0, 1, 0]

    def test_ignores_the_upper_byte(self):
        assert digital_line(array("H", [0xFF00, 0x0100, 0x8001]), 0) == [0, 0, 1]

    def test_accepts_any_sequence_of_ints_including_an_empty_one(self):
        assert digital_line([2, 3, 0], 1) == [1, 1, 0]
        assert digital_line(array("H"), 0) == []

    @pytest.mark.parametrize("line", [-1, 8, 15])
    def test_refuses_a_line_outside_port0(self, line):
        with pytest.raises(ValueError, match=f"PORT0 has lines D0 to D7, not D{line}"):
            digital_line([0], line)


class TestOverRange:
    def test_warns_when_ch_a_first_goes_over_range_then_counts(self, unit, caplog):
        unit.polls = [Poll(2), Poll(2, overflow=1), Poll(2), Poll(2, overflow=1)]

        with caplog.at_level(logging.WARNING, logger="picoscope_mso"):
            with open_stream(SERIAL, 5_000) as stream:
                for _ in range(4):
                    stream.read()
                warned_while_streaming = [record.getMessage() for record in caplog.records]
                assert stream.over_range_blocks == 2

        assert warned_while_streaming == [
            f"PicoScope {SERIAL}: CH A is over its +/-5000 mV range; "
            "clipped samples read full scale"]
        assert [record.getMessage() for record in caplog.records][1:] == [
            f"PicoScope {SERIAL}: CH A was over range in 2 blocks of this stream"]

    def test_ignores_ch_b_over_range(self, unit, caplog):
        unit.polls = [Poll(2, overflow=2)]

        with caplog.at_level(logging.WARNING, logger="picoscope_mso"):
            with open_stream(SERIAL, 5_000) as stream:
                stream.read()
                assert stream.over_range_blocks == 0

        assert caplog.records == []

    def test_samples_over_range_are_still_returned(self, unit):
        unit.polls = [Poll(3, overflow=1)]

        with open_stream(SERIAL, 5_000) as stream:
            assert stream.read().ch_a == streamed(0, 3)


class TestTeardown:
    def test_stops_and_closes_the_unit_on_exit(self, unit, open_units):
        with open_stream(SERIAL, 5_000):
            assert not unit.stopped
            assert len(open_units) == 1

        assert unit.stopped
        assert open_units == {}

    def test_stops_and_closes_the_unit_when_the_block_raises(self, unit, open_units):
        with pytest.raises(RuntimeError, match="reader failed"):
            with open_stream(SERIAL, 5_000):
                raise RuntimeError("reader failed")

        assert unit.stopped
        assert open_units == {}


@pytest.mark.picoscope
def test_the_fake_streaming_enums_and_callback_type_are_the_sdks():
    ps = sdk.load()

    for name in ("PS2000A_CHANNEL", "PS2000A_COUPLING", "PS2000A_TIME_UNITS", "PS2000A_RATIO_MODE",
                 "PS2000A_DIGITAL_PORT"):
        fake = getattr(fake_picosdk, name)
        assert {key: getattr(ps, name)[key] for key in fake} == fake, name
    assert ps.StreamingReadyType._argtypes_ == fake_picosdk.StreamingReadyType._argtypes_
    assert ps.StreamingReadyType._restype_ is fake_picosdk.StreamingReadyType._restype_


@pytest.mark.picoscope
def test_streams_ch_a_and_port0_of_a_connected_unit_at_100_000_samples_per_second():
    # Needs a supported unit over USB, which no other process holds. The largest
    # range of the 2206B MSO, so whatever CH A carries within +/-20 V is read.
    identities = discover()
    assert identities, "no unit found"

    with open_stream(identities[0].serial, 20_000) as stream:
        stream.read()
        start = time.monotonic()
        lengths = []
        while time.monotonic() - start < 3:
            read = stream.read()
            lengths.append((len(read.ch_a), len(read.port0)))
        elapsed = time.monotonic() - start

    assert all(ch_a == port0 for ch_a, port0 in lengths)
    # Blocks arrive about every 50 ms, so the count is known to a block or two.
    assert abs(sum(ch_a for ch_a, _ in lengths) - 100_000 * elapsed) < 10_000
    assert stream.over_range_blocks == 0
