"""High-tempo PCM, offline/runtime agreement and four-beat phase boundaries."""
import importlib.util
from pathlib import Path
import threading
from types import SimpleNamespace

import numpy as np
import pytest

import beatgrid
from tempo import BPM_MAX, fast_kick_bpm, fast_feature_bpm, fast_grid_bpm, vote_bpm


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "_cue_tempo", ROOT / "EasyRealityCue/src/ercue/model/tempo.py")
cue_tempo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cue_tempo)


def kicks(bpm, sr=22050, seconds=40, offbeat=0.0):
    """Known sample positions and accents, with optional quiet extra bass hits."""
    signal = np.zeros(int(sr * seconds), np.float32)
    t = np.arange(int(sr * .07)) / sr
    kick = (np.sin(2 * np.pi * 65 * t) * np.exp(-t / .015)).astype(np.float32)
    for k, when in enumerate(np.arange(.2, seconds - .1, 60 / bpm)):
        i = int(round(when * sr))
        signal[i:i + len(kick)] += kick * (1 if k % 4 == 0 else .8)
        j = i + int(round(30 / bpm * sr))
        if offbeat and j + len(kick) <= len(signal):
            signal[j:j + len(kick)] += kick * offbeat
    return signal


@pytest.mark.parametrize("bpm", [200, 210, 220, 240, 260, 280, 300, 237.4])
def test_fast_pcm_estimate_and_editor_copy_agree(bpm):
    f = beatgrid.features(kicks(bpm), 22050)
    low = f["Elow"]
    actual = fast_kick_bpm(low, f["dt"])
    assert actual == pytest.approx(bpm, abs=.08)
    assert actual == cue_tempo.fast_kick_bpm(low, f["dt"])
    assert beatgrid.analyze_bpm_only(kicks(bpm), 22050) == pytest.approx(bpm, abs=.08)


@pytest.mark.parametrize("bpm", [80, 110, 128, 150, 175, 190])
def test_slow_music_and_weak_bass_offbeats_are_not_doubled(bpm):
    f = beatgrid.features(kicks(bpm, offbeat=.15), 22050)
    assert fast_kick_bpm(f["Elow"], f["dt"]) == 0
    assert fast_grid_bpm(f["Elow"], f["dt"], [bpm * 2, bpm * 3]) == 0


def test_fast_evidence_rejects_noise_silence_short_and_invalid_windows():
    rng = np.random.default_rng(28)
    for e in (np.zeros(500), np.ones(500), rng.random(500),
              np.array([0, 1, 0]), np.full(500, np.nan)):
        assert fast_kick_bpm(e, .023) == 0
    assert fast_kick_bpm(np.arange(50), 0) == 0


def test_vote_preserves_measured_fraction_and_range_endpoint():
    assert vote_bpm([220] * 20) == (220.0, 1.0)
    assert vote_bpm([237.4] * 20 + [110] * 4) == pytest.approx((237.4, 20 / 24))
    assert vote_bpm([BPM_MAX] * 20) == (BPM_MAX, 1.0)


@pytest.mark.parametrize("raw,expected", [(256, 128), (350, 175), (440, 220), (200, 200)])
def test_unverified_harmonics_keep_the_existing_fold(raw, expected):
    from audio_engine import fold_bpm_to_range

    assert fold_bpm_to_range(raw) == expected


@pytest.mark.parametrize("bpm", [200, 210, 220, 237.4, 240, 260, 300])
@pytest.mark.parametrize("sr,block", [(44100, 1323), (48000, 1024)])
def test_live_pcm_locks_fast_tempo_and_clock_counts_every_beat(monkeypatch, bpm, sr, block):
    import audio_engine

    clock = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: clock[0], time=lambda: clock[0] + 10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    signal = kicks(bpm, sr, seconds=65)
    start = None
    for i in range(0, len(signal) - block, block):
        clock[0] = 1000 + (i + block) / sr
        analyzer.feed(signal[i:i + block, None], state)
        if clock[0] >= 1040 and start is None:
            start = (clock[0], state.beat_count + state.beat_phase)
    assert state.bpm_locked
    assert state.bpm == pytest.approx(bpm, abs=.2)
    elapsed = clock[0] - start[0]
    advanced = state.beat_count + state.beat_phase - start[1]
    assert advanced == pytest.approx(elapsed * bpm / 60, abs=.2)
    assert state.beat_count > 0


