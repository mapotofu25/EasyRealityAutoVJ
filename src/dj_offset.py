"""Compare independent fingerprint observations with the unadjusted deck timeline."""
from statistics import median

from dj_receiver import numeric


class OffsetMeasurement:
    """One measurement session. A GUI poll is not a new fingerprint observation."""
    count = 5

    def __init__(self):
        self.key = None
        self.samples = []
        self.reading = None
        self.rate = None

    def observe(self, packet, audio, *, now, perf):
        """Both clocks are sampled by the caller. Return (status, suggested ms)."""
        self.reading = None
        if not packet or not 0 <= now - packet[0] <= .35:
            return "dj", None
        stamp, frame, _, deck, _, matches = packet[:6]
        stamp = deck.get("pos_stamp", stamp)
        if not numeric(stamp) or not 0 <= now - stamp <= .35:
            return "dj", None
        flags = deck.get("valid") or {}
        pos = deck.get("pos")
        if (frame.selection.action != "follow" or frame.route is None
                or not deck.get("playing") or not flags.get("playing", True)
                or not flags.get("pos", True) or not numeric(pos)
                or (deck.get("loop") or {}).get("on")):
            return "dj", None
        t, off, r = (audio.get("recognized_" + k) for k in ("t", "offset", "rate"))
        if (not audio.get("running") or audio.get("dj_active")
                or not all(numeric(v) for v in (t, off, r))
                or not 0 < t <= perf or perf - t > 1 or off < 0
                or (audio.get("recognized_votes") or 0) < 8
                or audio.get("silent_sec", 0) >= 1 or audio.get("level", 0) <= .001):
            return "audio", None
        entry = matches.get(frame.selection.deck_id)
        if (not entry or entry[1].cue_position(pos) is None
                or entry[1].song_id != audio.get("recognized_song_id")
                or off >= entry[1].duration_s):
            return "version", None
        rate = deck.get("rate")
        if not numeric(rate) or rate <= 0:
            bpm, base = deck.get("bpm"), deck.get("base_bpm")
            rate = bpm/base if numeric(bpm) and numeric(base) and base > 0 else 1.
        self.reading = off, pos, r, rate
        if not .25 <= rate <= 4 or r <= 0 or abs(rate-r) > .15:
            return "speed", None
        key = frame.route, deck.get("id"), entry[1].song_id
        if key != self.key:
            self.key = key
            self.samples.clear()
        if self.rate is not None and abs(self.rate-rate) > .003:
            self.samples.clear()
        self.rate = rate
        # The recognizer publishes the end of its fingerprint window using its
        # estimated rate. Keep its independent start, project with the DJ clock.
        window = audio.get("recognized_window", 0)
        if numeric(window) and 0 < window <= 15:
            off += window * (rate-r)
        audio_now = off + (perf-t)*rate
        deck_now = pos + (now-stamp)*rate
        self.reading = audio_now, deck_now, r, rate
        if self.samples:
            prev_t, prev_stamp, prev_off, prev_pos, _ = self.samples[-1]
            if t == prev_t or stamp == prev_stamp:
                return "sampling", None
            if (not 0 < t-prev_t <= 1.5 or not 0 < stamp-prev_stamp <= 1.5
                    or abs(pos-prev_pos-(stamp-prev_stamp)*rate) > .15):
                self.samples.clear()
                return "unstable", None
        # Positive offset advances DJ; never reuse frame.position_s, already adjusted.
        delta = (audio_now - deck_now) * 1000 / rate
        self.samples.append((t, stamp, off, pos, delta))
        self.samples = self.samples[-(self.count+2):]
        if len(self.samples) < self.count:
            return "sampling", None
        center = median(s[-1] for s in self.samples)
        good = [s for s in self.samples if abs(s[-1]-center) <= 50]
        if len(good) < self.count or good[-1] != self.samples[-1]:
            return "unstable", None
        # An offset can correct a fixed latency, not a steadily drifting playhead.
        span = good[-1][0] - good[0][0]
        if abs(good[-1][-1] - good[0][-1]) > max(50, 20*span):
            return "speed", None
        ms = round(median(s[-1] for s in good))
        return ("ok", ms) if abs(ms) <= 2000 else ("range", None)
