from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMainWindow
from PySide6.QtCore import QTimer

import scan_review as sr
from media_workflows import MediaWorkflowController

pytestmark = pytest.mark.gui


@pytest.fixture
def case(qtbot, tmp_path, monkeypatch):
    win = QMainWindow()
    qtbot.addWidget(win)
    win.library_dir = lambda: str(tmp_path)
    files = [str(tmp_path / f"素材 {i}.mov") for i in range(3)]
    a, b, c = files
    for p in [a, b]:
        Path(p).write_bytes(b"fixture")
    win.library = {p: sr.MediaItem(p) for p in files}
    win.engine = NS(running=False, layers=[NS(clips=list(win.library.values()))])
    win.cfg = NS(data={"library": files[:], "clip_score": {c:.7}, "clip_tags_manual": {c:["X"]},
                       "proxy_paths": {c:"stale"}, "ui":{"favorites":[{"clips": files[:]}]}}, save=Mock())
    for name in ("reveal_in_explorer", "scan_tags", "_refresh_favorites_ui", "_layers_call",
                 "save_layers", "_start_thumb_backfill", "refresh_grid"):
        setattr(win, name, Mock())
    layer = win.engine.layers[0]
    layer.remove_clip_at = layer.clips.pop
    win._fill_tag_combo = Mock()
    win.remove_media = MediaWorkflowController(win).remove_media
    monkeypatch.setattr("media_workflows.request_pool_refresh", Mock())
    monkeypatch.setattr(sr, "request_pool_refresh", Mock())
    worker = NS(scan_issues={a:("partial", 200, 201), b:("truncated", 11, 25), c:("failed", 0, 0)})
    MediaWorkflowController(win)._show_scan_issues(worker)
    dlg = win._scan_review
    qtbot.waitUntil(dlg.isVisible)
    return win, dlg, files, worker


def test_review_and_keep(case, monkeypatch):
    win, dlg, (a, b, c), worker = case
    assert dlg.table.rowCount() == 3
    assert dlg.table.item(0, 2).text() == "200 / 201"
    play = Mock(return_value=True)
    monkeypatch.setattr(sr.QDesktopServices, "openUrl", play)
    row = dlg.table.cellWidget(0, 3).findChildren(sr.QPushButton)
    row[0].click()
    assert play.call_args.args[0].toLocalFile().replace("/", "\\") == a.replace("/", "\\")
    row[1].click()
    win.reveal_in_explorer.assert_called_once_with(a)
    dlg.buttons["keep"].click()
    assert dlg.table.rowCount() == 2 and a in win.library and a in sr.records(win)
    dlg.buttons["all"].click()
    assert not dlg.buttons["trash"].isEnabled()
    dlg.buttons["retry"].click()
    assert set(win.scan_tags.call_args.kwargs["paths"]) == {b, c}


def test_ignore_and_clear(case):
    win, dlg, files, worker = case
    dlg.buttons["all"].click()
    dlg.buttons["ignore"].click()
    assert sr.remember(win, worker) == []
    a = files[0]
    Path(a).write_bytes(b"updated fixture")
    assert sr.remember(win, worker) == [a]
    sr.remember(win, NS(scan_completed={a}, scan_issues={}))
    assert set(sr.records(win)) == set(files[1:])
    win.engine.running = True
    MediaWorkflowController(win)._show_scan_issues(worker)
    assert win._scan_review is None


def test_cancel_and_remove(case, monkeypatch):
    win, dlg, (a, b, c), _ = case
    QTimer.singleShot(0, lambda: dlg.findChild(sr.QMessageBox).reject())
    dlg.buttons["remove"].click()
    assert a in win.library
    monkeypatch.setattr(dlg, "confirm", lambda *_: True)
    dlg.buttons["all"].click()
    dlg.buttons["remove"].click()
    assert not win.library and Path(a).is_file() and Path(b).is_file()
    assert not sr.records(win) and not win.cfg.data["ui"]["favorites"][0]["clips"]


def test_recycle_and_stale(case, monkeypatch):
    win, dlg, (a, b, c), _ = case
    monkeypatch.setattr(sr.QFile, "supportsMoveToTrash", lambda: True)
    monkeypatch.setattr(sr.QFile, "moveToTrash", lambda p: False)
    monkeypatch.setattr(sr.QMessageBox, "warning", Mock())
    monkeypatch.setattr(dlg, "confirm", lambda *_: True)
    dlg.remove(True)
    assert Path(a).exists() and a in win.library
    def trash(p):
        Path(p).rename(p+".recycled")
        return True
    monkeypatch.setattr(sr.QFile, "moveToTrash", trash)
    dlg.remove(True)
    assert a not in win.library and Path(a+".recycled").is_file()
    Path(b).write_bytes(b"replaced after dialog opened")
    dlg.remove(True)
    assert Path(b).is_file() and b in win.library


def test_relink(case, tmp_path, monkeypatch):
    win, dlg, (a, b, c), _ = case
    with pytest.raises(ValueError):
        sr.relink(win, c, a)
    layer = win.engine.layers[0]
    layer._auto_played = {c: 7}
    layer._pool_history, layer.recent = [c], [b, c]
    layer._presec_path = c
    player = Mock()
    layer.cache = {c: player}
    new = tmp_path / "新路径.mp4"
    new.write_bytes(b"fixture")
    monkeypatch.setattr(sr.QFileDialog, "getOpenFileName", lambda *_: (str(new), ""))
    dlg.table.cellWidget(2, 3).findChild(sr.QPushButton).click()
    assert win.library[str(new)] is win.engine.layers[0].clips[2]
    assert layer._auto_played == {str(new): 7}
    assert layer._pool_history == [str(new)] and layer.recent == [b, str(new)]
    assert layer._presec_path is None and not layer.cache
    player.close.assert_called_once()
    assert c not in win.library and c not in win.cfg.data["proxy_paths"]
    assert win.cfg.data["clip_tags_manual"][str(new)] == ["X"]
    assert win.cfg.data["ui"]["favorites"][0]["clips"] == [a, b, str(new)]
    win.scan_tags.assert_called_once_with(paths=[str(new)])

def test_scan_finished_after_close_does_not_reopen_review(case, qtbot):
    win, dlg, paths, worker = case
    win._tag_scan = worker
    worker.isRunning = lambda: False
    controller = MediaWorkflowController(win)
    win._closing = True
    sr.close_review(win)
    qtbot.waitUntil(lambda: win._scan_review is None)
    win.cfg.save.reset_mock()
    win.refresh_grid.reset_mock()
    sr.records(win).clear()
    sr.finish_scan_records(win)
    assert not sr.records(win)  # Previously handled worker must not replay.
    pending = NS(scan_issues=worker.scan_issues, isRunning=lambda: False)
    win._tag_scan = pending
    sr.finish_scan_records(win)
    assert set(sr.records(win)) == set(paths)
    win.cfg.save.assert_called_once()
    sr.finish_scan_records(win)
    QTimer.singleShot(0, controller._on_scan_done)
    QTimer.singleShot(0, controller._on_dyn_scan_done)
    QTimer.singleShot(0, lambda: controller._on_scan_progress(8, 12))
    delivered = []
    QTimer.singleShot(0, lambda: delivered.append(True))
    qtbot.waitUntil(lambda: bool(delivered))
    controller._show_scan_issues(pending)
    assert sr.open_review(win) is None and win._scan_review is None
    win.cfg.save.assert_called_once()
    win.refresh_grid.assert_not_called()
