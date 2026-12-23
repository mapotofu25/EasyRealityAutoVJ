"""Scan acceleration must be optional and never persist a partial GPU pass."""
from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest.mock import Mock
import threading

import numpy as np
import pytest

import scan_gpu
import tagger
from ui_workers import DynTagScanThread


def worker(live):
    return NS(main=NS(engine=NS(running=live)), _decode_threads=2,
              _live_slots=threading.BoundedSemaphore(2), isInterruptionRequested=lambda: False)


def test_real_worker_auto_switch_and_cpu_restart(monkeypatch):
    w = worker(False)
    item = NS(kind="video", path="x.mp4")
    calls = []

    def gpu(path, threads, cancel, analyze, available):
        calls.append("gpu")
        assert available()
        w.main.engine.running = True
        assert not available()
        raise RuntimeError("show started")

    def cpu(path, threads):
        calls.append("cpu")
        return NS(isOpened=lambda: False, release=lambda: None)

    monkeypatch.setattr(scan_gpu, "scan", gpu)
    monkeypatch.setattr(tagger, "_open_analysis_capture", cpu)
    for _ in range(2):
        assert DynTagScanThread._scan_one(w, item)[1] == {}
    assert calls == ["gpu", "cpu", "cpu"]
    assert w._live_slots.acquire(False) and w._live_slots.acquire(False)


def test_cancel_during_gpu_failure_does_not_restart(monkeypatch):
    monkeypatch.setattr(scan_gpu, "scan", Mock(side_effect=ValueError("driver error")))
    cpu = Mock(side_effect=AssertionError("should not open"))
    monkeypatch.setattr(tagger, "_open_analysis_capture", cpu)
    assert tagger.Tagger.analyze_dynamic("x", "video", True, True,
                                         cancelled=lambda: True, acceleration=True)[-1] == {}
    cpu.assert_not_called()


def test_incomplete_gpu_result_discarded(monkeypatch):
    import av
    from contextlib import nullcontext
    stream = NS(width=1920, height=1080, frames=100, average_rate=30,
                codec_context=NS(name="dxv"))
    monkeypatch.setattr(av, "open", lambda *_, **kw: nullcontext(NS(streams=NS(video=[stream]))))
    import cv2
    cap = NS(isOpened=lambda: True, release=lambda: None,
             get=lambda key: 30 if key == cv2.CAP_PROP_FPS else 100,
             read=lambda: (True, np.zeros((1080, 1920, 3), np.uint8)))
    monkeypatch.setattr(tagger, "_open_analysis_capture", lambda *_: cap)
    monkeypatch.setattr(scan_gpu, "_retry_after", 0)
    monkeypatch.setattr(scan_gpu, "PixelStats", lambda *_: NS(ctx=NS(error="GL_NO_ERROR")))
    with pytest.raises(ValueError, match="incomplete"):
        scan_gpu.scan("video", 2, None, lambda *_: ({"frames": 99},), lambda: True)


def test_compute_gray_and_stride():
    import cv2
    with ExitStack() as stack:
        try:
            gpu = scan_gpu.PixelStats(stack, 320, 180)
        except (ImportError, RuntimeError) as exc:
            pytest.skip(str(exc))
        rng = np.random.default_rng(172)
        prev = ref = None
        for index in range(4):
            bgr = rng.integers(0, 256, (180, 320, 3), dtype=np.uint8)
            g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            stats = gpu.dispatch(bgr, 0, index % 2 == 0)
            np.testing.assert_array_equal(gpu.gray(), g)
            assert stats[0] == g.mean()
            assert stats[3] == (g[::4, ::4] > 200).mean()
            if prev is not None:
                assert stats[1] == cv2.absdiff(prev, g).mean()
                assert stats[2] == cv2.absdiff(ref, g).mean()
            prev = g
            if index % 2 == 0:
                ref = g


@pytest.mark.parametrize("w,h", [(1280, 720), (1920, 1080), (3840, 2160), (1280, 754), (320, 180)])
def test_identical_gray_reduction_and_decoder_guard(w, h):
    import cv2
    with ExitStack() as stack:
        try:
            gpu = scan_gpu.PixelStats(stack, w, h)
        except (ImportError, RuntimeError) as exc:
            pytest.skip(str(exc))
        rng = np.random.default_rng(236)
        frame = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        frame[:, :32:2] = 100
        frame[:, 1:32:2] = 101
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gpu.reference = g.copy()
        stats = gpu.dispatch(frame, 0, True)
        assert stats[0] == g.mean()
        source = g if h % 90 == w % 160 == 0 else g.astype(np.float32)
        small = cv2.resize(source, (160, 90), interpolation=cv2.INTER_AREA)
        np.testing.assert_array_equal(small, gpu.flow_image())
        gpu.reference = g.copy()
        gpu.reference[-1, -1] ^= 1
        with pytest.raises(ValueError, match="differs"):
            gpu.dispatch(frame, 0, True)
