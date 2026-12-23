"""Select presentation frames without slowing the source timeline."""


class FrameSampler:
    def __init__(self):
        self.reset()

    def reset(self):
        self._mode = None
        self._phase = 0.0

    def present(self, fps, cap, speed=1.0):
        mode = (fps, cap)  # Speed adjusts the step without restarting the sampling cycle.
        step = min(1.0, cap / (fps * speed)) if cap > 0 else 1.0
        if mode != self._mode:
            self._mode = mode
            self._phase = 0.0
            return True  # New limit, seek or resume: publish immediately.
        self._phase += step
        if self._phase >= 1.0 - 1e-9:
            self._phase -= 1.0
            return True
        return False
