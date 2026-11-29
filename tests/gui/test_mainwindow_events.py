from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (QApplication, QComboBox, QMainWindow, QPushButton,
                               QSlider, QSpinBox, QWidget, QListWidget)

from ui_main import MainWindow

pytestmark = pytest.mark.gui


class EventWindow(MainWindow):
    """Exercise the real filter without starting devices or opening production data."""
    def __init__(self):
        QMainWindow.__init__(self)
        self._preview_views = {}
        self.hidden_previews = 0

    def closeEvent(self, event):
        QMainWindow.closeEvent(self, event)

    def _hide_preview(self):
        self.hidden_previews += 1


@pytest.fixture(params=["zh", "en"])
def filtered_window(qapp, qtbot, request):
    from i18n import lang, set_lang
    previous = lang()
    set_lang(request.param)
    window = EventWindow()
    qtbot.addWidget(window)
    window.show()
    qapp.installEventFilter(window)
    yield window
    qapp.removeEventFilter(window)
    set_lang(previous)


@pytest.mark.parametrize("kind", [QComboBox, QSlider, QSpinBox])
def test_wheel_cannot_change_performance_controls(filtered_window, qtbot, kind):
    control = kind(filtered_window)
    if kind is QComboBox:
        control.addItems(["0", "1", "2"])
        control.setCurrentIndex(1)
        value = control.currentIndex
    else:
        control.setValue(1)
        value = control.value
    control.show()
    control.setFocus()
    qtbot.waitUntil(control.hasFocus)
    wheel = QWheelEvent(QPointF(5, 5), QPointF(control.mapToGlobal(QPoint(5, 5))),
                        QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(control, wheel)
    assert value() == 1


def test_button_space_is_consumed_and_screen_title_selects(filtered_window, qtbot):
    button = QPushButton("run", filtered_window)
    calls = []
    button.clicked.connect(lambda: calls.append("clicked"))
    button.show()
    button.setFocus()
    qtbot.waitUntil(button.hasFocus)
    qtbot.keyClick(button, Qt.Key_Space)
    assert calls == []
    title = QWidget(filtered_window)
    title._multi_screen_id = "screen-2"
    filtered_window.output_studio = SimpleNamespace(select_screen=calls.append)
    qtbot.mouseClick(title, Qt.LeftButton)
    assert calls == ["screen-2"]


def test_grid_hover_leave_still_hides_preview(filtered_window, qtbot):
    from PySide6.QtCore import QEvent
    grid = QListWidget(filtered_window)
    filtered_window._preview_views[grid.viewport()] = grid
    QApplication.sendEvent(grid.viewport(), QEvent(QEvent.Leave))
    assert filtered_window.hidden_previews == 1
