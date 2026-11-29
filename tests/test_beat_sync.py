import threading
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from beat_sync import PlaybackStart


@pytest.mark.parametrize("bpm", [60, 100, 128, 200, 220, 300])
def test_normal_kick_gaps_do_not_restart_the_group(bpm):
    detector = PlaybackStart()
    interval = 60 / bpm
    starts = []
    for tick in range(1000):
        now = tick * .01
        rms = .1 if now % interval < .06 else 0
        if detector.update(now, rms, interval):
            starts.append(now)
    assert starts == [0]


def test_silence_arms_one_restart_and_a_capture_gap_does_not_count_as_silence():
    detector = PlaybackStart()
    assert detector.update(10, .1)
    assert not detector.update(10.1, 0)
    assert not detector.update(15, 0)
    assert not detector.update(15.1, .1)
    for tick in range(150):
        assert not detector.update(16 + tick * .01, 0)
    assert detector.update(17.5, .1)
    assert not detector.update(17.51, .1)
    assert not detector.update(17.52, float("nan"))


def test_manual_and_silent_start_rephase_the_capture_clock_without_replacing_bpm(monkeypatch):
    import audio_engine

    clock = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: clock[0], time=lambda: clock[0] + 10000))
    state = audio_engine.AudioState()
    analyzer = audio_engine._Analyzer(44100, 1323)
    analyzer.bpm_smooth, analyzer._bpm_lock = 220, True
    tone = (.1 * np.sin(2 * np.pi * 65 * np.arange(1323) / 44100)).astype(np.float32)[:, None]

    def feed(data):
        clock[0] += .03
        analyzer.feed(data, state)

    feed(tone)
    first_event = state.beat_sync
    assert first_event == (clock[0], False)
    for _ in range(11):
        feed(tone)
    assert state.beat_sync == first_event
    assert audio_engine.AudioEngine.sync_beat(SimpleNamespace(state=state))
    requested = state.beat_sync_request
    song_position = state.recognized_offset
    feed(tone)
    assert state.beat_sync == (requested, True)
    assert state.beat_phase == pytest.approx(.03 * 220 / 60, abs=.01)
    assert state.downbeat_off == state.beat_count % 4
    assert state.bpm == 220
    assert state.recognized_offset == song_position
    for _ in range(40):
        feed(np.zeros_like(tone))
    feed(tone)
    assert state.beat_sync == (clock[0], False)
    assert state.beat_phase == 0
    assert state.is_bar
    assert state.bpm == 220


def test_inactive_input_does_not_queue_an_old_manual_sync():
    from audio_engine import AudioEngine, AudioState

    state = AudioState()
    assert not AudioEngine.sync_beat(SimpleNamespace(state=state))
    assert state.beat_sync_request == 0


def engine_host(width=4):
    from engine import AutoVJEngine

    player = object()
    layer = SimpleNamespace(player=player, cur=2, fixed=2, pair=(0, 2), pair_turn=1, beat_last=1)
    host = SimpleNamespace(_tick_lock=threading.RLock(), _bar_off_user=None,
        _grid_coord_delta=0.0, _grid_active_sid=None, _grid_last_out=None,
        _pos_ref=None, _beat_sync_seen=0.0, _scr_switch={"output": {"pos": 1, "due": 16}},
        layers=[layer], switch_pos=1, _next_due=16, _due_off=0,
        _grid_flip=0, _bar_off_sid=None, _section_log=lambda message: None)
    host.grid = None if width == 4 else ({}, .3, 0, 1, 1.1, 7)
    host._grid_state = lambda snap: host.grid
    host._beat_pos_grid = lambda snap, gs: 37.65
    for name in ("_apply_beat_sync", "_beat_pos", "_align_width", "_bar_off", "beat_grid_view",
                 "_bar_floor", "phrase_countdown"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    return host


@pytest.mark.parametrize("width", [4, 8])
def test_sync_restarts_the_grid_and_reschedules_without_touching_players(monkeypatch, width):
    import engine

    clock = [1000.0]
    monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    monkeypatch.setattr(engine, "_publish_grid_hint", lambda *a: None)
    host = engine_host(width)
    snap = {"beat_sync": (1000.0, True), "bpm": 220, "beat_active": True,
            "beat_count": 13, "beat_phase": .65, "downbeat_off": 0}
    # Establish the pre-sync coordinate before the deliberate rephase.
    host._beat_pos(snap)
    before = vars(host.layers[0]).copy()
    host._apply_beat_sync(snap)
    assert host.beat_grid_view(snap) == (0, width)
    assert host._next_due is None
    assert host._scr_switch["output"]["due"] is None
    assert host._bar_floor(host._beat_pos(snap), snap) == pytest.approx(host.switch_pos)
    for name in ("player", "cur", "fixed", "pair", "pair_turn"):
        assert getattr(host.layers[0], name) == before[name]
    origin = host._bar_off_user
    clock[0] += .4
    host._apply_beat_sync(snap)
    assert host._bar_off_user == origin  # The same snapshot is consumed once.


def test_late_render_tick_keeps_the_audio_start_time(monkeypatch):
    import engine

    monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: 1000.4))
    monkeypatch.setattr(engine, "_publish_grid_hint", lambda *a: None)
    host = engine_host()
    snap = {"beat_sync": (1000, False), "bpm": 120, "beat_active": True,
            "beat_count": 13, "beat_phase": .8, "downbeat_off": 0}
    host._apply_beat_sync(snap)
    assert host._bar_off_user == pytest.approx(13)
    assert host.beat_grid_view(snap) == (0, 4)
    snap["beat_count"], snap["beat_phase"] = 14, 0
    assert host.beat_grid_view(snap) == (1, 4)


