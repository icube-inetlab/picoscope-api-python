"""Capture CH A and PORT0 of a PicoScope into a fixture file (bench tool).

Run it where Pico's SDK and a unit are, not in CI. It streams CH A and PORT0
through :func:`picoscope_mso.open_stream`, as an application's reader does, and
stores every read unchanged, chunk boundaries included, so that tests can replay
exactly what a reader hands on.

Format (version 2): gzip of a one-line JSON header, a newline, then every CH A
sample as little-endian int16, one chunk after the other, then every PORT0 word
as little-endian uint16, in the same order; the header's ``chunk_lengths`` gives
each chunk's length in samples. :func:`read_fixture` reads it back.

Usage, from the directory that contains the package::

    python -m picoscope_mso.tools.capture_fixture --range-mv 5000 --seconds 4 --out stream.raw.gz
"""

import argparse
import gzip
import json
import logging
import sys
import time
from array import array
from pathlib import Path

from picoscope_mso import device

FIXTURE_VERSION = 2

logger = logging.getLogger("capture_fixture")


def capture(serial: str, range_mv: int, seconds: float) -> tuple[dict, list[device.Samples]]:
    """Stream CH A and PORT0 of unit ``serial`` until ``seconds`` of samples have been read.

    Returns the fixture header (all but ``chunk_lengths`` and ``version``, which
    :func:`write_fixture` adds) and every read, in order.
    """
    wanted = round(seconds * 1e9 / device.SAMPLE_INTERVAL_NS)
    chunks: list[device.Samples] = []
    read = 0
    with device.open_stream(serial, range_mv) as stream:
        while read < wanted:
            chunks.append(stream.read())
            read += len(chunks[-1].ch_a)
    identity = stream.identity
    header = {
        "description": "CH A and PORT0 of a PicoScope, as picoscope_mso.open_stream reads them.",
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "serial": identity.serial,
        "variant": identity.variant,
        "model": identity.model.name,
        "maximum_value": identity.maximum_value,
        "range_mv": range_mv,
        "coupling": "DC",
        "port0_threshold": device.PORT0_THRESHOLD,
        "sample_interval_ns": device.SAMPLE_INTERVAL_NS,
        "over_range_blocks": stream.over_range_blocks,
    }
    return header, chunks


def write_fixture(path: Path, header: dict, chunks: list[device.Samples]) -> None:
    """Write ``chunks`` and ``header`` in the format of the module docstring."""
    header = {**header, "version": FIXTURE_VERSION,
              "chunk_lengths": [len(chunk.ch_a) for chunk in chunks]}
    blob = b"".join(_little_endian(chunk.ch_a) for chunk in chunks) + b"".join(
        _little_endian(chunk.port0) for chunk in chunks)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb", compresslevel=9) as f:
        f.write(json.dumps(header, sort_keys=True).encode() + b"\n" + blob)


def read_fixture(path: Path) -> tuple[dict, list[device.Samples]]:
    """Return the header and the chunks of a fixture, chunk boundaries as captured.

    Raises:
        ValueError: the fixture is not in this module's format version, or holds
            more or fewer samples than its ``chunk_lengths`` count.
    """
    with gzip.open(path, "rb") as f:
        head, _, blob = f.read().partition(b"\n")
    header = json.loads(head)
    if header.get("version") != FIXTURE_VERSION:
        raise ValueError(f"{path}: fixture version {header.get('version')!r}, "
                         f"this tool reads version {FIXTURE_VERSION}")
    ch_a, port0 = array("h"), array("H")
    # A truncated or padded file would otherwise split CH A from PORT0 at the
    # wrong byte and still load.
    count = sum(header["chunk_lengths"])
    expected = count * (ch_a.itemsize + port0.itemsize)
    if len(blob) != expected:
        raise ValueError(f"{path}: {len(blob)} bytes of samples, where its chunk_lengths "
                         f"({count} samples) need {expected}")
    middle = count * ch_a.itemsize
    ch_a.frombytes(blob[:middle])
    port0.frombytes(blob[middle:])
    if sys.byteorder == "big":
        ch_a.byteswap()
        port0.byteswap()
    chunks = []
    start = 0
    for length in header["chunk_lengths"]:
        chunks.append(device.Samples(ch_a[start:start + length], port0[start:start + length]))
        start += length
    return header, chunks


def _little_endian(chunk: array) -> bytes:
    if sys.byteorder == "big":
        chunk = array(chunk.typecode, chunk)
        chunk.byteswap()
    return chunk.tobytes()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--serial", help="the unit to stream (default: the only one connected)")
    parser.add_argument("--range-mv", type=int, required=True,
                        help="CH A range in millivolts, one of the model's ranges")
    parser.add_argument("--seconds", type=float, default=4.0,
                        help="seconds of samples to record (default: 4)")
    parser.add_argument("--out", type=Path, required=True, help="fixture path, e.g. stream.raw.gz")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    serial = args.serial
    if serial is None:
        serials = device.enumerate_units()
        if len(serials) != 1:
            raise SystemExit(f"{len(serials)} units connected ({', '.join(serials) or 'none'}); "
                             "name one with --serial")
        serial = serials[0]
    header, chunks = capture(serial, args.range_mv, args.seconds)
    write_fixture(args.out, header, chunks)
    samples = sum(len(chunk.ch_a) for chunk in chunks)
    logger.info(f"wrote {args.out}: {header['model']} {header['serial']}, "
                f"+/-{args.range_mv} mV, {len(chunks)} reads, {samples} samples, "
                f"{header['over_range_blocks']} blocks over range, "
                f"{args.out.stat().st_size} bytes")


if __name__ == "__main__":
    main()
