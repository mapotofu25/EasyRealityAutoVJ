"""Startup rotation and full-scan length recovery."""
import json
import threading
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

import tagger
from auto_pool import record_auto_play, least_recent_clips
from engine import AutoVJEngine, Layer


def restore(data):
    host = SimpleNamespace(layers=[], cfg={"layers": [json.loads(json.dumps(data))]},
                           library={}, _tick_lock=threading.RLock())
    AutoVJEngine.rebuild_from_cfg(host)
    return host.layers[0]


def test_rotation_roundtrip_and_new_play():
    layer = Layer("automatic")
    layer.auto_mode = True
    a, b, c = [SimpleNamespace(path=p) for p in "abc"]
    for clip in (a, b, a):
        record_auto_play(layer, clip)
    data = layer.to_dict()
    record_auto_play(layer, c)
    after = restore(data)
    assert after._auto_played == {"a": 3, "b": 2}
    assert least_recent_clips(after, [a, b, c]) == [c]
    record_auto_play(after, c)
    assert after._auto_played["c"] == 4
    assert least_recent_clips(after, [a, b, c]) == [b]


@pytest.mark.parametrize("history", [None, [], {"a": -3, "b": True, "c": "1"}])
def test_bad_rotation_history_is_harmless(history):
    assert restore({"auto_mode": True, "auto_played": history})._auto_play_serial == 0
    assert restore({"auto_mode": True})._auto_played == {}
    assert restore({"auto_played": {"a": 12}})._auto_played == {}


@pytest.mark.parametrize("total", [0, 6, 12])
def test_unknown_length_retries_and_verifies(monkeypatch, total):
    frames = iter([1, 2, None, 3, 4, 5, 6])
    def read():
        v = next(frames, None)
        return (False, None) if v is None else (True, np.full((32, 32, 3), v, np.uint8))
    cap = SimpleNamespace(isOpened=lambda: True, read=read, release=lambda: None,
                          get=lambda p: 30 if p == cv2.CAP_PROP_FPS else 0)
    monkeypatch.setattr(tagger, "_open_analysis_capture", lambda *args: cap)
    monkeypatch.setattr(tagger, "_verify_frame_count", lambda *args: total)
    metrics = tagger.Tagger.analyze_dynamic("test.mov", "video", True, True)[4]
    if total:
        assert metrics["frames"] == 6
        assert metrics["missing_frames"] == total - 6
    else:
        assert not metrics


def test_vfr_count_uses_real_decoded_frames_and_allows_cancel(tmp_path):
    import av
    path = str(tmp_path / "test.mkv")
    with av.open(path, "w") as c:
        s = c.add_stream("ffv1", rate=25)
        s.width = s.height = 32
        s.pix_fmt = "yuv420p"
        for i in range(12):
            f = av.VideoFrame.from_ndarray(np.full((32, 32, 3), i, np.uint8), format="rgb24")
            f.pts = i * i + 1
            c.mux(s.encode(f))
        c.mux(s.encode())
    assert tagger._verify_frame_count(path, None) == 12
    assert tagger._verify_frame_count(path, lambda: True) == 0


def test_clip_history_never_waits_for_disk_and_does_not_trim(tmp_path, monkeypatch):
    import engine
    path = tmp_path / "clip_calls.log"
    path.write_text("old" + chr(10), encoding="utf8")
    gate, writing = threading.Event(), threading.Event()
    original = engine.open_log
    def slow_log(*args, **kwargs):
        stream = original(*args, **kwargs)
        write = stream.write
        def slow(line):
            writing.set()
            assert gate.wait(3)
            return write(line)
        return SimpleNamespace(write=slow, flush=stream.flush, close=stream.close)
    monkeypatch.setattr(engine, "open_log", slow_log)
    log = engine._LayerHealthLog(str(path), max_lines=10, append_only=True)
    try:
        for i in range(15):
            engine._log_clip_call(log, SimpleNamespace(name="A", clips=[]),
                                  SimpleNamespace(path=f"clip{i}.mov"))
        assert writing.wait(3)
        assert log._q.qsize() == 14
    finally:
        gate.set()
        log.close()
    lines = path.read_text(encoding="utf8").splitlines()
    assert len(lines) == 16 and lines[0] == "old"


def test_scoring_snapshot_does_not_resort_a_stale_winner():
    from match_engine import match_clips
    from tags_def import DYNAMIC_HIGH
    from unittest.mock import Mock
    lib = {p: SimpleNamespace(path=p, kind="video", roles={"bg": True},
                              all_tags=Mock(return_value=[DYNAMIC_HIGH]), score=None)
           for p in ("a", "b")}
    cache = {}
    for excluded in ("a", "b"):
        picked = match_clips(.95, lib, candidate_cache=cache, n=1, exclude_paths=[excluded])
        assert picked[0].path != excluded
    assert all(c.all_tags.call_count == 1 for c in lib.values())
