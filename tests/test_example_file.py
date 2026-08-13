"""End-to-end tests against the real DDA file in examples/.

These lock down what the tool reads out of a known-good file: the container
structure, the auto-detected profile, and the decoded values at every
supported rate. If a refactor changes any of these numbers, that is a
regression - not a test to update lightly.
"""

import contextlib
import csv
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dda2csv                                          # noqa: E402
from ddalib import decode as decoder                    # noqa: E402
from ddalib import inspection, laps, profiles, reader   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.join(HERE, os.pardir, "examples", "Run003-161369-00.00.dda")

# The example file: a 3-minute Anderstorp session, mostly rolling at low speed.
EXPECTED_CHANNELS = [
    "SPEED", "RPM", "GAS", "DIST", "GEAR", "PSI_LEAN_ANGLE", "TORQUE_FAST",
    "TORQUE_SLOW", "GPS_ALT", "GPS_LON", "GPS_LAT", "LAP", "INT_LAP1",
    "INT_LAP2",
]
EXPECTED_SUPERFRAMES = 180          # 60480 stream bytes / 336
EXPECTED_FRAMES = 1800              # 180 s at 10 Hz


class ExampleFileMixin(object):

    @classmethod
    def setUpClass(cls):
        if not os.path.exists(EXAMPLE):
            raise unittest.SkipTest("examples/Run003-161369-00.00.dda missing")
        cls.dda = reader.read(EXAMPLE)
        cls.profile = profiles.get("streetfighter_v4s_2023")


class TestContainer(ExampleFileMixin, unittest.TestCase):
    """The parts of the file that do not depend on a profile."""

    def test_reads_the_section_directory(self):
        self.assertEqual(sorted(self.dda.sections), ["ACQ", "DAQ", "DDA", "INF"])
        self.assertEqual(self.dda.sections["DDA"], (3, 2))
        self.assertEqual(self.dda.sections["INF"], (1, 42))
        self.assertEqual(self.dda.sections["DAQ"], (1, 306))
        self.assertEqual(self.dda.sections["ACQ"], (1, 1630))

    def test_rejects_a_non_dda_file(self):
        with tempfile.NamedTemporaryFile(suffix=".dda", delete=False) as fh:
            fh.write(b"not a dda file at all, sorry" * 8)
            path = fh.name
        try:
            with self.assertRaises(reader.DdaError):
                reader.read(path)
        finally:
            os.unlink(path)

    def test_reads_the_session_name(self):
        self.assertEqual(self.dda.session_name, "Anderstorp")

    def test_finds_the_channel_table(self):
        # The DAQ *section* offset (306) points at a section header, not at
        # the records; the table itself starts at 0x1FE. Probing must land on
        # the table, not on the section header.
        self.assertEqual(self.dda.daq_table_offset, 0x1FE)
        self.assertEqual(self.dda.channel_names, EXPECTED_CHANNELS)

    def test_reads_descriptions_without_leading_junk(self):
        by_name = {c["name"]: c for c in self.dda.channels}
        self.assertEqual(by_name["SPEED"]["description"], "Vehicle speed")
        self.assertEqual(by_name["SPEED"]["unit"], "Km/H")
        self.assertEqual(by_name["RPM"]["description"],
                         "Engine revolutions per min")
        self.assertEqual(by_name["GEAR"]["description"], "Gear")
        self.assertEqual(by_name["PSI_LEAN_ANGLE"]["unit"], "deg")

    def test_reads_the_scale_block(self):
        by_name = {c["name"]: c for c in self.dda.channels}
        self.assertAlmostEqual(by_name["GAS"]["scale"], 0.5, places=7)
        self.assertAlmostEqual(by_name["PSI_LEAN_ANGLE"]["scale"],
                               5.493159770965576, places=7)
        self.assertAlmostEqual(by_name["PSI_LEAN_ANGLE"]["min_limit"],
                               -449.9996643066406, places=4)
        # Channels without the 'D' marker carry no scale.
        self.assertIsNone(by_name["GPS_LAT"]["scale"])

    def test_stream_is_a_whole_number_of_superframes(self):
        self.assertEqual(self.dda.stream_size, 60480)
        self.assertEqual(self.dda.trailing(self.profile), 0)
        self.assertEqual(self.dda.stream_size // self.profile.superframe,
                         EXPECTED_SUPERFRAMES)