@pytest.mark.parametrize("bpm", [210, 220, 240, 260, 300])
def test_full_offline_analysis_and_anchor_publish_fast_tempo(monkeypatch, bpm):
    from bpm_anchor import BpmAnchor
    from audio_engine import AudioState
    import sys

    monkeypatch.setitem(sys.modules, "phrase_bt", SimpleNamespace(analyze=lambda *a, **kw: None,
                                                               WIN_DEFAULT=60))
    signal = kicks(bpm)
    grid = beatgrid.analyze_signal(signal, 22050)
    assert grid["bpm"] == pytest.approx(bpm, abs=.1)
    assert np.isfinite(grid["anchor"])
    state = AudioState()
    anchor = BpmAnchor(state, sr=22050, win_sec=30)
    anchor.feed(signal)
    assert anchor.analyze_once() == pytest.approx(bpm, abs=.1)
    assert state.bpm_anchor == pytest.approx(bpm, abs=.1)


def test_fast_correction_discards_an_unrelated_neural_bar_anchor(monkeypatch):
    import sys

    signal = kicks(220)
    bt = SimpleNamespace(analyze=lambda *a, **kw: None, WIN_DEFAULT=60)
    monkeypatch.setitem(sys.modules, "phrase_bt", bt)
    reference = beatgrid.analyze_signal(signal, 22050)
    bt.analyze = lambda *a, **kw: {"bpm": 150, "anchor": 2.13}
    corrected = beatgrid.analyze_signal(signal, 22050)
    assert corrected["bpm"] == reference["bpm"]
    assert corrected["anchor"] == reference["anchor"]


def test_sustained_flux_cannot_repeatedly_pull_the_beat_clock_back(monkeypatch):
    import audio_engine

    clock = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: clock[0], time=lambda: clock[0] + 10000))
    sr, block = 44100, 1323
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    analyzer.bpm_smooth, analyzer._bpm_lock, analyzer.last_beat_t = 220, True, clock[0]
    rg = analyzer._fft_plan()[-1]
    chunk = (.1 * np.sin(2 * np.pi * 65 * np.arange(block) / sr)).astype(np.float32)[:, None]
    for i in range(333):
        clock[0] += block / sr
        analyzer.prev_spec = np.zeros(1025)
        analyzer.prev_bass_spec = np.zeros(rg[1] - rg[0])
        analyzer.feed(chunk, state)
    assert state.beat_count + state.beat_phase == pytest.approx(333 * block / sr * 220 / 60, abs=.15)


def test_fresh_fast_anchor_corrects_half_tempo_and_expired_anchor_does_not(monkeypatch):
    import audio_engine

    clock = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: clock[0], time=lambda: clock[0] + 10000))
    signal = kicks(110, 44100, seconds=8)
    analyzers = [audio_engine._Analyzer(44100, 1323) for _ in range(2)]
    states = [audio_engine.AudioState() for _ in range(2)]
    for analyzer, state, age in zip(analyzers, states, (0, 90)):
        analyzer.bpm_smooth, analyzer._bpm_lock = 110, True
        state.bpm_anchor, state.bpm_anchor_t = 220, 11000 - age
    for i in range(0, len(signal) - 1323, 1323):
        clock[0] = 1000 + (i + 1323) / 44100
        for analyzer, state in zip(analyzers, states):
            analyzer.feed(signal[i:i + 1323, None], state)
    assert states[0].bpm == pytest.approx(220, abs=.1)
    assert states[1].bpm < 150


@pytest.mark.parametrize("cancel", ["stop", "song_change"])
def test_anchor_does_not_publish_obsolete_analysis(monkeypatch, cancel):
    from bpm_anchor import BpmAnchor
    from audio_engine import AudioState

    state = AudioState()
    anchor = BpmAnchor(state, sr=22050, win_sec=3)
    anchor.feed(np.zeros(3 * 22050))
    def analyze(*args):
        if cancel == "stop":
            anchor.stop()
        else:
            state.recognized_song_id = 5
        return 220
    monkeypatch.setattr(beatgrid, "analyze_bpm_only", analyze)
    assert anchor.analyze_once() == 0
    assert state.bpm_anchor == 0 and state.bpm_anchor_t == 0
    assert anchor.last_error == "analysis_cancelled"


def test_recognized_song_change_invalidates_the_previous_anchor(monkeypatch):
    import audio_engine

    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: 1000.0, time=lambda: 11000.0))
    analyzer, state = audio_engine._Analyzer(44100, 1323), audio_engine.AudioState()
    analyzer._bpm_song = 1
    analyzer.bpm_smooth, analyzer._bpm_lock = 110, True
    state.recognized_song_id = 2
    state.bpm_anchor, state.bpm_anchor_t = 220, 11000
    analyzer.feed(np.zeros((1323, 1), dtype=np.float32), state)
    assert analyzer._bpm_song == 2
    assert not analyzer._bpm_lock
    assert state.bpm_anchor == 0 and state.bpm_anchor_t == 0


