"""Detect a playback start without treating normal gaps between kicks as silence."""
import math


class PlaybackStart:
    def __init__(self):
        self.armed = True
        self.quiet_since = None
        self.last_t = None

    def update(self, now, rms, beat_interval=.5):
        if not math.isfinite(rms) or rms < 0:
            self.quiet_since = None
            return False
        if self.last_t is not None and not 0 <= now - self.last_t <= .25:
            self.quiet_since = None
        self.last_t = now
        if rms < 1e-4:
            if self.quiet_since is None:
                self.quiet_since = now
            if now - self.quiet_since >= max(.5, 2.5 * beat_interval):
                self.armed = True
            return False
        self.quiet_since = None
        if self.armed and rms >= 3e-4:
            self.armed = False
            return True
        return False
