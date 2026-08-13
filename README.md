# dda2csv

Convert Ducati **DDA** (Data Acquisition) telemetry files to CSV, with lap
times worked out from the GPS trace.

DDA files are written by the Ducati Data Analyser. The container format is the
same everywhere, but the *sample stream* — how many bytes a frame is, which
byte holds throttle, how fast each channel is logged — differs between bikes
and logger versions. So the layout lives in a **profile**, one small module per
known flavour, auto-detected from the file's own channel table.

The reference layout, reverse engineered from a 2023 Streetfighter V4 S logged
with DDA Graphic Analyzer 3.2.11 ("DDA for 1714 GPS ready"), is
`streetfighter_v4s_2023`.

## Requirements

Python 3.6+. No third-party packages. `tkinter` is used only for the optional
file picker.

## Usage

```sh
python dda2csv.py input.dda                  # -> input.csv next to it
python dda2csv.py input.dda -o out.csv
python dda2csv.py 20380909-Anderstorp-1      # every .dda in that folder
python dda2csv.py session/ -r -o csv/        # recurse, collect output
python dda2csv.py                            # no argument: file picker
```

Useful options:

| Option | What it does |
| --- | --- |
| `--rate 10\|20\|50` | Output sample rate in Hz. Which rates exist depends on the profile; the reference profile offers 10 (default), 20 and 50. |
| `--raw` | Also emit the still-unidentified channel columns. |
| `--start-finish LAT,LON` | Position of the timing line. Without it, the fastest point on the lap is used — lap *times* are still correct, they are just referenced to that point. |
| `--profile NAME` | Force a layout instead of auto-detecting. |
| `--list-profiles` | Show the known layouts and their columns. |
| `--inspect` | Describe a file's structure instead of converting it. Start here for a DDA file this tool does not recognise. |

## Output

One row per sample:

`time_s, speed_kmh, rpm, gear, throttle_pct, lean_deg, lat, lon, lap, lap_time`

Empty cells mean "no reading": no GPS fix (`lat`/`lon`), or the lean sensor not
reporting. `lap` counts start/finish crossings and `lap_time` is seconds since
the last one. With `--raw`, four unidentified columns are appended before the
lap columns.

Lean is reported as the sensor sees it. If your overlay needs upright = 0,
subtract the median lean the tool prints.

## How it is put together

```
dda2csv.py                  CLI: file/folder handling, CSV writing, summary
ddalib/
  reader.py                 the container: sections, DAQ channel table
  decode.py                 stream -> rows, driven by a profile
  laps.py                   start/finish detection from GPS
  inspection.py             --inspect report for unknown files
  profiles/
    base.py                 Channel and Profile: the vocabulary
    streetfighter_v4s_2023.py
tests/                      unit tests, incl. the real file in examples/
examples/                   a short real session, used by the tests
```

Everything outside `profiles/` is format-independent. Adding a new DDA flavour
means adding one module to `ddalib/profiles/` — it is picked up automatically.
See [docs/adding-a-profile.md](docs/adding-a-profile.md).

## File format

### Container

```
offset 0 : uint16  number of section-directory entries
then N x 10-byte entries: char[4] tag, uint16 version (BE), uint32 offset (LE)
Tags: DDA (magic/version), INF (session info), DAQ (channel table),
      ACQ (sample stream, runs to EOF)
```

`INF` opens with the session/track name as a NUL-terminated string
("Anderstorp" in the example file).

The `DAQ` *section* offset points at a section header, not at the channel
table; in every file seen so far the records themselves start at `0x1FE`. The
reader tries both and keeps whichever yields plausible records.

Each channel record is 0x50 bytes:

```
+0x00 char[14]  channel name       e.g. "PSI_LEAN_ANGLE"
+0x10 uint16    channel id / flags
+0x16 char[]    description, then unit, both NUL-terminated
+0x36 uint8     data type
+0x37 uint8     flags (1 = a scale block follows)
+0x38 uint8     0x44 'D' marker, only when scaled
+0x3C float32   scale
+0x40 float32   min-limit
```

The scale block is worth reading with `--inspect`: it carries the constants a
decoder needs. In the example file it gives GAS 0.5 and PSI_LEAN_ANGLE
5.49315977 with min-limit −449.9996643 — exactly the values this tool decodes
with.

### Sample stream (`streetfighter_v4s_2023`)

A repeating **336-byte superframe** is exactly one second: ten 10 Hz frames of
33 bytes, plus 6 bytes of 1 Hz data spliced *into the first frame*.

```
raw[  0..  4]  frame0 bytes 0..4
raw[  5..  7]  1 Hz field A (3 bytes)
raw[  8.. 22]  frame0 bytes 5..19
raw[ 23.. 25]  1 Hz field B (3 bytes) — DIST, 0xFFFFFF = not available
raw[ 26.. 38]  frame0 bytes 20..32
raw[ 39.. 71]  frame1 (33 bytes, clean)
...
raw[303..335]  frame9
```

Within a 33-byte frame:

| Offset | Field | Conversion |
| --- | --- | --- |
| +0 | SPEED u16 | × 0.065536 → km/h |
| +2, +20, +22, +29, +31 | RPM u16 | 50 Hz, five sub-samples |
| +4, +24 | GAS u8 | × 0.5 → %, 20 Hz |
| +5 | GEAR u8 | 0..6, 0 = neutral |
| +6, +25 | LEAN u16 | −raw × 0.0549316 + 450 → deg, 20 Hz; raw 0 = not reporting |
| +12 | GPS_LON i32 | × 1e-6 → degrees |
| +16 | GPS_LAT i32 | × 1e-6 → degrees |
| +8, +10, +27, +28 | unidentified | emitted by `--raw` |

A channel logged faster than the requested output rate is sub-sampled evenly:
output sub-sample *j* of *n* takes sub-sample `(j * sub_samples) // n`, so each
value belongs to its row's own timestamp.

### Validation

Against the original reference file (`Run014-106393-00_00.dda`, 23:27 of
Anderstorp):

- RPM max 15512 — exact match to the analyser's axis maximum
- GEAR takes exactly the seven values 0..6
- GAS max 100.0 % (raw 200 × 0.5)
- GPS bounding box 1002 m × 853 m, trace shape matches Anderstorp
- GPS path length 40.07 km ≈ 10 laps × 4.025 km
- Duration 1407 s = 23:27, matches the analyser's time axis
- speed/rpm forms five tight discrete bands (CV 1.3–4.3 %), increasing
  monotonically with gear number
- Lean correlates at r = −0.997 with lean derived from GPS curvature

One known discrepancy: the DAQ record declares SPEED scale 0.065625, while this
tool uses 0.065536 (= 65536/1e6), the value the GPS path-length check was done
against. The two differ by 0.14 % — 0.4 km/h at 300 km/h — so the available
data cannot separate them.

## Tests

```sh
python -m unittest discover -s tests -v
```

`tests/test_example_file.py` runs against the real session in `examples/` and
pins what the tool reads out of it — container structure, channel table,
detected profile, decoded values at 10/20/50 Hz, and the CSV.
`tests/test_profiles.py` covers the profile machinery with a synthetic file in
a deliberately different layout.