class TestProfileDetection(ExampleFileMixin, unittest.TestCase):

    def test_detects_the_streetfighter_profile(self):
        profile, score, confident = profiles.detect(self.dda)
        self.assertEqual(profile.name, "streetfighter_v4s_2023")
        self.assertTrue(confident)
        self.assertGreater(score, 0)

    def test_registry_is_self_consistent(self):
        self.assertIn("streetfighter_v4s_2023", profiles.names())
        for profile in profiles.all_profiles():
            self.assertIs(profiles.get(profile.name), profile)

    def test_unknown_profile_name_raises(self):
        with self.assertRaises(KeyError):
            profiles.get("no_such_bike")


class TestFraming(ExampleFileMixin, unittest.TestCase):

    def test_frame_count_and_size(self):
        frames = list(self.profile.iter_frames(self.dda.stream))
        self.assertEqual(len(frames), EXPECTED_FRAMES)
        self.assertTrue(all(len(f) == self.profile.frame for f in frames))

    def test_frame_zero_is_unspliced(self):
        # Frame 0 is rebuilt from three ranges of the superframe; frame 1 is a
        # clean copy. Check both against the raw bytes.
        stream = self.dda.stream
        frames = list(self.profile.iter_frames(stream))
        expected0 = bytes(stream[0:5] + stream[8:23] + stream[26:39])
        self.assertEqual(frames[0], expected0)
        self.assertEqual(frames[1], bytes(stream[39:72]))

    def test_lean_reads_the_upright_sentinel(self):
        # The bike is upright at t=0: lean raw is 0x2000 = 8192, which the
        # scale maps to 0 deg. This only holds if the splice is correct.
        frame = next(iter(self.profile.iter_frames(self.dda.stream)))
        self.assertEqual(frame[6] | (frame[7] << 8), 8192)

    def test_one_hz_fields(self):
        one_hz = decoder.decode_one_hz(self.dda, self.profile)
        self.assertEqual(len(one_hz), EXPECTED_SUPERFRAMES)
        # DIST is 0xFFFFFF ("not available") throughout this session.
        self.assertEqual(one_hz[0]["dist"], b"\xff\xff\xff")


