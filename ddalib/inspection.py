"""Structure report for a DDA file - the starting point for a new profile.

`dda2csv.py FILE --inspect` prints everything ddalib can work out without
knowing the sample-stream layout: sections, the declared channel table with
the scales the file carries, and a guess at the repeat period of the stream.
"""

from . import profiles


def _period_scores(stream, lo=8, hi=1024, sample_bytes=120000, probes=1500):
    """Rank candidate repeat periods.

    A telemetry stream repeats a fixed record, so byte i and byte i+P hold the
    same field when P is the true period - and similar fields hold similar
    values. Mean |stream[i] - stream[i+P]| is therefore minimal at the true
    period (and at its multiples).
    """
    buf = stream[:sample_bytes]
    results = []
    for period in range(lo, hi + 1):
        span = len(buf) - period
        if span < period * 4:
            continue
        step = max(1, span // probes)
        total = count = 0
        for i in range(0, span, step):
            total += abs(buf[i + period] - buf[i])
            count += 1
        if count:
            results.append((total / float(count), period))
    results.sort()
    return results


def _hexdump(data, start, length, width=16):
    lines = []
    for i in range(start, min(start + length, len(data)), width):
        chunk = data[i:i + width]
        text = "".join(chr(c) if 32 <= c < 127 else "." for c in chunk)
        lines.append("  %06X  %-*s  %s"
                     % (i, width * 3, chunk.hex(" "), text))
    return lines


def report(dda, profile=None, detected=None):
    """Build the --inspect report as a list of lines."""
    out = []
    out.append("file      : %s" % dda.path)
    out.append("size      : %d bytes" % dda.size)
    if dda.session_name:
        out.append("session   : %s" % dda.session_name)

    out.append("")
    out.append("sections  : %d" % len(dda.sections))
    for tag in sorted(dda.sections, key=lambda t: dda.sections[t][1]):
        version, offset = dda.sections[tag]
        out.append("  %-4s version %-3d offset %6d (0x%X)"
                   % (tag, version, offset, offset))

    out.append("")
    out.append("channel table at 0x%X: %d records"
               % (dda.daq_table_offset, len(dda.channels)))
    for c in dda.channels:
        extra = ""
        if c["scale"] is not None:
            extra = "  scale %.9g  min-limit %.9g" % (c["scale"], c["min_limit"])
        out.append("  %-16s %-32s %-6s type 0x%02X%s"
                   % (c["name"], c["description"][:32], c["unit"],
                      c["type"] or 0, extra))

    out.append("")
    if "ACQ" in dda.sections:
        stream = dda.stream
        out.append("sample stream: %d bytes from 0x%X"
                   % (len(stream), dda.acq_offset))

        out.append("")
        out.append("profile match:")
        for score, candidate in profiles.rank(dda):
            trailing = len(stream) % candidate.superframe
            out.append("  %-28s score %-3d superframe %d -> %d records, "
                       "%d trailing bytes"
                       % (candidate.name, score, candidate.superframe,
                          len(stream) // candidate.superframe, trailing))

        out.append("")
        out.append("repeat-period guess (lower difference = more likely):")
        ranked = _period_scores(stream)[:8]
        for diff, period in ranked:
            divides = "divides the stream" if len(stream) % period == 0 \
                else "leaves %d bytes" % (len(stream) % period)
            out.append("  %4d bytes  mean diff %6.2f  %s"
                       % (period, diff, divides))
        if ranked:
            # Multiples of the true period score just as well as the period
            # itself, so among the top candidates that divide the stream
            # cleanly, the smallest is the one to try first.
            divisors = [p for _, p in ranked if len(stream) % p == 0]
            best = min(divisors) if divisors else ranked[0][1]
            out.append("")
            out.append("best guess: superframe = %d bytes (%d records). "
                       "Multiples of the true period score well too, so the "
                       "smallest clean divisor above is usually right."
                       % (best, len(stream) // best))
            out.append("")
            out.append("first %d bytes of the stream:" % min(best * 2, 512))
            out += _hexdump(dda.data, dda.acq_offset, min(best * 2, 512))
    else:
        out.append("sample stream: none (no ACQ section)")

    if profile is not None:
        out.append("")
        out.append("using profile: %s%s"
                   % (profile.name, "" if detected else " (forced)"))
    return out
