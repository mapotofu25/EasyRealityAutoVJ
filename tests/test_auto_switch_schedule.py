"""Exercise the timer path, rather than directly asking for the next clip."""
from types import MethodType

import pytest

import engine
from engine import AutoVJEngine
from tags_def import DYNAMIC_MID
from test_auto_pool_variety import scene


def scheduler(monkeypatch, mode):
    host, layer, clips, players, clock = scene(monkeypatch, [DYNAMIC_MID] * 12)
    host.mode = mode
    host.switch_pos, host._next_due, host._due_off = 0., None, 0.
    host._grid_active_sid, host._grid_last_out = None, None
    host._grid_coord_delta, host._bar_off_user = 0., None
    host._out_cfg, host._sec_energy = None, None
    host._grid_state = lambda snap: None
    host._mode_for_screen = lambda screen: mode
    host._section_log = lambda message: None
    host.cfg["mode"] = {"sensitivity": 1}
    host.ALIGN_MIN_OFFSET = AutoVJEngine.ALIGN_MIN_OFFSET
    host._bt_log_t = clock[0]
    for name in ("_beat_pos", "_align_width", "_bar_off", "_current_interval",
                 "_section_beat_len", "_section_next_due",
                 "_next_switch_due", "_auto_switch_tick"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    return host, layer, clips, clock


@pytest.mark.parametrize("mode,interval", [("normal", 16), ("fast", 8)])
@pytest.mark.parametrize("bpm", [0, 128, 220])
def test_scheduler_keeps_switching_with_or_without_a_locked_live_tempo(monkeypatch, mode, interval, bpm):
    host, layer, clips, clock = scheduler(monkeypatch, mode)
    origin = clock[0]
    played, times = [], []
    for tick in range(2401):
        elapsed = tick / 20
        clock[0] = origin + elapsed
        beat = elapsed * bpm / 60
        snap = {"energy": .5, "energy_trend": 0., "bpm": bpm,
                "beat_active": bpm > 0, "beat_count": int(beat),
                "beat_phase": beat % 1, "downbeat_off": 0}
        host._refresh_auto_layers(snap)
        previous = layer._auto_play_serial
        host._auto_switch_tick(snap)
        if layer._auto_play_serial != previous:
            played.append(layer.clips[layer.cur].path)
            times.append(elapsed)
    expected_seconds = interval * 60 / (bpm or 120)
    assert len(times) >= int(120 / expected_seconds) - 1
    assert all(b - a == pytest.approx(expected_seconds, abs=.06)
               for a, b in zip(times, times[1:]))
    assert len(layer.clips) == 4
    assert len(set(played[:4])) == 4
    assert all(a != b for a, b in zip(played, played[1:]))
    layer.close_all()


def test_recognized_sections_keep_the_original_scheduling_priority(monkeypatch):
    host, layer, _, clock = scheduler(monkeypatch, "normal")
    snap = {"energy": .5, "energy_trend": 0., "bpm": 120,
            "beat_active": True, "beat_count": 0, "beat_phase": 0.}
    host._refresh_auto_layers(snap)
    played = layer._auto_play_serial
    host._sec_list = [{"t0": 0.}, {"t0": 30.}]
    host._sec_idx, host._sec_info, host._sec_energy = 0, {"sec": 0.}, .5
    host.AUTO_SWITCH_MAX_BEATS = AutoVJEngine.AUTO_SWITCH_MAX_BEATS
    host._auto_switch_tick(snap)
    assert host._next_due == 60 and host._due_kind == "section"
    for beat in range(1, 61):
        clock[0] += .5
        snap["beat_count"] = beat
        host._sec_info["sec"] = beat * .5
        host._auto_switch_tick(snap)
    assert layer._auto_play_serial == played  # Section handling, not a second beat cut, owns this boundary.
    layer.close_all()