class TestDecode(ExampleFileMixin, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        super(TestDecode, cls).setUpClass()
        cls.rows = decoder.decode(cls.dda, cls.profile)

    def test_row_count_and_columns(self):
        self.assertEqual(len(self.rows), EXPECTED_FRAMES)
        self.assertEqual(list(self.rows[0]),
                         ["time_s", "speed_kmh", "rpm", "gear",
                          "throttle_pct", "lean_deg", "lat", "lon"])

    def test_raw_columns_are_opt_in(self):
        plain = decoder.decode(self.dda, self.profile)
        with_raw = decoder.decode(self.dda, self.profile, include_raw=True)
        self.assertNotIn("raw_08", plain[0])
        self.assertEqual(list(with_raw[0])[-4:],
                         ["raw_08", "raw_10", "raw_27", "raw_28"])

    def test_timestamps_are_evenly_spaced(self):
        self.assertEqual(self.rows[0]["time_s"], 0.0)
        self.assertAlmostEqual(self.rows[-1]["time_s"], 179.9, places=3)
        for a, b in zip(self.rows, self.rows[1:]):
            self.assertAlmostEqual(b["time_s"] - a["time_s"], 0.1, places=6)

    def test_values_are_physically_plausible(self):
        for row in self.rows:
            self.assertGreaterEqual(row["speed_kmh"], 0.0)
            self.assertLessEqual(row["speed_kmh"], 400.0)
            self.assertGreaterEqual(row["rpm"], 0)
            self.assertLessEqual(row["rpm"], 20000)
            self.assertIn(row["gear"], (0, 1, 2, 3, 4, 5, 6))
            self.assertGreaterEqual(row["throttle_pct"], 0.0)
            self.assertLessEqual(row["throttle_pct"], 100.0)
            if row["lean_deg"] is not None:
                self.assertGreater(row["lean_deg"], -70.0)
                self.assertLess(row["lean_deg"], 70.0)

    def test_known_values_for_this_session(self):
        self.assertAlmostEqual(max(r["speed_kmh"] for r in self.rows),
                               16.52, places=2)
        self.assertEqual(max(r["rpm"] for r in self.rows), 2936)
        self.assertAlmostEqual(max(r["throttle_pct"] for r in self.rows),
                               15.5, places=1)
        self.assertEqual(sorted({r["gear"] for r in self.rows}), [0, 1, 2])

    def test_gps_is_at_anderstorp(self):
        fixes = [r for r in self.rows if r["lat"] is not None]
        self.assertEqual(len(fixes), 1185)
        # Anderstorp Raceway, Sweden. The whole trace fits in a small box.
        self.assertTrue(all(57.25 < r["lat"] < 57.27 for r in fixes))
        self.assertTrue(all(13.59 < r["lon"] < 13.61 for r in fixes))
        # lat and lon are blanked together when there is no fix.
        for row in self.rows:
            self.assertEqual(row["lat"] is None, row["lon"] is None)

    def test_no_fix_before_the_gps_locks_on(self):
        # The first minute of this session has no GPS fix at all.
        self.assertIsNone(self.rows[0]["lat"])
        self.assertIsNotNone(self.rows[615]["lat"])

    def test_lean_zero_point(self):
        # Upright reads exactly 0.00 deg, and the sensor's "not reporting"
        # raw 0 becomes an empty cell rather than +450 deg.
        self.assertEqual(self.rows[0]["lean_deg"], 0.0)
        leans = [r["lean_deg"] for r in self.rows if r["lean_deg"] is not None]
        self.assertEqual(len(leans), 1797)
        self.assertGreater(min(leans), -10.0)
        self.assertLess(max(leans), 16.0)


class TestRates(ExampleFileMixin, unittest.TestCase):

    def test_supported_rates(self):
        self.assertEqual(self.profile.rates, [10, 20, 50])
        self.assertEqual(self.profile.default_rate, 10)

    def test_row_counts_scale_with_rate(self):
        for rate, expected in ((10, 1800), (20, 3600), (50, 9000)):
            rows = decoder.decode(self.dda, self.profile, rate)
            self.assertEqual(len(rows), expected)
            self.assertAlmostEqual(rows[1]["time_s"], 1.0 / rate, places=6)

    def test_faster_rates_are_a_superset_of_slower_ones(self):
        # A 10 Hz channel must read the same at every output rate.
        slow = decoder.decode(self.dda, self.profile, 10)
        fast = decoder.decode(self.dda, self.profile, 50)
        for i, row in enumerate(slow):
            self.assertEqual(row["speed_kmh"], fast[i * 5]["speed_kmh"])
            self.assertEqual(row["gear"], fast[i * 5]["gear"])

    def test_sub_samples_are_spread_across_the_frame(self):
        # RPM is logged at 50 Hz: at 50 Hz out, consecutive rows within one
        # frame come from the five different offsets, so they are not all
        # equal over a session where the engine is running.
        fast = decoder.decode(self.dda, self.profile, 50)
        window = [r["rpm"] for r in fast[6000:6005]]
        self.assertGreater(len(set(window)), 1)

    def test_ten_hz_rpm_comes_from_the_row_timestamp(self):
        # RPM is logged at 50 Hz. At 10 Hz out we take the sub-sample that
        # belongs to the row's own timestamp - frame offset +2 - like every
        # other channel. (Versions before the profile rewrite took offset
        # +22 here, i.e. the sample 40 ms after the row's timestamp.)
        rows = decoder.decode(self.dda, self.profile, 10)
        frames = list(self.profile.iter_frames(self.dda.stream))
        for i in (0, 100, 900, EXPECTED_FRAMES - 1):
            self.assertEqual(rows[i]["rpm"], frames[i][2] | (frames[i][3] << 8))

    def test_rejects_an_unsupported_rate(self):
        for bad in (1, 15, 100):
            with self.assertRaises(ValueError):
                decoder.decode(self.dda, self.profile, bad)


class TestLaps(ExampleFileMixin, unittest.TestCase):

    def test_no_laps_in_a_slow_session(self):
        # This session never gets near racing speed, so no start/finish
        # crossing should be counted - but the columns must still be there.
        rows = decoder.decode(self.dda, self.profile)
        crossings, line = laps.add_lap_columns(rows, self.profile)
        self.assertEqual(laps.lap_times(crossings), [])
        self.assertIn("lap", rows[0])
        self.assertIn("lap_time", rows[0])
        if line:
            self.assertAlmostEqual(line[0], 57.26, places=1)


class TestCli(ExampleFileMixin, unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_converts_to_csv(self):
        out = os.path.join(self.tmp, "out.csv")
        info = dda2csv.convert_one(EXAMPLE, out, verbose=False)
        self.assertEqual(info["profile"], "streetfighter_v4s_2023")
        self.assertTrue(info["confident"])
        self.assertEqual(info["samples"], EXPECTED_FRAMES)
        self.assertFalse(info["short"])

        with open(out, newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), EXPECTED_FRAMES)
        self.assertEqual(list(rows[0]),
                         ["time_s", "speed_kmh", "rpm", "gear",
                          "throttle_pct", "lean_deg", "lat", "lon",
                          "lap", "lap_time"])
        # Missing values are empty cells, never "None".
        self.assertEqual(rows[0]["lat"], "")
        self.assertEqual(rows[0]["lon"], "")
        with open(out) as fh:
            self.assertNotIn("None", fh.read())

    def test_main_writes_a_file(self):
        out = os.path.join(self.tmp, "main.csv")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(dda2csv.main([EXAMPLE, "-o", out,
                                           "--rate", "20"]), 0)
        with open(out, newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 3600)
        # The summary the user reads must name the profile and the session.
        report = printed.getvalue()
        self.assertIn("streetfighter_v4s_2023", report)
        self.assertIn("Anderstorp", report)
        self.assertIn("3600 @ 20 Hz", report)
        self.assertNotIn("WARNING", report)

    def test_forced_profile(self):
        out = os.path.join(self.tmp, "forced.csv")
        info = dda2csv.convert_one(EXAMPLE, out,
                                   forced_profile="streetfighter_v4s_2023",
                                   verbose=False)
        self.assertEqual(info["profile"], "streetfighter_v4s_2023")

    def test_list_profiles(self):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(dda2csv.main(["--list-profiles"]), 0)
        self.assertIn("streetfighter_v4s_2023", printed.getvalue())

    def test_inspect_report(self):
        profile, confident = dda2csv.resolve_profile(self.dda)
        text = "\n".join(inspection.report(self.dda, profile, confident))
        self.assertIn("Anderstorp", text)
        self.assertIn("streetfighter_v4s_2023", text)
        self.assertIn("PSI_LEAN_ANGLE", text)
        # The period guess should recover the 336-byte superframe.
        self.assertIn("336", text)

    def test_find_inputs(self):
        found = dda2csv.find_inputs(os.path.dirname(EXAMPLE))
        self.assertEqual([os.path.basename(f) for f in found],
                         ["Run003-161369-00.00.dda"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
