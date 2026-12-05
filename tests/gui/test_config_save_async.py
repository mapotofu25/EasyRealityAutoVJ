# -*- coding: utf-8 -*-
"""Regression: non-forced Config.save() must not fsync on the GUI thread.

The field symptom was a visible freeze on every UI click: the first save after
the 0.4s coalesce window ran StateStore.save() synchronously on the GUI thread.
That call is ~250ms on the user's split state because it performs six fsyncs.
"""
import threading
import time

from PySide6.QtWidgets import QApplication


class _SlowStore:
    """Fake StateStore that records which thread performs the (slow) write."""

    def __init__(self, delay=0.20):
        self.exists = True
        self.delay = delay
        self.calls = []
        self._lock = threading.Lock()

    def save(self, snapshot):  # noqa: ARG002
        with self._lock:
            self.calls.append(threading.current_thread().name)
        time.sleep(self.delay)


def test_config_save_returns_before_disk_io(config_factory):
    cfg = config_factory()
    store = _SlowStore()
    cfg._store = store
    cfg.companions.submit = lambda *a, **k: None
    # Force the path that used to write synchronously (no recent write).
    cfg._last_write_t = 0.0
    cfg._batch = 0

    t0 = time.perf_counter()
    cfg.save()
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.05, "Config.save() blocked the GUI thread for %.1f ms" % (elapsed * 1000.0)
    assert cfg._dirty is True

    # The deferred writer should run on its timer thread, not the main thread.
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not store.calls:
        QApplication.processEvents()
        time.sleep(0.01)
    assert store.calls, "deferred save never ran"
    assert store.calls[0] != "MainThread", "Config.save() still wrote on the GUI thread"
