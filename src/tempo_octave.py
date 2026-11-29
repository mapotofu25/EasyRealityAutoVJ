"""Bounded half/double tempo selection, independent of audio and Qt."""
import math


DEFAULT_RANGE = (100.0, 180.0)


def bpm_range(low, high):
    try:
        if isinstance(low, bool) or isinstance(high, bool):
            return DEFAULT_RANGE
        low, high = float(low), float(high)
        if math.isfinite(low) and math.isfinite(high) and 40 <= low < high <= 300:
            return low, high
    except (TypeError, ValueError):
        pass  # Invalid persisted preferences use the documented initial range.
    return DEFAULT_RANGE


class OctaveCorrection:
    def __init__(self):
        self.reset()

    def reset(self):
        self.factor = 1.0
        self.bpm = 0.0
        self.pending = None
        self.samples = 0
        self.since = 0.0

    def update(self, raw, low, high, now):
        factor = (2.0 if raw < low and low <= raw*2 <= high else
                  .5 if raw > high and low <= raw/2 <= high else 1.0)
        target = raw * factor
        # Equivalent 70/140/280 observations are a clock-continuous handoff.
        equivalent = self.bpm and abs(target-self.bpm) <= self.bpm*.08
        if not self.bpm or factor == self.factor or equivalent:
            self.factor, self.bpm, self.pending = factor, target, None
        else:
            held = raw * self.factor
            # Small pitch movements at a range edge must not flip the octave.
            if 40 <= held <= 300 and low*.98 <= held <= high*1.02:
                self.pending = None
                self.bpm = held
            else:
                if self.pending != factor:
                    self.pending, self.since, self.samples = factor, now, 0
                self.samples += 1
                if now-self.since >= .75 and self.samples >= 3:
                    self.factor, self.bpm, self.pending = factor, target, None
                # Hold the last effective tempo while a different octave settles.
        return self.bpm
