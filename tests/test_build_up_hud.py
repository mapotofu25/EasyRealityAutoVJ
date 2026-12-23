"""Build Up uses the same song position and marker selection as the live effect."""
from types import SimpleNamespace as NS

from engine import AutoVJEngine
from i18n import T, Tf
from show_tick import snapshot_ui
from ui_main import MainWindow


def test_bad_records_do_not_create_a_show_at_zero():
    from build_up_timing import markers
    broken = [{}, {"start": -1}, {"start": False}, {"start": "nan"},
              {"start": 2, "beats": 0}, {"start": 4, "beats": float("inf")}]
    assert markers({"build_ups": broken + [{"start": 0}]}) == [{"start": 0., "beats": 32}]


def test_build_up_preview_and_live_marker(monkeypatch):
    monkeypatch.setattr("build_up_timing.time.perf_counter", lambda: 100.)
    host = NS(running=True, _song_grid_lookup={
        1: {"beat_len": .4, "build_ups": [{"start": 30}, {"start": 2}]},
        2: {"beat_len": .5, "build_up": {"start": 9}},
        3: {"beat_len": .5, "sections": [{"type": "build"}]}},
        _phase_set=lambda _: None, switch_countdown=lambda _: None,
        phrase_countdown=lambda _: None, beat_grid_view=lambda _: None,
        grid_segment_info=lambda _: None)
    snap = dict(recognized_song_id=1, recognized_t=100., level=.9)

    def sample(pos, mode="energy"):
        snap["recognized_offset"] = pos
        AutoVJEngine._build_up_flash_alpha(host, snap, mode)
        host._ui_snap = {}
        snapshot_ui(host, snap)
        return host._ui_snap["build_up_cd"]

    assert sample(0.) == 5
    assert sample(1.6) == 1
    assert sample(2.) == 0 and host._bu_effect
    assert sample(14.8) == 38
    assert sample(30.) == 0
    assert sample(43.) is None
    assert sample(0., "off") is None
    assert sample(0., "flash") == 5
    snap.update(recognized_song_id=2, recognized_t=99., recognized_rate=1.5)
    assert sample(6.) == 3
    snap["silent_sec"] = 2.
    assert sample(6.) is None
    snap.update(silent_sec=0., recognized_t=0.)
    host._sec_last_song_id, host._sec_last_sec = 2, 8.7
    assert sample(-1.) == 1
    snap["recognized_song_id"] = 3
    assert sample(0.) is None
    snap["recognized_song_id"] = -1
    assert sample(0.) is None


def test_both_preview_huds_hide_stale_countdowns():
    left, right = [], []
    win = NS(engine=NS(running=True), _hud_base="HUD",
             preview_panel=NS(update_hud=left.append),
             output_studio=NS(set_hud=right.append))
    for count in [32, 32, 1, 0, None]:
        MainWindow._refresh_build_up_hud(win, {"build_up_cd": count})
    assert left == right == [
        "HUD\n" + Tf("距下一次 Build Up 演出还有 {} 拍", 32),
        "HUD\n" + Tf("距下一次 Build Up 演出还有 {} 拍", 1),
        "HUD\n" + T("Build Up 演出中"), "HUD"]
    MainWindow._refresh_build_up_hud(win, {"build_up_cd": 8})
    win.engine.running = False
    MainWindow._refresh_build_up_hud(win, {"build_up_cd": 8})
    assert left[-1] == right[-1] == "HUD"
