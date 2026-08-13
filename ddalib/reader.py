"""Profile-independent parsing of the DDA container.

Every DDA file seen so far starts with a section directory and carries a DAQ
channel table of fixed-size records. Nothing in here knows about frame or
superframe layout - that is the profile's job (see ddalib.profiles).

Header
  offset 0 : uint16  number of section-directory entries
  then N x 10-byte entries:  char[4] tag, uint16 version (big endian),
                             uint32 offset (little endian)
  Tags seen: DDA (magic/version), INF (session info), DAQ (channel table),
             ACQ (sample stream, runs to EOF).

DAQ channel table
  fixed-size records of 0x50 bytes:
     +0x00 char[14]  channel name        (e.g. "SPEED")
     +0x10 uint16    channel id / flags
     +0x16 char[]    description, then unit, both NUL-terminated
     +0x36 uint8     data type
     +0x37 uint8     flags (1 = a scale block follows)
     +0x38 uint8     0x44 'D' marker, present only when scaled
     +0x3C float32   scale
     +0x40 float32   min-limit / offset

  The scale block is worth reading: in the reference file it holds exactly the
  constants the decoder needs (SPEED 0.065536, GAS 0.5, PSI_LEAN_ANGLE
  5.493160 with min-limit -449.99966).
"""

import struct

# Offset of the first DAQ record in the files we have. The DAQ *section*
# offset from the directory points at a section header, not at the records,
# so this fallback matters; probe_channel_table() tries both and keeps
# whichever yields more plausible records.
DEFAULT_DAQ_TABLE_OFFSET = 0x1FE
DEFAULT_DAQ_RECORD_SIZE = 0x50

# Offsets within one DAQ record
REC_DESC = 0x16
REC_TYPE = 0x36
REC_FLAGS = 0x37
REC_MARKER = 0x38
REC_SCALE = 0x3C
REC_MINLIM = 0x40
SCALE_MARKER = 0x44             # ord('D')


class DdaError(Exception):
    """Raised when a file is not a DDA container we can parse."""


class DdaFile(object):
    """A parsed DDA container: sections, declared channels, sample stream."""

    def __init__(self, path, data, sections, channels, daq_table_offset):
        self.path = path
        self.data = data
        self.sections = sections            # tag -> (version, offset)
        self.channels = channels            # [{name, description, unit, ...}]
        self.daq_table_offset = daq_table_offset

    @property
    def session_name(self):
        """The INF section opens with a NUL-terminated name (the track)."""
        if "INF" not in self.sections:
            return ""
        start = self.sections["INF"][1]
        raw = self.data[start:start + 64].split(b"\0")[0]
        return raw.decode("latin-1") if _printable(raw) else ""

    @property
    def size(self):
        return len(self.data)

    @property
    def acq_offset(self):
        if "ACQ" not in self.sections:
            raise DdaError("no ACQ section: the file has no sample stream")
        return self.sections["ACQ"][1]

    @property
    def stream(self):
        return self.data[self.acq_offset:]

    @property
    def stream_size(self):
        return self.size - self.acq_offset

    @property
    def dda_version(self):
        return self.sections["DDA"][0] if "DDA" in self.sections else None

    @property
    def channel_names(self):
        return [c["name"] for c in self.channels]

    def trailing(self, profile):
        """Bytes at the end of the stream that do not form a whole superframe."""
        return self.stream_size % profile.superframe


def read_sections(data):
    """Parse the section directory. Returns {tag: (version, offset)}."""
    if len(data) < 12 or data[2:5] != b"DDA":
        raise DdaError("not a DDA file (missing DDA magic at offset 2)")

    count = struct.unpack_from("<H", data, 0)[0]
    if count == 0 or 2 + count * 10 > len(data):
        raise DdaError("implausible section count (%d)" % count)

    sections = {}
    off = 2
    for _ in range(count):
        tag = data[off:off + 4].split(b"\0")[0].decode("latin-1")
        ver = struct.unpack_from(">H", data, off + 4)[0]
        pos = struct.unpack_from("<I", data, off + 6)[0]
        sections[tag] = (ver, pos)
        off += 10
    return sections


def _printable(raw):
    return raw and all(32 <= c < 127 for c in raw)


def read_channel_table(data, start, record_size=DEFAULT_DAQ_RECORD_SIZE, end=None):
    """Read fixed-size DAQ records from `start` until an empty/invalid name."""
    if end is None:
        end = len(data)
    channels = []
    rec = start
    while rec + record_size <= end:
        raw_name = data[rec:rec + 14].split(b"\0")[0]
        if not _printable(raw_name):
            break
        # Description starts at +0x16. Reading from +0x12 leaks two junk bytes
        # into every description ( ",[Vehicle speed" instead of "Vehicle
        # speed"), which is what earlier versions of this tool did.
        tail = data[rec + REC_DESC:rec + record_size]
        parts = [p for p in tail.split(b"\0") if p]
        desc = parts[0].decode("latin-1", "replace") if parts else ""
        unit = parts[1].decode("latin-1", "replace") if len(parts) > 1 else ""
        record = bytes(data[rec:rec + record_size])
        scale = min_limit = None
        if record_size > REC_MINLIM + 4 and record[REC_MARKER] == SCALE_MARKER:
            scale = struct.unpack_from("<f", record, REC_SCALE)[0]
            min_limit = struct.unpack_from("<f", record, REC_MINLIM)[0]
        channels.append({
            "name": raw_name.decode("latin-1"),
            "description": desc,
            "unit": unit,
            "type": record[REC_TYPE] if record_size > REC_TYPE else None,
            "scale": scale,
            "min_limit": min_limit,
            "offset": rec,
            "record": record,
        })
        rec += record_size
    return channels


def probe_channel_table(data, sections, record_size=DEFAULT_DAQ_RECORD_SIZE):
    """Find the DAQ table without help from a profile.

    Tries the offset from the section directory first, then the offset seen in
    the reference files. Returns (offset, channels) for whichever yields more
    plausible records.
    """
    end = sections["ACQ"][1] if "ACQ" in sections else len(data)
    candidates = []
    if "DAQ" in sections:
        candidates.append(sections["DAQ"][1])
    if DEFAULT_DAQ_TABLE_OFFSET not in candidates:
        candidates.append(DEFAULT_DAQ_TABLE_OFFSET)

    best_offset, best_channels = candidates[0], []
    for start in candidates:
        if start >= end:
            continue
        found = read_channel_table(data, start, record_size, end)
        if len(found) > len(best_channels):
            best_offset, best_channels = start, found
    return best_offset, best_channels


def read(path, daq_table_offset=None, daq_record_size=DEFAULT_DAQ_RECORD_SIZE):
    """Read and parse the container part of a DDA file."""
    with open(path, "rb") as fh:
        data = fh.read()

    sections = read_sections(data)
    if daq_table_offset is None:
        offset, channels = probe_channel_table(data, sections, daq_record_size)
    else:
        end = sections["ACQ"][1] if "ACQ" in sections else len(data)
        offset = daq_table_offset
        channels = read_channel_table(data, offset, daq_record_size, end)
    return DdaFile(path, data, sections, channels, offset)


def reread_channels(dda, profile):
    """Re-read the channel table using the offsets a profile prescribes."""
    if profile.daq_table_offset is None:
        return
    end = dda.sections["ACQ"][1] if "ACQ" in dda.sections else dda.size
    channels = read_channel_table(dda.data, profile.daq_table_offset,
                                  profile.daq_record_size, end)
    if channels:
        dda.channels = channels
        dda.daq_table_offset = profile.daq_table_offset
