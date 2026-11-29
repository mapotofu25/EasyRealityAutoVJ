"""Human tap estimation and the optional performance beat clock (monotonic seconds)."""
from collections import deque
from dataclasses import dataclass
import math
from statistics import median

from tempo_octave import OctaveCorrection, bpm_range


MIN_BPM, MAX_BPM = 40.0, 300.0
MODES = ("auto", "manual", "hybrid")


def valid_bpm(value):
    if isinstance(value, bool):
        return 0.0
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isfinite(value) and MIN_BPM-1e-7 <= value <= MAX_BPM+1e-7:
        return max(MIN_BPM, min(MAX_BPM, value))
    return 0.0


@dataclass(frozen=True)
class TapResult:
    count: int
    bpm: float
    first: float
    at: float


class TapEstimator:
    def __init__(self):
        self.times = deque(maxlen=9)
        self.first = 0.0
        self.count = 0

    def reset(self):
        self.times.clear()
        self.count = 0

    def tap(self, at):
        if not math.isfinite(at):
            raise ValueError("Tap timestamp must be finite monotonic seconds")
        if self.times:
            gap = at - self.times[-1]
            # A held key, switch bounce or out-of-order MIDI event is not another beat.
            if gap < 60 / MAX_BPM * .65:
                return None
            intervals = [b-a for a, b in zip(self.times, list(self.times)[1:])]
            expected = median(intervals) if intervals else 60/MIN_BPM
            if gap > max(2.0, expected * 2.5):
                self.reset()
            elif intervals and not .65 * expected <= gap <= 1.45 * expected:
                # A missed beat or a deliberate new tempo starts a fresh estimate.
                self.reset()
        if not self.times:
            self.first = at
        self.times.append(at)
        self.count += 1
        bpm = 0.0
        if len(self.times) >= 4:
            intervals = [b-a for a, b in zip(self.times, list(self.times)[1:])]
            center = median(intervals)
            good = [v for v in intervals if abs(v-center) <= center * .2]
            if len(good) >= 3:
                bpm = valid_bpm(60 / (sum(good) / len(good)))
        return TapResult(self.count, bpm, self.first, at)


@dataclass(frozen=True)
class TempoRequest:
    mode: str = "auto"
    bpm: float = 120.0
    tap: TapResult | None = None
    sync_at: float = 0.0
    octave_enabled: bool = False
    octave_low: float = 100.0
    octave_high: float = 180.0


