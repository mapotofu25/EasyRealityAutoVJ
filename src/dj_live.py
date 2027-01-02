"""DJ input worker and immutable-to-consumers snapshots for the AVJ clock."""
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
import uuid

from dj_follow import DeckFrame, FollowSession
from dj_identity import (TrackIdentity, VersionMatch, contradicts, flac_audio_id,
                         resolve_version)
from dj_receiver import Receiver, numeric
from dj_selection import DeckState
from song_identity import local_song_id

LOG = logging.getLogger(__name__)


def offset_seconds(settings):
    value = settings.get("offset_ms", 0)
    if not settings.get("offset_enabled", True) or not numeric(value):
        return 0.0
    return max(-2000, min(2000, value)) / 1000


def positive(n):
    return n if numeric(n) and n > 0 else None


def track_info(track, path=""):
    def text(key):
        value = track.get(key)
        return value.strip()[:512] if isinstance(value, str) else ""
    return TrackIdentity(text("title"), text("artist"), positive(track.get("duration")),
                         text("file_md5"), text("fp_id"), str(path or ""))


def association_key(app, track):
    """Never persist a path, title or a binding based on a title alone."""
    path = track.get("path")
    length = positive(track.get("duration"))
    if not isinstance(path, str) or not path or not length:
        return None
    data = [app, path, track.get("artist"), track.get("title"), round(length, 1)]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def catalog(cfg):
    from app_paths import runtime_root
    import imported_lib
    result, covers = {}, {}
    for path, meta in list((cfg.get("music_meta") or {}).items()):
        if not isinstance(meta, dict):
            continue
        sid = local_song_id(path, meta)
        grid = meta.get("grid") or {}
        duration = grid.get("dur") or meta.get("duration") or meta.get("dur")
        if sid is None:
            continue
        result[sid] = track_info(dict(meta, duration=duration, file_md5=meta.get("file_md5") or meta.get("md5"),
                                      title=meta.get("title") or Path(path).stem), path=str(path))
        covers[sid] = path
    for signature, rec in (cfg.get("cue", {}).get("fp_songs") or {}).items():
        if isinstance(rec, dict) and type(rec.get("song_id")) is int:
            result.setdefault(rec["song_id"], track_info(dict(rec, fp_id=signature,
                                duration=rec.get("duration_sec") or rec.get("duration"))))
    for row in imported_lib.display_rows(str(runtime_root())):
        sid = row["sid"]
        result.setdefault(sid, track_info(dict(row, duration=row.get("dur"))))
        if row.get("cover"):
            covers[sid] = row["cover"]
    return result, covers


def catalog_signature(cfg):
    """Cheap change detector: newly scanned/imported songs refresh without restart."""
    items = []
    for path, meta in (cfg.get("music_meta") or {}).items():
        if not isinstance(meta, dict):
            continue
        grid = meta.get("grid") or {}
        items.append((str(path), meta.get("song_id"), meta.get("file_md5"),
                      meta.get("fp_id"), grid.get("dur") if isinstance(grid, dict) else None,
                      meta.get("title"), meta.get("artist")))
    extra = [tuple(str(x) for x in (cfg.get("music_library") or ()))]
    try:
        from app_paths import runtime_root
        import imported_lib
        stat = os.stat(imported_lib.meta_db_path(str(runtime_root())))
        extra.append((stat.st_mtime_ns, stat.st_size))
    except Exception:
        extra.append(None)
    try:
        fp_songs = ((cfg.get("cue") or {}).get("fp_songs") or {})
        extra.append(tuple(sorted((str(k), v.get("song_id")) for k, v in fp_songs.items()
                                  if isinstance(v, dict))))
    except Exception:
        extra.append(None)
    return (tuple(items), tuple(extra))


def binding_digest(item):
    return hashlib.sha256(repr(item).encode()).hexdigest()


def _number(deck, key):
    val = deck.get(key)
    return val if numeric(val) else None


_EPS = 0.01


