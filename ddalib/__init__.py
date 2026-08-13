"""ddalib - read Ducati DDA telemetry files.

The container (section directory, DAQ channel table) is common to every DDA
file we have seen; the *sample stream* layout differs between bikes and
logger versions. That variable part lives in `ddalib.profiles`, one module
per known flavour.

    from ddalib import reader, profiles, decode

    dda = reader.read(path)                     # container only
    profile, score = profiles.detect(dda)       # pick a sample-stream layout
    rows = decode.decode(dda, profile, rate=10)
"""

__version__ = "2.0.0"
