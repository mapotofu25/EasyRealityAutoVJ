"""Conservative, causal section estimates for display; never control playback."""
from collections import deque
from dataclasses import dataclass
import math
from statistics import fmean


@dataclass(frozen=True, slots=True)
class SectionEstimate:
    label: str = "unknown"
    updated_at: float = 0.0  # time.perf_counter(), seconds


@dataclass(frozen=True, slots=True)
class _Features:
    at: float
    energy: float
    bass: float
    kicks: float
    impact: float
    bright: float


class LiveSectionEstimator:
    """Reuse capture features at <=4 Hz, keeping at most 20 seconds of history.

    No song identity, future samples, or global track normalization is required.
    shortcut: mixed Master audio is ambiguous; validate DJ sets before using
    these heuristic estimates for anything beyond a status indicator.
    """
    SAMPLE_SEC = 0.25
    GAP_SEC = 1.5
    HISTORY_SEC = 20.0
    CONFIRM_SEC = 2.5

    def __init__(self):
        self._history = deque(maxlen=81)
        self._candidate = self._confirmed = "unknown"
        self._candidate_since = 0.0
        self._last_sample_at = None
        self._last_input_at = None
        self._quiet_since = None
        self.estimate = SectionEstimate()

    def update(self, now, *, energy, bass_share, kick_rate, kick_impact,
               brightness, rms):
        values = (now, energy, bass_share, kick_rate, kick_impact, brightness, rms)
        if not all(math.isfinite(v) for v in values):
            self.__init__()
            return self.estimate
        if self._last_input_at is not None and (
                now < self._last_input_at or now - self._last_input_at > self.GAP_SEC):
            self.__init__()
        # Observe every capture block before the 4 Hz gate: sampling only the
        # gaps between kicks can otherwise erase context or invent silence.
        if self._last_input_at is not None and now - self._last_input_at > 2 * self.SAMPLE_SEC:
            self._quiet_since = None  # Missing input is not observed silence.
        self._last_input_at = now
        if rms >= 1e-4:
            self._quiet_since = None
        elif self._quiet_since is None:
            self._quiet_since = now
        if self._last_sample_at is not None and now - self._last_sample_at < self.SAMPLE_SEC:
            return self.estimate
        self._last_sample_at = now
        while self._history and now - self._history[0].at > self.HISTORY_SEC:
            self._history.popleft()
        self._history.append(_Features(now, max(0.0, min(1.0, energy)),
            max(0.0, min(1.0, bass_share)), max(0.0, kick_rate),
            max(0.0, kick_impact), max(0.0, min(1.0, brightness))))
        if self._quiet_since is not None and now - self._quiet_since >= 1.0:
            # Silence must not retain a preceding Drop or its transition history.
            self._history.clear()
            proposal = "silent"
        elif not self._history or now - self._history[0].at < 5.0:
            proposal = "unknown"
        else:
            proposal = self._classify(now)
        if proposal != self._candidate:
            self._candidate, self._candidate_since = proposal, now
        if proposal == "unknown":
            self._confirmed = "unknown"
        delay = 0.0 if proposal == "silent" else self.CONFIRM_SEC
        label = "unknown"
        if proposal != "unknown" and now - self._candidate_since >= delay:
            label = self._confirmed = proposal
        self.estimate = SectionEstimate(label, now)
        return self.estimate

    def _classify(self, now):
        recent = [f for f in self._history if f.at >= now - 1.0]
        reference = [f for f in self._history if now - 9.0 <= f.at <= now - 3.0]
        if not reference:
            return "unknown"

        def mean(frames, name):
            return fmean(getattr(f, name) for f in frames)

        energy, bass, kicks, impact, bright = (
            mean(recent, name) for name in ("energy", "bass", "kicks", "impact", "bright"))
        old_energy, old_bass, old_kicks, old_impact, old_bright = (
            mean(reference, name) for name in ("energy", "bass", "kicks", "impact", "bright"))
        gain = energy - old_energy
        drums = energy >= 0.55 and bass >= 0.25 and kicks >= 1.2
        entered_drop = (gain >= 0.16 and bass - old_bass >= 0.06
                        and (kicks - old_kicks >= 0.65 or impact > max(1e-6, old_impact) * 1.5))
        if drums and (entered_drop or self._confirmed == "drop" or self._candidate == "drop"):
            return "drop"

        reduced = energy < 0.42 and kicks < 0.9
        left_drums = old_energy >= 0.55 and old_kicks >= 1.2 and gain < -0.18
        if reduced and (left_drums or self._confirmed == "breakdown"):
            return "breakdown"

        # A fader move alone changes energy, not these gain-independent features.
        rising_texture = bright - old_bright >= 0.035
        rising_drums = kicks - old_kicks >= 0.5 and impact > max(1e-6, old_impact) * 1.2
        if gain >= 0.10 and energy >= 0.18 and (rising_texture or rising_drums):
            return "build"

        stable = [f for f in self._history if f.at >= now - 4.0]
        # Beat counts can fluctuate even on a constant tone; texture must agree.
        if all(max(getattr(f, name) for f in stable) - min(getattr(f, name) for f in stable) < limit
               for name, limit in (("energy", 0.12), ("bass", 0.12), ("bright", 0.09))):
            return "steady"
        return "unknown"
