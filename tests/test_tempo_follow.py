"""Continuous fader changes must move the clock, not only the BPM label."""
from types import SimpleNamespace

import numpy as np
import pytest

import audio_engine
from engine import content_speed
from tempo_follow import TempoFollower, grid_tempo, recent_rate, retime_beat


def fader_signal(start, end, sr, warmup=12, ramp=60, hold=10):
    t = np.arange(round((warmup + ramp + hold) * sr)) / sr
    b = np.clip(t - warmup, 0, ramp)
    cycles = (start * t + .5 * (end-start) / ramp * b**2
              + (end-start) * np.maximum(t-warmup-ramp, 0)) / 60
    peaks = np.flatnonzero(np.diff(np.floor(cycles), prepend=-1) > 0)
    pcm = np.zeros(len(t), dtype=np.float32)
    kt = np.arange(round(.07 * sr)) / sr
    kick = (.8 * np.sin(2*np.pi*65*kt) * np.exp(-kt/.015)).astype(np.float32)
    for p in peaks:
        stop = min(len(pcm), p+len(kick))
        pcm[p:stop] += kick[:stop-p]
    return pcm


@pytest.mark.parametrize("start,end,sr,block", [
    (128, 140, 44100, 1323), (140, 128, 44100, 1323),
    (220, 232, 44100, 1323), (232, 220, 44100, 1323),
    (196, 206, 44100, 1323), (206, 196, 44100, 1323),
    (128, 140, 48000, 1024), (220, 232, 48000, 1024),
])
def test_fader_ramp_tracks_within_two_bpm_and_preserves_beats(monkeypatch, start, end, sr, block):
    now = [1000.0]
    monkeypatch.setattr(audio_engine, "time", SimpleNamespace(
        perf_counter=lambda: now[0], time=lambda: now[0]+10000))
    analyzer, state = audio_engine._Analyzer(sr, block), audio_engine.AudioState()
    signal = fader_signal(start, end, sr)
    last_count, last_position = 0, 0
    errors, positions = [], []
    for i in range(0, len(signal)-block, block):
        sec = (i+block)/sr
        now[0] = 1000+sec
        # A background window can keep publishing the old tempo while ramping.
        state.bpm_anchor, state.bpm_anchor_t = start, now[0]+10000
        analyzer.feed(signal[i:i+block, None], state)
        expected = start + (end-start) * np.clip((sec-12)/60, 0, 1)
        if 20 <= sec <= 72:
            errors.append(abs(state.bpm-expected))
            assert state.display_section.label != 'build'
        if sec > 78:
            assert state.bpm == pytest.approx(end, abs=.5)
            assert state.bpm_following
            assert content_speed(state.snapshot()) == pytest.approx(end/128, abs=.5/128)
        assert state.beat_count >= last_count
        position = state.beat_count + state.beat_phase
        if sec > 12:
            assert -.12 <= position-last_position < .3
        if 11.99 <= sec <= 12.04 or 71.99 <= sec <= 72.04:
            positions.append((sec, position))
        last_count, last_position = state.beat_count, position
    # 30ms capture envelopes quantize nearby fast kicks; bound the whole ramp,
    # rather than requiring an unrealistically exact instantaneous BPM.
    assert max(errors) < 2.0
    assert len(positions) >= 2
    begin, finish = positions[0], positions[-1]
    expected_beats = (finish[0]-begin[0]) * (start+end) / 120
    assert finish[1]-begin[1] == pytest.approx(expected_beats, abs=1)


@pytest.mark.parametrize("reference,pulse", [(128, 256), (220, 110), (128, 150)])
def test_follow_does_not_change_tempo_family(reference, pulse):
    dt = .02
    t = np.arange(500)*dt
    env = np.exp(-((t % (60/pulse))/.025)**2)
    follower = TempoFollower()
    assert all(follower.update(env, dt, reference, sec) == 0 for sec in range(1, 6))


def test_missing_kicks_expire_short_window_authority():
    dt = .02
    t = np.arange(500)*dt
    env = np.exp(-((t % (60/128))/.025)**2)
    follower = TempoFollower()
    for sec in range(1, 6):
        follower.update(env, dt, 126, sec)
    assert follower.active(5)
    assert follower.update(np.zeros_like(env), dt, 128, 6) == 0
    assert not follower.active(18)
    assert follower.update(env, dt, 0, 9) == 0
    assert not follower.active(9)


@pytest.mark.parametrize("old,new,phase", [(128, 130, .5), (220, 218, .99), (196, 206, 1.02)])
def test_retime_preserves_fractional_beat(old, new, phase):
    now = 1000.0
    last = now-phase*60/old
    adjusted = retime_beat(last, now, old, new)
    assert (now-adjusted)*new/60 == pytest.approx(phase)


def test_content_speed_only_prefers_confirmed_follower():
    snap = dict(bpm=140, bpm_anchor=128, lib_bpm=128, bpm_following=True)
    assert content_speed(snap) == pytest.approx(140/128)
    assert content_speed(snap, sync_on=False) == 1
    snap['bpm_following'] = False
    assert content_speed(snap) == 1


