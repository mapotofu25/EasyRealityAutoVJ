"""Stopped-song boundaries must discard old tempo and asynchronous results."""
from types import SimpleNamespace

import numpy as np
import pytest

import audio_engine
from bpm_anchor import BpmAnchor


def pulse_signal(bpm, seconds=8, sr=22050):
    t = np.arange(round(seconds * sr)) / sr
    phase = (t - .05) % (60 / bpm)
    return (.8 * np.sin(2 * np.pi * 65 * phase) * np.exp(-phase / .015) * (phase < .07)).astype("float32")


@pytest.fixture
def capture(monkeypatch):
    sr, block = 48000, 1024
    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()

    def play(seconds, bpm=0, offbeat=0):
        result = []
        for index in range(round(seconds * sr / block)):
            positions = (np.arange(block) + index * block) / sr
            phase = (positions - .05) % (60 / bpm) if bpm else positions
            pcm = .8 * np.sin(2 * np.pi * 65 * phase) * np.exp(-phase / .015)
            pcm[phase >= .07] = 0
            if not bpm:
                pcm[:] = 0
            if bpm and offbeat:
                ph = (positions - .05 - 30 / bpm) % (60 / bpm)
                pcm += offbeat * np.sin(2 * np.pi * 65 * ph) * np.exp(-ph / .015) * (ph < .07)
            now[0] += block / sr
            analyzer.feed(pcm.astype("float32")[:, None], state)
            result.append((index * block / sr, state.bpm, state.display_section.label))
        return result
    return analyzer, state, play


@pytest.mark.parametrize("new_bpm", [110, 128, 175, 220, 260])
def test_five_second_stop_clears_old_song_and_new_pulses_settle_within_nine_seconds(capture, new_bpm):
    analyzer, state, play = capture
    analyzer.bpm_smooth = analyzer.bpm_display = state.bpm = 200
    analyzer._bpm_lock = state.bpm_locked = True
    analyzer._bpm_votes.extend([200] * 60)
    state.bpm_anchor, state.bpm_anchor_t = 200, 11000
    state.lib_bpm, state.recognized_song_id = 200, 15
    analyzer._bpm_song = 15
    analyzer.beat_count = 125
    play(5)
    assert state.analysis_epoch == 1
    assert state.bpm == state.bpm_display == state.bpm_anchor == state.lib_bpm == 0
    assert not state.bpm_locked and state.recognized_song_id == -1
    assert analyzer.beat_count >= 125
    samples = play(12, new_bpm, offbeat=.05)
    good = [seconds for seconds, bpm, _ in samples if abs(bpm-new_bpm) < .3]
    assert good and good[0] < 9
    assert state.bpm_locked
    assert state.bpm == pytest.approx(new_bpm, abs=.3)
    assert state.bpm_display == pytest.approx(new_bpm, abs=.3)


def test_short_beat_gap_does_not_clear_locked_tempo(capture):
    analyzer, state, play = capture
    analyzer.bpm_smooth = state.bpm = 128
    analyzer._bpm_lock = True
    play(1)
    assert state.analysis_epoch == 0 and state.bpm == 128


def test_loopback_without_silent_packets_also_discards_old_song(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(48000), audio_engine.AudioState()
    pcm = np.full((1024, 1), .01, dtype="float32")
    analyzer.feed(pcm, state)
    analyzer.bpm_smooth, analyzer._bpm_lock = 200, True
    state.bpm_anchor = 200
    now[0] += 5
    analyzer.feed(pcm, state)
    assert state.analysis_epoch == 1
    assert state.bpm == state.bpm_anchor == 0 and not state.bpm_locked
    assert state.beat_sync[0] == now[0]


def test_anchor_discards_previous_audio_on_new_playback_epoch():
    state = audio_engine.AudioState()
    anchor = BpmAnchor(state, sr=100, win_sec=30)
    anchor.feed(np.ones(3000))
    assert anchor._filled == 3000
    state.analysis_epoch += 1
    state.silent_sec = 5
    anchor.feed(np.zeros(100))
    assert anchor._filled == 0
    assert not anchor._due(10000)[0]
    state.silent_sec = 0
    anchor.feed(np.full(100, 2))
    assert np.array_equal(anchor._snapshot(500), np.full(100, 2))


def test_inflight_anchor_cannot_publish_into_another_playback_epoch(monkeypatch):
    import beatgrid

    state = audio_engine.AudioState()
    anchor = BpmAnchor(state, sr=22050)
    anchor.feed(np.ones(22050 * 30))

    def finish_old_song(*args):
        state.analysis_epoch += 1
        return 220
    monkeypatch.setattr(beatgrid, "analyze_bpm_only", finish_old_song)
    assert anchor.analyze_once() == 0
    assert state.bpm_anchor == 0 and anchor.last_error == "analysis_cancelled"


@pytest.mark.parametrize("bpm", [200, 220, 260, 300])
def test_short_fast_preview_publishes_only_supported_fast_pulses(bpm):
    state = audio_engine.AudioState()
    anchor = BpmAnchor(state, sr=22050)
    anchor.feed(pulse_signal(bpm))
    assert anchor._due(10000) == (True, "preview")
    assert anchor.analyze_once(preview=True) == pytest.approx(bpm, abs=.2)
    assert state.bpm_anchor == pytest.approx(bpm, abs=.2)


@pytest.mark.parametrize("bpm", [110, 128, 175, 190])
def test_short_preview_keeps_ambiguous_slower_music_for_full_confirmation(bpm):
    state = audio_engine.AudioState()
    anchor = BpmAnchor(state, sr=22050)
    anchor.feed(pulse_signal(bpm))
    assert anchor._due(10000) == (True, "preview")
    assert anchor.analyze_once(preview=True) == 0
    assert state.bpm_anchor == 0


def test_short_preview_has_bounded_attempts_and_cancels_obsolete_work(monkeypatch):
    import beatgrid

    state = audio_engine.AudioState()
    anchor = BpmAnchor(state, sr=22050)
    anchor.feed(pulse_signal(220))
    assert anchor._due(10000) == (True, "preview")
    assert anchor._due(10000) == (False, "")

    def stale_fast_result(*args):
        state.analysis_epoch += 1
        return 220
    monkeypatch.setattr(beatgrid, "fast_feature_bpm", stale_fast_result)
    assert anchor.analyze_once(preview=True) == 0
    assert state.bpm_anchor == 0 and anchor.last_error == "analysis_cancelled"


def test_full_window_still_runs_after_a_successful_fast_preview(monkeypatch):
    import bpm_anchor

    clock = [10000.0]
    monkeypatch.setattr(bpm_anchor, "time", SimpleNamespace(time=lambda: clock[0]))
    state = audio_engine.AudioState()
    anchor = BpmAnchor(state, sr=22050)
    anchor.feed(pulse_signal(220))
    assert anchor._due(clock[0]) == (True, "preview")
    assert anchor.analyze_once(preview=True) > 0
    anchor.feed(pulse_signal(220, seconds=22))
    clock[0] += 22
    assert anchor._due(clock[0]) == (True, "full")
    assert anchor.analyze_once() == pytest.approx(220, abs=.2)
    assert anchor._full_done
