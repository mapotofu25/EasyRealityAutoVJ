"""Causal feature replay and isolation from existing audio scheduling fields."""
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import numpy as np
import pytest

from live_section import LiveSectionEstimator, SectionEstimate


BASE = dict(energy=0.25, bass_share=0.25, kick_rate=0.4,
            kick_impact=1.0, brightness=0.15, rms=0.1)
DROP = dict(energy=0.85, bass_share=0.65, kick_rate=2.5,
            kick_impact=4.0, brightness=0.22, rms=0.15)


class Replay:
    def __init__(self):
        self.estimator = LiveSectionEstimator()
        self.now = 1000.0

    def play(self, seconds, features):
        labels = []
        for i in range(round(seconds * 4)):
            values = features(i / 4) if callable(features) else features
            labels.append(self.estimator.update(self.now, **values).label)
            self.now += 0.25
        return labels


def test_build_drop_and_breakdown_are_confirmed_and_drop_is_not_six_second_event():
    stream = Replay()
    assert stream.play(10, BASE)[-1] == "steady"
    build = lambda t: dict(BASE, energy=0.25 + t * 0.035, brightness=0.15 + t * 0.012)
    assert "build" in stream.play(12, build)
    labels = stream.play(20, DROP)
    assert labels[0] != "drop"  # never announce the transition on its first transient
    assert "unknown" in labels[:4]
    assert "drop" in labels[:24]
    assert labels[-1] == "drop"
    assert stream.play(15, dict(BASE, kick_rate=0.2))[-1] == "breakdown"


@pytest.mark.parametrize("features", [
    lambda t: dict(BASE, energy=0.25 + t * 0.025),  # volume ramp, unchanged texture
    lambda t: dict(DROP, bass_share=0.15 + t * 0.025),  # restore bass through EQ
])
def test_gain_or_eq_change_alone_does_not_claim_build_or_drop(features):
    stream = Replay()
    stream.play(10, features(0))
    assert not {"build", "drop"}.intersection(stream.play(20, features))


def test_fake_drop_shorter_than_confirmation_never_becomes_confirmed_drop():
    stream = Replay()
    stream.play(10, BASE)
    labels = stream.play(1, DROP) + stream.play(10, BASE)
    assert "drop" not in labels


def test_dense_audio_at_cold_start_does_not_invent_unheard_drop_entry():
    stream = Replay()
    labels = stream.play(12, DROP)
    assert labels[0] == "unknown" and labels[-1] == "steady"
    assert "drop" not in labels


def test_jump_to_ambiguous_audio_and_capture_gap_discard_old_label():
    stream = Replay()
    stream.play(10, BASE)
    assert stream.play(10, DROP)[-1] == "drop"
    assert stream.play(2, dict(BASE, energy=0.5, kick_rate=1.05))[-1] == "unknown"
    stream.now += 3.0
    assert stream.play(1, DROP) == ["unknown"] * 4
    assert len(stream.estimator._history) == 4


def test_silence_restart_clock_reversal_and_invalid_features_reset_history():
    stream = Replay()
    stream.play(10, BASE)
    assert stream.play(10, DROP)[-1] == "drop"
    assert stream.play(2, dict(BASE, rms=0.0))[-1] == "silent"
    assert stream.play(1, DROP) == ["unknown"] * 4
    stream.now -= 100.0
    assert stream.play(0.25, DROP) == ["unknown"]
    result = stream.estimator.update(stream.now, **dict(DROP, energy=float("nan")))
    assert result == SectionEstimate() and not stream.estimator._history


def test_history_and_update_rate_are_bounded():
    stream = Replay()
    stream.play(600, BASE)
    assert len(stream.estimator._history) <= 81
    estimate = stream.estimator.estimate
    assert stream.estimator.update(estimate.updated_at + 0.01, **DROP) is estimate
    with pytest.raises(FrozenInstanceError):
        estimate.label = "drop"


def test_silence_does_not_bypass_four_hz_sampling_when_history_is_empty():
    detector = LiveSectionEstimator()
    updates = {detector.update(1000 + i * 0.01, **dict(BASE, rms=0)).updated_at
               for i in range(201)}
    assert len(updates) <= 9
    assert detector.estimate.label == "silent" and not detector._history


@pytest.mark.parametrize("bpm", [60, 128, 175, 200, 220, 240, 260, 300])
@pytest.mark.parametrize("offset", [0.0, 0.037])
def test_beat_gaps_do_not_erase_context_or_alias_into_silence(bpm, offset):
    detector = LiveSectionEstimator()
    labels = []
    for index in range(1601):
        elapsed = index * 0.01
        # Feed every capture block, including the sound between 4 Hz samples.
        phase = (elapsed + offset) % (60 / bpm)
        rms = 0.1 if phase < 0.08 else 0.0
        labels.append(detector.update(1000 + elapsed, **dict(DROP, rms=rms)).label)
    assert "silent" not in labels
    assert labels[-1] == "steady"
    assert detector._history[-1].at - detector._history[0].at >= 15


