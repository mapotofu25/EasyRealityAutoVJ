"""Regression checks for the shared library mutation path."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from engine import Layer
from media_manager import MediaItem
from media_service import change_media, record_proxy


def test_remove_updates_every_reference_and_persisted_layers(tmp_path):
    a, b = [MediaItem(str(tmp_path / name)) for name in ("a.mp4", "b.mp4")]
    old = a.path
    library = {old: a, b.path: b}
    group = {"clips": [old, b.path, old]}
    data = {"ui": {"favorites": [group]}, "clip_tags": {old: ["shared"]},
            "clip_tags_manual": {old: ["manual"]}, "proxy_paths": {old: "p"},
            "proxy_meta": {old: {}}, "video_scan_issues": {old: {}}}
    first, second = Layer("user"), Layer("auto")
    first.clips = [a, b, a]
    first.ensure_clip_xforms()
    expected = dict(first.clip_xforms[1])
    first.cur, first.fixed, first.prev_idx = 1, 2, 0
    second.auto_clips = [b, a]
    second._auto_played = {old: 3, b.path: 4}
    second.recent = second._pool_history = [old, b.path]
    player = Mock()
    second.cache = {old: player}
    second.player = player
    change = change_media(data, library, [first, second], a)
    assert change.layer_indices == (0, 1)
    assert data["library"] == list(library) == group["clips"] == [b.path]
    assert first.to_dict()["clips"] == second.to_dict()["auto_clips"] == [b.path]
    assert first.clip_xforms == [expected]
    assert (first.cur, first.fixed, first.prev_idx) == (0, -1, -1)
    assert second._auto_played == {b.path: 4}
    assert second.recent == second._pool_history == [b.path]
    player.close.assert_not_called()
    assert data["clip_tags"][old] == ["shared"]
    for key in ("proxy_paths", "proxy_meta", "video_scan_issues", "clip_tags_manual"):
        assert old not in data[key]
    with pytest.raises(ValueError):
        change_media(data, library, [], a)


def test_proxy_lifecycle_and_reimport():
    item = SimpleNamespace(path="a.mov", proxy_path=None)
    library = {item.path: item}
    data = {"clip_adj": {item.path: {"x": 2}}, "ui": {"favorites": [{"clips": [item.path]}]}}
    record_proxy(data, library, item.path, "p", {"codec": "dxv"})
    assert data["proxy_paths"][item.path] == item.proxy_path == "p"
    record_proxy(data, library, item.path, "p", {"overwrite": True})
    assert not data["proxy_paths"] and item.proxy_path is None
    change_media(data, library, [], item, reimport=True)
    record_proxy(data, library, item.path, "late", {})
    assert not data["proxy_meta"] and not data["proxy_paths"]
    assert data["clip_adj"][item.path] == {"x": 2}
    assert data["ui"]["favorites"][0]["clips"] == [item.path]

@pytest.mark.parametrize("size", [(320, 240), (1280, 720)])
def test_scan_parity_including_persisted_fields(tmp_path, size):
    import cv2
    import numpy as np
    from media_scan_service import apply_scan
    from tagger import Tagger
    from tags_def import DYNAMIC_FLICKER, DYNAMIC_HIGH

    w, h = size
    path = str(tmp_path / "motion.avi")
    out = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 30.0, size)
    assert out.isOpened()
    try:
        for i in range(36):
            frame = np.full((h, w, 3), 15 if i % 6 else 110, dtype=np.uint8)
            frame[30:h-30, i*5:i*5+120] = (240, 20, 150)
            out.write(frame)
    finally:
        out.release()

    def run(acceleration):
        item = MediaItem(path)
        item.manual_tags, item.disabled_tags = [DYNAMIC_HIGH], [DYNAMIC_FLICKER]
        state = {"clip_tags_manual": {path: item.manual_tags},
                 "clip_tags_disabled": {path: item.disabled_tags},
                 "clip_unverified": {path: True}}
        *_, coverage, metrics = Tagger.analyze_dynamic(
            path, "video", with_coverage=True, with_metrics=True, acceleration=acceleration)
        assert metrics["frames"] == 36
        assert apply_scan(state, item, ("video", metrics, coverage, False)) is None
        return metrics.get("backend"), (state, item.tags, item.manual_tags, item.disabled_tags,
                                        item.score, item.roles, item.scanned, item._has_alpha)

    cpu_backend, expected = run(False)
    backend, actual = run(True)
    assert not cpu_backend and actual == expected
    if w == 320:
        assert not backend
    elif not backend:
        pytest.skip("Accelerator unavailable; CPU fallback equality checked")
    else:
        assert backend == "cpu-gl"
