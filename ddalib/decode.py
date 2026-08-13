"""Turn a DDA sample stream into rows, driven entirely by a profile."""

TIME_KEY = "time_s"

# Enough decimals to keep a rate whose period is not a round decimal (say
# 3 Hz) honest, while leaving 10/20/50 Hz timestamps written exactly as
# before: their true values never have more than two decimals, so rounding to
# six is a no-op for them.
TIME_DIGITS = 6


def available_rates(profile):
    return profile.rates


def check_rate(profile, rate):
    if rate % profile.frames_per_second:
        raise ValueError(
            "rate %d Hz is not a multiple of the %d Hz frame rate"
            % (rate, profile.frames_per_second))
    if rate not in profile.rates:
        raise ValueError("profile %s can emit %s Hz, not %d"
                         % (profile.name,
                            "/".join(str(r) for r in profile.rates), rate))


def _blank_groups(channels):
    groups = {}
    for ch in channels:
        if ch.blank_group:
            groups.setdefault(ch.blank_group, []).append(ch)
    return groups


def decode(dda, profile, rate=None, include_raw=False):
    """Decode the ACQ stream into a list of dict rows.

    Missing samples are None; the CSV writer turns those into empty cells.

    A channel logged faster than the requested rate is sub-sampled evenly:
    output sub-sample j of n takes sub-sample (j * sub_samples) // n, so at
    10 Hz a 50 Hz channel yields its first sample of each frame - the one that
    actually belongs to the row's timestamp.
    """
    rate = profile.default_rate if rate is None else rate
    check_rate(profile, rate)

    fps = profile.frames_per_second
    n_out = rate // fps
    channels = profile.columns(include_raw)
    groups = _blank_groups(channels)
    step = 1.0 / rate

    rows = []
    for i, frame in enumerate(profile.iter_frames(dda.stream)):
        if len(frame) < profile.frame:
            break
        base_t = i / float(fps)
        for j in range(n_out):
            row = {TIME_KEY: round(base_t + j * step, TIME_DIGITS)}
            for ch in channels:
                index = (j * ch.sub_samples) // n_out
                row[ch.key] = ch.value(frame, index)
            for members in groups.values():
                if all(row[ch.key] is None or abs(row[ch.key]) < ch.blank_eps
                       for ch in members):
                    for ch in members:
                        row[ch.key] = None
            rows.append(row)
    return rows


def decode_one_hz(dda, profile):
    """The spliced 1 Hz fields, as raw bytes per second. Diagnostics only."""
    return list(profile.iter_one_hz(dda.stream))
