#!/usr/bin/env python3
"""
dda2csv.py - Convert Ducati DDA (Data Acquisition) telemetry files to CSV.

Usage
  python3 dda2csv.py input.dda [-o output.csv] [--rate 10|20|50] [--raw]
  python3 dda2csv.py 20380909-Anderstorp-1           converts all .dda files
                                                     in that folder
  python3 dda2csv.py input.dda --inspect             describe an unknown file
  python3 dda2csv.py --list-profiles                 show known DDA layouts

The container format (section directory, DAQ channel table) is common to
every DDA file and is parsed by ddalib.reader. The *sample stream* layout
differs between bikes and logger versions, so it lives in a profile:
ddalib/profiles/<name>.py, one module per known flavour, auto-detected from
the channel table. The reference layout - a 2023 Streetfighter V4 S logged
with DDA Graphic Analyzer 3.2.11 - is `streetfighter_v4s_2023`.

See README.md for the file format and docs/adding-a-profile.md for how to
support a DDA file this tool does not recognise yet.
"""

import argparse
import csv
import os
import sys

from ddalib import decode as decoder
from ddalib import inspection, laps, profiles, reader


def resolve_profile(dda, forced=None):
    """Pick the profile for a file. Returns (profile, confident)."""
    if forced:
        return profiles.get(forced), True
    profile, _score, confident = profiles.detect(dda)
    return profile, confident


def load(path, forced_profile=None):
    """Read a file and pair it with a profile."""
    dda = reader.read(path)
    profile, confident = resolve_profile(dda, forced_profile)
    reader.reread_channels(dda, profile)
    return dda, profile, confident


def write_csv(rows, out_path):
    """Write rows to CSV, turning None into empty cells."""
    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()),
                                restval="")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if v is None else v)
                             for k, v in row.items()})