def test_sync_survives_the_first_recognition_coordinate_handoff(monkeypatch):
    import engine
    from engine import AutoVJEngine

    monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: 1000))
    monkeypatch.setattr(engine, "_publish_grid_hint", lambda *a: None)
    host = engine_host()
    snap = {"beat_sync": (1000, True), "bpm": 120, "beat_active": True,
            "beat_count": 13, "beat_phase": .65, "downbeat_off": 0}
    host._apply_beat_sync(snap)
    origin = host._bar_off_user
    host._beat_pos_grid = MethodType(AutoVJEngine._beat_pos_grid, host)
    host._grid_clock = SimpleNamespace(pos=lambda now: 37.65, hint_hold=lambda: 0)
    host.grid = ({}, .5, 0, 1, 1, 7)
    snap["recognized_t"] = 1000.1
    assert host.beat_grid_view(snap) == (0, 8)
    assert host._bar_off_user == origin
    assert host._beat_sync_pinned
    assert host.phrase_countdown(snap) == pytest.approx((8, 4))
    host.grid = ({}, .5, 0, 1, 1, 8)
    host._beat_pos(snap)
    assert host._bar_off_user is None
    assert not host._beat_sync_pinned


def test_new_playback_waits_for_fresh_recognition_instead_of_adopting_the_old_song(monkeypatch):
    import engine
    from engine import AutoVJEngine

    monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: 1000.0))
    monkeypatch.setattr(engine, "_publish_grid_hint", lambda *a: None)
    host = engine_host(8)
    host._beat_pos_grid = MethodType(AutoVJEngine._beat_pos_grid, host)
    host._grid_clock = SimpleNamespace(pos=lambda now: 37.65 if host.grid[5] == 7 else 120.2,
                                      hint_hold=lambda: 0)
    snap = {"beat_sync": (1000, False), "bpm": 120, "beat_active": True,
            "beat_count": 13, "beat_phase": .65, "recognized_t": 990}
    host._beat_pos(snap)
    host._apply_beat_sync(snap)
    assert host.beat_grid_view(snap) == (0, 8)
    assert host._bar_off_sid is None
    host.grid = ({}, .5, 0, 1, 1, 8)
    snap["recognized_t"] = 1000.1
    assert host.beat_grid_view(snap) == (0, 8)
    assert host._bar_off_sid == 8
    assert host._beat_sync_pinned


def test_sync_keeps_the_first_beat_when_the_idle_clock_hands_over_to_audio(monkeypatch):
    import engine

    clock = [1000.0]
    monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    monkeypatch.setattr(engine, "_publish_grid_hint", lambda *a: None)
    host = engine_host()
    snap = {"bpm": 0, "beat_active": False, "beat_count": 0, "beat_phase": 0}
    host._beat_pos(snap)
    clock[0] = 1010.15
    snap["beat_sync"] = (clock[0], False)
    host._apply_beat_sync(snap)
    assert host.beat_grid_view(snap) == (0, 4)
    clock[0] += .03
    snap.update(bpm=220, beat_active=True, beat_phase=.11)
    assert host.beat_grid_view(snap) == (0, 4)
    snap["beat_count"] = 1
    assert host.beat_grid_view(snap) == (1, 4)


def test_audio_events_reach_the_actual_grid_on_start_resume_and_manual_sync(monkeypatch):
    import audio_engine
    import engine

    clock = [1000.0]
    source_time = SimpleNamespace(perf_counter=lambda: clock[0], time=lambda: clock[0] + 10000)
    monkeypatch.setattr(audio_engine, "time", source_time)
    monkeypatch.setattr(engine, "time", source_time)
    monkeypatch.setattr(engine, "_publish_grid_hint", lambda *a: None)
    analyzer, state = audio_engine._Analyzer(44100, 1323), audio_engine.AudioState()
    analyzer.bpm_smooth, analyzer._bpm_lock = 220, True
    host = engine_host()
    signal = (.1 * np.sin(2 * np.pi * 65 * np.arange(1323) / 44100)).astype(np.float32)[:, None]

    def feed(playing):
        clock[0] += .03
        analyzer.feed(signal if playing else np.zeros_like(signal), state)
        snap = state.snapshot()
        host._apply_beat_sync(snap)
        return host.beat_grid_view(snap)

    assert feed(True) == (0, 4)
    # A constant tone has no onsets, so this also exercises the 120 BPM fallback.
    for _ in range(24):
        feed(True)
    assert host.beat_grid_view(state.snapshot())[0] != 0
    assert audio_engine.AudioEngine.sync_beat(SimpleNamespace(state=state))
    assert feed(True) == (0, 4)
    for _ in range(40):
        feed(False)
    assert feed(True) == (0, 4)