class PerformanceTempo:
    """Render-thread clock; GUI hands over only the latest immutable request.

    Manual tempo never changes recognition position, library BPM or playback rate.
    Hybrid retains the tapped/automatic ratio and accepts small sustained changes.
    """
    def __init__(self):
        self.request = None
        self.mode = "auto"
        self.bpm = 0.0
        self.active = False
        self.at = None
        self.pos = 0.0
        self.origin = 0.0
        self.sequence = None
        self.auto_reference = 0.0
        self.correction = False
        self.observations = deque(maxlen=3)
        self.last_observation = -math.inf
        self.song = None
        self.epoch = None
        self.octave = OctaveCorrection()
        self.source = None
        self.raw_bpm = 0.0
        self.align_width = 4.0

    @staticmethod
    def automatic_bpm(snap):
        if snap.get("silent_sec", 0) >= 2:
            return 0.0
        live = valid_bpm(snap.get("bpm"))
        if live and snap.get("beat_active"):
            return live
        lib = valid_bpm(snap.get("lib_bpm"))
        rate = snap.get("recognized_rate", 1.0)
        if lib and not isinstance(rate, bool) and isinstance(rate, (int, float)):
            return valid_bpm(lib * rate)
        return 0.0

    def update(self, snap, request, now, previous_pos=0.0, previous_origin=0.0,
               align_width=4.0):
        dt = max(0.0, now-self.at) if self.at is not None else 0.0
        if self.active:
            self.pos += dt * self.bpm / 60
        self.at = now
        rephase = False
        changed = request is not self.request
        if changed:
            old_mode = self.mode
            self.request = request
            self.mode = request.mode if request.mode in MODES else "auto"
            if old_mode != self.mode:
                self.correction = False
                self.auto_reference = 0.0
                self.observations.clear()
                if not self.active:
                    self.pos = previous_pos
            if self.mode == "manual":
                self.bpm = valid_bpm(request.bpm) or 120.0
            tap = request.tap
            if tap and tap.bpm and self.mode != "auto":
                self.bpm = tap.bpm
                self.correction = True
                self.auto_reference = 0.0
                self.observations.clear()
                if self.sequence != tap.first:
                    self.sequence = tap.first
                    self.origin = self.pos - (tap.count-1) - max(0, now-tap.at)*self.bpm/60
                    rephase = True
                # Taps after confirmation adjust the closest beat, not the bar origin.
                desired = self.origin + tap.count-1 + max(0, now-tap.at)*self.bpm/60
                self.pos += max(-.15, min(.15, desired-self.pos))
            if request.sync_at and request.sync_at != getattr(self, "_sync_seen", 0):
                self._sync_seen = request.sync_at
                self.origin = self.pos-max(0, now-request.sync_at)*self.bpm/60
                rephase = True
        sid = snap.get("recognized_song_id", -1)
        epoch = snap.get("analysis_epoch")
        new_song = self.song not in (None, -1) and sid not in (None, -1, self.song)
        if self.mode == "hybrid" and self.correction:
            new_tap = changed and request.tap is not None and request.tap.bpm > 0
            if not new_tap and (new_song or (self.epoch is not None and epoch is not None and epoch != self.epoch)):
                self.correction = False
                self.auto_reference = 0.0
                self.observations.clear()
        if sid not in (None, -1):
            self.song = sid
        new_epoch = self.epoch is not None and epoch is not None and epoch != self.epoch
        self.epoch = epoch
        active = self.mode == "manual" or (self.mode == "hybrid" and self.correction)
        if active and self.mode == "hybrid":
            candidate = self.automatic_bpm(snap)
            if candidate and now-self.last_observation >= .25:
                self.last_observation = now
                reference = self.auto_reference or self.bpm
                candidate = min((candidate/2, candidate, candidate*2), key=lambda v: abs(v-reference))
                if not self.auto_reference or abs(candidate-reference) <= reference*.08:
                    self.observations.append(candidate)
                    if len(self.observations) == 3 and max(self.observations)-min(self.observations) <= reference*.025:
                        measured = median(self.observations)
                        if self.auto_reference:
                            target = self.bpm * measured/self.auto_reference
                            self.bpm = valid_bpm(target) or self.bpm
                        self.auto_reference = measured
                else:
                    self.observations.clear()
        manual = active
        self.raw_bpm = self.automatic_bpm(snap)
        if not manual and request.octave_enabled:
            if new_song or new_epoch or snap.get("silent_sec", 0) >= 2:
                self.octave.reset()
            if self.raw_bpm:
                low, high = bpm_range(request.octave_low, request.octave_high)
                self.bpm = self.octave.update(self.raw_bpm, low, high, now)
                active = True
            elif self.source == "octave" and snap.get("silent_sec", 0) < 2:
                active = True  # Preserve the clock through short estimate gaps.
        else:
            self.octave.reset()
        source = "manual" if manual else "octave" if active else None
        if source == "octave" and self.source != "octave":
            if not self.active:
                self.pos = previous_pos
            self.origin = previous_origin
            self.align_width = align_width
        if manual and not self.active:
            self.origin = self.origin if rephase else self.pos
            rephase = True
        self.active = active
        self.source = source
        if not active:
            return snap, False
        result = dict(snap, tempo_active=True, tempo_bpm=self.bpm,
                      tempo_source=source, tempo_align_width=self.align_width,
                      tempo_pos=self.pos, tempo_origin=self.origin,
                      bpm=self.bpm, bpm_display=self.bpm, beat_active=True,
                      beat_count=math.floor(self.pos), beat_phase=self.pos % 1)
        return result, rephase

    def status(self):
        return {"mode": self.mode, "active": self.active, "bpm": self.bpm if self.active else 0.0,
                "source": self.source, "raw_bpm": self.raw_bpm,
                "octave_factor": self.octave.factor, "octave_pending": self.octave.pending is not None}
