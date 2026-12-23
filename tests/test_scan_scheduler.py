"""Adaptive admission changes scheduling only. It never supplies analysis fields."""
import pytest

import scan_scheduler as ss


@pytest.fixture
def scheduler(monkeypatch):
    monkeypatch.setattr(ss, "_gate", ss._GpuGate())
    monkeypatch.setattr(ss, "_cpu_sample", lambda cpus: (0, 0))
    return ss.ScanScheduler(16, 200, 7, 2)


def test_nonblocking_spill_and_shrink(scheduler):
    assert all(ss.try_gpu() for _ in range(5))
    assert not ss.try_gpu()
    ss._gate.resize(1)
    for _ in range(4):
        ss.release_gpu()
        assert not ss.try_gpu()
    ss.release_gpu()
    assert ss.try_gpu()
    ss.release_gpu()
    with pytest.raises(ValueError):
        ss.release_gpu()


def feedback(monkeypatch, scheduler, *, load, elapsed, backend="d3d11va-gl"):
    busy, total = scheduler._sample
    monkeypatch.setattr(ss, "_cpu_sample", lambda cpus: (busy + load, total + 100))
    scheduler._start -= 2
    metrics = {"frames": 300}
    if backend:
        metrics["backend"] = backend
    for _ in range(max(3, scheduler.target)):
        scheduler.complete(("video", metrics, .4, False), elapsed)


def test_probe_rolls_back_if_throughput_falls(scheduler, monkeypatch):
    feedback(monkeypatch, scheduler, load=40, elapsed=1)
    assert (scheduler.gpu, scheduler.target) == (6, 6)
    feedback(monkeypatch, scheduler, load=40, elapsed=2)
    assert (scheduler.gpu, scheduler.target) == (5, 5)
    feedback(monkeypatch, scheduler, load=97, elapsed=1)
    assert scheduler.target < 7 and scheduler.gpu < 5
    assert scheduler.window(True) == 2
    before = scheduler.target
    feedback(monkeypatch, scheduler, load=10, elapsed=1)
    assert scheduler.window(False) == before


def test_no_gpu_credit_for_cpu_or_bad_decodes(scheduler, monkeypatch):
    for result in [None, (), ("video", {}, None, False)]:
        scheduler.complete(result, .1)
    for _ in range(6):
        feedback(monkeypatch, scheduler, load=10, elapsed=1, backend=None)
    assert scheduler.target == 7 and scheduler.gpu == 5


def test_growth_bounded_and_backend_change_not_a_regression(scheduler, monkeypatch):
    feedback(monkeypatch, scheduler, load=20, elapsed=1)
    for _ in range(8):
        feedback(monkeypatch, scheduler, load=20, elapsed=8, backend="dxv-gl")
    assert scheduler.gpu == 6 and scheduler.target == 6 and scheduler.maximum == 7
    small = ss.ScanScheduler(2, 20, 1, 1)
    assert small.maximum == small.max_gpu == small.window(False) == small.window(True) == 1
