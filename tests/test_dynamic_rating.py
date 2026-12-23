from types import SimpleNamespace

import pytest

from dynamic_rating import score_from_metrics, motion_for_score
from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER


@pytest.mark.parametrize("value", [None, -1, float("nan"), float("inf"), "bad"])
def test_invalid_analysis_has_no_score(value):
    assert score_from_metrics({"diff": value}, "bg") is None
    assert motion_for_score(None) == ""


@pytest.mark.parametrize("key,step", [
    ("diff", 1), ("flow75", .1), ("act_p90", 2), ("frac30", .01),
    ("local_speed", .1), ("flash", .01), ("jump_rate", .1)])
def test_each_cue_has_a_continuous_response(key, step):
    scores = [score_from_metrics({"diff": 0, "jump_n": 5, key: step*i}, "fg")
              for i in range(25)]
    assert scores[0] == 0
    assert all(0 <= a < b <= 1 for a, b in zip(scores, scores[1:]))


def test_flicker_is_independent_and_a_single_cut_is_not_a_train():
    for role in ("fg", "bg"):
        metrics = {"diff": 4, "jump_n": 1, "jump_rate": 3}
        assert score_from_metrics(metrics, role) == score_from_metrics(
            {"diff": 4, "flicker": True}, role)
        assert score_from_metrics(dict(metrics, jump_n=5), role) > .67


def test_bands_derived_from_persisted_score():
    assert [motion_for_score(s) for s in (.349, .35, .719, .72)] == [
        DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_MID, DYNAMIC_HIGH]


def test_rating_follows_music_thresholds(monkeypatch):
    import sections
    monkeypatch.setattr(sections, "TIER_LO", .25)
    monkeypatch.setattr(sections, "TIER_HI", .8)
    assert [motion_for_score(s) for s in (.249, .25, .79, .8)] == [
        DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_MID, DYNAMIC_HIGH]


def test_worker_persists_continuous_score_and_independent_flash_tag():
    from media_manager import MediaItem
    from scan_versions import VIDEO_SCAN_VERSION
    from ui_workers import DynTagScanThread

    class Config(dict):
        @property
        def data(self):
            return self

    cfg = Config(clip_tags={}, clip_score={}, clip_roles={}, clip_scanned={})
    worker = SimpleNamespace(main=SimpleNamespace(cfg=cfg))
    item = SimpleNamespace(path="fixture.mov", manual_tags=[], disabled_tags=[])
    scores = []
    for speed in (1.5, 1.8, 2.1):
        metrics = {"diff": 2, "local_speed": speed, "flicker": True}
        DynTagScanThread._apply_scan(worker, item, ("video", metrics, .1, True))
        assert item.score == cfg["clip_score"][item.path] == score_from_metrics(metrics, "fg")
        assert cfg["clip_scan_version"][item.path] == VIDEO_SCAN_VERSION
        assert set(MediaItem.all_tags(item)) == {DYNAMIC_FLICKER, DYNAMIC_MID}
        scores.append(item.score)
    assert scores[0] < scores[1] < scores[2]
