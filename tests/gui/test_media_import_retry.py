"""Parallel companion imports retry lock contention, never permanent failures."""
import sqlite3
from unittest.mock import Mock

import pytest

from media_import import ImportWorker

pytestmark = pytest.mark.gui


@pytest.mark.parametrize(("code", "failures", "expected_calls"), [
    (sqlite3.SQLITE_BUSY, 1, 2),
    (sqlite3.SQLITE_LOCKED, 2, 3),
    (sqlite3.SQLITE_BUSY, 3, 3),
    (sqlite3.SQLITE_READONLY, 1, 1),
])
def test_import_sqlite_retry(qtbot, tmp_path, monkeypatch, code, failures, expected_calls):
    path = tmp_path / "source.mov"
    path.write_bytes(b"fixture")
    error = sqlite3.OperationalError("test")
    error.sqlite_errorcode = code
    analysis = {"clip_scanned": True}
    reuse = Mock(side_effect=[error] * failures + [analysis])
    monkeypatch.setattr("companion_sync.reuse_video", reuse)
    worker = ImportWorker([str(path)])
    items, errors = [], []
    worker.batch.connect(items.extend)
    worker.companion_failed.connect(errors.append)
    with qtbot.waitSignal(worker.done, timeout=5000):
        worker.start()
    assert worker.wait(1000)
    assert reuse.call_count == expected_calls
    assert len(items) == 1
    if failures < expected_calls:
        assert not errors and items[0]._portable_analysis == analysis
    else:
        assert len(errors) == 1 and "test" in errors[0]
