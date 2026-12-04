"""The fixture-capture tool, against the fake SDK."""

import gzip
import json
import re
from array import array

import pytest

from fake_picosdk import FakeUnit, Poll
from picoscope_mso import Samples, device
from picoscope_mso.tools.capture_fixture import capture, main, read_fixture, write_fixture

SERIAL = "13033/0024"
# What capture() adds to the header besides the unit and the range.
STREAM = {"coupling": "DC", "port0_threshold": 9_000, "sample_interval_ns": 10_000}


@pytest.fixture
def units(fake_sdk, monkeypatch):
    """The fake SDK's connected units, initially none, polled with no pause."""
    monkeypatch.setattr(device, "RING_SAMPLES", 8)
    monkeypatch.setattr(device, "POLL_INTERVAL_S", 0)
    return fake_sdk.library.units


def seconds(samples: int) -> float:
    return samples * 10e-6


def samples(ch_a: list[int], port0: list[int]) -> Samples:
    return Samples(array("h", ch_a), array("H", port0))


def port0_word(k: int) -> int:
    """The fake unit's PORT0 word at the k-th sample: the upper byte set, unlike CH A's."""
    return 0xA500 + k


def streamed(start: int, stop: int) -> Samples:
    """What the fake streams from the start-th sample to the one before the stop-th."""
    return Samples(array("h", range(start, stop)), array("H", map(port0_word, range(start, stop))))


class TestFormat:
    def test_reads_back_what_it_writes(self, tmp_path):
        chunks = [samples([0, -1, 32_767], [0, 0xFFFF, 0x8000]), samples([], []),
                  samples([-32_768, 5], [3, 0x7FFF])]
        path = tmp_path / "sub" / "stream.raw.gz"

        write_fixture(path, {"range_mv": 5_000}, chunks)

        header, read = read_fixture(path)
        assert read == chunks
        assert header == {"range_mv": 5_000, "version": 2, "chunk_lengths": [3, 0, 2]}

    def test_is_gzipped_json_header_then_ch_a_int16_then_port0_uint16_little_endian(
            self, tmp_path):
        path = tmp_path / "stream.raw.gz"

        write_fixture(path, {"range_mv": 5_000},
                      [samples([1, -2], [0x0003, 0xFF01]), samples([258], [0x8000])])

        head, _, blob = gzip.decompress(path.read_bytes()).partition(b"\n")
        assert json.loads(head)["chunk_lengths"] == [2, 1]
        assert blob == bytes([0x01, 0x00, 0xFE, 0xFF, 0x02, 0x01,
                              0x03, 0x00, 0x01, 0xFF, 0x00, 0x80])

    @pytest.mark.parametrize("version", [1, 3, None])
    def test_refuses_another_format_version(self, tmp_path, version):
        path = tmp_path / "stream.raw.gz"
        header = {"chunk_lengths": [1]} | ({} if version is None else {"version": version})
        path.write_bytes(gzip.compress(json.dumps(header).encode() + b"\n\x01\x00"))

        with pytest.raises(ValueError, match=f"fixture version {version!r}, this tool reads "
                                             "version 2"):
            read_fixture(path)

    @pytest.mark.parametrize("change", [-4, 4], ids=["one-sample-short", "one-sample-long"])
    def test_refuses_samples_its_header_does_not_count(self, tmp_path, change):
        path = tmp_path / "stream.raw.gz"
        write_fixture(path, {"range_mv": 5_000}, [samples([1, -2], [3, 4]), samples([5], [6])])
        head, _, blob = gzip.decompress(path.read_bytes()).partition(b"\n")
        blob = blob[:change] if change < 0 else blob + bytes(change)
        path.write_bytes(gzip.compress(head + b"\n" + blob))

        with pytest.raises(ValueError, match=re.escape(
                f"{len(blob)} bytes of samples, where its chunk_lengths (3 samples) need 12")):
            read_fixture(path)


class TestCapture:
    def test_stores_every_read_until_the_duration_is_streamed(self, units):
        unit = FakeUnit(SERIAL, port0_word=port0_word)
        unit.polls = [Poll(3), Poll(), Poll(5), Poll(4)]
        units.append(unit)

        header, chunks = capture(SERIAL, 5_000, seconds(8))

        assert chunks == [streamed(0, 3), streamed(3, 8)]
        assert unit.polls == [Poll(4)]
        assert unit.stopped

    def test_keeps_the_read_that_passes_the_duration_whole(self, units):
        unit = FakeUnit(SERIAL)
        unit.polls = [Poll(6), Poll(6)]
        units.append(unit)

        _, chunks = capture(SERIAL, 5_000, seconds(8))

        assert [(len(chunk.ch_a), len(chunk.port0)) for chunk in chunks] == [(6, 6), (6, 6)]

    def test_describes_the_unit_the_range_and_over_range(self, units):
        unit = FakeUnit(SERIAL)
        unit.polls = [Poll(2, overflow=1)]
        units.append(unit)

        header, _ = capture(SERIAL, 2_000, seconds(2))

        assert {key: header[key] for key in (
            "serial", "variant", "model", "maximum_value", "range_mv", "coupling",
            "port0_threshold", "sample_interval_ns", "over_range_blocks")} == {
            "serial": SERIAL, "variant": "2206BMSO", "model": "PicoScope 2206B MSO",
            "maximum_value": 32512, "range_mv": 2_000, **STREAM, "over_range_blocks": 1}


class TestMain:
    def test_captures_the_only_connected_unit_into_the_file(self, units, tmp_path):
        unit = FakeUnit(SERIAL, port0_word=port0_word)
        unit.polls = [Poll(4)]
        units.append(unit)
        path = tmp_path / "stream.raw.gz"

        main(["--range-mv", "5000", "--seconds", str(seconds(4)), "--out", str(path)])

        header, chunks = read_fixture(path)
        assert chunks == [streamed(0, 4)]
        assert (header["serial"], header["range_mv"]) == (SERIAL, 5_000)

    def test_captures_the_unit_serial_names(self, units, tmp_path):
        units += [FakeUnit("AAAA/0001"), FakeUnit("BBBB/0002", maximum_value=200)]
        units[1].polls = [Poll(4)]
        path = tmp_path / "stream.raw.gz"

        main(["--serial", "BBBB/0002", "--range-mv", "5000", "--seconds", str(seconds(4)),
              "--out", str(path)])

        assert read_fixture(path)[0]["maximum_value"] == 200

    @pytest.mark.parametrize(("serials", "listed"), [
        ([], "0 units connected (none)"),
        (["AAAA/0001", "BBBB/0002"], "2 units connected (AAAA/0001, BBBB/0002)"),
    ])
    def test_needs_a_serial_unless_exactly_one_unit_is_connected(self, units, tmp_path, serials,
                                                                 listed):
        units += [FakeUnit(serial) for serial in serials]

        with pytest.raises(SystemExit, match=re.escape(f"{listed}; name one with --serial")):
            main(["--range-mv", "5000", "--out", str(tmp_path / "stream.raw.gz")])

        assert not (tmp_path / "stream.raw.gz").exists()