def normalize(rows, mixer, offset_s, sides=None):
    """Only measured signals take priority. Unassigned crossfader sides are unknown."""
    result = {}
    weights = {}
    for d in rows:
        num = d["id"]
        flags = d.get("valid") or {}
        playing = d.get("playing") if flags.get("playing", True) else None
        fader = _number(d, "fader") if flags.get("fader", True) else None
        audible = d.get("audible") if flags.get("audible", False) else None
        if fader is not None and fader <= 0.01:
            audible = False
        elif audible is None and fader is not None:
            audible = fader > 0.01
        trim = _number(d, "trim")
        gain = min(2.0, max(0.0, 2 * trim)) if trim is not None else 1.0
        xf = (mixer or {}).get("crossfader")
        side = d.get("xf_side") or (sides or {}).get(str(num))
        if numeric(xf) and side in ("left", "right"):
            gain *= xf if side == "right" else 1.0 - xf
        eq = d.get("eq")
        if isinstance(eq, dict):
            values = [_number(eq, k) for k in ("low", "mid", "high")]
            if all(v is not None for v in values):
                gain *= max(0.0, 1 + sum(values) / 3)
        if playing is True and audible is True and (fader is None or fader > _EPS):
            # ProDJ Link reports on-air state but not a channel fader; use a
            # neutral weight instead of dropping the only measured live signal.
            weights[num] = max(0.0, (fader if fader is not None else 1.0) * gain)
        paused = playing is False and d.get("loaded") is True and flags.get("playing", False)
        state = DeckState(playing, audible, paused=paused)
        pos = _number(d, "pos") if flags.get("pos", True) else None
        bpm = positive(d.get("bpm"))
        base = positive(d.get("base_bpm"))
        rate = positive(d.get("rate")) or (bpm / base if bpm and base else 1.0)
        if pos is not None:
            pos = max(0.0, pos + offset_s * rate)
        result[num] = DeckFrame(state, d.get("revision") or None, pos, bpm or (base * rate if base else None),
                                _number(d, "filter") if flags.get("filter", True) else None)
    total = sum(weights.values())
    for num, weight in weights.items():
        old = result[num]
        result[num] = DeckFrame(DeckState(True, True, weight / total if total else 0),
                                old.revision, old.position_s, old.bpm, old.filter_position)
    return result


