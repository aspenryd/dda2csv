# Adding a profile for a new DDA layout

A profile describes how one flavour of DDA sample stream is laid out. Adding
one is a single new module in `ddalib/profiles/` — the registry finds it by
itself, and the reader, decoder and CLI need no changes.

## 1. Look at the file

```sh
python dda2csv.py yourfile.dda --inspect
```

You get the section directory, the channel table with the scales the file
carries, how each known profile scores against it, and a guess at the repeat
period of the sample stream.

If a known profile scores well, you are done — the file already converts. If
everything scores 0, the tool falls back to the reference profile and warns;
what comes out will be nonsense, and you need a new profile.

## 2. Work out the framing

`--inspect` ranks candidate repeat periods by how similar byte *i* and byte
*i+P* are across the stream. Multiples of the true period score just as well,
so among the top candidates that divide the stream cleanly, start with the
smallest. That is your superframe.

Then work out how many frames it holds. A superframe is normally one second,
so a 336-byte superframe holding ten frames means 33-byte frames at 10 Hz.
Watch for **splicing**: some writers interrupt the first frame to insert
low-rate fields, so frame 0 is not contiguous while frames 1..n are. A
give-away is a 3-byte `ff ff ff` ("not available") sitting at a fixed offset
once per superframe.

## 3. Work out the channels

The channel table tells you the names, units and scales, but not the byte
offsets — those you find by looking for values that behave correctly:

- **Gear** is a byte that only ever takes 0..6.
- **Throttle** is a byte that maxes at 200 (× 0.5 = 100 %).
- **GPS** is a pair of int32s that look like your latitude and longitude
  × 1e6.
- **RPM** is a u16 that peaks at the bike's rev limit. If the same value
  repeats at several offsets in a frame, the channel is logged faster than the
  frame rate — one offset per sub-sample, in time order.

The type byte at +0x36 of a channel record is a hint. Observed on the
reference file:

| Type | Channels | Looks like |
| --- | --- | --- |
| 0x01 | SPEED, RPM, DIST, TORQUE_* | u16 |
| 0x05 | GAS, GEAR, LAP, INT_LAP* | u8 |
| 0x09 | GPS_ALT | — |
| 0x11 | PSI_LEAN_ANGLE | u16, scaled |
| 0x31 | GPS_LON, GPS_LAT | i32 |

## 4. Write the module

`ddalib/profiles/<name>.py`, with a module-level `PROFILE` whose `name`
matches the filename:

```python
from .base import Channel, Profile

PROFILE = Profile(
    name="panigale_v2_2020",          # must equal the module name
    title="Ducati Panigale V2 (2020), DDA 3.x",
    description="short line shown by --list-profiles",
    superframe=336,
    frame=33,
    frames_per_second=10,

    # Only if frame 0 is spliced: the (start, length) ranges of the superframe
    # that rebuild it, and how many bytes it consumes before frame 1.
    frame0_segments=((0, 5), (8, 15), (26, 13)),
    frame0_span=39,
    one_hz_fields=(("field_a", 5, 3), ("dist", 23, 3)),

    # Auto-detection: channel names that identify this format.
    expect_channels=("SPEED", "RPM", "GAS", "GEAR"),
    dda_version=3,

    # Lets lap detection find the columns whatever you called them.
    roles={"speed": "speed_kmh", "lat": "lat", "lon": "lon"},

    channels=(
        Channel("speed_kmh", (0,), "u16", scale=0.065536, digits=2,
                unit="km/h", source="SPEED", summary=True),
        Channel("rpm", (2, 20, 22, 29, 31), "u16", unit="rpm", source="RPM"),
        Channel("gear", (5,), "u8", source="GEAR"),
        Channel("unknown_08", (8,), "u16", raw=True),
    ),
)
```

### Channel options

| Argument | Meaning |
| --- | --- |
| `offsets` | One byte offset per sub-sample, in time order. `len(offsets)` sets the channel's rate: `frames_per_second * len(offsets)`. |
| `kind` | `u8`, `i8`, `u16`, `i16`, `u24`, `u32`, `i32` (all little-endian). |
| `scale`, `offset_value` | `value = raw * scale + offset_value`. Leave both at their defaults to emit the raw integer. |
| `digits` | Decimals to round to. |
| `missing_if_zero` | Raw 0 means "not reporting" → empty cell. |
| `blank_group` | Columns in the same group are blanked together when all read as zero (used for `lat`/`lon`). |
| `summary` | Show min/max in the console summary. |
| `report_median` | Also print the median, for sensors with a bias offset. |
| `raw` | Only emitted with `--raw`. |

`Profile` validates itself on construction: the segments must rebuild the
frame, the frames must fit the superframe, and no channel may read past the
end of a frame. A mistake raises `ValueError` at import, not silently wrong
numbers.

## 5. Check it

```sh
python dda2csv.py yourfile.dda --inspect        # your profile should score
python dda2csv.py yourfile.dda --rate 10
```

Sanity-check the output: gear in 0..6, throttle peaking near 100, speed and
rpm rising and falling together, the GPS trace shaped like the circuit. Then
add a test — copy the pattern in `tests/test_profiles.py`, which builds a
synthetic file with `tests/synthetic.py` and decodes it with a made-up
profile, so you do not have to commit a large binary.

If you can share the file, add a short session to `examples/` and pin the real
numbers the way `tests/test_example_file.py` does.
