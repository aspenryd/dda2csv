"""Lap detection from GPS, independent of any particular column naming.

Column names come from the profile's `roles` mapping, so a profile that calls
its columns something else still gets lap times.
"""

import math

EARTH_M_PER_DEG = 111320.0
MIN_LAP_SECONDS = 20.0      # reject double-triggers on the same crossing
GATE_HALF_WIDTH = 30.0      # metres either side of the line centre
MIN_CROSSING_KMH = 20.0

LAP_KEY = "lap"
LAP_TIME_KEY = "lap_time"


def _keys(profile):
    lat = profile.roles.get("lat")
    lon = profile.roles.get("lon")
    speed = profile.roles.get("speed")
    return lat, lon, speed


def _seed_point(rows, keys, start_finish):
    """Pick the point defining the start/finish line, and a heading through it."""
    lat_k, lon_k, speed_k = keys
    fixed = [i for i, r in enumerate(rows) if r.get(lat_k) is not None]
    if len(fixed) < 100:
        return None

    if start_finish:
        lat0, lon0 = start_finish
    else:
        # No line given: use the fastest point on the lap. It sits on the main
        # straight, which is crossed exactly once per lap in one direction.
        fast = max(fixed, key=lambda i: rows[i][speed_k])
        lat0, lon0 = rows[fast][lat_k], rows[fast][lon_k]

    klon = math.cos(math.radians(lat0)) * EARTH_M_PER_DEG

    def dist(i):
        dx = (rows[i][lon_k] - lon0) * klon
        dy = (rows[i][lat_k] - lat0) * EARTH_M_PER_DEG
        return math.hypot(dx, dy)

    i0 = min(fixed, key=dist)
    pos = fixed.index(i0)
    a, b = fixed[max(0, pos - 3)], fixed[min(len(fixed) - 1, pos + 3)]
    hx = (rows[b][lon_k] - rows[a][lon_k]) * klon
    hy = (rows[b][lat_k] - rows[a][lat_k]) * EARTH_M_PER_DEG
    norm = math.hypot(hx, hy)
    if norm == 0:
        return None
    return lat0, lon0, klon, hx / norm, hy / norm


def add_lap_columns(rows, profile, start_finish=None):
    """Add 'lap' and 'lap_time' columns from start/finish line crossings.

    The line is placed through the seed point, perpendicular to the direction
    of travel there. A crossing is counted when the along-track coordinate
    changes from negative to positive within the gate width, and the exact
    crossing time is linearly interpolated between the bracketing samples.

    Returns (crossing times, (lat, lon) of the line) - or ([], None) when the
    file has no usable GPS.
    """
    lat_k, lon_k, speed_k = keys = _keys(profile)
    seed = None
    if lat_k and lon_k and speed_k:
        seed = _seed_point(rows, keys, start_finish)
    if seed is None:
        for r in rows:
            r[LAP_KEY] = None
            r[LAP_TIME_KEY] = None
        return [], None
    lat0, lon0, klon, ux, uy = seed

    crossings = []
    prev = None
    for r in rows:
        if r[lat_k] is None:
            continue
        x = (r[lon_k] - lon0) * klon
        y = (r[lat_k] - lat0) * EARTH_M_PER_DEG
        along = x * ux + y * uy            # + = past the line
        lateral = -x * uy + y * ux         # offset along the line itself
        cur = (r["time_s"], along, lateral, r[speed_k])
        if (prev and prev[1] < 0 <= along
                and abs(lateral) < GATE_HALF_WIDTH
                and r[speed_k] > MIN_CROSSING_KMH):
            span = along - prev[1]
            frac = (-prev[1] / span) if span else 0.0
            t = prev[0] + frac * (cur[0] - prev[0])
            if not crossings or t - crossings[-1] > MIN_LAP_SECONDS:
                crossings.append(t)
        prev = cur

    for r in rows:
        n = 0
        for t in crossings:
            if t <= r["time_s"]:
                n += 1
            else:
                break
        r[LAP_KEY] = n
        base = crossings[n - 1] if n else 0.0
        r[LAP_TIME_KEY] = round(r["time_s"] - base, 2)

    return crossings, (lat0, lon0)


def lap_times(crossings):
    return [crossings[i + 1] - crossings[i] for i in range(len(crossings) - 1)]
