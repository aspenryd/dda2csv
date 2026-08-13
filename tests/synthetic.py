"""Build small, valid DDA files in memory, for tests.

The container is written the way real files are laid out (see
ddalib/reader.py), so tests can exercise the reader without shipping more
binary sample files.
"""

import struct

SECTION_ENTRY = 10
INF_OFFSET = 42
DAQ_SECTION_OFFSET = 306
DAQ_TABLE_OFFSET = 0x1FE
RECORD_SIZE = 0x50


def _record(name, description="", unit="", type_byte=1, scale=None,
            min_limit=0.0):
    rec = bytearray(RECORD_SIZE)
    rec[0:len(name)] = name.encode("latin-1")
    struct.pack_into("<H", rec, 0x10, 0x1234)
    rec[0x14:0x16] = b"\x2c\x5b"            # the two junk bytes real files have
    blob = description.encode("latin-1") + b"\0" + unit.encode("latin-1") + b"\0"
    rec[0x16:0x16 + len(blob)] = blob
    rec[0x36] = type_byte
    if scale is not None:
        rec[0x37] = 1
        rec[0x38] = 0x44                    # 'D': a scale block follows
        struct.pack_into("<f", rec, 0x3C, scale)
        struct.pack_into("<f", rec, 0x40, min_limit)
    return bytes(rec)


def build(stream, channels=(("SPEED", 0.065536), ("RPM", None)),
          session="Testtorp", dda_version=3):
    """Return the bytes of a DDA file wrapping `stream`."""
    table = b"".join(_record(name, description="%s description" % name.title(),
                             unit="u", scale=scale)
                     for name, scale in channels)
    acq_offset = DAQ_TABLE_OFFSET + len(table)

    data = bytearray(acq_offset)
    struct.pack_into("<H", data, 0, 4)
    for i, (tag, version, offset) in enumerate((
            ("DDA", dda_version, 2),
            ("INF", 1, INF_OFFSET),
            ("DAQ", 1, DAQ_SECTION_OFFSET),
            ("ACQ", 1, acq_offset))):
        at = 2 + i * SECTION_ENTRY
        data[at:at + 4] = tag.encode("ascii").ljust(4, b"\0")
        struct.pack_into(">H", data, at + 4, version)
        struct.pack_into("<I", data, at + 6, offset)

    name = session.encode("latin-1") + b"\0"
    data[INF_OFFSET:INF_OFFSET + len(name)] = name
    # The DAQ section header is not the channel table - just as in real files.
    header = b"\x1bZ\x03\xda\x0cACQ\0"
    data[DAQ_SECTION_OFFSET:DAQ_SECTION_OFFSET + len(header)] = header
    data[DAQ_TABLE_OFFSET:acq_offset] = table
    return bytes(data) + bytes(stream)


def write(path, *args, **kwargs):
    with open(path, "wb") as fh:
        fh.write(build(*args, **kwargs))
    return path
