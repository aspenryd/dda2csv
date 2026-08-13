"""Ducati Streetfighter V4 S (2023) - DDA Graphic Analyzer 3.2.11.

Reverse engineered from "DDA for 1714 GPS ready" logs (Anderstorp), e.g.
Run014-106393-00_00.dda and examples/Run003-161369-00.00.dda.

DAQ table (14 channels)
  SPEED, RPM, GAS, DIST, GEAR, PSI_LEAN_ANGLE, TORQUE_FAST, TORQUE_SLOW,
  GPS_ALT, GPS_LON, GPS_LAT, LAP, INT_LAP1, INT_LAP2

ACQ sample stream
  A repeating 336-byte SUPERFRAME = exactly one second of data.
  Each superframe holds ten 10 Hz FRAMES of 33 bytes, plus 6 bytes of
  1 Hz data that are spliced *into the first frame*:

    raw[ 0.. 4]  frame0 bytes  0.. 4
    raw[ 5.. 7]  1 Hz field A (3 bytes)
    raw[ 8..22]  frame0 bytes  5..19
    raw[23..25]  1 Hz field B (3 bytes) - DIST, 0xFFFFFF = not available
    raw[26..38]  frame0 bytes 20..32
    raw[39..71]  frame1  (33 bytes, clean)
    ...
    raw[303..335] frame9

  Frames 1..9 are contiguous 33-byte records. Only frame 0 is split.

33-byte FRAME layout (offsets within the frame)
  +0  u16  SPEED     x 0.065536      -> km/h
  +2  u16  RPM       (sub-sample 1 of 5; RPM is logged at 50 Hz)
  +4  u8   GAS       x 0.5           -> % throttle   (sub-sample 1 of 2, 20 Hz)
  +5  u8   GEAR                      -> 0..6 (0 = neutral)
  +6  u16  LEAN      -raw*0.0549316+450 -> deg       (sub-sample 1 of 2, 20 Hz)
  +8  u16  (unidentified, 12-bit range)
  +10 u16  (unidentified)
  +12 i32  GPS_LON   x 1e-6          -> degrees
  +16 i32  GPS_LAT   x 1e-6          -> degrees
  +20 u16  RPM       (sub-sample 2)
  +22 u16  RPM       (sub-sample 3)
  +24 u8   GAS       (sub-sample 2)
  +25 u16  LEAN      (sub-sample 2)
  +27 u8   (unidentified)
  +28 u8   (unidentified)
  +29 u16  RPM       (sub-sample 4)
  +31 u16  RPM       (sub-sample 5)

Scales
  SPEED, GAS and PSI_LEAN_ANGLE carry their scale in the DAQ record itself
  (float32 at +0x3C, min-limit at +0x40): 0.06562500, 0.5, and 5.49315977
  with min-limit -449.9996643. GAS and PSI_LEAN_ANGLE below are exactly those
  values.

  SPEED is the one exception: the DAQ record says 0.065625 but this decoder
  uses 0.065536 (= 65536/1e6, a typical fixed-point scale), because that is
  the value the GPS path-length validation was done against. The two differ
  by 0.14%, i.e. 0.02 km/h at 16 km/h and 0.4 km/h at 300 km/h, so no test
  here can separate them; run --inspect to see what your own file declares.

VALIDATION performed on the reference file (Run014-106393-00_00.dda)
  RPM max            = 15512    exact match to analyzer's axis maximum
  GEAR               = {0..6}   exactly seven discrete values
  GAS max            = 100.0 %  (raw 200 x 0.5)
  GPS bounding box   = 1002 m x 853 m, trace shape matches Anderstorp
  GPS path length    = 40.07 km ~ 10 laps x 4.025 km
  Duration           = 1407 s = 23:27, matches the analyzer's time axis
  Gear ratios        = speed/rpm forms 5 tight discrete bands (CV 1.3-4.3%),
                       increasing monotonically with gear number
  Lean angle         = r = -0.997 against lean derived from GPS curvature
"""

from .base import Channel, Profile

SPEED_SCALE = 0.065536              # -> km/h
GAS_SCALE = 0.5                     # -> %
GPS_SCALE = 1e-6                    # -> deg

# The DAQ record stores scale=5.493159770965576 and min-limit=-449.99966.
# lean_deg = -(raw * scale/100 + min_limit). Verified at r = -0.997 against
# lean angle derived independently from GPS curvature (RMS residual 3.4 deg).
LEAN_SCALE = -5.493159770965576 / 100.0
LEAN_OFFSET = 449.9996643066406

PROFILE = Profile(
    name="streetfighter_v4s_2023",
    title="Ducati Streetfighter V4 S (2023), DDA 3.2.11 / 1714 GPS ready",
    description="336-byte superframe, ten 33-byte 10 Hz frames, "
                "1 Hz fields spliced into frame 0",
    superframe=336,
    frame=33,
    frames_per_second=10,
    frame0_segments=((0, 5), (8, 15), (26, 13)),
    frame0_span=39,
    one_hz_fields=(("field_a", 5, 3), ("dist", 23, 3)),
    daq_table_offset=0x1FE,
    expect_channels=("SPEED", "RPM", "GAS", "GEAR", "PSI_LEAN_ANGLE",
                     "GPS_LON", "GPS_LAT", "DIST"),
    dda_version=3,
    # The format every known file uses: assumed when nothing matches outright.
    fallback=True,
    roles={"speed": "speed_kmh", "lat": "lat", "lon": "lon"},
    notes=("1 Hz DIST and the two unidentified 16-bit fields are not decoded; "
           "run --inspect to see them.",),
    channels=(
        Channel("speed_kmh", (0,), "u16", scale=SPEED_SCALE, digits=2,
                unit="km/h", source="SPEED", summary=True),
        Channel("rpm", (2, 20, 22, 29, 31), "u16", unit="rpm", source="RPM",
                summary=True),
        Channel("gear", (5,), "u8", unit="#", source="GEAR"),
        Channel("throttle_pct", (4, 24), "u8", scale=GAS_SCALE, digits=1,
                unit="%", source="GAS"),
        Channel("lean_deg", (6, 25), "u16", scale=LEAN_SCALE,
                offset_value=LEAN_OFFSET, digits=2, unit="deg",
                source="PSI_LEAN_ANGLE", missing_if_zero=True, summary=True,
                report_median=True),
        Channel("lat", (16,), "i32", scale=GPS_SCALE, digits=7, unit="deg",
                source="GPS_LAT", blank_group="gps"),
        Channel("lon", (12,), "i32", scale=GPS_SCALE, digits=7, unit="deg",
                source="GPS_LON", blank_group="gps"),
        # Still unidentified; emitted only with --raw.
        Channel("raw_08", (8,), "u16", raw=True),
        Channel("raw_10", (10,), "u16", raw=True),
        Channel("raw_27", (27,), "u8", raw=True),
        Channel("raw_28", (28,), "u8", raw=True),
    ),
)
