"""Bounded parallel generation, live pause, queue additions and progressive UI."""
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QSize, QThread
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel, QListWidget, QWidget

import media_manager as mm
from library_grid import connect_thumbnail_updates
from tests.test_thumbnail_generation import make_video

pytestmark = pytest.mark.gui


def cached_picture(tmp_path, index):
    path = tmp_path / f"source-{index}.png"
    image = QImage(160, 90, QImage.Format_ARGB32)
    image.fill(QColor(20, 150, 70, 100))
    assert image.save(str(path), "PNG")
    return mm.MediaItem(str(path))


def test_two_active_jobs_append_and_cancel_without_launching_more(qtbot, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    items = [cached_picture(tmp_path, index) for index in range(5)]
    release = threading.Event()
    entered = [threading.Event(), threading.Event()]
    calls, lock = [], threading.Lock()
    for index, item in enumerate(items):
        original = item.ensure_thumbnail
        def generate(index=index, original=original):
            with lock:
                calls.append(index)
            if index < 2:
                entered[index].set()
                assert release.wait(3)
            return original()
        monkeypatch.setattr(item, "ensure_thumbnail", generate)
    worker = mm.ThumbWorker(items[:1])
    worker.start()
    try:
        qtbot.waitUntil(entered[0].is_set)
        worker.items.extend(items[1:])
        # Wake the coordinator while the first task remains blocked.
        qtbot.waitUntil(entered[1].is_set)
        assert sorted(calls) == [0, 1]
        worker.requestInterruption()
    finally:
        release.set()
        assert worker.wait(4000)
    assert sorted(calls) == [0, 1]


def test_failure_does_not_stop_other_jobs(qtbot, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    items = [cached_picture(tmp_path, index) for index in range(3)]
    def fail():
        raise OSError("bad media fixture")
    monkeypatch.setattr(items[0], "ensure_thumbnail", fail)
    worker = mm.ThumbBackfillWorker(items)
    ready = []
    worker.ready.connect(ready.append)
    with qtbot.waitSignal(worker.done, timeout=5000) as signal:
        worker.start()
    assert worker.wait(1000)
    assert signal.args == [2]
    assert set(ready) == set(worker.completed_paths) == {items[1].path, items[2].path}


def test_appended_batch_finishes_without_replacing_running_worker(qtbot, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    items = [cached_picture(tmp_path, index) for index in range(3)]
    entered, release = threading.Event(), threading.Event()
    original = items[0].ensure_thumbnail
    def block():
        entered.set()
        assert release.wait(3)
        return original()
    monkeypatch.setattr(items[0], "ensure_thumbnail", block)
    worker = mm.ThumbWorker(items[:1])
    progress, ready = [], []
    worker.progress.connect(lambda done, total: progress.append((done, total)))
    worker.ready.connect(ready.append)
    worker.start()
    try:
        qtbot.waitUntil(entered.is_set)
        worker.items.extend(items[1:])
        with qtbot.waitSignal(worker.done, timeout=5000):
            release.set()
    finally:
        release.set()
        assert worker.wait(4000)
    assert set(ready) == {item.path for item in items}
    assert progress[-1] == (3, 3)


def test_cancel_has_bounded_wait_even_if_decoder_stalls(qtbot, tmp_path, monkeypatch):
    item = cached_picture(tmp_path, 0)
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    def stall():
        entered.set()
        release.wait(5)
        completed.set()
        return ""
    monkeypatch.setattr(item, "ensure_thumbnail", stall)
    worker = mm.ThumbWorker([item])
    worker.start()
    try:
        qtbot.waitUntil(entered.is_set)
        worker.requestInterruption()
        assert worker.wait(1600), "Native decode must not prevent coordinator shutdown"
    finally:
        release.set()
        qtbot.waitUntil(completed.is_set)
        assert worker.wait(1000)


def test_legacy_alpha_jpeg_repaired_without_ascii_copy(qtbot, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    source = tmp_path / "旧透明素材.mov"
    make_video(source, "qtrle", "argb", alpha=True)
    item = mm.MediaItem(str(source))
    jpeg = Path(item.thumb)
    image = QImage(120, 68, QImage.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(jpeg), "JPG")
    def no_copy(*args):
        pytest.fail("Supported video paths must not make an ASCII source copy")
    monkeypatch.setattr(mm, "_ascii_safe_path", no_copy)
    worker = mm.ThumbWorker([item])
    with qtbot.waitSignal(worker.done, timeout=5000):
        worker.start()
    assert worker.wait(1000)
    assert not jpeg.exists()
    assert Path(item.thumb).suffix == ".png"
    assert QImage(item.thumb).pixelColor(0, 0).alpha() == pytest.approx(110, abs=1)


def test_icons_appear_on_gui_before_last_job_finishes(qtbot, tmp_path, monkeypatch):
    from media_workflows import MediaWorkflowController
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    items = [cached_picture(tmp_path, index) for index in range(2)]
    host = QWidget()
    qtbot.addWidget(host)
    host.library = {item.path: item for item in items}
    host.grid, host.lbl_lib_count = QListWidget(host), QLabel(host)
    host.grid.setIconSize(QSize(120, 68))
    host.kind_filter = host.role_filter = host.dyn_filter = 0
    host._sync_lib_controls = lambda: None
    host._item_text = lambda item: item.name
    host._tint_role = lambda *args: None
    host._media_wf = MediaWorkflowController(host)
    host._populate_grid = host._media_wf._populate_grid
    changes = []
    def refresh(*args, **kwargs):
        assert QThread.currentThread() == host.thread()
        changes.append(kwargs["updated_paths"])
        host._media_wf.refresh_grid(*args, **kwargs)
    host.refresh_grid = refresh
    host._media_wf.refresh_grid(icons_only=True)
    assert host.grid.item(0).icon().isNull()
    release, entered = threading.Event(), threading.Event()
    original = items[1].ensure_thumbnail
    def block():
        entered.set()
        assert release.wait(4)
        return original()
    monkeypatch.setattr(items[1], "ensure_thumbnail", block)
    worker = mm.ThumbWorker(items)
    connect_thumbnail_updates(worker, host)
    worker.start()
    try:
        qtbot.waitUntil(entered.is_set)
        qtbot.waitUntil(lambda: bool(changes), timeout=2000)
        assert not host.grid.item(0).icon().isNull(), (changes, items[0].thumb,
            items[0].resolve_thumb(), host.grid.iconSize(), host.grid.item(0).data(256))
        assert worker.isRunning() and host.grid.item(1).icon().isNull()
        assert changes == [{items[0].path}]
    finally:
        release.set()
        assert worker.wait(4000)
    qtbot.waitUntil(lambda: not host.grid.item(1).icon().isNull())
