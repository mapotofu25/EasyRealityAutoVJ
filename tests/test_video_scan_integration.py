"""Integration boundaries for video analysis and live selection."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from engine import AutoVJEngine
from media_manager import MediaItem
from match_engine import match_clips, score_of
from tags_def import DYNAMIC_FLICKER as F, DYNAMIC_LOW as L, DYNAMIC_MID as M, DYNAMIC_HIGH as H
from ui_workers import DynTagScanThread, is_scanned


def fixture():
    item = MediaItem("clip.mp4")
    item.tags, item.score = [L], .1
    item.manual_tags, item.disabled_tags = [F], [H]
    state = dict(clip_score={item.path: .1}, clip_tags={item.path: [L]},
                 clip_tags_manual={item.path: [F]}, clip_tags_disabled={item.path: [H]},
                 clip_scan_version={item.path: "1.9"}, clip_scanned={item.path: True})
    worker = NS(main=NS(cfg=NS(data=state)))
    return item, state, worker


@pytest.mark.parametrize("metrics", [{}, {"diff": -1}, {"frames": 1485, "missing_frames": 1515, "diff": 2}])
def test_decode_failures_do_not_overwrite(metrics):
    item, state, worker = fixture()
    before = deepcopy(state)
    result = DynTagScanThread._apply_scan(worker, item, ("video", metrics, .2, False))
    assert result[0] in ("failed", "truncated")
    assert state == before and item.score == .1 and set(item.all_tags()) == {L, F}
    new = MediaItem("new.mp4")
    assert DynTagScanThread._apply_scan(worker, new, None)
    assert not is_scanned(new) and state == before


@pytest.mark.parametrize("missing", [0, 1])
def test_rescan_keeps_manual_decisions(missing):
    item, state, worker = fixture()
    result = DynTagScanThread._apply_scan(worker, item, ("video", dict(
        frames=2375-missing, missing_frames=missing, diff=2, local_speed=1.8), .1, True))
    assert result == (("partial", 2374, 2375) if missing else None)
    assert state["clip_scan_version"][item.path] == "1.6"
    assert state["clip_tags_manual"][item.path] == item.manual_tags == [F]
    assert state["clip_tags_disabled"][item.path] == item.disabled_tags == [H]
    assert M in item.all_tags() and F in item.all_tags()
    item.manual_tags.append(L)
    assert set(item.all_tags()) == {L, F}


def test_manual_build_cannot_draw_exploration_or_warm_high(monkeypatch):
    from test_auto_pool_variety import scene
    host, layer, clips, _, _ = scene(monkeypatch, [H]*12 + [M]*6 + [L]*10)
    host._bu_active = True
    host._sec_info = dict(state="ok", type="build", tier="mid", material_tier="mid",
                          allow_flash=False, flash_policy="deny")
    layer._presec_path = clips[0].path
    clips[-1].all_tags = lambda: [M, F]
    layer._auto_played = {c.path: i+1 for i,c in enumerate(clips[12:18])}
    host._refresh_auto_layers({"energy": .5}, force_tier="mid", presec=True)
    assert len(layer.clips) == 4 and all(c.all_tags() == [M] for c in layer.clips)
    layer.close_all()


def test_flash_is_not_a_tier_and_low_energy_never_leaks():
    from test_missing_media import media
    low = media("f", [L, F])
    high = media("h", [H])
    assert score_of(low) == .2
    assert not match_clips(.71, {"f": low}, tier="high")
    assert not match_clips(.31, {"f": low})
    assert match_clips(.95, {"f": low, "h": high}, prefer_flash=True)[0] is high


def test_high_energy_bias_does_not_override_deny(monkeypatch):
    from test_missing_media import media
    clips = {"a": media("a", [H]), "b": media("b", [H, F])}
    monkeypatch.setattr("match_engine.random.random", lambda: .5)
    assert match_clips(.84, clips)[0].path == "a"
    assert match_clips(.85, clips)[0].path == "b"
    assert match_clips(.95, clips, allow_flash=False) == [clips["a"]]


@pytest.mark.parametrize("with_table", [False, True])
def test_manual_marker_overrides_high_energy_for_32_beats(with_table):
    host = AutoVJEngine.__new__(AutoVJEngine)
    host._song_grid_lookup = {1: {"beat_len": .5, "build_ups": [{"start": 4}]}}
    host._sections_for_sid = lambda sid: ([dict(t0=0, t1=40, energy=.96, name="Intro",
                                              type="intro", tier="high")] if with_table else [])
    host._sec_seen_path = host._sec_path = "song"
    host._sec_applied_idx = -1
    host._sec_reset_n = 0
    host._sec_why = ""
    host.layers = []
    host._apply_section_switch = Mock()
    host._section_log = Mock()
    host._cue_pos_tracker = NS(beat_len=.5)
    for t in (4., 19.99, 20.):
        snap = dict(energy=.96, dj_active=True, dj_cue=(1, t))
        host._section_tick(snap)
        if t < 20.:
            assert host._sec_info["name"] == "Build Up 演出"
            assert host._sec_info["material_tier"] == "mid"
            assert not host._sec_info["allow_flash"]
            assert host._sec_energy == .5 and snap["energy"] == .96
        else:
            assert not host._bu_active
            assert host._sec_energy == (.96 if with_table else None)


@pytest.mark.gui
def test_scan_retry_only_failed(qtbot):
    from PySide6.QtWidgets import QMainWindow, QPushButton
    from scan_review import ScanReview
    from media_workflows import MediaWorkflowController
    win = QMainWindow()
    win.engine = NS(running=False)
    win.scan_tags = Mock()
    win.cfg = NS(data={}, save=Mock())
    win.library = {p: MediaItem(p) for p in ("bad.mov", "few.mov")}
    qtbot.addWidget(win)
    worker = NS(scan_issues={"bad.mov": ("failed", 0, 0), "few.mov": ("partial", 999, 1000)})
    MediaWorkflowController(win)._show_scan_issues(worker)
    box = win.findChild(ScanReview)
    assert [box.table.item(i, 0).text() for i in range(2)] == ["bad.mov", "few.mov"]
    retry = box.findChild(QPushButton, "retryFailedVideos")
    import shiboken6
    retry.click()
    qtbot.waitUntil(lambda: not shiboken6.isValid(box), timeout=2000)
    win.scan_tags.assert_called_once_with(paths=["bad.mov"])
