from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel

from i18n import lang, set_lang
from ui_main import MainWindow


pytestmark = pytest.mark.gui


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("locked", [False, True])
def test_last_live_bpm_survives_silence_reanalysis_and_song_change(language, locked, qtbot):
    previous = lang()
    set_lang(language)
    host = SimpleNamespace()
    label = QLabel()
    qtbot.addWidget(label)
    snapshot = {"bpm_display": 220, "bpm_locked": locked}
    try:
        label.setText(MainWindow._bpm_text(host, snapshot))
        assert label.text() == ("BPM 220" if locked else "BPM ≈220")
        for missing in ({}, {"bpm": 0, "analysis_epoch": 1},
                        {"recognized_song_id": 4}, None):
            label.setText(MainWindow._bpm_text(host, missing))
            assert label.text() == "BPM ≈220"
        assert MainWindow._bpm_text(host, {"bpm_display": 152, "bpm_locked": True}) == "BPM 152"
        assert MainWindow._bpm_text(host, {}, prefix="") == "≈152"
    finally:
        set_lang(previous)


def test_library_display_hold_expiry_keeps_an_approximation_without_faking_analysis(monkeypatch):
    import ui_main

    clock = [100.0]
    monkeypatch.setattr(ui_main.time, "time", lambda: clock[0])
    host = SimpleNamespace()
    snapshot = {"lib_bpm": 200.1, "recognized_song_id": 3, "recognized_rate": 1.1}
    original = snapshot.copy()
    assert MainWindow._bpm_text(host, snapshot) == "BPM 200.1"
    assert snapshot == original
    clock[0] += 1
    assert MainWindow._bpm_text(host, {"recognized_song_id": 3}) == "BPM 200.1"
    clock[0] += 10
    assert MainWindow._bpm_text(host, {"recognized_song_id": 3}) == "BPM ≈200.1"
    assert MainWindow._bpm_text(host, {"recognized_song_id": 8}) == "BPM ≈200.1"
    assert MainWindow._bpm_text(host, {"lib_bpm": 128, "recognized_song_id": 8}) == "BPM 128.0"


@pytest.mark.parametrize("bad", [None, "invalid", float("nan"), float("inf"), -1, True])
def test_invalid_bpm_never_erases_or_replaces_the_last_number(bad):
    host = SimpleNamespace()
    assert MainWindow._bpm_text(host, {"bpm_display": 220}) == "BPM ≈220"
    assert MainWindow._bpm_text(host, {"lib_bpm": bad, "bpm_display": bad}) == "BPM ≈220"


@pytest.mark.parametrize("language,expected", [("zh", "BPM 判断中"), ("en", "BPM Listening")])
def test_cold_start_does_not_invent_a_bpm(language, expected):
    previous = lang()
    set_lang(language)
    try:
        assert MainWindow._bpm_text(SimpleNamespace(), {}) == expected
    finally:
        set_lang(previous)


def test_dj_status_uses_engine_tempo_before_audio_cache(qtbot):
    host = SimpleNamespace(_bpm_last_display="99")
    snap = {"bpm_display": 121, "lib_bpm": 110, "dj_bpm": 140, "dj_action": "follow"}
    assert MainWindow._bpm_text(host, snap) == "BPM 140.0 · DJ"
    for action in ("fade", "hold"):
        assert MainWindow._bpm_text(host, dict(snap, dj_action=action)).startswith("DJ · ")
    assert MainWindow._bpm_text(host, {"bpm_display": 128, "bpm_locked": True}) == "BPM 128"