def test_source_restart_stops_old_anchor_and_clears_its_value():
    from audio_engine import AudioEngine, AudioState

    state = AudioState()
    state.bpm_anchor, state.bpm_anchor_t = 220, 1000
    stopped = []
    host = SimpleNamespace(state=state, _gen=1, _submit=lambda job: None,
                           _anchor=SimpleNamespace(stop=lambda: stopped.append(True)))
    AudioEngine.start(host)
    assert stopped == [True]
    assert state.bpm_anchor == 0 and state.bpm_anchor_t == 0


def test_dense_mix_grid_requires_a_supported_tempo_family():
    # A gap and extra hits defeat strict inter-onset timing; the stable grid remains.
    dt = .02
    t = np.arange(4000) * dt
    phase = (t * 220 / 60) % 1
    env = np.exp(-np.minimum(phase, 1-phase) ** 2 / .012)
    env[(t > 20) & (t < 35)] = .05
    env += np.random.default_rng(35).random(t.size) * .1
    peaks = [(287.1, 4), (220, 3.8), (110, 3.2), (143.55, 2.3)]
    assert fast_grid_bpm(env, dt, [220]) == pytest.approx(220, abs=.1)
    assert fast_feature_bpm({"Elow": env, "dt": dt}, peaks) == pytest.approx(220, abs=.1)


def test_fast_pulse_is_rejected_when_the_half_time_peak_is_stronger():
    # Addicted 2 Love (Digi-Tizio Mix): 144.4 BPM, 8th-note kicks look like 288.8.
    # The scan's 144.4 peak is stronger than the fast peak; fast confirmation must
    # not override the stronger supported half-time family.
    dt = .01
    t = np.arange(8000) * dt
    phase = (t * 288.8 / 60) % 1
    env = np.exp(-np.minimum(phase, 1 - phase) ** 2 / .004)
    peaks = [(144.4, 2.606), (288.8, 2.354)]
    assert fast_kick_bpm(env, dt) == pytest.approx(288.8, abs=.5)
    assert fast_feature_bpm({"Elow": env, "dt": dt}, peaks) == 0


def test_fast_pulse_is_kept_when_the_fast_peak_is_stronger():
    # A genuine 288 BPM pulse must survive when the fast candidate is the stronger
    # one; the guard only resolves double-time ambiguity.
    dt = .01
    t = np.arange(8000) * dt
    phase = (t * 288.8 / 60) % 1
    env = np.exp(-np.minimum(phase, 1 - phase) ** 2 / .004)
    peaks = [(144.4, 2.2), (288.8, 2.7)]
    assert fast_feature_bpm({"Elow": env, "dt": dt}, peaks) == pytest.approx(288.8, abs=.5)


@pytest.mark.parametrize("width,offset", [(4, .5), (4, 2.25), (8, 3.5), (8, -2.25)])
def test_grid_cells_use_phase_before_quantizing(width, offset):
    from engine import AutoVJEngine

    host = SimpleNamespace(_tick_lock=threading.RLock(),
                           _beat_pos=lambda snap: host.pos,
                           _align_width=lambda snap: width, _bar_off=lambda snap: offset,
                           pos=0.0)
    method = AutoVJEngine.beat_grid_view
    for k in range(width * 3):
        for frac in (.01, .2, .7, .99):
            host.pos = offset + k + frac
            assert method(host, {}) == (k % width, width)


def test_cue_and_performance_bpm_contract(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "EasyRealityCue/src"))
    from ercue.model import bpm_core

    assert (bpm_core.HOP, bpm_core.BPM_MIN, bpm_core.BPM_MAX) == (
        beatgrid.HOP, beatgrid.BPM_MIN, beatgrid.BPM_MAX)
    assert (ROOT / "src/tempo.py").read_bytes() == (
        ROOT / "EasyRealityCue/src/ercue/model/tempo.py").read_bytes()
    for bpm in (128, 210, 220, 240, 300):
        signal = kicks(bpm)
        assert bpm_core.detect_bpm(signal, 22050)[0] == pytest.approx(
            beatgrid.analyze_bpm_only(signal, 22050), abs=1e-6)
    assert bpm_core.selftest()


def test_cue_standalone_selftest_entrypoint(tmp_path):
    import subprocess
    import sys

    result = subprocess.run([sys.executable, "-X", "utf8", str(
        ROOT / "EasyRealityCue/src/ercue/model/bpm_core.py")], cwd=tmp_path,
        capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
