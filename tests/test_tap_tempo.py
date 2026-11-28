import math
from types import MethodType

import pytest

from tap_tempo import TapEstimator, TempoRequest, PerformanceTempo, valid_bpm


@pytest.mark.parametrize("bpm", [40, 60, 128, 200, 220, 300])
def test_four_taps_confirm_and_long_history_remains_bounded(bpm):
    estimator = TapEstimator()
    for index in range(100):
        tap = estimator.tap(100 + index*60/bpm)
        assert tap.count == index+1
        if index < 3:
            assert tap.bpm == 0
        else:
            assert tap.bpm == pytest.approx(bpm)
    assert len(estimator.times) == 9


def test_jitter_bounce_long_pause_and_missed_beat():
    estimator = TapEstimator()
    for t in (10, 10.47, 10.95, 11.40, 11.88):
        tap = estimator.tap(t)
    assert tap.bpm == pytest.approx(128, abs=2)
    assert estimator.tap(11.90) is None
    assert estimator.tap(11.8) is None
    assert estimator.tap(12.82).count == 1
    assert estimator.tap(18).count == 1
    with pytest.raises(ValueError):
        estimator.tap(math.nan)


@pytest.mark.parametrize("value", [True, None, 0, -2, math.nan, math.inf, "bad", 301])
def test_invalid_tempo_is_not_published(value):
    assert valid_bpm(value) == 0


def confirmed(bpm, start=100):
    estimator = TapEstimator()
    for index in range(4):
        tap = estimator.tap(start + index*60/bpm)
    return tap


def raw(bpm=128, **extra):
    return dict(bpm=bpm, beat_active=True, lib_bpm=200, recognized_rate=1.1,
                recognized_song_id=12, analysis_epoch=1, **extra)


def test_auto_is_the_identical_snapshot_and_manual_uses_its_own_clock():
    clock = PerformanceTempo()
    snap = raw()
    assert clock.update(snap, TempoRequest(), 100)[0] is snap
    request = TempoRequest("manual", 220)
    first, phase = clock.update(snap, request, 101, 20.5)
    assert phase and first["bpm"] == 220 and first["tempo_pos"] == 20.5
    later, phase = clock.update(snap, request, 104)
    assert later["tempo_pos"] == pytest.approx(31.5)
    assert not phase
    assert snap == raw()  # Shared recognition state is untouched.
    assert later["lib_bpm"] == 200 and later["recognized_rate"] == 1.1
    assert clock.update(snap, TempoRequest(), 104.1)[0] is snap


def test_continuous_tapping_does_not_reset_bar_or_switch_schedule_every_beat():
    clock, estimator = PerformanceTempo(), TapEstimator()
    origin = None
    for index in range(20):
        tap = estimator.tap(100 + index*.5)
        if not tap.bpm:
            continue
        snap, phase = clock.update(raw(), TempoRequest("manual", tap.bpm, tap), tap.at)
        if origin is None:
            assert phase
            origin = snap["tempo_origin"]
        else:
            assert not phase
        assert snap["tempo_origin"] == origin
        assert (snap["tempo_pos"]-origin) % 4 == pytest.approx(index % 4)


def test_hybrid_keeps_manual_correction_and_follows_small_automatic_changes():
    clock = PerformanceTempo()
    tap = confirmed(128)
    request = TempoRequest("hybrid", 128, tap)
    # Incorrect automatic estimate is corrected, rather than restored on the next tick.
    for i in range(16):
        snap, _ = clock.update(raw(140), request, tap.at + i*.25)
    assert snap["bpm"] == pytest.approx(128)
    for i in range(16, 80):
        auto = 140 + min(4, (i-16)*.1)
        snap, _ = clock.update(raw(auto), request, tap.at+i*.25)
    assert snap["bpm"] == pytest.approx(128*144/140, abs=.1)
    held = snap["bpm"]
    for i in range(80, 84):
        snap, _ = clock.update(raw(220), request, tap.at+i*.25)
    assert snap["bpm"] == held
    for i in range(84, 90):
        snap, _ = clock.update(raw(72), request, tap.at+i*.25)
    assert snap["bpm"] == pytest.approx(held)  # Half-speed family preserves the correction.


@pytest.mark.parametrize("field,value", [("recognized_song_id", 13), ("analysis_epoch", 2)])
def test_hybrid_releases_old_correction_on_new_song_or_capture_epoch(field, value):
    clock = PerformanceTempo()
    tap = confirmed(128)
    request = TempoRequest("hybrid", 128, tap)
    snap = raw()
    clock.update(snap, request, tap.at)
    snap[field] = value
    result, _ = clock.update(snap, request, tap.at+1)
    assert result is snap and not clock.active


def test_manual_clock_drives_original_auto_switch_scheduler(monkeypatch):
    from engine import AutoVJEngine, content_speed
    from test_auto_switch_schedule import scheduler
    host, layer, clips, times = scheduler(monkeypatch, "normal")
    host._performance_tempo = PerformanceTempo()
    host._tempo_request = TempoRequest("manual", 220)
    host._scr_switch = {}
    host._tempo_snapshot = MethodType(AutoVJEngine._tempo_snapshot, host)
    start = times[0]
    switches = []
    for tick in range(1201):
        times[0] = start + tick*.05
        snap = host._tempo_snapshot(raw(128))
        snap.update(energy=.5, energy_trend=0.)
        host._refresh_auto_layers(snap)
        before = layer._auto_play_serial
        host._auto_switch_tick(snap)
        if layer._auto_play_serial != before:
            switches.append(times[0]-start)
    assert len(switches) >= 12
    assert all(b-a == pytest.approx(16*60/220, abs=.06) for a, b in zip(switches, switches[1:]))
    assert content_speed(snap, True) == pytest.approx(220/128)
    assert content_speed(snap, False) == 1
    layer.close_all()


def test_explicit_sync_changes_origin_without_changing_bpm():
    clock = PerformanceTempo()
    clock.update(raw(), TempoRequest("manual", 220), 100)
    snap, phase = clock.update(raw(), TempoRequest("manual", 220, sync_at=101), 101.05)
    assert phase and snap["bpm"] == 220
    assert snap["tempo_pos"]-snap["tempo_origin"] == pytest.approx(.05*220/60)


def test_tempo_and_device_preferences_stay_local_in_compatible_project_schema():
    from data_schema import split_state, join_state
    state = {"audio": {"tempo": {"mode": "hybrid", "manual_bpm": 220,
                               "midi_device": [2, "Controller"], "future_extension": True}},
             "layers": [], "future_extension": {"keep": 1}}
    parts = split_state(state)
    assert "audio" not in parts.project
    assert parts.settings["audio"] == state["audio"]
    assert join_state(parts) == state


def test_leaving_manual_clock_keeps_continuous_beat_position(monkeypatch):
    from engine import AutoVJEngine
    from test_auto_switch_schedule import scheduler
    host, layer, _, _ = scheduler(monkeypatch, "normal")
    host._beat_pos({"tempo_active": True, "tempo_pos": 25.5})
    position = host._beat_pos(dict(bpm=128, beat_active=True, beat_count=200, beat_phase=.2))
    assert position == pytest.approx(25.5)
    next_pos = host._beat_pos(dict(bpm=128, beat_active=True, beat_count=200, beat_phase=.7))
    assert next_pos == pytest.approx(26)
    layer.close_all()
