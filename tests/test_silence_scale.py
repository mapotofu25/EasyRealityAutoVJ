import threading
from types import SimpleNamespace

from engine import AutoVJEngine
import engine as engine_module


def _silence_host():
    return SimpleNamespace(
        _silent_last_t=0.0, _silent_since=0.0, _loud_since=0.0,
        _silent_debounce_on=False, _silent_now_debounced=False)


def _run_silence(host, snap, times):
    for t in times:
        engine_module.time.perf_counter = lambda t=t: t
        AutoVJEngine._silent_hide_tick(host, snap)


def test_hide_silent_uses_dbfs_not_scaled_meter(monkeypatch):
    host = _silence_host()
    real = engine_module.time.perf_counter
    try:
        # Audible quiet music around -32 dBFS: level is dB-normalized to 0.
        _run_silence(host, {"silent_sec": 0.0, "lv_db": -32.0, "level": 0.0},
                     (10.0, 10.2, 10.4, 10.6, 10.8))
        assert host._silent_now_debounced is False

        # True silence crosses the threshold after the debounce.
        _run_silence(host, {"silent_sec": 0.0, "lv_db": -65.0, "level": 0.0},
                     (11.0, 11.2, 11.4, 11.6, 11.8))
        assert host._silent_now_debounced is True
    finally:
        engine_module.time.perf_counter = real


def test_hide_silent_keeps_legacy_level_fallback(monkeypatch):
    host = _silence_host()
    real = engine_module.time.perf_counter
    try:
        _run_silence(host, {"silent_sec": 0.0, "level": 0.02},
                     (10.0, 10.2, 10.4, 10.6, 10.8))
        assert host._silent_now_debounced is True
    finally:
        engine_module.time.perf_counter = real


def test_rebuild_initializes_manual_layers_only(monkeypatch, tmp_path):
    import media_manager

    class Item:
        def __init__(self, path):
            self.path = str(path)

    monkeypatch.setattr(media_manager, "MediaItem", Item)
    clip = str(tmp_path / "clip.png")
    layers = [
        {"name": "manual", "lid": "manual", "visible": True, "opacity": 1.0,
         "auto_mode": False, "is_cuesheet": False, "clips": [clip],
         "clip_xforms": [{}], "fixed": 0},
        {"name": "auto", "lid": "auto", "visible": True, "opacity": 1.0,
         "auto_mode": True, "is_cuesheet": False, "clips": [clip],
         "clip_xforms": [{}], "fixed": -1},
        {"name": "cue", "lid": "cue", "visible": True, "opacity": 1.0,
         "auto_mode": False, "is_cuesheet": True, "clips": [],
         "clip_xforms": [], "fixed": -1},
    ]
    host = SimpleNamespace(
        cfg={"layers": layers}, layers=[], library={},
        _tick_lock=threading.RLock(),
        _get_player=lambda lay, item: object())
    AutoVJEngine.rebuild_from_cfg(host)
    by_name = {lay.name: lay for lay in host.layers}
    assert by_name["manual"].player is not None and by_name["manual"].cur == 0
    assert by_name["auto"].player is None and by_name["auto"].cur == -1
    assert by_name["cue"].player is None and by_name["cue"].cur == -1
