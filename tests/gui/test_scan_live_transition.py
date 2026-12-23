"""Exercise live throttling with unfinished scans and no file I/O."""
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from ui_workers import DynTagScanThread

pytestmark = pytest.mark.gui


class Config(dict):
    def save(self):
        pass


@pytest.mark.parametrize("start_live", [False, True])
@pytest.mark.parametrize("cpus,idle_lanes", [(12, 3), (16, 5)])
def test_show_transition_mid_batch(qtbot, monkeypatch, start_live, cpus, idle_lanes):
    monkeypatch.setattr("ui_workers.os.cpu_count", lambda: cpus)
    host = QObject()
    host.engine = SimpleNamespace(running=start_live)
    host.cfg = Config()
    host.library = {str(i): SimpleNamespace(path=str(i), kind="video") for i in range(10)}
    worker = DynTagScanThread(host, force=True)
    entered, done, passed = [], [], []
    probe = threading.Event()
    resume = threading.Event()

    def analyze(path, kind, *, cancelled, acceleration, **kwargs):
        entered.append(path)
        assert probe.wait(5)
        if cancelled():
            return "", False, 0, None, {}
        passed.append((path, acceleration()))
        assert resume.wait(5)
        return "", False, 0, None, {"frames": 20}

    monkeypatch.setattr("tagger.Tagger.analyze_dynamic", analyze)
    monkeypatch.setattr(worker, "_apply_scan", lambda item, result: done.append(item.path))
    worker.start()
    try:
        qtbot.waitUntil(lambda: len(entered) == (2 if start_live else idle_lanes), timeout=3000)
        host.engine.running = True
        probe.set()
        qtbot.waitUntil(lambda: len(passed) == 2, timeout=2000)
        qtbot.wait(200)
        assert len(passed) == 2 and not any(gpu for _, gpu in passed)
        host.engine.running = False
        # With both original jobs still active, idle lanes must refill.
        qtbot.waitUntil(lambda: len(passed) == idle_lanes, timeout=2000)
        assert all(gpu for _, gpu in passed[2:])
        resume.set()
        qtbot.waitUntil(lambda: not worker.isRunning(), timeout=3000)
        assert sorted(done) == sorted(host.library)
    finally:
        host.engine.running = False
        probe.set()
        resume.set()
        assert worker.wait(5000)


def test_cancel_during_decode_remains_cancelled_after_qthread_exit(qtbot, monkeypatch):
    host = QObject()
    host.engine = SimpleNamespace(running=False)
    host.cfg = Config()
    host.library = {"video.mov": SimpleNamespace(path="video.mov", kind="video")}
    worker = DynTagScanThread(host, force=True)
    reading, resume, stopped = threading.Event(), threading.Event(), threading.Event()

    def analyze(path, kind, *, cancelled, **kwargs):
        reading.set()
        if resume.wait(5) and cancelled():
            stopped.set()
        return "", False, 0, None, {}

    monkeypatch.setattr("tagger.Tagger.analyze_dynamic", analyze)
    worker.start()
    try:
        qtbot.waitUntil(reading.is_set, timeout=2000)
        worker.requestInterruption()
        assert worker.wait(2000)
        resume.set()
        assert stopped.wait(2)
        assert not worker.scan_completed
    finally:
        resume.set()
        worker.wait(5000)
