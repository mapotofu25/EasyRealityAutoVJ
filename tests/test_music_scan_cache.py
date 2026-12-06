"""Music scan completion must invalidate the waveform panel cache.

The panel caches a miss as ``False``; a scan can create the ``.wj`` file after
that miss.  If the finished refresh runs before the cache is cleared, the
waveform stays blank until a full app restart.
"""
from types import SimpleNamespace

from music_workflows import MusicWorkflowController


class _Bar:
    def __init__(self):
        self.hidden = False

    def hide(self):
        self.hidden = True


class _Panel:
    def __init__(self):
        self.invalidated = 0

    def invalidate_wave_cache(self):
        self.invalidated += 1


def test_scan_done_invalidates_wave_cache_before_refresh():
    panel = _Panel()
    bar = _Bar()
    win = SimpleNamespace(_scan_pending=True, music_bar=bar, music_panel=panel)
    MusicWorkflowController(win)._on_music_scan_done()
    assert bar.hidden is True
    assert win._scan_pending is False
    assert panel.invalidated == 1
