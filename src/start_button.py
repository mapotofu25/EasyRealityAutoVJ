"""Local idle animation for the main toolbar's start button."""
import math

from PySide6.QtCore import QElapsedTimer, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QPushButton


class StartButton(QPushButton):
    """Preserve the theme's native button drawing and brighten only its interior."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self._running = False
        self._elapsed = QElapsedTimer()
        self._pulse = QTimer(self)
        self._pulse.setInterval(50)
        self._pulse.timeout.connect(self.update)
        self.pressed.connect(self._sync_pulse)
        self.released.connect(self._sync_pulse)

    def set_running(self, running):
        # Pause-auto leaves the show running. Only a real stop enables start.
        self._running = bool(running)
        self._sync_pulse()

    def _sync_pulse(self):
        active = not self._running and self.isVisible() and not self.isDown()
        if active == self._pulse.isActive():
            return
        if active:
            self._elapsed.start()
            self._pulse.start()
        else:
            self._pulse.stop()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_pulse()

    def hideEvent(self, event):
        self._pulse.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._pulse.isActive() or not self.isEnabled():
            return
        phase = self._elapsed.elapsed() * math.tau / 2600
        alpha = round(28 * (1 - math.cos(phase)))
        if not alpha:
            return
        painter = QPainter(self)
        try:
            # Screen leaves white text unchanged. Keep the CSS border intact.
            painter.setCompositionMode(QPainter.CompositionMode_Screen)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(QColor(48, 222, 122, alpha))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        finally:
            painter.end()
