"""PCM regressions for energy reference confirmation, independent of BPM voting."""
from types import SimpleNamespace

import numpy as np
import pytest

import audio_engine


@pytest.mark.parametrize("bpm", [128, 200, 220, 260, 300])
def test_kick_increase_confirms_previous_reference_without_waiting_ninety_seconds(monkeypatch, bpm):
    sr, block = 48000, 1024
    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    confirmed_before_increase = []
    energy = []
    for index in range(round(28 * sr / block)):
        positions = (np.arange(block) + index * block) / sr
        phase = positions % (60 / bpm)
        amplitude = 0.008 if positions[0] < 12 else 0.04
        pcm = amplitude * np.sin(2 * np.pi * 65 * phase) * np.exp(-phase / 0.06)
        pcm[phase >= 0.15] = 0
        now[0] = 1000 + positions[-1]
        analyzer.feed(pcm.astype("float32")[:, None], state)
        if positions[0] < 12:
            confirmed_before_increase.append(analyzer._peak_confirmed)
        elif positions[0] > 22:
            energy.append(state.energy)
    assert not any(confirmed_before_increase)
    assert analyzer.kick_peak < audio_engine._KICK_PEAK_ABS_FLOOR
    assert analyzer._peak_age < 90
    assert analyzer._peak_confirmed
    assert np.mean(energy) > 0.65


@pytest.mark.parametrize("had_drums", [False, True])
def test_midrange_tone_stays_low_after_optional_confirmed_drums(monkeypatch, had_drums):
    sr, block = 48000, 1024
    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    tail = []
    for index in range(round(38 * sr / block)):
        positions = (np.arange(block) + index * block) / sr
        if had_drums and positions[0] < 24:
            phase = positions % (60 / 220)
            amplitude = 0.008 if positions[0] < 12 else 0.04
            pcm = amplitude * np.sin(2 * np.pi * 65 * phase) * np.exp(-phase / 0.06)
            pcm[phase >= 0.15] = 0
        else:
            pcm = 0.08 * np.sin(2 * np.pi * 1000 * positions)
        now[0] = 1000 + positions[-1]
        analyzer.feed(pcm.astype("float32")[:, None], state)
        if positions[0] > 34:
            tail.append(state.energy)
    assert np.mean(tail) < 0.45
    assert state.dbg["vocal_f"] == pytest.approx(0.55)


def test_silence_restart_discards_previous_confirmation(monkeypatch):
    sr, block = 48000, 1024
    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    analyzer._peak_confirmed = True
    analyzer._kick_confirm_peak = 2.0
    for index in range(round(4 * sr / block)):
        now[0] += block / sr
        analyzer.feed(np.zeros((block, 1), dtype="float32"), state)
    analyzer.feed(np.full((block, 1), 0.01, dtype="float32"), state)
    assert not analyzer._peak_confirmed
    assert analyzer._kick_confirm_peak == 0
