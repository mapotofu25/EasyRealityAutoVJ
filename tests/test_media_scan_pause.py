"""Only background jobs with an engine pause gate should say they are paused."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QProgressBar

import i18n
from media_workflows import MediaWorkflowController


@pytest.fixture
def workflow(qtbot, monkeypatch):
    monkeypatch.setattr(i18n, "_current", "zh")
    host = NS(engine=NS(running=True), codec_bar=QProgressBar(), thumb_bar=QProgressBar(),
              thumb_backfill=NS(isRunning=lambda: True))
    for bar in (host.codec_bar, host.thumb_bar):
        qtbot.addWidget(bar)
    host.codec_bar.show()
    return MediaWorkflowController(host)


@pytest.mark.parametrize("kind", ["codec", "thumb"])
def test_show_paused_then_resume_without_progress_signal(workflow, kind):
    host = workflow.win
    bar = getattr(host, kind + "_bar")
    progress = (workflow._on_codec_probe_progress if kind == "codec"
                else workflow._on_backfill_progress)
    label = "编码" if kind == "codec" else "缩略图"
    progress(0, 596)
    assert label in bar.text() and "0/596" in bar.text()
    assert "演出" in bar.text() and "暂停" in bar.text()
    host.engine.running = False
    workflow.refresh_scan_pause()
    assert "暂停" not in bar.text() and "0/596" in bar.text()
    progress(13, 596)
    host.engine.running = True
    workflow.refresh_scan_pause()
    assert "暂停" in bar.text() and "13/596" in bar.text()
    assert bar.value() == 13 and bar.maximum() == 596
    bar.hide()
    workflow.refresh_scan_pause()
    assert bar.isHidden()


def test_non_pausing_thumbnail_owners(workflow):
    win = workflow.win
    workflow._on_backfill_progress(1, 120)
    win._import_in_progress = True
    win.thumb_bar.setFormat("导入 2/30")
    workflow.refresh_scan_pause()
    assert win.thumb_bar.text() == "导入 2/30"
    win._import_in_progress = False
    win.thumb_worker = NS(isRunning=lambda: True)
    workflow._on_thumb_progress(3, 10)
    workflow.refresh_scan_pause()
    assert "暂停" not in win.thumb_bar.text() and "3/10" in win.thumb_bar.text()
    win.thumb_worker = None
    win.alpha_mig = object()
    win.sender = lambda: win.alpha_mig
    workflow._on_backfill_progress(5, 20)
    workflow.refresh_scan_pause()
    assert "暂停" not in win.thumb_bar.text() and "5/20" in win.thumb_bar.text()


def test_paused_language_and_completion(workflow, monkeypatch):
    monkeypatch.setattr(i18n, "_current", "en")
    workflow._on_codec_probe_progress(2, 3)
    assert "paused" in workflow.win.codec_bar.text().lower()
    workflow._on_codec_probe_progress(3, 3)
    assert "paused" not in workflow.win.codec_bar.text().lower()

@pytest.mark.parametrize("kind", ["codec", "thumb"])
def test_worker_stalls_at_zero_then_completes(workflow, kind, qtbot, monkeypatch, tmp_path):
    import av
    import media_manager
    import media_workflows
    import thumbnail_cache
    from PySide6.QtCore import QObject, Slot

    class Relay(QObject):
        @Slot(int, int)
        def progress(self, done, total):
            if kind == "codec":
                workflow._on_codec_probe_progress(done, total)
            else:
                workflow._on_backfill_progress(done, total)

    relay = Relay()
    win = workflow.win
    bar = getattr(win, kind + "_bar")
    item = NS(path=str(tmp_path / "item.mov"), _codec=None, mtime=0,
              resolve_thumb=lambda **kw: False, ensure_thumbnail=lambda: False)
    win.library = {item.path: item}
    if kind == "codec":
        monkeypatch.setattr(media_manager, "gpu_decode_enabled", lambda: True)
        monkeypatch.setattr(av, "open", lambda *a, **kw: NS(
            streams=NS(video=[NS(codec_context=NS(name="dxv"))]), close=lambda: None))
        win._on_codec_probe_progress = relay.progress
        win._on_codec_probe_done = lambda n: None
        win._on_codec_probe_finished = lambda: None
        workflow._start_codec_probe()
        worker = win.codec_probe
    else:
        win.thumb_backfill = None
        win._on_backfill_progress = relay.progress
        win._on_backfill_done = lambda n: None
        monkeypatch.setattr(media_workflows, "connect_thumbnail_updates", lambda *args: None)
        monkeypatch.setattr(thumbnail_cache, "restore_legacy_cache", lambda *args: None)
        workflow._start_thumb_backfill()
        worker = win.thumb_backfill
    try:
        qtbot.waitUntil(lambda: "暂停" in bar.text(), timeout=3000)
        assert worker.isRunning() and worker.should_pause()
        assert bar.value() == 0
        win.engine.running = False
        workflow.refresh_scan_pause()
        assert "暂停" not in bar.text() and not worker.should_pause()
        qtbot.waitUntil(lambda: bar.value() == 1, timeout=3000)
    finally:
        worker.requestInterruption()
        assert worker.wait(3000)