def _fmt_time(seconds):
    return "%d:%06.3f" % (int(seconds) // 60, seconds % 60)


def convert_one(path, out_path, rate=None, raw=False, start_finish=None,
                forced_profile=None, verbose=True):
    """Convert a single .dda file. Returns a summary dict."""
    dda, profile, confident = load(path, forced_profile)
    rows = decoder.decode(dda, profile, rate, raw)
    if not rows:
        raise ValueError("no samples decoded with profile %s" % profile.name)
    rate = rate or profile.default_rate

    crossings, line = laps.add_lap_columns(rows, profile, start_finish)
    write_csv(rows, out_path)

    duration = rows[-1]["time_s"]
    lap_list = laps.lap_times(crossings)
    trailing = dda.trailing(profile)
    speed_key = profile.roles.get("speed")
    lat_key = profile.roles.get("lat")
    max_speed = max(r[speed_key] for r in rows) if speed_key else None

    if verbose:
        if not confident:
            print("WARNING: no profile matched this file; assuming %s."
                  % profile.name)
            print("         Run with --inspect to see its structure, or pass "
                  "--profile to choose another layout.")
        print("profile: %s  (%s)" % (profile.name, profile.title))
        if dda.session_name:
            print("session: %s" % dda.session_name)
        print("channels declared in file: "
              + ", ".join(c["name"] for c in dda.channels))
        print("samples: %d @ %d Hz   duration: %.1f s (%d:%02d)"
              % (len(rows), rate, duration,
                 int(duration) // 60, int(duration) % 60))
        for ch in profile.columns():
            if not ch.summary:
                continue
            values = sorted(r[ch.key] for r in rows if r[ch.key] is not None)
            if values:
                print("  %-12s %8.2f to %8.2f %s"
                      % (ch.key, values[0], values[-1], ch.unit))
        for ch in profile.columns():
            if not ch.report_median:
                continue
            values = sorted(r[ch.key] for r in rows if r[ch.key] is not None)
            if values:
                print("median %s while logging: %+.1f %s  (subtract this to "
                      "zero the sensor bias if your overlay needs upright = 0)"
                      % (ch.key, values[len(values) // 2], ch.unit))
        if lat_key:
            fixes = sum(1 for r in rows if r[lat_key] is not None)
            print("GPS fix on %.1f%% of samples" % (100.0 * fixes / len(rows)))
        if line:
            print("start/finish line: %.6f, %.6f%s"
                  % (line[0], line[1],
                     "" if start_finish else " (auto: fastest point)"))
        if lap_list:
            ordered = sorted(lap_list)
            print("%d timed laps, best %s, median %s"
                  % (len(lap_list), _fmt_time(ordered[0]),
                     _fmt_time(ordered[len(ordered) // 2])))
            print("  " + "  ".join("L%d %s" % (i + 1, _fmt_time(t))
                                   for i, t in enumerate(lap_list)))
        else:
            print("no complete laps detected")
        for note in profile.notes:
            print("note: %s" % note)
        if trailing:
            print("note: %d trailing bytes were not a whole superframe "
                  "and were skipped" % trailing)
        print("wrote " + out_path)

    return {"samples": len(rows), "duration": duration, "laps": lap_list,
            "short": duration < 10.0, "profile": profile.name,
            "confident": confident,
            "best": min(lap_list) if lap_list else None,
            "max_speed": max_speed}


def find_inputs(path, recursive=False):
    """Resolve a file or a folder into a sorted list of .dda files."""
    if os.path.isfile(path):
        return [path]
    if not os.path.isdir(path):
        sys.exit("not found: " + path)
    found = []
    if recursive:
        for root, _, names in os.walk(path):
            found += [os.path.join(root, n) for n in names
                      if n.lower().endswith(".dda")]
    else:
        found = [os.path.join(path, n) for n in os.listdir(path)
                 if n.lower().endswith(".dda")
                 and os.path.isfile(os.path.join(path, n))]
    return sorted(found)


def choose_input():
    """No path on the command line: offer a file/folder picker if we can."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError:
        return None
    root = tk.Tk()
    root.withdraw()
    pick_folder = messagebox.askyesno(
        "DDA to CSV", "Convert a whole folder?\n\n"
        "Yes = choose a folder (all .dda files in it)\n"
        "No  = choose a single .dda file")
    if pick_folder:
        path = filedialog.askdirectory(title="Select a folder containing .dda files")
    else:
        path = filedialog.askopenfilename(
            title="Select a .dda file",
            filetypes=[("Ducati DDA telemetry", "*.dda"), ("All files", "*.*")])
    root.destroy()
    return path or None


def list_profiles():
    print("known DDA profiles:\n")
    for profile in profiles.all_profiles():
        print("  %s" % profile.name)
        print("    %s" % profile.title)
        print("    %s" % profile.description)
        print("    superframe %d B, %d frames of %d B, output rates %s Hz"
              % (profile.superframe, profile.frames_per_second, profile.frame,
                 "/".join(str(r) for r in profile.rates)))
        print("    columns: %s"
              % ", ".join(ch.key for ch in profile.columns()))
        print("")


def build_parser():
    ap = argparse.ArgumentParser(
        description="Convert Ducati DDA telemetry to CSV. "
                    "INPUT may be a .dda file or a folder of them.")
    ap.add_argument("input", nargs="?",
                    help="a .dda file, or a folder containing .dda files. "
                         "If omitted, a file/folder picker is opened.")
    ap.add_argument("-o", "--output",
                    help="output CSV path for a single file, or an output "
                         "folder when INPUT is a folder. "
                         "Default: alongside each input file.")
    ap.add_argument("-r", "--recursive", action="store_true",
                    help="also search sub-folders when INPUT is a folder")
    ap.add_argument("--rate", type=int, default=None,
                    help="output sample rate in Hz. Which rates exist depends "
                         "on the profile; the reference profile supports 10, "
                         "20 and 50 (default: its 10 Hz frame rate)")
    ap.add_argument("--raw", action="store_true",
                    help="also emit the still-unidentified channel columns")
    ap.add_argument("--profile", metavar="NAME",
                    help="force a DDA layout instead of auto-detecting it. "
                         "See --list-profiles.")
    ap.add_argument("--list-profiles", action="store_true",
                    help="list the known DDA layouts and exit")
    ap.add_argument("--inspect", action="store_true",
                    help="print the structure of INPUT instead of converting "
                         "it - the starting point for a new profile")
    ap.add_argument("--start-finish", metavar="LAT,LON",
                    help="start/finish line position in decimal degrees. "
                         "If omitted, the fastest point on the lap is used, "
                         "which still yields correct lap times but referenced "
                         "to that point instead of the timing line.")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.list_profiles:
        list_profiles()
        return 0

    if args.profile and args.profile not in profiles.names():
        sys.exit("unknown profile %r (known: %s)"
                 % (args.profile, ", ".join(profiles.names())))

    target = args.input or choose_input()
    if not target:
        sys.exit("no input selected (pass a .dda file or a folder)")

    start_finish = None
    if args.start_finish:
        try:
            start_finish = tuple(float(v) for v in args.start_finish.split(","))
            if len(start_finish) != 2:
                raise ValueError
        except ValueError:
            sys.exit("--start-finish must be LAT,LON in decimal degrees")

    files = find_inputs(target, args.recursive)
    if not files:
        sys.exit("no .dda files found in " + target)

    if args.inspect:
        for path in files:
            dda = reader.read(path)
            profile, confident = resolve_profile(dda, args.profile)
            print("\n".join(inspection.report(dda, profile, confident)))
            print("")
        return 0

    single = len(files) == 1 and os.path.isfile(target)
    out_dir = None
    if not single and args.output:
        out_dir = args.output
        os.makedirs(out_dir, exist_ok=True)

    if not single:
        print("found %d .dda file%s in %s\n"
              % (len(files), "" if len(files) == 1 else "s", target))

    ok, failed, used = [], [], set()
    for i, path in enumerate(files, 1):
        name = os.path.basename(path)
        if single:
            out = args.output or os.path.splitext(path)[0] + ".csv"
        else:
            stem = os.path.splitext(name)[0] + ".csv"
            out = os.path.join(out_dir, stem) if out_dir else \
                os.path.splitext(path)[0] + ".csv"
            while out in used:      # same stem from a different sub-folder
                base, ext = os.path.splitext(out)
                parent = os.path.basename(os.path.dirname(path)) or "dup"
                out = "%s_%s%s" % (base, parent, ext)
            used.add(out)
            print("[%d/%d] %s" % (i, len(files), name))
        try:
            info = convert_one(path, out, args.rate, args.raw, start_finish,
                               args.profile, verbose=single)
            ok.append((name, info))
            if not single:
                best = info["best"]
                print("      %s: %d samples, %d:%02d, %d laps%s -> %s%s"
                      % (info["profile"], info["samples"],
                         int(info["duration"]) // 60,
                         int(info["duration"]) % 60, len(info["laps"]),
                         ", best %s" % _fmt_time(best) if best else "",
                         os.path.basename(out),
                         "   WARNING: very short, file may be truncated"
                         if info["short"] else ""))
                if not info["confident"]:
                    print("      WARNING: no profile matched; assumed %s"
                          % info["profile"])
        except Exception as exc:
            failed.append((name, exc))
            print("      FAILED: %s" % exc)

    if not single:
        print("\nconverted %d of %d file%s"
              % (len(ok), len(files), "" if len(files) == 1 else "s"))
        for name, exc in failed:
            print("  failed: %s (%s)" % (name, exc))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
