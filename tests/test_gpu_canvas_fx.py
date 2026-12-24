from concurrent.futures import Future
from queue import Queue
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QImage

from engine import AutoVJEngine
from gpu_canvas_fx import CanvasEffects


def image(alpha):
    arr = np.random.default_rng(8).integers(0, 256, (360, 640, 4), dtype=np.uint8)
    if not alpha:
        arr[:, :, 3] = 255
    return QImage(arr.data, 640, 360, 2560, QImage.Format_ARGB32).convertToFormat(
        QImage.Format_ARGB32_Premultiplied)


def pixels(im):
    return np.frombuffer(im.constBits(), np.uint8).reshape(360, 640, 4)


def engine(names, gpu=True):
    cfg = dict(enabled=True, effects={name: dict(on=True, level=35) for name in names})
    plan = dict(postfx_cfg=cfg, mods={}, effects_override=None, seed=3, spectrum=None,
                trail_key="main", reset_trails=False)
    h = SimpleNamespace(_out_cfg=dict(mode="single"),
                        cfg=dict(perf=dict(gpu_decode=gpu)),
                        _prepare_postfx=lambda *a, **kw: plan, _gpu_log=lambda msg: None,
                        _render_note=pytest.fail)
    h._try_gpu_postfx = AutoVJEngine._try_gpu_postfx.__get__(h)
    h.apply = AutoVJEngine._apply_postfx.__get__(h)
    return h


@pytest.mark.parametrize("alpha", [False, True])
def test_real_shader_matches_cpu(alpha, monkeypatch):
    monkeypatch.delenv("AUTOVJ_GPU_POSTFX", raising=False)
    a = image(alpha)
    b = a.copy()
    names = ["bloom", "chromatic", "exposure"]
    engine(names, False).apply({}, canvas=a)
    h = engine(names)
    worker = h._canvas_fx = CanvasEffects()
    try:
        try:
            worker.ready.result(5)
        except Exception as exc:
            pytest.skip(str(exc))
        apply = worker.apply
        monkeypatch.setattr(worker, "apply", lambda *args: apply(*args, timeout=3))
        assert h.apply({}, canvas=b) is None
        assert worker.completed == 1, worker.error
        np.testing.assert_array_equal(pixels(a)[:, :, 3], pixels(b)[:, :, 3])
        assert np.all(pixels(b)[:, :, :3] <= pixels(b)[:, :, 3:])
        assert np.max(np.abs(pixels(a).astype(int) - pixels(b))) <= 3
    finally:
        worker.close()
    assert not worker.thread.is_alive()


def test_late_frame_never_replaces_new_screen():
    worker = CanvasEffects.__new__(CanvasEffects)
    worker.jobs = Queue(maxsize=1)
    worker.ready = Future()
    worker.ready.set_result("test")
    worker.pending = worker.error = None
    worker.completed = worker.timeouts = worker._late = 0
    worker._closed = False
    im = image(True)
    before = im.copy()
    for i in range(5):
        assert not worker.apply(im, {}, timeout=0)
        future = worker.jobs.get_nowait()[0]
        assert not worker.apply(im, {}, timeout=0)
        future.set_result(image(False))
    assert im == before and worker.error is None and worker.completed == 0
    assert worker.timeouts == 5


def test_opt_out_and_failure_keep_cpu_pixels(monkeypatch):
    a = image(True)
    b, c = a.copy(), a.copy()
    names = ["softfocus"]
    engine(names, False).apply({}, canvas=a)
    h = engine(names)
    monkeypatch.setenv("AUTOVJ_GPU_POSTFX", "0")
    h.apply({}, canvas=b)
    assert not hasattr(h, "_canvas_fx")
    monkeypatch.delenv("AUTOVJ_GPU_POSTFX")
    h._canvas_fx = SimpleNamespace(error="unavailable")
    h.apply({}, canvas=c)
    assert a == b == c and a != image(True)


def test_trails_stay_on_cpu():
    h = engine(["trails", "bloom"])
    assert h.apply({}, canvas=image(False)) is not None
    assert not hasattr(h, "_canvas_fx")


def test_timed_out_gpu_frame_does_not_also_run_cpu_postfx(monkeypatch):
    from concurrent.futures import Future
    done = Future()
    done.set_result(None)
    fake = SimpleNamespace(error=None, completed=0, timeouts=1, last_timed_out=True,
                           pending=done, apply=lambda *a: False)
    h = engine(["softfocus"])
    h._canvas_fx = fake
    monkeypatch.setattr("postprocess.postfx_effects_bgr",
                        lambda *a, **k: pytest.fail("CPU fallback should be skipped"))
    assert h.apply({}, canvas=image(True)) is None


def test_initializing_gpu_worker_skips_cpu_postfx(monkeypatch):
    fake = SimpleNamespace(error=None, completed=0, timeouts=0,
                           ready=Future(), last_timed_out=False)
    h = engine(["softfocus"])
    h._canvas_fx = fake
    monkeypatch.setattr("postprocess.postfx_effects_bgr",
                        lambda *a, **k: pytest.fail("CPU fallback should be skipped"))
    assert h.apply({}, canvas=image(True)) is None


def test_busy_gpu_skips_cpu_postfx_for_that_frame():
    plan = dict(postfx_cfg=dict(enabled=True, effects={}), seed=0, mods={},
                spectrum=None, reset_trails=False, effects_override={},
                trail_key="main", filter_override=None)
    h = SimpleNamespace(_prepare_postfx=lambda *a, **k: plan,
                        _try_gpu_postfx=lambda tgt, plan: None,
                        _postfx_reset_trails=lambda key: None)
    h._apply_postfx = AutoVJEngine._apply_postfx.__get__(h)
    assert h._apply_postfx({}, canvas=object()) is None

