"""Recognition must keep one coherent set of evidence per accepted window."""
from unittest.mock import Mock, patch
import time
import numpy as np
import pytest

import audio_engine as ae
import fp


def single_window(monkeypatch, db, current=-1):
    with patch("threading.Thread.start"):
        engine = ae.AudioEngine()
    engine.set_recognizer(db)
    engine._fp_buf = ae._AudioRing(48000*12)
    engine._fp_buf.write(np.full(48000*10, .1, dtype=np.float32))
    engine.state.running = True
    engine.state.silent_sec = 0
    engine.state.recognized_song_id = current
    engine._recognizer_engine = Mock(current_song_id=current, tentative_song_id=-1,
                                     cand_bar=0, cand_hits=0)
    engine._rec_stop.is_set = Mock(side_effect=[False, True])
    engine._rec_diag = Mock()
    engine._chroma_t = engine._cold_t = time.perf_counter()
    monkeypatch.setattr(ae, "_boost_current_thread", lambda: None)
    monkeypatch.setattr(time, "sleep", lambda *_: None)
    engine._recognize_loop()
    engine._recognizer_engine.tick.assert_called_once()
    return engine


@pytest.mark.parametrize("sid", [0, 1, 1624569847])
def test_locked_refinement_uses_actual_id(monkeypatch, sid):
    db = Mock(last_song_votes={sid: 33}, last_hit_rate=.2, last_hs=[("x", 0)])
    db.match.return_value = sid, 9, 10.
    db.fit_rates.return_value = {sid: (1.04, 18, 220)}
    engine = single_window(monkeypatch, db, sid)
    db.fit_rates.assert_called_once_with(db.last_hs, [sid])
    assert engine._fit_rate == 1.04


def test_long_retry_cannot_leak_its_votes(monkeypatch):
    db = Mock()
    def match(sig, *args, **kwargs):
        sid = 99 if len(sig) > 48000 * 6 else 42
        db.last_song_votes = {sid: 8}
        db.last_song_best = {sid: 3}
        db.last_global_song = sid
        db.last_global_votes = 3
        db.last_hit_rate = .1
        db.last_hs = [("key", sid)]
        return sid, 3, 16.
    db.match.side_effect = match
    engine = single_window(monkeypatch, db)
    assert db.match.call_count == 2
    assert db.last_song_votes == {42: 8}
    assert db.last_hs == [("key", 42)]
    assert db.last_global_song == 42
    assert engine._last_gate_win == "long_fail"


def test_empty_input_resets_evidence(tmp_path):
    db = fp.FingerprintDB(str(tmp_path / "fp.db"))
    try:
        db.last_song_votes = {33: 80}
        assert db.match(None, 44100, hs=[]) == (-1, 0, 0.)
        assert not db.last_song_votes
    finally:
        db.close()


def test_alternate_lead_logged_as_warp():
    assert ae._fp_gate_label(42, 20, 130, 3, 120, .8) == "warp"
    assert ae.fp_lock_gate(42, 20, 130, 3, 120, .8)