def test_short_silence_preserves_drop_but_sustained_silence_discards_it():
    stream = Replay()
    stream.play(10, BASE)
    assert stream.play(10, DROP)[-1] == "drop"
    assert "silent" not in stream.play(0.5, dict(DROP, rms=0))
    assert stream.play(0.25, DROP)[-1] == "drop"
    assert stream.play(2, dict(BASE, rms=0))[-1] == "silent"
    assert not stream.estimator._history
    assert stream.play(1, DROP) == ["unknown"] * 4


def test_missing_capture_blocks_do_not_count_as_observed_silence():
    detector = LiveSectionEstimator()
    for elapsed in (0, 0.25, 1.25):
        detector.update(1000 + elapsed, **dict(BASE, rms=0))
    assert detector.estimate.label != "silent"
    for elapsed in (1.5, 1.75, 2, 2.25):
        detector.update(1000 + elapsed, **dict(BASE, rms=0))
    assert detector.estimate.label == "silent"


@pytest.mark.parametrize("sr, block", [(48000, 1024), (44100, 1323)])
@pytest.mark.parametrize("bpm", [128, 200, 220, 240, 300])
def test_pcm_kicks_with_quiet_gaps_keep_section_context(monkeypatch, sr, block, bpm):
    import audio_engine

    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    for index in range(round(12 * sr / block)):
        positions = (np.arange(block) + index * block) / sr
        phase = positions % (60 / bpm)
        pcm = 0.8 * np.sin(2 * np.pi * 65 * phase) * np.exp(-phase / 0.03)
        pcm[phase >= 0.10] = 0
        now[0] = 1000 + positions[-1]
        analyzer.feed(pcm.astype("float32")[:, None], state)
        assert state.display_section.label != "silent"
    history = analyzer._display_section._history
    assert history[-1].at - history[0].at > 11


def test_display_estimator_cannot_change_existing_audio_fields(monkeypatch):
    import audio_engine

    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzers = [audio_engine._Analyzer(48000) for _ in range(2)]
    states = [audio_engine.AudioState() for _ in range(2)]
    analyzers[1]._display_section = SimpleNamespace(
        update=lambda *args, **kwargs: SectionEstimate("drop", now[0]))
    rng = np.random.default_rng(14)
    for i in range(100):
        samples = (rng.standard_normal((1024, 1)) * (0.04 if i < 50 else 0.16)).astype("float32")
        for analyzer, state in zip(analyzers, states):
            analyzer.feed(samples, state)
        snapshots = [state.snapshot() for state in states]
        estimates = [snap.pop("display_section") for snap in snapshots]
        assert snapshots[0] == snapshots[1]
        assert estimates[1]["label"] == "drop"
        now[0] += 1024 / 48000
    assert analyzers[0]._display_section.estimate.updated_at > 1000
    import json
    json.dumps(states[0].snapshot())
    states[0].snapshot()["display_section"]["label"] = "modified"
    assert states[0].snapshot()["display_section"]["label"] != "modified"


def test_source_restart_clears_display_before_new_capture():
    from audio_engine import AudioEngine, AudioState

    state = AudioState()
    state.running = True
    state.display_section = SectionEstimate("drop", 1000)
    engine = SimpleNamespace(state=state, _gen=1, _submit=lambda task: None)
    AudioEngine.start(engine)
    assert not state.running and state.display_section == SectionEstimate()


def test_real_pcm_silence_and_stationary_tone_reach_status_without_song_identity(monkeypatch):
    import audio_engine

    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0] + 10000))
    analyzer, state = audio_engine._Analyzer(48000), audio_engine.AudioState()
    for index in range(round(12 * 48000 / 1024)):
        positions = (np.arange(1024) + index * 1024) / 48000
        pcm = np.zeros(1024) if positions[0] < 2 else 0.08 * np.sin(2 * np.pi * 220 * positions)
        analyzer.feed(pcm.astype("float32")[:, None], state)
        if 1.5 < positions[0] < 2:
            assert state.snapshot()["display_section"]["label"] == "silent"
        now[0] += 1024 / 48000
    snapshot = state.snapshot()
    assert snapshot["recognized_song_id"] == -1
    detector = analyzer._display_section
    ranges = {name: round(max(getattr(f, name) for f in detector._history if f.at > now[0] - 4)
                         - min(getattr(f, name) for f in detector._history if f.at > now[0] - 4), 3)
              for name in ("energy", "bass", "kicks", "bright")}
    assert snapshot["display_section"]["label"] == "steady", str(ranges)
    assert now[0] - snapshot["display_section"]["updated_at"] < 0.3
