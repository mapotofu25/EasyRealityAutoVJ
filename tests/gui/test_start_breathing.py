"""Start-button painting and the real show controls without audio or outputs."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QHBoxLayout, QMainWindow, QWidget

from i18n import tr
from start_button import StartButton
import theme
from ui_main import MainWindow


pytestmark = pytest.mark.gui


class PaintProbe(QLabel):
    count = 0

    def paintEvent(self, event):
        self.count += 1
        super().paintEvent(event)


class Toolbar(MainWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self.allow_stop = True
        self.audio = SimpleNamespace(state=SimpleNamespace(running=False))
        self.out_win = SimpleNamespace(isVisible=lambda: False)
        self.engine = SimpleNamespace(running=False, pause_auto=False,
                                      toggle_run=self._toggle, set_pause_auto=self._pause)
        self.btn_run = StartButton(tr("start"))
        self.btn_run.clicked.connect(self.toggle_run)
        self.lbl_status = QLabel()
        self.probe = PaintProbe("unrelated")
        self.setCentralWidget(QWidget())
        layout = QHBoxLayout(self.centralWidget())
        layout.addWidget(self.btn_run)
        layout.addWidget(self.probe)
        layout.addWidget(self.lbl_status)
        self._style_top_bar()

    def _confirm_show_exit(self):
        return self.allow_stop

    def _pause(self, paused):
        self.engine.pause_auto = paused

    def _toggle(self):
        self.engine.running = not self.engine.running
        return self.engine.running

    def start_audio(self):
        self.active_during_start = self.btn_run._pulse.isActive()
        self.audio.state.running = True

    def closeEvent(self, event):
        QMainWindow.closeEvent(self, event)


@pytest.fixture
def toolbar(qtbot):
    window = Toolbar()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(window.btn_run.isVisible)
    return window


def test_start_stops_before_audio_and_stop_restores_even_after_pause(toolbar, qtbot):
    btn = toolbar.btn_run
    assert btn._pulse.isActive()
    qtbot.mousePress(btn, Qt.LeftButton)
    assert not btn._pulse.isActive()
    qtbot.mouseRelease(btn, Qt.LeftButton)
    assert toolbar.engine.running and not toolbar.active_during_start
    assert not btn._pulse.isActive() and btn.text() == tr("stop")
    toolbar.toggle_pause_auto()
    assert toolbar.engine.pause_auto and not btn._pulse.isActive()
    toolbar.allow_stop = False
    btn.click()
    assert toolbar.engine.running and not btn._pulse.isActive()
    toolbar.allow_stop = True
    toolbar.toggle_run()  # Same entry used by keyboard shortcuts.
    assert not toolbar.engine.running and toolbar.engine.pause_auto
    assert btn._pulse.isActive() and btn.text() == tr("start")


def test_hidden_or_running_button_has_no_active_timer(toolbar):
    btn = toolbar.btn_run
    toolbar.hide()
    assert not btn._pulse.isActive()
    toolbar.show()
    assert btn._pulse.isActive()
    btn.click()
    toolbar.hide()
    toolbar.show()
    assert not btn._pulse.isActive()


def test_failed_toggle_preserves_button_state(toolbar):
    toolbar.engine.toggle_run = lambda: None
    toolbar.toggle_run()
    assert toolbar.btn_run._pulse.isActive()
    assert toolbar.btn_run.text() == tr("start")


@pytest.mark.parametrize("style", ["dark", "light"])
def test_idle_brightens_only_the_button_interior(toolbar, qtbot, qapp, style):
    previous = theme.current()
    btn = toolbar.btn_run
    try:
        theme.apply(qapp, style)
        toolbar._style_top_bar()
        btn.set_running(True)
        qtbot.wait(60)
        original = btn.grab().toImage()
        css = btn.styleSheet()
        x, y = 8, original.height() // 2
        base = original.pixelColor(x, y)
        assert base.name() == theme.V("live").lower()
        paints = toolbar.probe.count
        btn.set_running(False)

        def brightened():
            return btn.grab().toImage().pixelColor(x, y).green() >= base.green() + 8

        qtbot.waitUntil(brightened, timeout=2500)
        assert btn.styleSheet() == css
        assert btn.grab().toImage().pixel(0, y) == original.pixel(0, y)
        assert toolbar.probe.count == paints
        btn.set_running(True)
        assert btn.grab().toImage() == original
    finally:
        theme.apply(qapp, previous)
