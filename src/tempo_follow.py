"""Bounded short-window evidence for gradual tempo and recognized-rate changes."""
from collections import deque
import math

import numpy as np

from tempo import BPM_MIN, BPM_MAX, kick_bpm, fast_grid_bpm


class TempoFollower:
    """Follow nearby, repeatedly measured kicks without changing tempo family."""

    def __init__(self):
        self._samples = deque(maxlen=3)
        self.bpm = 0.0
        self.updated_at = -math.inf
        self.source = ""
        self._observation_seen = 0.0
        # Brief fills/breaks retain the last confirmed speed; actual stops reset it.
        self._max_age = 12.0

    def update(self, envelope, dt, reference, now, observation=(0.0, 0.0)):
        if not (math.isfinite(reference) and BPM_MIN <= reference <= BPM_MAX):
            self.__init__()
            return 0.0
        # Several seconds average the 21/30ms capture-block quantization.
        window = 6.0
        e = np.asarray(envelope)[-round(window / dt):]
        candidate = kick_bpm(e, dt, min_peaks=6)
        # A pulse fit must include a recent kick, rather than leftover old audio.
        tail = max(1, round(1.5 * 60 / reference / dt))
        recent = e[-tail:]
        source, sample_at, needed = "pulse", now, 3
        if (candidate <= 0 or abs(candidate-reference) > max(3.0, reference*.04)
                or recent.size == 0 or recent.max() < e.max()*.1):
            candidate, sample_at = observation
            source, needed = "grid", 2
            if not (0 < now-sample_at <= 3 and candidate > 0
                    and abs(candidate-reference) <= max(3.0, reference*.04)):
                self._samples.clear()
                return 0.0
            if sample_at <= self._observation_seen:
                return 0.0
            self._observation_seen = sample_at
        if self._samples and not 0 < sample_at-self._samples[-1][0] <= 3:
            self._samples.clear()
        if self._samples and abs(candidate - self._samples[-1][1]) > max(1.5, reference * .01):
            self._samples.clear()
        self._samples.append((sample_at, candidate))
        if len(self._samples) < needed:
            return 0.0
        # Stable block-quantization noise must not replace a better long-window lock.
        if not self.active(now):
            threshold = 1.5 if source == "grid" else .6
            deltas = [value-reference for _, value in self._samples]
            if not (min(deltas) >= threshold or max(deltas) <= -threshold):
                return 0.0
        if source == "pulse" and max(v for _, v in self._samples)-min(v for _, v in self._samples) < .35:
            full = kick_bpm(envelope, dt)
            if full > 0 and abs(full-candidate) < max(.5, reference*.005):
                candidate = full
        self.bpm = candidate if not self.active(now) else .35 * self.bpm + .65 * candidate
        self.updated_at = now
        self.source = source
        return self.bpm

    def active(self, now):
        return self.bpm > 0 and 0 <= now - self.updated_at <= self._max_age


def grid_tempo(features, reference):
    """Confirm a nearby grid using beat/offbeat contrast, in the worker only."""
    if not BPM_MIN <= reference <= BPM_MAX:
        return 0.0
    env, dt = features['Elow'], features['dt']
    radius = max(3.0, reference*.04)
    direct = kick_bpm(env, dt)
    if direct and abs(direct-reference) <= radius:
        return direct
    import beatgrid as BG
    if np.max(env)-np.median(env) <= 1e-12:
        return 0.0
    onset = BG.onset_env(features, 'mix')
    lo, hi = max(BPM_MIN, reference-radius), min(BPM_MAX, reference+radius)
    peaks = BG.scan_bpm(features, onset, lo=lo, hi=hi, coarse=.5, topk=1)
    if not peaks or peaks[0][1] < 4:
        return 0.0
    candidate = peaks[0][0]
    if candidate-lo < .3 or hi-candidate < .3:
        return 0.0
    # Contrast validates the family; concentration supplies the precise BPM.
    good = fast_grid_bpm(BG.onset_env(features, 'low'), dt, [candidate], radius=.25,
                         min_bpm=BPM_MIN, min_beats=8)
    return candidate if good else 0.0


def recent_rate(points):
    """Use a shorter offset slope only when recognition positions are very clean.

    Times and offsets are seconds in wall-clock and original-song coordinates.
    Quantized/noisy recognition retains the existing long-baseline estimator.
    """
    if not points:
        return None
    end = points[-1][0]
    a = np.asarray([p for p in points if end - p[0] <= 4.0], dtype=float)
    if len(a) < 7 or a[-1, 0] - a[0, 0] < 3.0 or not np.isfinite(a).all():
        return None
    t, off = a[:, 0] - a[:, 0].mean(), a[:, 1] - a[:, 1].mean()
    variance = float(np.dot(t, t))
    if variance <= 0:
        return None
    rate = float(np.dot(t, off) / variance)
    if not .6 <= rate <= 1.6 or np.max(np.abs(off - rate * t)) > .035:
        return None
    return rate


def retime_beat(last_beat, now, old_bpm, new_bpm):
    """Change future beat duration without jumping the current fractional beat."""
    if last_beat > 0 and old_bpm > 0 and new_bpm > 0:
        return now - (now - last_beat) * old_bpm / new_bpm
    return last_beat
