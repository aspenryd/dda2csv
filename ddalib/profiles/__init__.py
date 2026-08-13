"""Registry of known DDA sample-stream layouts.

Every module in this package that defines a module-level `PROFILE` is picked
up automatically, so adding support for a new bike or logger version is a
matter of dropping one file in here. See docs/adding-a-profile.md.
"""

import importlib
import pkgutil

from .base import Channel, Profile, read_field   # noqa: F401  (re-exported)

_REGISTRY = None


def _load():
    global _REGISTRY
    if _REGISTRY is not None:
        return _REGISTRY
    registry = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_") or info.name == "base":
            continue
        module = importlib.import_module("%s.%s" % (__name__, info.name))
        profile = getattr(module, "PROFILE", None)
        if profile is None:
            continue
        if profile.name != info.name:
            raise ValueError("profile %r lives in module %r; the names must "
                             "match" % (profile.name, info.name))
        registry[profile.name] = profile
    _REGISTRY = registry
    return registry


def all_profiles():
    return [_load()[name] for name in sorted(_load())]


def names():
    return sorted(_load())


def get(name):
    registry = _load()
    if name not in registry:
        raise KeyError("unknown profile %r (known: %s)"
                       % (name, ", ".join(sorted(registry))))
    return registry[name]


def score(profile, dda):
    """How well `profile` explains `dda`. 0 means "not this format"."""
    points = 0
    if profile.expect_channels:
        present = set(dda.channel_names)
        hits = profile.expect_channels & present
        if not hits:
            return 0
        points += 2 * len(hits)
        if profile.expect_channels <= present:
            points += 3
    try:
        stream = dda.stream_size
    except Exception:
        return 0
    if stream < profile.superframe:
        return 0
    if stream % profile.superframe == 0:
        points += 2
    if profile.dda_version is not None and dda.dda_version == profile.dda_version:
        points += 1
    return points


def rank(dda):
    """All profiles scored against a file, best first."""
    scored = [(score(p, dda), p) for p in all_profiles()]
    return sorted(scored, key=lambda sp: (-sp[0], sp[1].name))


def detect(dda):
    """Pick the profile that best explains `dda`.

    Returns (profile, score, confident). When nothing scores above zero the
    fallback profile is returned with confident=False, so a file that looks
    unfamiliar is still converted - just with a warning rather than silently.
    """
    ranked = rank(dda)
    if not ranked:
        raise LookupError("no profiles are registered")
    best_score, best = ranked[0]
    if best_score > 0:
        return best, best_score, True
    for profile in all_profiles():
        if profile.fallback:
            return profile, 0, False
    return best, 0, False