class LiveInput:
    """A single writer publishes complete frames. UI and renderer never wait for I/O."""
    def __init__(self, settings, cfg):
        self.settings = dict(settings)
        self.cfg = cfg
        self.stop_event = threading.Event()
        self.thread = None
        self.locked = None
        self.error = ""
        self.latest = None
        self.session = None
        self.session_bindings = {}
        self.library, self.covers = {}, {}
        self.lookup = {}
        self.heard = {}             # path -> song ids found by sound, None while listening
        self.refresh = True
        self.relook = False
        self._catalog_sig = None
        self._catalog_check = 0.0
        self.status = "starting"
        self.images = {}
        self.parts = {}

    def _receive_art(self, kind, msg, now):
        num = msg["deck"]
        item = self.parts.setdefault(num, {})
        if not msg["index"]:
            item.clear()
        item[msg["index"]] = msg["data"]
        if len(item) == msg["count"]:
            raw = base64.b64decode("".join(item[i] for i in range(len(item))))
            self.images[num] = (msg["revision"], raw)

    def _local_cover(self, sid):
        path = self.covers.get(sid)
        if path:
            try:
                from dj.artwork import thumbnail, _local_audio
                if Path(path).suffix.lower() == ".jpg":
                    with open(path, "rb") as image:
                        raw = image.read(256 * 1024)
                    return raw
                local = _local_audio(path)
                if local:
                    return base64.b64decode(thumbnail(local))
            except (OSError, ValueError, RuntimeError):
                LOG.debug("Local DJ thumbnail unavailable")
        return None

    def start(self, previous=None):
        self.thread = threading.Thread(target=self._run, args=(previous,), name="DJ input", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.latest = None

    def _run(self, previous=None):
        # Allow the prior socket owner to finish off the UI thread.
        if previous is not None:
            previous.join(timeout=3)
        if self.stop_event.is_set():
            return
        adapter = artwork = None
        try:
            mode = self.settings["mode"]
            if mode == "lan":
                adapter = provider = Receiver(self.settings["port"], self.settings.get("address", ""))
            else:
                from dj.hub import DjHub
                from dj.adapters.virtualdj import VirtualDjAdapter
                from dj.adapters.djay import DjayAdapter
                from dj.adapters.prodjlink import ProDjLinkAdapter
                provider = DjHub(uuid.uuid4().hex, mode)
                if mode == "virtualdj":
                    adapter = VirtualDjAdapter(provider, osc_port=self.settings["port"],
                                               http_port=self.settings.get("http", 80),
                                               listen_port=self.settings.get("back", 40101), start_http=True)
                elif mode == "prodjlink":
                    adapter = ProDjLinkAdapter(provider)
                else:
                    adapter = DjayAdapter(provider, listen_port=self.settings["port"])
            adapter.start()
            if mode == "virtualdj":
                from dj.artwork import CoverSender
                artwork = CoverSender()
            self.status = "waiting"
            while not self.stop_event.is_set():
                now_cat = time.monotonic()
                check_cat = (now_cat - self._catalog_check >= 0.5)
                if check_cat:
                    self._catalog_check = now_cat
                if self.refresh or check_cat:
                    try:
                        sig = catalog_signature(self.cfg)
                    except Exception:
                        sig = self._catalog_sig
                    if self.refresh or sig != self._catalog_sig:
                        self.refresh = False
                        self._catalog_sig = sig
                        self.library, self.covers = catalog(self.cfg)
                        self.lookup.clear()
                        self.heard = {}
                        self.images.clear()
                try:
                    raw = provider.snapshot()
                    now = time.monotonic()
                    if mode == "prodjlink":
                        raw["source"]["connected"] = bool(adapter.status().get("connected"))
                        adapter.decorate(raw)
                    elif mode != "lan":
                        channels = adapter.status()
                        raw["source"]["connected"] = any((channels.get(c) or {}).get("ok")
                                                         for c in ("osc", "http"))
                    if artwork:
                        artwork.tick(raw, now, self._receive_art)
                        for deck in raw["decks"]:
                            digest = artwork.content_id(deck)
                            if digest:
                                deck["track"]["file_md5"] = digest
                    self.consume(raw, now)
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    self.latest = None
                    self.status = "invalid"
                self.stop_event.wait(1 / 40)
        except Exception as exc:
            self.error = type(exc).__name__
            self.status = "error"
            LOG.warning("DJ input stopped: %s", self.error)
        finally:
            self.latest = None
            if artwork:
                artwork.stop()
            if adapter:
                try:
                    adapter.stop()
                except Exception as exc:
                    LOG.warning("DJ shutdown: %s", type(exc).__name__)

    def _match(self, d, key):
        track = d.get("track") or {}
        identity = track_info(track, track.get("path") or "")
        memory_key = association_key(self.settings["mode"], track)
        manual = self.session_bindings.get(key)
        saved = (self.cfg.get("dj_links") or {}).get(memory_key) if memory_key else None
        if manual is None and saved and saved.get("sid") in self.library:
            if binding_digest(self.library[saved["sid"]]) == saved.get("digest"):
                manual = saved["sid"]
        if manual in self.library:
            item = self.library[manual]
            if (identity.duration_s and item.duration_s
                    and abs(identity.duration_s - item.duration_s) <= 1.0):
                if not contradicts(identity, item):
                    return VersionMatch("exact", manual, min(identity.duration_s, item.duration_s))
            return VersionMatch("conflict")
        # The remote path never reaches file I/O. Only the local catalog provides cover paths.
        version = resolve_version(identity, self.library)
        if version.status in ("exact", "ambiguous") or self.settings["mode"] == "lan":
            return version
        return self._same_audio(identity) or self._same_sound(identity) or version

    def _same_audio(self, identity):
        """The same recording in another file, whatever its tags say."""
        from dj.artwork import _local_audio

        def audio_id(path):
            try:
                local = _local_audio(path) if path.lower().endswith(".flac") else None
                return flac_audio_id(local) if local else b""
            except (OSError, ValueError):
                return b""
        current = audio_id(identity.path) if identity.duration_s else b""
        if not current:
            return None
        hits = [sid for sid, item in self.library.items()
                if item.duration_s and abs(item.duration_s - identity.duration_s) <= 1.0
                and audio_id(item.path) == current]
        if len(hits) != 1:
            return VersionMatch("ambiguous") if hits else None
        return VersionMatch("exact", hits[0],
                            min(identity.duration_s, self.library[hits[0]].duration_s))

    def _same_sound(self, identity):
        """Fingerprints cover every format. They take about a second, so listen aside
        and let the deck be matched again when the answer is in."""
        path, length = identity.path, identity.duration_s
        wanted = {sid for sid, item in self.library.items() if length and item.duration_s
                  and abs(item.duration_s - length) <= 1.0}
        if not path or not wanted:
            return None
        if path not in self.heard:
            self.heard[path] = None
            threading.Thread(target=self._listen, args=(path, wanted, self.heard),
                             name="DJ recording", daemon=True).start()
        hits = [sid for sid in self.heard[path] or () if sid in wanted]
        if len(hits) != 1:
            return VersionMatch("ambiguous") if hits else None
        return VersionMatch("exact", hits[0], min(length, self.library[hits[0]].duration_s))

    def _listen(self, path, wanted, heard):
        from app_paths import runtime_root, storage_join
        from dj.artwork import _local_audio
        from dj_recording import same_recording
        found = []
        try:
            local = _local_audio(path)
            if local:
                found = same_recording(local, wanted,
                                       storage_join(runtime_root(), "fingerprints.db"))
        except Exception:
            LOG.warning("DJ track could not be compared by sound", exc_info=True)
        heard[path] = found
        if found and heard is self.heard:
            self.relook = True

    def consume(self, raw, now):
        if self.relook:
            self.relook = False
            self.lookup.clear()
        session = raw.get("session")
        if session != self.session or not hasattr(self, "follow"):
            self.session = session
            self.follow = FollowSession()
            self.session_bindings.clear()
            self.missing_since = None
            self.lookup.clear()
            self.images.clear()
        source = raw.get("source") or {}
        rows = raw.get("decks") or []
        connected = bool(source.get("connected") and rows)
        self.status = "connected" if connected else "waiting"
        frames = normalize(rows, raw.get("mixer"), offset_seconds(self.settings),
                           self.settings.get("xf_sides"))
        decision = self.follow.update(frames, now, connected=connected, locked_deck=self.locked)
        if decision.selection.reason == "incomplete":
            if self.missing_since is None:
                self.missing_since = now
            elif now - self.missing_since >= 1.0:
                self.follow = FollowSession()
                decision = self.follow.update(frames, now, connected=connected, locked_deck=self.locked)
                self.missing_since = None
        else:
            self.missing_since = None
        matches = {}
        for d in rows:
            num = d["id"]
            tr = d.get("track") or {}
            key = (session, num, d.get("revision"), track_info(tr), tr.get("path"))
            if self.lookup.get(num, (None,))[0] != key:
                version = self._match(d, key)
                self.lookup[num] = key, version
                if version.song_id is not None and not d.get("art"):
                    cover = self._local_cover(version.song_id)
                    if cover:
                        self.images[num] = (d.get("revision"), cover)
            revision, cover = self.images.get(num, (-1, None))
            if revision == d.get("revision") and cover and not d.get("art"):
                d["art"] = cover
            matches[num] = self.lookup[num]
        target = decision.selection.deck_id
        match = matches[target][1] if target in matches else VersionMatch("unknown")
        cue = decision.cue(decision.route, match)
        current = next((d for d in rows if d["id"] == target), {})
        if self.stop_event.is_set():
            return
        live_decks = tuple(n for n, frame in frames.items() if frame.state.live is True)
        self.latest = (now, decision, cue, current, tuple(rows), matches, live_decks)
