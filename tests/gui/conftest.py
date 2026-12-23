"""Real storage and Qt widgets, without acquiring audio devices or video outputs."""
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog, QWidget


@pytest.fixture
def config_factory(tmp_path, monkeypatch):
    from app_paths import refresh_layout, runtime_root
    from data_migration import migrate_data

    root = tmp_path / "app-data"
    monkeypatch.setenv("AUTO_VJ_DATA_DIR", str(root))
    migrate_data(root)
    refresh_layout()
    import config
    monkeypatch.setattr(config, "CONFIG_FILE", str(runtime_root() / "config.json"))
    configurations = []

    def create():
        cfg = config.Config()
        configurations.append(cfg)
        return cfg

    yield create
    for cfg in configurations:
        try:
            cfg.quiesce()
        finally:
            cfg.companions.stop()
    refresh_layout()


@pytest.fixture(params=["zh", "en"])
def data_dialog(request, qtbot, config_factory):
    from data_management import DataManagementDialog
    from i18n import lang, set_lang

    previous = lang()
    set_lang(request.param)

    class Host(QWidget):
        # Only the main-window boundary is replaced. The dialog, worker, state
        # stores, companion files and project packages use production code.
        def __init__(self):
            super().__init__()
            self.cfg = config_factory()
            self.engine = SimpleNamespace(running=False)
            self.library = {}
            self.grid_refreshes = self.tag_refreshes = 0

        def refresh_grid(self):
            self.grid_refreshes += 1

        def _fill_tag_combo(self):
            self.tag_refreshes += 1

    host = Host()
    qtbot.addWidget(host)
    dialog = DataManagementDialog(host)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isVisible)
    yield dialog
    dialog.close()
    set_lang(previous)


@pytest.fixture
def answer_boxes(qtbot):
    """Click actual modal message-box buttons, with a bounded failure escape."""
    timers = []
    pending = []
    errors = []

    def arrange(*answers):
        choices = deque(answers)
        pending.append(choices)
        timer = QTimer()
        timers.append(timer)

        def answer():
            box = QApplication.activeModalWidget()
            if isinstance(box, QMessageBox) and choices:
                button = box.button(choices.popleft())
                if button is None:
                    errors.append("Expected message-box button is unavailable")
                    box.reject()
                else:
                    qtbot.mouseClick(button, Qt.LeftButton)
                if not choices:
                    timer.stop()

        timer.timeout.connect(answer)
        timer.start(10)
        guard = QTimer()
        guard.setSingleShot(True)
        timers.append(guard)

        def escape():
            if choices and isinstance(QApplication.activeModalWidget(), QProgressDialog):
                # Import/export can spend longer than the interaction timeout
                # doing real I/O. No confirmation button exists to click yet.
                guard.start(8000)
                return
            if choices:
                errors.append("Message-box interaction exceeded 8 seconds")
                box = QApplication.activeModalWidget()
                if isinstance(box, QMessageBox):
                    box.reject()
                # Keep polling: if a dialog opens after this guard fires the
                # test must fail at teardown, not hang in a nested Qt loop.

        guard.timeout.connect(escape)
        guard.start(8000)

    yield arrange
    for timer in timers:
        timer.stop()
    assert not errors, errors
    assert not any(pending), "Expected confirmation was never presented"
