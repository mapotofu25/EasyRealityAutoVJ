"""Exercise the scan coordinator's real executor and progress delivery."""
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QThread

from ui_workers import DynTagScanThread

pytestmark = pytest.mark.gui


class Config(dict):
    def save(self):
        self.saves = getattr(self, "saves", 0) + 1


@pytest.mark.parametrize("busy,cpus,count,expected", [
    # Initial GPU window before any clip has returned throughput feedback.
    (False, 12, 8, 3), (False, 16, 8, 5), (True, 16, 8, 2), (True, 12, 8, 2), (False, 1, 3, 1),
    (False, 2, 3, 1), (False, None, 5, 2), (False, 12, 1, 1), (False, 12, 0, 0),
])
def test_scan_bounds_active_workers_and_reuses_completed_items(qtbot, monkeypatch, busy, cpus, count, expected):
    import ui_workers
    monkeypatch.setattr(ui_workers.os, "cpu_count", lambda: cpus)
    main = QObject()
    items = [SimpleNamespace(path=f"clip-{i}.mov", kind="video", scanned=False) for i in range(count)]
    main.library = {item.path: item for item in items}
    main.library["already.mov"] = SimpleNamespace(path="already.mov", kind="video", scanned=True)
    main.library["still.png"] = SimpleNamespace(path="still.png", kind="image", scanned=False)
    main.engine = SimpleNamespace(running=busy)
    main.cfg = Config()
    worker = DynTagScanThread(main)
    entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    active = peak = 0
    calls, applied, progress = [], [], []
    def scan(item):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            calls.append(item.path)
            if active == expected:
                entered.set()
        try:
            assert release.wait(4)
            return item.path
        finally:
            with lock:
                active -= 1
    def apply(item, result):
        assert QThread.currentThread() is worker
        assert item.path == result
        applied.append(item.path)
    monkeypatch.setattr(worker, "_scan_one", scan)
    monkeypatch.setattr(worker, "_apply_scan", apply)
    worker.progress.connect(lambda done, total: progress.append((done, total)))
    worker.start()
    try:
        if expected:
            qtbot.waitUntil(entered.is_set, timeout=3000)
            assert len(calls) == expected
        release.set()
        qtbot.waitUntil(lambda: not worker.isRunning(), timeout=5000)
    finally:
        release.set()
        assert worker.wait(5000)
    assert peak == expected
    assert set(calls) == set(applied) == {item.path for item in items}
    if count:
        qtbot.waitUntil(lambda: len(progress) == count)
        assert progress[-1] == (count, count)
    assert main.cfg["dyn_tag_ver"] == 9 and main.cfg.saves == 1
