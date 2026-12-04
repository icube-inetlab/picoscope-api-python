# picoscope-api-python

A Python driver for the **PicoScope 2000A MSO** mixed-signal oscilloscopes
over Pico Technology's `ps2000a` SDK: the PicoScope 2206B MSO today, the 2205
MSO once a unit is recorded (see Status).

It is maintained as a separate component and consumed as a git submodule,
mounted at `picoscope_mso/`, by the energy-monitoring project it was developed
for ([icube-inetlab/monitoring](https://github.com/icube-inetlab/monitoring); see its
[ADR 0013](https://github.com/icube-inetlab/monitoring/blob/HEAD/docs/adr/0013-multi-driver-monitoring-architecture.md)).

## Status

Discovery, identification, streaming CH A and the digital PORT0 (D0..D7) side
by side, the conversion to volts and the extraction of one digital line work.

| Module | Role |
|--------|------|
| `sdk.py` | loads picosdk's `ps2000a` module on first use, so the package imports without the SDK; `check_loadable()` loads it and returns nothing, for a helper process |
| `device.py` | `enumerate_units()`, `identify(serial)`, `discover()`: find the units and identify each one (variant, model, `MaximumValue`); `open_stream(serial, range_mv)`: stream CH A and PORT0 at 10 us, read through `Stream.read()` as `Samples`; `digital_line(port0, n)`: line Dn's levels |
| `convert.py` | `adc_to_volts(counts, range_mv, maximum_value)`: ADC counts to volts, vectorized with numpy; import it as `picoscope_mso.convert` |
| `models.py` | the model table: a unit's `PICO_VARIANT_INFO` string -> `ModelSpec` |
| `errors.py` | the driver's errors: `UnsupportedModelError`, `PicoStatusError`, `SampleIntervalError` |
| `tools/capture_fixture.py` | bench tool: records CH A and PORT0 reads into a fixture file, chunk boundaries included |

Each model-table entry (variant string, channels, digital ports, input ranges,
analog-offset support) is recorded from a real unit on the bench, not copied
from data sheets:

| Variant | Model | Analog channels | Digital ports | Input ranges | Analog offset |
|---------|-------|-----------------|---------------|--------------|---------------|
| `2206BMSO` | PicoScope 2206B MSO | 2 | 2 (D0..D15) | +/-20 mV to +/-20 V | yes |

The PicoScope 2205 MSO gets its entry once a unit is on the bench; until then,
like any variant missing from the table, its units are refused with
`UnsupportedModelError`.

Verified on a PicoScope 2206B MSO (Raspberry Pi CM4, picosdk 1.1,
`libps2000a` 2.2.158; the monitoring project's ADR 0013, addenda A2 to A4 and
A7): discovery and identification; streaming at exactly 10 us with no gap,
CH A and PORT0 sample for sample; D0 and D1 levels and edges; a PPS edge on
the same sample on CH B and D0. Still to verify: a DC reference read through
`convert.py`, before its golden master freezes it, and the PS2205 MSO. The
monitoring project's `docs/hardware-validation.md` holds the procedures.

## Requirements

- Python >= 3.12.
- To drive a unit: `picosdk`, Pico's Python wrappers (see `requirements.txt`),
  and Pico's native `libps2000a`, installed from Pico's packages and never
  redistributed here. `convert.py` also needs numpy, which picosdk installs;
  the rest of the package does not import it.

The package is not published: it is imported from the directory above it, as
`picoscope_mso`.

### Installing `libps2000a`

`libps2000a` is not in Debian's or Raspberry Pi OS's archives: it comes from
Pico's apt repository, which must be added first:

```sh
sudo curl -fsSL https://labs.picotech.com/Release.gpg.key \
    -o /usr/share/keyrings/picotech-archive-keyring.asc
echo "deb [signed-by=/usr/share/keyrings/picotech-archive-keyring.asc] https://labs.picotech.com/picoscope7/debian/ picoscope main" \
    | sudo tee /etc/apt/sources.list.d/picoscope7.list
sudo apt update
sudo apt install libps2000a
```

Tested with this source and `libps2000a` 2.2.158 on a Raspberry Pi CM4
(Debian 12, arm64).

The package installs `/opt/picoscope/lib/libps2000a.so` (it depends on
`libusb-1.0-0`), and its install script writes two files that `dpkg -S`
therefore does not attribute to it:

- `/etc/ld.so.conf.d/picoscope.conf`, which adds `/opt/picoscope/lib` to the
  loader's configuration. The script runs `ldconfig` before writing it, so
  after a first install the library may be missing from the cache: if
  `ldconfig -p | grep libps2000a` prints nothing, run `sudo ldconfig`;
- `/etc/udev/rules.d/95-pico.rules`, a udev rule that opens Pico's USB devices
  (vendor `0ce9`) to every user; the script then reloads the rules. A unit
  connected during the install may need replugging.

picosdk finds the library with `ctypes.util.find_library`, which looks in the
`ldconfig` cache first. It searches `LD_LIBRARY_PATH` too, but only through
binutils' `ld` and `objdump`, so the cache is the dependable route.

## Usage

```python
from picoscope_mso import discover

for unit in discover():   # UnitIdentity: serial, variant, model (ModelSpec), maximum_value
    print(unit.serial, unit.model.name, unit.maximum_value)
```

`discover()` lists the units (`enumerate_units()`), then opens each one by
serial, reads its variant and `MaximumValue` and closes it (`identify()`):
about 1 s, then 3 s per unit. A unit that another process holds open is not
listed. It raises `UnsupportedModelError` for a variant missing from the model
table (a ps2000a scope without digital ports included), and `PicoStatusError`,
naming the call and its `PICO_...` status, for a failed SDK call; a unit it
opened is closed either way. Results and errors are plain data, so they survive
pickling across processes.

Streaming keeps a unit open for as long as a `with` block lasts:

```python
from picoscope_mso import digital_line, open_stream
from picoscope_mso.convert import adc_to_volts

with open_stream("13033/0024", 5_000) as stream:  # CH A, DC, +/-5 V, and PORT0, every 10 us
    samples = stream.read()  # Samples: what arrived since the last read
    volts = adc_to_volts(samples.ch_a, stream.range_mv, stream.identity.maximum_value)
    d0 = digital_line(samples.port0, 0)  # 0 or 1 per sample, beside volts[i]
```

`open_stream()` opens the unit by serial, identifies it, and refuses with
`ValueError` a range its model lacks. It then sets CH A to DC coupling on that
range with no analog offset, and disables CH B; it enables PORT0 (D0..D7) at a
logic threshold of 9000 in the SDK's units, about 1.37 V, suited to 3.3 V
logic, and disables PORT1. It starts streaming CH A and PORT0 with no trigger
and no down-sampling, each into a one-second ring buffer. The unit must set
exactly the 10 us interval it is asked for, in nanoseconds; any other interval
raises `SampleIntervalError`. On exit, error included, it stops streaming and
closes the unit.

`read()` polls the SDK every 10 ms until samples arrive; on a 2206B MSO they
come in blocks of 4864 samples about every 48 ms. The streaming callback copies
each block out of both rings, from the same position, before the SDK can
overwrite it, so every read continues exactly where the previous one ended,
across the end of the rings too. A read is a `Samples`, which pickles, for a
reader process to hand on: `ch_a`, int16 ADC counts in an `array('h')`, and
`port0`, PORT0's uint16 words in an `array('H')`, as many as CH A samples,
`port0[i]` being the same sample as `ch_a[i]`. Bit n of a word is line Dn's
level; `digital_line(port0, n)` returns them as a list of 0 and 1, for n from 0
to 7. When the SDK reports CH A over range, the first such block logs a
warning; the stream counts every such block (`over_range_blocks`) and logs the
count when it stops. Clipped samples read `MaximumValue`, i.e. full scale.

`adc_to_volts()` computes `counts * range_mv / (1000 * maximum_value)` in
float64, rounding once. Once a DC reference has validated it on the bench, a
golden master freezes it.

Every function loads the SDK through `sdk.load()`, which lets picosdk's failures
through unchanged, for the caller to classify: `ModuleNotFoundError` (picosdk or
numpy missing), `CannotFindPicoSDKError` (`libps2000a` not found) and
`CannotOpenPicoSDKError` (`libps2000a` found but not loadable).

Loading `libps2000a` starts no thread; an open unit runs the SDK's own (libusb's
event thread among them) until it is closed. Importing picosdk does start
threads: it imports numpy, whose OpenBLAS starts a pool (3 threads on a 4-core
CM4) and stops it at each `fork()`. Discovery and streaming work in a child
forked from a process that loaded the SDK, and in one forked from a process that
never did. The monitoring application still keeps the SDK out of its parent
process: it runs discovery in a spawned helper process and lets its reader load
the SDK.

## Tests

| Tier | Marker | Enabled by | Requirements |
|------|--------|------------|--------------|
| Pure software (default) | *(none)* | always | pytest, a fake picosdk standing in; the conversion tests also need numpy and are skipped without it |
| PicoScope | `picoscope` | `--run-picoscope` | picosdk and `libps2000a`; the discovery and streaming tests also need a supported PicoScope MSO over USB, which no other process holds open |

The checkout must be named `picoscope_mso`, since the tests import it under that
name:

```sh
git clone https://github.com/icube-inetlab/picoscope-api-python.git picoscope_mso
cd picoscope_mso
uv run --no-project --python 3.12 --with pytest --with numpy pytest     # default tier
uv run --no-project --python 3.12 --with pytest --with picosdk pytest --run-picoscope
```

| File | Covers |
|------|--------|
| `tests/test_sdk.py` | lazy loading, `check_loadable`, and the errors `sdk.load()` lets through |
| `tests/test_discovery.py` | enumeration and identification with 0, 1 and 2 units, an unknown variant, a scope without digital ports, failed calls (every unit closed); the `picoscope` tier discovers the real units and checks the fake's status codes against picosdk |
| `tests/test_stream.py` | streaming CH A and PORT0: the channel, port and streaming settings (CH B and PORT1 disabled), a range the model lacks, an interval other than 10 us, a failed configuration, reads as blocks arrive and after empty polls, the ring's wrap-around (a block ending at its end, one crossing it, many turns without a gap), PORT0 words beside their CH A samples across reads and wrap-arounds, static D0/D1 levels and edge counts, `digital_line`, CH A over range, a failed poll, teardown on every path; the `picoscope` tier checks the fake's enums and callback type against picosdk and streams a real unit at 100 000 samples per second |
| `tests/test_convert.py` | ADC counts to volts: full scale on every range, a single rounding, no int16 overflow, the input types, invalid ranges and `MaximumValue` (needs numpy) |
| `tests/test_capture_fixture.py` | the fixture format (its version, and samples its read lengths do not count), and a capture through the fake SDK: the reads kept whole, the header, the unit choice |
| `tests/test_models.py` | the range table (checked against picosdk in the `picoscope` tier), `ModelSpec`, the shipped entries, `identify_model` |
| `tests/test_errors.py` | the error messages, and pickling across processes |
| `tests/fake_picosdk.py` | the fake picosdk: a ps2000a import that loads a stand-in library or raises; the stand-in serves `FakeUnit`s through the discovery and streaming calls, each poll of a stream scripted as a `Poll` and PORT0's words as a function of the sample index |

## Capturing a fixture

On a host with Pico's SDK and a unit, from the directory that contains the
package:

```sh
python -m picoscope_mso.tools.capture_fixture --range-mv 5000 --seconds 4 --out stream.raw.gz
```

It streams CH A and PORT0 through `open_stream()` and stores every read
unchanged, for tests to replay what a reader hands on. Format version 2: gzip
of a one-line JSON header (unit, variant, `MaximumValue`, range, PORT0
threshold, interval, over-range count, each read's length), then every CH A
sample as little-endian int16 and every PORT0 word as little-endian uint16.
`--serial` chooses among several units; `read_fixture()` reads a file back as
`Samples`, one per read, and refuses another version (version 1 held CH A
alone) or a file holding more or fewer samples than its read lengths count.

## License

BSD 3-Clause. See [LICENSE](LICENSE) for the full text.

picosdk (ISC license) and `libps2000a` (Pico Technology's end-user license)
belong to Pico Technology; neither is part of this repository.

> "PicoScope" is a trademark of Pico Technology Ltd and is referenced here only
> to name the hardware this driver supports, not to imply any endorsement.

## Acknowledgements

Yann Florance (ICube Laboratory) wrote the first PicoScope 2205 MSO acquisition
for the monitoring project. This driver builds on that work.
