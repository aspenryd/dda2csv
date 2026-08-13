"""Tests for the profile mechanism itself.

The point of the profile layer is that a DDA file with a *different* sample
layout can be supported by describing it, without touching the reader, the
decoder or the CLI. These tests describe a made-up layout that shares nothing
with the Streetfighter one - different superframe, frame size, frame rate,
splice pattern and channels - and check it decodes correctly.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dda2csv                                      # noqa: E402
import synthetic                                    # noqa: E402
from ddalib import decode as decoder                # noqa: E402
from ddalib import laps, profiles, reader           # noqa: E402
from ddalib.profiles import Channel, Profile        # noqa: E402

# A deliberately unfamiliar layout:
#   20-byte superframe = three 6-byte frames at 3 Hz,
#   with a 2-byte 1 Hz field spliced into the middle of frame 0.
#
#   sf[0:2]   frame0 bytes 0..1
#   sf[2:4]   1 Hz field
#   sf[4:8]   frame0 bytes 2..5
#   sf[8:14]  frame1
#   sf[14:20] frame2
TOY = Profile(
    name="toy",
    title="A made-up layout used only by the tests",
    superframe=20,
    frame=6,
    frames_per_second=3,
    frame0_segments=((0, 2), (4, 4)),
    frame0_span=8,
    one_hz_fields=(("marker", 2, 2),),
    expect_channels=("VOLTS", "TEMP"),
    roles={"speed": "volts"},
    channels=(
        Channel("volts", (0,), "u8", scale=0.1, digits=2, unit="V",
                summary=True),
        Channel("temp", (1,), "i8", unit="C"),
        Channel("flow", (2, 3), "u8", scale=0.5, digits=1, unit="l/s"),
        Channel("counter", (4,), "u16", missing_if_zero=True),
        Channel("spare", (3,), "u8", raw=True),
    ),
)


def toy_superframe(n):
    """One superframe whose every byte is a known function of its index."""
    sf = bytearray(TOY.superframe)
    for i in range(TOY.superframe):
        sf[i] = (n * 20 + i) % 256
    return bytes(sf)


class TestProfileValidation(unittest.TestCase):
    """A malformed profile must fail loudly at import time, not silently."""

    def _profile(self, **kwargs):
        base = dict(name="bad", title="bad", superframe=20, frame=6,
                    frames_per_second=3,
                    channels=(Channel("a", (0,), "u8"),))
        base.update(kwargs)
        return Profile(**base)

    def test_accepts_a_sound_profile(self):
        self.assertEqual(self._profile().frame, 6)

    def test_rejects_segments_that_do_not_rebuild_the_frame(self):
        with self.assertRaises(ValueError):
            self._profile(frame0_segments=((0, 2), (4, 3)), frame0_span=8)

    def test_rejects_frames_that_overflow_the_superframe(self):
        with self.assertRaises(ValueError):
            self._profile(superframe=10, frames_per_second=3)

    def test_rejects_a_channel_reading_past_the_frame(self):
        with self.assertRaises(ValueError):
            self._profile(channels=(Channel("a", (5,), "u16"),))

    def test_rejects_duplicate_columns(self):
        with self.assertRaises(ValueError):
            self._profile(channels=(Channel("a", (0,), "u8"),
                                    Channel("a", (1,), "u8")))

    def test_rejects_a_role_pointing_nowhere(self):
        with self.assertRaises(ValueError):
            self._profile(roles={"speed": "nope"})

    def test_rejects_an_unknown_field_type(self):
        with self.assertRaises(ValueError):
            Channel("a", (0,), "float128")

    def test_rejects_a_channel_with_no_offsets(self):
        with self.assertRaises(ValueError):
            Channel("a", ())


class TestToyLayout(unittest.TestCase):
    """A layout sharing nothing with the reference one still decodes."""

    @classmethod
    def setUpClass(cls):
        cls.stream = b"".join(toy_superframe(n) for n in range(4))
        cls.data = synthetic.build(cls.stream,
                                   channels=(("VOLTS", 0.1), ("TEMP", None)))
        cls.tmp = tempfile.mkdtemp()
        cls.path = os.path.join(cls.tmp, "toy.dda")
        with open(cls.path, "wb") as fh:
            fh.write(cls.data)
        cls.dda = reader.read(cls.path)

    def test_container_round_trips(self):
        self.assertEqual(self.dda.channel_names, ["VOLTS", "TEMP"])
        self.assertEqual(self.dda.session_name, "Testtorp")
        self.assertEqual(self.dda.stream_size, len(self.stream))
        self.assertEqual(self.dda.trailing(TOY), 0)

    def test_synthetic_records_parse_like_real_ones(self):
        volts = self.dda.channels[0]
        self.assertEqual(volts["description"], "Volts description")
        self.assertEqual(volts["unit"], "u")
        self.assertAlmostEqual(volts["scale"], 0.1, places=6)
        self.assertIsNone(self.dda.channels[1]["scale"])

    def test_frames_are_unspliced(self):
        frames = list(TOY.iter_frames(self.stream))
        self.assertEqual(len(frames), 4 * TOY.frames_per_second)
        sf = self.stream[:TOY.superframe]
        self.assertEqual(frames[0], bytes(sf[0:2] + sf[4:8]))
        self.assertEqual(frames[1], bytes(sf[8:14]))
        self.assertEqual(frames[2], bytes(sf[14:20]))

    def test_one_hz_field_is_lifted_out(self):
        one_hz = list(TOY.iter_one_hz(self.stream))
        self.assertEqual(len(one_hz), 4)
        self.assertEqual(one_hz[0]["marker"], self.stream[2:4])
        self.assertEqual(one_hz[1]["marker"], self.stream[22:24])

    def test_decoded_values(self):
        rows = decoder.decode(self.dda, TOY)
        self.assertEqual(len(rows), 12)
        # First frame is superframe bytes 0,1,4,5,6,7.
        self.assertEqual(rows[0]["time_s"], 0.0)
        self.assertAlmostEqual(rows[0]["volts"], 0.0, places=6)   # byte 0 = 0
        self.assertEqual(rows[0]["temp"], 1)                      # byte 1 = 1
        self.assertAlmostEqual(rows[0]["flow"], 2.0, places=6)    # byte 4 = 4
        self.assertEqual(rows[0]["counter"], 6 | (7 << 8))        # bytes 6,7
        # Second frame is superframe bytes 8..13.
        self.assertAlmostEqual(rows[1]["time_s"], 1 / 3.0, places=6)
        self.assertAlmostEqual(rows[1]["volts"], 0.8, places=6)   # byte 8
        self.assertEqual(rows[1]["temp"], 9)

    def test_signed_fields(self):
        # A frame where temp's byte is >= 0x80 must decode negative.
        stream = bytearray(toy_superframe(0))
        stream[1] = 0xF0
        dda = reader.read(synthetic.write(
            os.path.join(self.tmp, "signed.dda"), bytes(stream)))
        rows = decoder.decode(dda, TOY)
        self.assertEqual(rows[0]["temp"], -16)

    def test_missing_if_zero(self):
        stream = bytearray(toy_superframe(0))
        stream[6] = stream[7] = 0           # counter reads raw 0
        dda = reader.read(synthetic.write(
            os.path.join(self.tmp, "zero.dda"), bytes(stream)))
        rows = decoder.decode(dda, TOY)
        self.assertIsNone(rows[0]["counter"])

    def test_rates_follow_the_channels(self):
        # flow has two sub-samples per frame at 3 Hz, so 3 and 6 Hz exist.
        self.assertEqual(TOY.rates, [3, 6])
        self.assertEqual(TOY.default_rate, 3)
        rows = decoder.decode(self.dda, TOY, 6)
        self.assertEqual(len(rows), 24)
        self.assertAlmostEqual(rows[1]["time_s"], 1 / 6.0, places=6)
        # At 6 Hz the two flow sub-samples appear in consecutive rows.
        sf = self.stream
        self.assertAlmostEqual(rows[0]["flow"], sf[4] * 0.5, places=6)
        self.assertAlmostEqual(rows[1]["flow"], sf[5] * 0.5, places=6)
        # A 3 Hz channel repeats across both.
        self.assertEqual(rows[0]["volts"], rows[1]["volts"])

    def test_raw_columns(self):
        rows = decoder.decode(self.dda, TOY, include_raw=True)
        self.assertIn("spare", rows[0])
        self.assertNotIn("spare", decoder.decode(self.dda, TOY)[0])

    def test_trailing_bytes_are_skipped_not_fatal(self):
        dda = reader.read(synthetic.write(
            os.path.join(self.tmp, "ragged.dda"), self.stream + b"\x01\x02\x03"))
        self.assertEqual(dda.trailing(TOY), 3)
        self.assertEqual(len(decoder.decode(dda, TOY)), 12)

    def test_laps_are_skipped_without_gps_roles(self):
        rows = decoder.decode(self.dda, TOY)
        crossings, line = laps.add_lap_columns(rows, TOY)
        self.assertEqual(crossings, [])
        self.assertIsNone(line)
        self.assertIsNone(rows[0]["lap"])

    def test_csv_writes_blanks_for_missing_values(self):
        rows = decoder.decode(self.dda, TOY)
        laps.add_lap_columns(rows, TOY)
        out = os.path.join(self.tmp, "toy.csv")
        dda2csv.write_csv(rows, out)
        with open(out) as fh:
            text = fh.read()
        self.assertIn("time_s,volts,temp,flow,counter,lap,lap_time", text)
        self.assertNotIn("None", text)


class TestDetection(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def _read(self, name, **kwargs):
        path = os.path.join(self.tmp, name)
        synthetic.write(path, b"\0" * 3360, **kwargs)
        return reader.read(path)

    def test_a_familiar_channel_table_scores(self):
        dda = self._read("known.dda", channels=(
            ("SPEED", 0.065536), ("RPM", None), ("GAS", 0.5), ("DIST", None),
            ("GEAR", None), ("PSI_LEAN_ANGLE", 5.49316), ("GPS_LON", None),
            ("GPS_LAT", None)))
        profile, score, confident = profiles.detect(dda)
        self.assertEqual(profile.name, "streetfighter_v4s_2023")
        self.assertTrue(confident)
        self.assertGreater(score, 10)

    def test_an_unfamiliar_file_falls_back_with_a_warning(self):
        dda = self._read("alien.dda", channels=(("WATTS", None),
                                                ("LUMENS", None)))
        profile, score, confident = profiles.detect(dda)
        self.assertEqual(score, 0)
        self.assertFalse(confident)
        self.assertTrue(profile.fallback)

    def test_forcing_a_profile_overrides_detection(self):
        dda = self._read("alien2.dda", channels=(("WATTS", None),))
        profile, confident = dda2csv.resolve_profile(
            dda, "streetfighter_v4s_2023")
        self.assertEqual(profile.name, "streetfighter_v4s_2023")
        self.assertTrue(confident)

    def test_every_registered_profile_is_usable(self):
        for profile in profiles.all_profiles():
            self.assertTrue(profile.rates)
            self.assertTrue(profile.columns())
            self.assertTrue(profile.title)
            self.assertEqual(profile.frame0_span + profile.frame *
                             (profile.frames_per_second - 1)
                             <= profile.superframe, True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
