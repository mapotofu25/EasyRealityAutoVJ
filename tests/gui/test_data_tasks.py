import threading
import time

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QProgressDialog, QPushButton, QWidget

from data_tasks import run_task

pytestmark = pytest.mark.gui


def test_cancel_keeps_events_running_and_waits_for_worker(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.show()
    finished = threading.Event()
    heartbeat = []
    worker_ids = []
    clicked = []

    def operation(progress, cancelled):
        worker_ids.append(threading.get_ident())
        deadline = time.monotonic() + 4
        while not cancelled():
            if time.monotonic() >= deadline:
                raise TimeoutError("Cancellation was not delivered")
            progress(1, 2, "large clip.mov")
            finished.wait(.01)
        # Completion follows cancellation, just as transactional cleanup would.
        finished.wait(.06)
        finished.set()
        raise InterruptedError("cancelled after cleanup")

    timer = QTimer(parent)

    def interact():
        heartbeat.append(1)
        dialog = parent.findChild(QProgressDialog)
        if dialog and dialog.isVisible() and len(heartbeat) >= 4 and not clicked:
            qtbot.mouseClick(dialog.findChild(QPushButton), Qt.LeftButton)
            clicked.append(True)

    timer.timeout.connect(interact)
    timer.start(10)
    try:
        with pytest.raises(InterruptedError, match="after cleanup"):
            run_task(parent, "Transfer", operation)
    finally:
        timer.stop()
    assert clicked and finished.is_set()
    assert len(heartbeat) >= 4
    assert worker_ids[0] != threading.get_ident()
    assert not any(t.name == "data-operation" and t.is_alive() for t in threading.enumerate())
    assert not parent.findChild(QProgressDialog).isVisible()


def test_worker_error_retains_context_and_closes_progress(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)

    def fail(progress, cancelled):
        raise OSError("disk full: isolated/clip.mov")

    with pytest.raises(OSError, match="disk full: isolated/clip.mov"):
        run_task(parent, "Transfer", fail)
    assert not parent.findChild(QProgressDialog).isVisible()


def test_success_returns_result_on_gui_thread(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    main_thread = threading.get_ident()
    result = run_task(parent, "Transfer", lambda progress, cancelled: {"thread": threading.get_ident(), "count": 3})
    assert result["count"] == 3 and result["thread"] != main_thread
    assert not parent.findChild(QProgressDialog).isVisible()
