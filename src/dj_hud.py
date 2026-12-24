"""Read a single DJ snapshot for both previews, without advancing the show clock."""
import time

from dj_receiver import numeric
from i18n import T


def _clock(seconds):
    if not numeric(seconds) or seconds < 0:
        return "—"
    minutes, sec = divmod(int(seconds), 60)
    return f"{minutes:02d}:{sec:02d}"


def _short(value, limit):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit-1] + "…"


def dj_display(source, now=None):
    packet = getattr(source, "latest", None)
    if not packet or source.status != "connected":
        return None
    stamp, frame, cue, deck = packet[:4]
    age = (time.monotonic() if now is None else now) - stamp
    choice = frame.selection
    if not 0 <= age < 1.6 or choice.reason == "disconnected":
        return None
    active = packet[6] if len(packet) > 6 else ()
    overlap = T("叠歌中") + " · Deck " + " + ".join(map(str, active)) if len(active) > 1 else ""
    if choice.reason == "ambiguous" and overlap:
        return dict(dj_header=overlap, dj_title="", recognized_song_id=-1, recognized_rate=1.0)
    if (choice.action not in ("follow", "fade")
            or not deck or deck.get("id") != choice.deck_id or deck.get("loaded") is False):
        return None
    track = deck.get("track") or {}
    title = _short(track.get("title"), 48)
    artist = _short(track.get("artist"), 28)
    loop = deck.get("loop") or {}
    labels = [f"Deck {choice.deck_id}"]
    if overlap:
        labels.append(T("叠歌中"))
    if loop.get("on"):
        beats = loop.get("beats")
        labels.append(f"Loop {beats:g} " + T("拍") if numeric(beats) and beats > 0 else "Loop")
    pos = deck.get("pos") if (deck.get("valid") or {}).get("pos", True) else None
    if numeric(pos):
        labels.append(_clock(pos) + " / " + _clock(track.get("duration")))
    return dict(dj_action=choice.action, dj_bpm=frame.bpm, dj_loop=bool(loop.get("on")),
                dj_header=" · ".join(labels), dj_title=" — ".join(filter(None, [artist, title])),
                recognized_rate=1.0, recognized_song_id=cue[0] if cue else -1)


def song_line(snap, library, genres):
    dj = snap.get("dj_header")
    if not dj and (not snap.get("running") or snap.get("silent_sec", 0) >= 2):
        return ""
    meta = library.get(snap.get("recognized_song_id", -1)) or {}
    if dj:
        title = snap.get("dj_title") or _short(meta.get("title"), 48)
        return dj + ("\n" + title if title else "")
    if meta:
        title = meta.get("title") or ""
        extra = "·".join((meta.get("genres") or [])[:3]) or meta.get("artist") or ""
        return f"{T('曲目')}  {title}  {extra}".rstrip()
    return f"{T('曲目')}  {'·'.join(genres[:3])}" if genres else ""

