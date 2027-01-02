"""Tests for out-of-library false-positive rejection while preserving fast in-library locking."""
import time
from unittest.mock import Mock, patch

import numpy as np
import pytest

import audio_engine as ae
from charge_engine import ChargeBarEngine, FpResult, MatchEvent


def _make_engine(monkeypatch, db, *, current=-1, bpm_live=0.0, lib_bpm_map=None, ticks=1):
    with patch("threading.Thread.start"):
        engine = ae.AudioEngine()
    engine.set_recognizer(db)
    engine._fp_buf = ae._AudioRing(48000 * 12)
    engine._fp_buf.write(np.full(48000 * 10, 0.1, dtype=np.float32))
    engine.state.running = True
    engine.state.silent_sec = 0.0
    engine.state.bpm_display = float(bpm_live)
    engine.state.recognized_song_id = current
    if lib_bpm_map is not None:
        engine.set_song_bpm_provider(lambda sid: float(lib_bpm_map.get(int(sid), 0.0)))
    if current >= 0:
        eng = ChargeBarEngine()
        eng.current_song_id = current
        eng.cur_bar = eng.BAR_CAP
        eng.slot_filled = True
        eng._last_leak_t = 100.0
        engine._recognizer_engine = eng
    engine._rec_stop.is_set = Mock(side_effect=[False] * ticks + [True])
    engine._rec_diag = Mock()
    engine._chroma_t = engine._cold_t = time.perf_counter()
    monkeypatch.setattr(ae, "_boost_current_thread", lambda: None)
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    return engine


def test_in_library_strong_track_still_locks_on_first_tick():
    eng = ChargeBarEngine()
    out = eng.tick(FpResult(matched=True, song_id=10, aligned_votes=85, offset_sec=12.0), 100.0)
    assert out.event == MatchEvent.CONFIRMED
    assert eng.current_song_id == 10


def test_in_library_mid_strong_track_requires_time_span_and_locks_fast():
    eng = ChargeBarEngine()
    # Single 45-vote transient cannot instant-lock
    out1 = eng.tick(FpResult(matched=True, song_id=10, aligned_votes=45, offset_sec=12.0), 100.0)
    assert out1.event != MatchEvent.CONFIRMED
    assert eng.current_song_id == -1
    # Rapid 0.35s overlapping tick also does not confirm yet
    out2 = eng.tick(FpResult(matched=True, song_id=10, aligned_votes=45, offset_sec=12.35), 100.35)
    assert out2.event != MatchEvent.CONFIRMED
    # Consistent hit >= 1.0s later confirms quickly
    out3 = eng.tick(FpResult(matched=True, song_id=10, aligned_votes=45, offset_sec=13.05), 101.05)
    assert out3.event == MatchEvent.CONFIRMED
    assert eng.current_song_id == 10


def test_in_library_warped_080x_confirms_within_2s():
    eng = ChargeBarEngine()
    t = 100.0
    off = 20.0
    confirmed_at = None
    for _ in range(10):
        out = eng.tick(FpResult(matched=True, song_id=22, aligned_votes=22, offset_sec=off), t)
        if out.event == MatchEvent.CONFIRMED:
            confirmed_at = t
            break
        t += 0.35
        off += 0.35 * 0.80
    assert confirmed_at is not None
    assert 101.5 <= confirmed_at <= 103.0
    assert eng.current_song_id == 22


def test_out_of_library_rapid_15vote_noise_cannot_spam_switch_window():
    eng = ChargeBarEngine()
    eng.tick(FpResult(matched=True, song_id=1, aligned_votes=120, offset_sec=10.0), 100.0)
    assert eng.current_song_id == 1

    # Simulate 10 rapid 0.35s ticks of a spurious 15-vote hit from the same 4.5s sliding buffer
    t = 100.35
    off = 50.0
    for _ in range(10):
        out = eng.tick(FpResult(matched=True, song_id=99, aligned_votes=15, offset_sec=off), t)
        assert out.event != MatchEvent.CONFIRMED
        assert eng.current_song_id == 1
        t += 0.35
        off += 0.35


def test_in_library_strong_switch_still_fast():
    eng = ChargeBarEngine()
    eng.tick(FpResult(matched=True, song_id=1, aligned_votes=120, offset_sec=10.0), 100.0)
    assert eng.current_song_id == 1

    # Strong incoming library song (80 votes) switches in ~0.7s (2 spaced buckets >= 0.5s)
    eng.tick(FpResult(matched=True, song_id=2, aligned_votes=80, offset_sec=5.0), 101.0)
    assert eng.current_song_id == 1
    out = eng.tick(FpResult(matched=True, song_id=2, aligned_votes=85, offset_sec=5.6), 101.6)
    assert out.event == MatchEvent.CONFIRMED
    assert eng.current_song_id == 2


