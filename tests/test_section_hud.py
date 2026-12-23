"""Song-section status never inherits the material scheduler's count."""
from types import SimpleNamespace as NS

import pytest

from i18n import Tf
from show_tick import snapshot_ui
from ui_main import MainWindow


@pytest.fixture
def engine():
    return NS(_phase_set=lambda _: None,
              _sec_info={"state": "ok", "sid": 8, "sec": 4.0},
              _sec_last_song_id=8, _sec_last_sec=4., _sec_idx=0,
              _sec_list=[{"t0": 0.}, {"t0": 8.}], _sec_grid_bl=.5,
              _song_grid_lookup={}, _due_kind="beat", _bu_countdown=32,
              switch_countdown=lambda _: 0, phrase_countdown=lambda _: None,
              beat_grid_view=lambda _: None, grid_segment_info=lambda _: None)


def sample(engine, **snap):
    engine._ui_snap = {}
    snapshot_ui(engine, snap)
    assert engine._ui_snap["switch_cd"] == 0
    assert engine._ui_snap["build_up_cd"] == 32
    return engine._ui_snap["section_cd"]


def test_song_time_unrounded_independent_of_switch(engine):
    assert sample(engine, bpm=220, recognized_rate=1.3) == 8
    engine._sec_last_sec = 3.999
    assert sample(engine) == 9
    engine._sec_last_sec = 7.999
    assert sample(engine) == 1
    engine._sec_last_sec = 8.
    assert sample(engine) is None


def test_tempo_change_inside_section(engine):
    engine._song_grid_lookup[8] = {"beat_len": .25, "segments": [
        {"t0": 0., "beat_len": .4}, {"t0": 6., "beat_len": .5}]}
    assert sample(engine) == 9
    engine._sec_last_sec = 6.
    assert sample(engine) == 4
    engine._song_grid_lookup[8].pop("segments")
    assert sample(engine) == 8


@pytest.mark.parametrize("snap", [{"dj_loop": True}, {"dj_action": "hold"}, {"dj_action": "fade"}])
def test_dj_suspend(engine, snap):
    assert sample(engine, **snap) is None


@pytest.mark.parametrize("updates", [
    {"_sec_info": {"state": "lost"}}, {"_sec_last_song_id": 9}, {"_sec_list": []},
    {"_sec_idx": 1}, {"_sec_idx": -1}, {"_sec_grid_bl": 0.}, {"_sec_grid_bl": "bad"},
    {"_sec_last_sec": float("nan")}, {"_sec_list": [{}, {}]},
])
def test_no_reliable_next_section(engine, updates):
    vars(engine).update(updates)
    assert sample(engine) is None


def test_huds_change_on_section_only():
    left, right = [], []
    win = NS(engine=NS(running=True), _hud_base="mode\nsong",
             preview_panel=NS(update_hud=left.append),
             output_studio=NS(set_hud=right.append))
    for count in (8, 8, 7, None):
        MainWindow._refresh_build_up_hud(win, {"section_cd": count, "switch_cd": 0})
    assert left == right == [
        "mode" + Tf("  |  距下一段 {} 拍", 8) + "\nsong",
        "mode" + Tf("  |  距下一段 {} 拍", 7) + "\nsong",
        "mode\nsong"]
