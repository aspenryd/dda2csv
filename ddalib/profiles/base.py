"""The declarative vocabulary a DDA profile is written in.

A *profile* describes how one flavour of DDA sample stream is laid out: how
big a superframe is, how frames are packed inside it, and where each channel
sits within a frame. Everything else in ddalib is profile-independent, so
supporting a new bike or logger version means adding one module - no changes
to the reader, the decoder or the CLI.
"""

import struct

# name -> (struct format, size in bytes)
FIELD_TYPES = {
    "u8": ("<B", 1),
    "i8": ("<b", 1),
    "u16": ("<H", 2),
    "i16": ("<h", 2),
    "u32": ("<I", 4),
    "i32": ("<i", 4),
    "u24": (None, 3),           # little-endian 24-bit, handled specially
}


def read_field(buf, offset, kind):
    """Read one scalar of `kind` at `offset` in `buf`."""
    if kind == "u24":
        return buf[offset] | (buf[offset + 1] << 8) | (buf[offset + 2] << 16)
    fmt, _ = FIELD_TYPES[kind]
    return struct.unpack_from(fmt, buf, offset)[0]


class Channel(object):
    """One output column, and where to find it inside a frame.

    offsets
        One byte offset per sub-sample within the frame. A channel logged at
        50 Hz in a 10 Hz frame has five offsets; a 10 Hz channel has one. The
        channel's own rate is therefore len(offsets) * frames_per_second.
    scale / offset_value / digits
        value = raw * scale + offset_value, rounded to `digits` decimals.
        A channel with scale 1 and offset 0 is emitted as a plain integer.
    missing_if_zero
        Raw 0 means "sensor not reporting" -> empty cell.
    blank_group
        Channels sharing a group are blanked together when every member reads
        as good as zero (used for lat/lon: no GPS fix means neither is valid).
    """

    def __init__(self, key, offsets, kind="u16", scale=1.0, offset_value=0.0,
                 digits=None, unit="", source="", missing_if_zero=False,
                 blank_group="", blank_eps=1e-4, summary=False,
                 report_median=False, raw=False, description=""):
        if not offsets:
            raise ValueError("channel %s has no offsets" % key)
        if kind not in FIELD_TYPES:
            raise ValueError("channel %s has unknown type %r" % (key, kind))
        self.key = key
        self.offsets = tuple(offsets)
        self.kind = kind
        self.scale = scale
        self.offset_value = offset_value
        self.digits = digits
        self.unit = unit
        self.source = source            # matching DAQ channel name, if any
        self.missing_if_zero = missing_if_zero
        self.blank_group = blank_group
        self.blank_eps = blank_eps
        self.summary = summary          # include in the console summary line
        self.report_median = report_median
        self.raw = raw                  # only emitted with --raw
        self.description = description

    @property
    def sub_samples(self):
        return len(self.offsets)

    @property
    def size(self):
        return FIELD_TYPES[self.kind][1]

    def value(self, frame, index):
        """Decode sub-sample `index`. Returns None when the sample is absent."""
        raw = read_field(frame, self.offsets[index], self.kind)
        if self.missing_if_zero and raw == 0:
            return None
        if self.scale == 1.0 and self.offset_value == 0.0:
            return raw
        value = raw * self.scale + self.offset_value
        return round(value, self.digits) if self.digits is not None else value

    def __repr__(self):
        return "Channel(%s @ %s)" % (self.key, list(self.offsets))


class Profile(object):
    """How one flavour of DDA sample stream is laid out.

    superframe / frame / frames_per_second
        The stream is a repeat of `superframe` bytes holding
        `frames_per_second` frames of `frame` bytes.
    frame0_segments / frame0_span
        Some writers splice low-rate (1 Hz) fields into the middle of the
        first frame of each superframe. `frame0_segments` lists the
        (start, length) byte ranges of the superframe that, concatenated,
        rebuild frame 0; `frame0_span` is how many bytes of the superframe
        that consumes before frame 1 begins. Leave both unset for a stream
        with no splicing.
    one_hz_fields
        The spliced-in fields, as (name, start, length). Reported by
        --inspect; not decoded into columns.
    roles
        Maps well-known roles ("speed", "lat", "lon") to column keys, so
        generic code such as lap detection does not hard-code column names.
    expect_channels
        DAQ channel names that identify this format, used for auto-detection.
    """

    def __init__(self, name, title, superframe, frame, frames_per_second,
                 channels, frame0_segments=(), frame0_span=None,
                 one_hz_fields=(), roles=None, expect_channels=(),
                 dda_version=None, daq_table_offset=None,
                 daq_record_size=0x50, description="", notes=(),
                 fallback=False):
        self.name = name
        self.title = title
        self.superframe = superframe
        self.frame = frame
        self.frames_per_second = frames_per_second
        self.channels = tuple(channels)
        self.frame0_segments = tuple(frame0_segments)
        self.frame0_span = frame if frame0_span is None else frame0_span
        self.one_hz_fields = tuple(one_hz_fields)
        self.roles = dict(roles or {})
        self.expect_channels = frozenset(expect_channels)
        self.dda_version = dda_version
        self.daq_table_offset = daq_table_offset
        self.daq_record_size = daq_record_size
        self.description = description
        self.notes = tuple(notes)
        self.fallback = fallback        # used when nothing matches confidently
        self._validate()

    def _validate(self):
        if self.frame0_segments:
            total = sum(length for _, length in self.frame0_segments)
            if total != self.frame:
                raise ValueError(
                    "%s: frame0_segments cover %d bytes, frame is %d"
                    % (self.name, total, self.frame))
        needed = self.frame0_span + self.frame * (self.frames_per_second - 1)
        if needed > self.superframe:
            raise ValueError(
                "%s: %d frames need %d bytes, superframe is only %d"
                % (self.name, self.frames_per_second, needed, self.superframe))
        for ch in self.channels:
            for off in ch.offsets:
                if off + ch.size > self.frame:
                    raise ValueError(
                        "%s: channel %s reads past the end of the frame"
                        % (self.name, ch.key))
        keys = [ch.key for ch in self.channels]
        if len(set(keys)) != len(keys):
            raise ValueError("%s: duplicate channel keys" % self.name)
        for role, key in self.roles.items():
            if key not in keys:
                raise ValueError("%s: role %s points at unknown column %s"
                                 % (self.name, role, key))

    @property
    def rates(self):
        """Output rates this profile can emit, in Hz."""
        return sorted({self.frames_per_second * ch.sub_samples
                       for ch in self.channels})

    @property
    def default_rate(self):
        return self.frames_per_second

    def columns(self, include_raw=False):
        return [ch for ch in self.channels if include_raw or not ch.raw]

    def iter_frames(self, stream):
        """Yield every frame in the stream, un-splicing frame 0."""
        n_super = len(stream) // self.superframe
        for s in range(n_super):
            base = s * self.superframe
            sf = stream[base:base + self.superframe]
            if self.frame0_segments:
                yield b"".join(bytes(sf[o:o + n])
                               for o, n in self.frame0_segments)
            else:
                yield bytes(sf[:self.frame])
            for k in range(1, self.frames_per_second):
                start = self.frame0_span + self.frame * (k - 1)
                yield bytes(sf[start:start + self.frame])

    def iter_one_hz(self, stream):
        """Yield {name: raw bytes} for the spliced 1 Hz fields, once a second."""
        n_super = len(stream) // self.superframe
        for s in range(n_super):
            base = s * self.superframe
            yield {name: bytes(stream[base + o:base + o + n])
                   for name, o, n in self.one_hz_fields}

    def __repr__(self):
        return "Profile(%s)" % self.name
