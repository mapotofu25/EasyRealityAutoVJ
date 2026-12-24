"""Strict DJ version checks, separate from the legacy library coverage index.

Call on a shortlist when track evidence changes, never in the render loop.
Only supply whole-file MD5 or complete fp2 signatures from trusted analysis.
A live fingerprint hit belongs in partial_ids, not in fp_id.
"""
from collections.abc import Mapping
from dataclasses import dataclass
import math
import os
import re
import unicodedata


@dataclass(frozen=True)
class TrackIdentity:
    title: str = ""
    artist: str = ""
    duration_s: float | None = None
    file_md5: str = ""
    fp_id: str = ""
    path: str = ""


@dataclass(frozen=True)
class VersionMatch:
    status: str
    song_id: int | None = None
    duration_s: float | None = None

    def cue_position(self, position_s: float | None) -> float | None:
        """Accept a fresh position on the same timeline, never infer an edit offset."""
        if (self.status == "exact" and self.song_id is not None and self.duration_s
                and _finite(position_s) and 0 <= position_s < self.duration_s):
            return position_s
        return None


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _text(value):
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _path_key(value):
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        return os.path.normcase(os.path.normpath(value.strip()))
    except (OSError, ValueError):
        return ""


def _evidence(track):
    md5 = _text(track.file_md5)
    fp = _text(track.fp_id)
    return (md5 if re.fullmatch("[0-9a-f]{32}", md5) else "",
            fp if re.fullmatch("fp2-[0-9a-f]{16}", fp) else "")


def flac_audio_id(path) -> bytes:
    """Sample format, length and MD5 of the decoded audio, from the FLAC header.

    Unlike a whole-file digest it survives edited tags, artwork and re-compression.
    Empty when the file is not FLAC or its encoder left the digest unset.
    """
    with open(path, "rb") as source:
        head = source.read(42)
    if len(head) < 42 or head[:4] != b"fLaC" or head[4] & 127 or not any(head[26:]):
        return b""
    return head[18:]


def contradicts(left: TrackIdentity, right: TrackIdentity) -> bool:
    """A previous association must not overrule new content or edition evidence."""
    pairs = [(a, b) for a, b in zip(_evidence(left), _evidence(right)) if a and b]
    if any(a != b for a, b in pairs):
        return True
    if pairs:
        return False
    a, b = _text(left.title), _text(right.title)
    return bool(a and b and a != b and re.search(
        r"\b(?:remix|extended|edit|vip|bootleg|mashup|rework|mix)\b", a + " " + b))


def resolve_version(current: TrackIdentity, candidates: Mapping[int, TrackIdentity],
                    *, partial_ids: set[int] | frozenset[int] = frozenset()) -> VersionMatch:
    """Resolve one local song, leaving ambiguous, missing or partial matches unbound."""
    evidence = _evidence(current)
    title, artist = _text(current.title), _text(current.artist)
    current_path = _path_key(current.path)
    exact = []
    conflict = partial = suggested = False
    for sid, local in candidates.items():
        comparable = [(a, b) for a, b in zip(evidence, _evidence(local)) if a and b]
        same = any(a == b for a, b in comparable)
        same_path = bool(current_path and current_path == _path_key(local.path))
        other_title = _text(local.title)
        text_hit = bool(title and artist and title == other_title and artist == _text(local.artist))
        fragment = sid in partial_ids
        if not (same or same_path or text_hit or fragment):
            continue
        lengths = [n for n in (current.duration_s, local.duration_s) if _finite(n) and n > 0]
        # Allow rounding in DJ duration fields, never adjust the actual playhead.
        mismatch = len(lengths) == 2 and abs(lengths[0] - lengths[1]) > 1.0
        if mismatch or any(a != b for a, b in comparable):
            conflict = True
        elif same or same_path:
            exact.append((sid, min(lengths) if lengths else None))
        elif fragment and title and other_title and title != other_title:
            conflict = True
        elif fragment:
            partial = True
        else:
            suggested = True
    if len(exact) > 1:
        return VersionMatch("ambiguous")
    if exact:
        return VersionMatch("exact", *exact[0])
    if conflict:
        return VersionMatch("conflict")
    if partial:
        return VersionMatch("partial")
    return VersionMatch("candidate" if suggested else "unknown")
