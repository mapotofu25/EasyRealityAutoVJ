"""Actual DXV writes and error paths in a disposable library."""
from types import SimpleNamespace as NS
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

import proxy_convert as pc
import proxy_plan as pp


@pytest.fixture
def setup(tmp_path, monkeypatch):
    src = tmp_path / "same.mp4"
    src.write_bytes(b"keep original")
    it = NS(path=str(src), kind="video",
            _proxy_meta=dict(codec="h264", pf="yuv420p", w=3840, h=2160,
                             dur=.1, fps=30000/1001, frames=3))
    job, _ = pp._classify(it)
    worker = pc.ProxyConvertWorker([job], NS(engine=NS(running=False)), str(tmp_path / "lib"))
    def frames(job):
        for i in range(3):
            frame = np.full((12, 16, 4), i * 50, np.uint8)
            frame[..., 3] = 255
            yield frame
    monkeypatch.setattr(pc, "_iter_bgra", frames)
    yield src, worker, job
    assert src.read_bytes() == b"keep original"
    assert not list(tmp_path.rglob("*.tmp.mov"))


def test_proxy_separate_and_reusable(setup):
    src, worker, job = setup
    ok, _, dst, meta = worker._run_one(0, job)
    assert ok, meta
    assert not meta["overwrite"] and job["item"].proxy_path == dst
    assert Path(dst).parent == src.parent / "lib" / "已转码" / "external"
    with av.open(dst) as movie:
        stream = movie.streams.video[0]
        assert (stream.width, stream.height) == (1920, 1080)
        assert stream.average_rate == Fraction(30000, 1001)
        assert len(list(movie.decode(stream))) == 3
    assert not pp.build_plan([job["item"]], "again")["jobs"]
    previous = Path(dst).read_bytes()
    other, _ = worker._convert_one(job, 0)
    assert other != dst
    assert Path(dst).read_bytes() == previous


@pytest.mark.parametrize("failure", ["space", "cancel", "short", "decoder", "late_alpha"])
def test_no_partial_proxy(setup, failure, monkeypatch):
    src, worker, job = setup
    if failure == "space":
        space = iter((2**30, 0))
        monkeypatch.setattr(pc.shutil, "disk_usage", lambda _: NS(free=next(space)))
    elif failure == "cancel":
        worker.stop()
    elif failure == "short":
        job["source_frames"] += 1
    elif failure == "late_alpha":
        def late(job):
            yield np.full((12, 16, 4), 255, np.uint8)
            yield np.full((12, 16, 4), 90, np.uint8)
        monkeypatch.setattr(pc, "_iter_bgra", late)
    else:
        def corrupt(job):
            yield np.full((12, 16, 4), 255, np.uint8)
            raise ValueError("bad frame")
        monkeypatch.setattr(pc, "_iter_bgra", corrupt)
    with pytest.raises((OSError, RuntimeError, ValueError)):
        worker._convert_one(job, 0)
    assert not list(src.parent.rglob("*.mov"))


@pytest.mark.parametrize("mode", ["copy", "move", "link", "busy", "late_busy", "legacy"])
def test_library_policy(tmp_path, monkeypatch, mode):
    from proxy_policy import remember_import, restore_imports
    from media_service import record_proxy
    src = tmp_path / "in-library.mp4"
    src.write_bytes(b"source")
    item = NS(path=str(src), kind="video", _reference_only=mode == "link")
    data = {}
    if mode != "legacy":
        remember_import(data, item)
    it = NS(path=str(src), kind="video", _thumb_path=lambda ext: str(tmp_path / ("none" + ext)),
            _proxy_meta=dict(codec="h264", pf="yuv420p", w=3840, h=2160, dur=1., fps=30., frames=1))
    restore_imports(data, {it.path: it})
    job, _ = pp._classify(it)
    worker = pc.ProxyConvertWorker([job], NS(engine=NS(running=False)), str(tmp_path))
    busy = iter((mode == "busy", mode == "late_busy"))
    monkeypatch.setattr(worker, "_path_in_use", lambda _: next(busy))
    monkeypatch.setattr(pc, "_iter_bgra", lambda _: iter([np.full((8, 8, 4), 255, np.uint8)]))
    ok, _, dst, meta = worker._run_one(0, job)
    assert ok, meta
    expected = mode in ("copy", "move", "legacy")
    assert meta["overwrite"] is expected
    assert (src.read_bytes() != b"source") is expected
    assert (Path(dst) == src) is expected
    record_proxy(data, {it.path: it}, it.path, dst, meta)
    assert (it.proxy_path is None) is expected
    if mode == "link":
        assert data["proxy_meta"][it.path]["reference_only"] is True

def test_cannot_replace_a_different_file_that_arrived_during_encoding(tmp_path):
    src = tmp_path / "local.mp4"
    src.write_bytes(b"old")
    item = NS(path=str(src))
    worker = pc.ProxyConvertWorker([], NS(engine=NS(running=False)), str(tmp_path))
    job = dict(item=item, path=str(src), uhd=True)
    original = pc._source_identity(src)
    tmp = tmp_path / "output.tmp.mov"
    tmp.write_bytes(b"encoded")
    src.write_bytes(b"new user file")
    with pytest.raises(RuntimeError, match="源文件已变化"):
        worker._commit(job, str(tmp), str(src), True, original)
    assert src.read_bytes() == b"new user file"
