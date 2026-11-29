"""Preferred octave changes the performance clock, never recognition coordinates."""
from dataclasses import replace
import math
from types import MethodType

import pytest

from tap_tempo import PerformanceTempo, TempoRequest
from tempo_octave import OctaveCorrection, bpm_range
from test_tap_tempo import raw, confirmed


@pytest.mark.parametrize("bpm,expected,factor", [(70, 140, 2), (140, 140, 1), (280, 140, .5),
                                               (200, 100, .5), (220, 110, .5), (190, 190, 1),
                                               (40, 40, 1), (300, 150, .5)])
def test_only_original_half_or_double_is_used(bpm, expected, factor):
    correction = OctaveCorrection()
    assert correction.update(bpm, 100, 180, 0) == expected
    assert correction.factor == factor
    for index in range(50):
        assert correction.update(bpm, 100, 180, index*.1) == expected


@pytest.mark.parametrize("bounds", [(None, 180), (True, 180), (100, math.inf), (math.nan, 180),
                                   (180, 100), (100, 100), (39, 180), (100, 301)])
def test_invalid_saved_ranges_use_safe_defaults(bounds):
    assert bpm_range(*bounds) == (100, 180)


def test_range_edges_are_inclusive_and_small_pitch_changes_do_not_flip_octave():
    correction = OctaveCorrection()
    assert correction.update(200, 100, 200, 0) == 200
    for i in range(1, 30):
        assert correction.update(200 + i % 3, 100, 200, i*.1) >= 200
        assert correction.factor == 1
    # A new octave must persist; a single bad observation cannot halve the show.
    assert correction.update(212, 100, 200, 3) >= 200
    assert correction.pending == .5
    assert correction.update(200, 100, 200, 3.1) == 200
    for i in range(12):
        value = correction.update(212, 100, 200, 4+i*.1)
    assert value == 106 and correction.factor == .5


def test_equivalent_estimates_and_pitch_follow_without_phase_resets():
    clock, request = PerformanceTempo(), TempoRequest(octave_enabled=True)
    expected = 37.25
    for i in range(500):
        bpm = 140 + i*.01
        observed = bpm * (1, 2, .5)[i % 3]
        snap = raw(observed)
        snap.update(recognized_pos=28.4, cue_beat=52, downbeat_off=1.25)
        if i:
            expected += .05 * (140 + (i-1)*.01) / 60
        result, rephase = clock.update(snap, request, i*.05, 37.25, 1.25, 8)
        assert not rephase
        assert result["bpm"] == pytest.approx(bpm)
        assert result["tempo_pos"] == pytest.approx(expected)
        assert result["tempo_origin"] == 1.25 and result["tempo_align_width"] == 8
        assert result["recognized_pos"] == 28.4 and result["cue_beat"] == 52
        assert snap["bpm"] == observed and result["lib_bpm"] == snap["lib_bpm"]


def test_manual_entry_and_confirmed_taps_have_priority_over_range():
    clock = PerformanceTempo()
    manual = TempoRequest("manual", 220, octave_enabled=True)
    assert clock.update(raw(280), manual, 0)[0]["bpm"] == 220
    tap = confirmed(220)
    hybrid = replace(manual, mode="hybrid", tap=tap)
    for i in range(12):
        result, _ = clock.update(raw(280), hybrid, tap.at + i*.25)
        assert result["bpm"] == pytest.approx(220)
        assert result["tempo_source"] == "manual"
    # A new capture releases only the tapped override, then uses the user's range.
    result, rephase = clock.update(dict(raw(280), analysis_epoch=2), hybrid, tap.at+4)
    assert result["bpm"] == 140 and result["tempo_source"] == "octave" and not rephase


def test_silence_and_new_song_clear_pending_octave_but_keep_preferences():
    clock, request = PerformanceTempo(), TempoRequest(octave_enabled=True, octave_high=200)
    clock.update(raw(200), request, 0)
    clock.update(raw(212), request, .1)
    assert clock.octave.pending == .5
    gap = dict(raw(0), lib_bpm=0, beat_active=False, silent_sec=.5)
    assert clock.update(gap, request, .2)[0]["bpm"] == 200
    silence = dict(gap, silent_sec=5)
    assert clock.update(silence, request, 5)[0] is silence
    assert clock.octave.bpm == 0 and not clock.active
    result, rephase = clock.update(dict(raw(280), analysis_epoch=2), request, 6, 50, 2)
    assert result["bpm"] == 140 and not rephase
    result, _ = clock.update(dict(raw(200), recognized_song_id=99), request, 6.1)
    assert result["bpm"] == 200 and clock.octave.factor == 1