def test_fp_lock_gate_rejects_scattered_noise_and_scales_long_window():
    # Scattered out-of-library noise: low concentration (15/200=7.5%) and weak single-point lead (15 vs 7)
    assert not ae.fp_lock_gate(42, 15, 200, 7, 190, 0.95)
    # Existing duplicate-version warp case still accepted (20/130=15.4%, 20 vs 3)
    assert ae._fp_gate_label(42, 20, 130, 3, 120, 0.80) == "warp"
    # 9s long window (win_scale=2.0) requires scaled tot/votes for warp
    assert not ae.fp_lock_gate(42, 18, 200, 5, 90, 0.95, win_scale=2.0)
    assert ae._fp_gate_label(42, 25, 260, 5, 100, 0.85, win_scale=2.0) == "warp"
    assert ae._fp_gate_label(42, 103, 300, 10, 120, 0.95, win_scale=2.0) == "strict"


def test_chroma_cold_thresholds_exceed_out_of_library_max():
    assert ae.CHROMA_COLD_GATE > 0.288
    assert ae.CHROMA_COLD_WEAK > 0.229
    assert ae.CHROMA_COLD_LEAD > 0.070
    assert ae.CHROMA_COLD_COOLDOWN >= 0.8


def test_challenger_noise_blocked_while_locked_and_real_crossfade_passes(monkeypatch):
    # Case 1: Locked on song 1, out-of-library audio yields scattered noise on song 99
    db = Mock()
    db.match.return_value = (99, 14, 30.0)
    db.last_song_votes = {99: 150, 88: 140, 1: 4}
    db.last_song_best = {99: 14, 88: 8, 1: 4}
    db.last_hit_rate = 0.94
    db.last_hs = [("h", 0)]
    engine = _make_engine(monkeypatch, db, current=1, bpm_live=140.0, lib_bpm_map={1: 140.0, 99: 140.0}, ticks=1)
    engine._recognize_loop()
    assert engine._last_gate == "none"
    assert engine._recognizer_engine.current_song_id == 1
    assert engine._recognizer_engine.no_match_since is not None

    # Case 2: Locked on song 1, real DJ crossfade into library song 2 (song 1 still loud in mix!)
    db2 = Mock()
    db2.match.return_value = (2, 24, 5.0)
    db2.last_song_votes = {2: 180, 1: 160, 88: 40}
    db2.last_song_best = {2: 24, 1: 20, 88: 4}
    db2.last_hit_rate = 0.90
    db2.last_hs = [("h", 0)]
    engine2 = _make_engine(monkeypatch, db2, current=1, bpm_live=140.0, lib_bpm_map={1: 140.0, 2: 140.0}, ticks=1)
    engine2._recognize_loop()
    # Outgoing song 1 is excluded from competitor lead, so song 2 passes warp gate cleanly!
    assert engine2._last_gate == "warp"


def test_bpm_mismatch_vetoes_new_song_immediately_without_2tick_hold(monkeypatch):
    # Empty slot: song 77 (175 BPM) matches with 85 votes while live audio is 128 BPM
    db = Mock()
    db.match.return_value = (77, 85, 10.0)
    db.last_song_votes = {77: 200}
    db.last_song_best = {77: 85}
    db.last_hit_rate = 0.85   # below CHROMA_BPMVETO_HIT=0.90 so chroma won't override
    db.last_hs = [("h", 0)]
    engine = _make_engine(monkeypatch, db, current=-1, bpm_live=128.0, lib_bpm_map={77: 175.0}, ticks=1)
    engine._recognize_loop()
    assert engine._last_gate == "bpm"
    assert engine._recognizer_engine.current_song_id == -1


def test_locked_song_still_protected_by_bpm_hold(monkeypatch):
    # Already locked on song 77 (142 BPM); live BPM glitches to 198 BPM during breakdown
    db = Mock()
    db.match.return_value = (77, 50, 40.0)
    db.last_song_votes = {77: 160}
    db.last_song_best = {77: 50}
    db.last_hit_rate = 0.85
    db.last_hs = [("h", 0)]
    engine = _make_engine(monkeypatch, db, current=77, bpm_live=198.0, lib_bpm_map={77: 142.0}, ticks=1)
    engine._recognize_loop()
    assert engine._last_gate == "bpm_hold"
    assert engine._recognizer_engine.current_song_id == 77