def test_brief_pitch_nudge_does_not_latch_a_new_tempo():
    dt = .01
    t = np.arange(2400)*dt
    bpm = 128*(1+.04*np.exp(-((t-12)/.15)**2))
    cycles = np.cumsum(bpm)*dt/60
    env = np.exp(-((cycles % 1)/.05)**2)
    follower = TempoFollower()
    observed = [follower.update(env[max(0, end-1000):end], dt, 128, end*dt)
                for end in range(1000, len(env), 100)]
    assert observed == [0]*len(observed)


@pytest.mark.parametrize("end", [1.1, .9])
def test_recognized_rate_follows_clean_position_ramp_without_bpm_ratio(end):
    estimator = audio_engine.RateEstimator()
    for t in np.arange(0, 81, .5):
        ramp = np.clip(t-12, 0, 60)
        off = 100+t + .5*(end-1)/60*ramp**2 + (end-1)*max(t-72, 0)
        rate = estimator.update(10, off, 1000+t)
        expected = 1+(end-1)*np.clip((t-12)/60, 0, 1)
        if t > 20:
            assert rate == pytest.approx(expected, abs=.006)
    assert estimator.update(-1, 0, 1100) == 1


def test_short_recognized_rate_rejects_quantized_and_noisy_offsets():
    t = np.arange(0, 16, .5)
    assert recent_rate(list(zip(t, np.floor(t)))) is None
    assert recent_rate(list(zip(t, t+.15*np.cos(3*t)))) is None
    assert recent_rate([(0, 0), (3, 3)]) is None


@pytest.mark.parametrize("bpm", [110, 128, 196, 206, 232, 280])
def test_local_grid_fit_follows_nearby_tempos_without_changing_family(bpm):
    dt = .01
    t = np.arange(600)*dt
    env = np.exp(-((t % (60/bpm))/.025)**2)
    result = grid_tempo({'Elow': env, 'dt': dt}, bpm-2)
    assert result == pytest.approx(bpm, abs=.4)
    assert grid_tempo({'Elow': np.zeros(600), 'dt': dt}, bpm) == 0


def test_dense_energy_uses_onset_grid_instead_of_guessing_from_the_bass_tone():
    dt, bpm = .01, 212
    t = np.arange(600)*dt
    onset = np.exp(-((t % (60/bpm))/.018)**2)
    rng = np.random.default_rng(408)
    energy = 2+onset+rng.uniform(0, 2, len(t))
    features = dict(Elow=energy, dt=dt, flux=onset, flux_low=onset)
    assert grid_tempo(features, 210) == pytest.approx(bpm, abs=.8)


def test_one_background_observation_cannot_confirm_or_stay_fresh_forever():
    follower = TempoFollower()
    zeros = np.zeros(500)
    assert follower.update(zeros, .02, 126, 10.5, (128, 10)) == 0
    assert follower.update(zeros, .02, 126, 11.5, (128, 10)) == 0
    assert not follower.active(11.5)
    assert follower.update(zeros, .02, 126, 12.5, (128, 12)) == pytest.approx(128)
    assert follower.active(12.5)
    assert follower.update(zeros, .02, 126, 18, (128, 12)) == 0
    assert not follower.active(25)


@pytest.mark.parametrize('cancel', ['epoch', 'song', 'stop'])
def test_background_follow_rejects_inflight_observation_after_cancel(monkeypatch, cancel):
    import beatgrid
    import tempo_follow
    from bpm_anchor import BpmAnchor

    state = audio_engine.AudioState()
    state.bpm, state.bpm_locked = 128, True
    anchor = BpmAnchor(state, sr=100)
    anchor.feed(np.ones(600))
    monkeypatch.setattr(beatgrid, 'features', lambda *a: {})
    def compute(*args):
        if cancel == 'epoch':
            state.analysis_epoch += 1
        elif cancel == 'song':
            state.recognized_song_id = 20
        else:
            anchor.stop()
        return 130
    monkeypatch.setattr(tempo_follow, 'grid_tempo', compute)
    assert anchor.follow_once() == 0
    assert state.tempo_observation == (0, 0)


def test_background_follow_is_throttled_and_yields_to_good_capture_pulses(monkeypatch):
    import bpm_anchor
    from bpm_anchor import BpmAnchor

    now = [1000.0]
    monkeypatch.setattr(bpm_anchor, 'time', SimpleNamespace(
        time=lambda: now[0]+10000, perf_counter=lambda: now[0]))
    state = audio_engine.AudioState()
    state.bpm, state.bpm_locked = 128, True
    anchor = BpmAnchor(state, sr=100)
    anchor.feed(np.ones(600))
    assert anchor.follow_due(11000)
    anchor._follow_last_t = 11000
    assert not anchor.follow_due(11001)
    state.tempo_pulse_at = 1000
    assert not anchor.follow_due(11002)
    now[0] = 1003
    assert anchor.follow_due(11003)
    state.silent_sec = 3
    assert not anchor.follow_due(11003)


@pytest.mark.parametrize('rate', [.9, 1.1])
def test_recognized_grid_rate_update_changes_future_speed_without_jump(rate):
    from beatgrid import GridClock

    clock = GridClock()
    clock.update(1, .5, 0, 20, 1, 1000)
    before = clock.pos(1010)
    clock.update_rate(.5, rate, 1010)
    assert clock.pos(1010) == pytest.approx(before)
    assert clock.pos(1011) == pytest.approx(before+rate/.5)
    assert clock.ref_time() == 1000  # No new recognized position was accepted.