def engine_clock(monkeypatch):
    from engine import AutoVJEngine
    from test_auto_switch_schedule import scheduler
    host, layer, clips, times = scheduler(monkeypatch, "normal")
    host._performance_tempo = PerformanceTempo()
    host._tempo_request = TempoRequest(octave_enabled=True)
    host._scr_switch = {}
    for name in ("_tempo_snapshot", "_apply_beat_sync"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    return host, layer, times


def test_effective_bpm_drives_real_switch_scheduler_and_bpm_sync(monkeypatch):
    from engine import content_speed
    host, layer, times = engine_clock(monkeypatch)
    start, switches = times[0], []
    for tick in range(1201):
        times[0] = start + tick*.05
        snap = host._tempo_snapshot(raw((70, 140, 280)[tick % 3]))
        snap.update(energy=.5, energy_trend=0.)
        host._refresh_auto_layers(snap)
        before = layer._auto_play_serial
        host._auto_switch_tick(snap)
        if layer._auto_play_serial != before:
            switches.append(times[0]-start)
    assert len(switches) >= 8
    assert all(b-a == pytest.approx(16*60/140, abs=.06) for a, b in zip(switches, switches[1:]))
    assert content_speed(snap, True) == pytest.approx(140/128)
    assert content_speed(snap, False) == 1
    layer.close_all()


def test_toggle_handoff_keeps_phase_future_cut_and_current_media(monkeypatch):
    host, layer, times = engine_clock(monkeypatch)
    host._tempo_request = TempoRequest()
    base = dict(raw(280), beat_count=37, beat_phase=.25, downbeat_off=1.25)
    host._beat_pos(base)
    host.switch_pos, host._next_due, host._due_off = 33.25, 49.25, 1.25
    host._scr_switch = {0: {"pos": 33.25, "due": 49.25}}
    for i in range(4):
        host._tempo_request = replace(host._tempo_request, octave_enabled=True)
        snap = host._tempo_snapshot(base)
        assert host._beat_pos(snap) == pytest.approx(37.25)
        assert host._bar_off(snap) == 1.25 and host._align_width(snap) == 4
        host._tempo_request = replace(host._tempo_request, octave_enabled=False)
        snap = host._tempo_snapshot(base)
        assert host._beat_pos(snap) == pytest.approx(37.25)
        assert host._bar_off(snap) == 1.25
        assert host.switch_pos == 33.25 and host._next_due == 49.25
        assert host._scr_switch[0] == {"pos": 33.25, "due": 49.25}
        assert layer._auto_play_serial == 0
    layer.close_all()


def test_corrected_automatic_clock_still_accepts_audio_start_sync(monkeypatch):
    host, layer, times = engine_clock(monkeypatch)
    snap = host._tempo_snapshot(dict(raw(280), beat_sync=(times[0]-.05, False)))
    host._apply_beat_sync(snap)
    assert host._beat_sync_seen == times[0]-.05
    assert host._bar_off(snap) == pytest.approx((host._beat_pos(snap)-.05*140/60) % 4)
    layer.close_all()


def test_grid_handoff_preserves_eight_beat_alignment(monkeypatch):
    host, layer, _ = engine_clock(monkeypatch)
    host._grid_state = lambda snap: ({}, .5, 0., 0., 1., 12)
    host._beat_pos_grid = lambda snap, gs: 37.25
    host._bar_off_user, host._beat_sync_pinned = 5.25, True
    host._beat_pos(raw(280))
    host._next_due, host._due_off = 53.25, 5.25
    snap = host._tempo_snapshot(raw(280))
    assert host._align_width(snap) == 8 and host._bar_off(snap) == 5.25
    assert host._beat_pos(snap) == 37.25
    host._tempo_request = TempoRequest()
    snap = host._tempo_snapshot(raw(280))
    assert host._beat_pos(snap) == 37.25
    assert host._align_width(snap) == 8 and host._bar_off(snap) == 5.25
    assert host._next_due == 53.25
    layer.close_all()


def test_boundary_buffer_never_exceeds_performance_clock_limits():
    correction = OctaveCorrection()
    assert correction.update(149, 150, 300, 0) == 298
    for i in range(12):
        bpm = correction.update(153, 150, 300, i*.1)
        assert 40 <= bpm <= 300
    assert bpm == 153
