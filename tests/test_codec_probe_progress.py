from types import SimpleNamespace

from PySide6.QtWidgets import QProgressBar

from media_manager import CodecProbeWorker
from media_workflows import MediaWorkflowController


def test_codec_worker_reports_progress(qtbot, monkeypatch, tmp_path):
    import av

    class Stream:
        video = [SimpleNamespace(codec_context=SimpleNamespace(name="dxv"))]

    class Container:
        streams = Stream()

        def close(self):
            pass

    monkeypatch.setattr(av, "open", lambda *a, **kw: Container())
    items = [SimpleNamespace(path=str(tmp_path / f"{i}.mov"), _codec=None)
             for i in range(5)]
    worker = CodecProbeWorker(items)
    progress = []
    worker.progress.connect(lambda done, total: progress.append((done, total)))
    with qtbot.waitSignal(worker.done, timeout=3000) as blocker:
        worker.start()
    worker.wait(3000)
    assert blocker.args == [5]
    assert progress[0] == (0, 5)
    assert progress[-1] == (5, 5)
    assert all(it._is_dxv for it in items)


def test_codec_progress_updates_and_hides_status_bar(qtbot):
    bar = QProgressBar()
    messages = []
    host = SimpleNamespace(codec_bar=bar, _closing=False,
                           statusBar=lambda: SimpleNamespace(
                               showMessage=lambda text, ms: messages.append(text)))
    workflow = MediaWorkflowController(host)
    workflow._on_codec_probe_progress(3, 10)
    assert bar.maximum() == 10 and bar.value() == 3
    assert "3/10" in bar.text()
    workflow._on_codec_probe_done(4)
    assert bar.isHidden()
    assert messages and "4" in messages[-1]
