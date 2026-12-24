"""Engine-side DJ timebase. The original audio state is never written."""
import time
from dj_receiver import numeric
from dj_live import offset_seconds


class Clock:
    def __init__(self, source):
        self.source = source
        self.silence = None
        if source.settings.get("dj_only"):
            from audio_engine import AudioState
            self.silence = AudioState()
        self.beats = None
        self.last = None
        self.route = None
        self.alpha = 1.0
        self.reported_beat = self.raw = None
        self.seen_t = 0
        self.backward_at = self.hold_until = float('-inf')
        self.owned = False
        self.anchor = None

    def merge(self, snap, now=None):
        source = self.source
        # AudioEngine.stop intentionally retains the last measurement for the UI.
        # Never feed that stale song, energy or spectrum into a data-only show.
        if self.silence is not None:
            snap.update(self.silence.snapshot())
        packet = source.latest
        now = time.monotonic() if now is None else now
        lv = snap.get("lv_db")
        try:
            audible = float(lv) > -60.0
        except (TypeError, ValueError):
            audible = snap.get("level", 0) > .001
        audio = bool(snap.get("running") and snap.get("silent_sec", 0) < 2 and
                     (audible or snap.get("beat_active")))
        recognized = audio and (snap.get("recognized_song_id") is not None and snap["recognized_song_id"] >= 0)
        disconnected = not packet or now - packet[0] > 1.6
        if not disconnected:
            stamp, frame, cue, deck = packet[:4]
            disconnected = frame.selection.reason == "disconnected"
            if recognized and frame.selection.reason in ("no_live_deck", "ambiguous"):
                return snap
        if (recognized and source.settings.get("audio_first")) or (disconnected and (recognized or not self.owned)):
            self.last = self.beats = self.route = self.raw = self.anchor = None
            self.reported_beat = None
            self.alpha, self.owned = 1.0, False
            return snap
        action = "hold" if disconnected else frame.selection.action
        if action == "follow":
            self.owned = True
        if not self.owned:
            return snap
        dt = max(0, now - self.last) if self.last is not None else 0
        self.last = now
        if action == "fade":
            self.alpha = max(0, self.alpha - dt / .45)
        elif action == "follow":
            self.alpha = min(1, self.alpha + dt / .45)
        snap.update(dj_active=True, dj_action=action, dj_gain=self.alpha, dj_has_audio=audio,
                    dj_route=None, dj_filter_position=None, dj_cue=None, silent_sec=0,
                    recognized_song_id=-1, recognized_offset=-1, recognized_votes=0,
                    recognized_rate=1.0, recognized_t=0, bpm_anchor=0, lib_bpm=0)
        if action != "follow":
            self.raw = self.anchor = self.reported_beat = None
            return snap
        if frame.route is not self.route:
            self.raw = self.anchor = None
            self.route = frame.route
            self.backward_at = self.hold_until = float('-inf')
            self.reported_beat = None
        snap.update(dj_route=frame.route, dj_filter_position=frame.filter_position)
        bpm = frame.bpm
        if bpm and 10 <= bpm <= 500:
            initial = self.beats is None
            if initial:
                self.beats = float(snap.get("beat_count", 0)) + float(snap.get("beat_phase", 0))
            prev = int(self.beats)
            measured = deck.get("beatpos")
            if numeric(measured) and measured != self.reported_beat:
                self.reported_beat = measured
                advance = offset_seconds(source.settings) + max(0, now - stamp)
                observed = measured + advance * bpm / 60
                # VirtualDJ positions before the grid origin are negative.
                if observed < 0:
                    observed %= 4
                if initial:
                    self.beats = observed
                else:
                    # A new track or loop may jump hundreds of beats. Preserve the
                    # scheduling timeline while aligning to the nearest matching bar.
                    predicted = self.beats + dt * bpm / 60
                    aligned = observed + 4 * round((predicted - observed) / 4)
                    self.beats = max(self.beats, aligned)
            else:
                self.beats += dt * bpm / 60
            beat = int(self.beats)
            snap.update(bpm=bpm, bpm_display=bpm, bpm_locked=True, beat_active=True,
                        is_beat=prev != beat, is_bar=prev != beat and beat % 4 == 0,
                        beat_phase=self.beats % 1, beat_count=beat, bar_count=beat // 4)
        if cue is None:
            return snap
        sid, raw = cue
        rate = deck.get("rate")
        if not numeric(rate) or not 0.25 <= rate <= 4:
            base = deck.get("base_bpm")
            rate = bpm / base if numeric(bpm) and numeric(base) and base > 0 and .25 <= bpm/base <= 4 else 1.
        loop = deck.get("loop") or {}
        if raw != self.raw:
            # A single reverse jump is a seek. Repeated reverse movement is
            # scratching, so suspend cue entry until forward play stabilizes.
            if self.raw is not None and raw < self.raw - .01 and not loop.get("on"):
                if stamp - self.backward_at < .25:
                    self.hold_until = stamp + .20
                self.backward_at = stamp
            self.raw, self.seen_t = raw, deck.get("pos_stamp", stamp)
        age = now - self.seen_t
        if age > 1.5 or now < self.hold_until:
            snap.update(dj_action="hold")
            return snap
        pos = raw + min(.35, max(0, age)) * rate
        # Repeated loop rounds keep the same cue event while its material runs.
        if loop.get("on"):
            if self.anchor is None:
                self.anchor = pos
            pos = self.anchor
        else:
            self.anchor = None
        snap.update(dj_cue=(sid, pos), dj_loop=self.anchor is not None, recognized_song_id=sid,
                    recognized_offset=pos, recognized_rate=rate, recognized_t=time.perf_counter(),
                    recognized_votes=100)
        return snap


def apply_position(engine, snap):
    """Bypass fingerprint smoothing for already confirmed DJ timeline positions."""
    if not snap.get("dj_active") or getattr(engine, "_cue_manual_clock", False):
        if getattr(engine, "_dj_bound", None) is not None:
            engine._dj_bound = None
            engine._cue_pos_song = -1
            engine._cue_pos_next_t = 0
            if getattr(engine, "_cue_pos_src", "") == "dj":
                engine.set_cue_position(None, "dj_end")
        return False
    if snap["dj_action"] != "follow":
        return True
    cue = snap["dj_cue"]
    if cue is None:
        engine._dj_bound = (None, -1)
        engine._cue_sid = engine._cue_pos_song = -1
        engine.set_cue_position(None, "dj")
        return True
    sid, position = cue
    layers = engine._cue_runtime_layers()
    key = (snap["dj_route"], sid, tuple(id(engine._cue_state(l).sheet) for l in layers))
    if key != getattr(engine, "_dj_bound", None):
        path = engine._cue_song_path(sid)
        query = engine._cue_track_query(path) if path else engine._cue_track_query_by_sid(sid)
        if query:
            engine._cue_auto_bind(path, dict(query, _dj_strict=True))
            engine._cue_reconcile_tracks(sid, layers)
        else:
            for layer in layers:
                engine._cue_unbind_track(layer=layer)
        engine._dj_bound = key
    engine._cue_sid = engine._cue_pos_song = sid
    engine._cue_pos_bl = 1.0
    engine.set_cue_position(position, "dj")
    return True

