"""Local Build Up demos. No media files, decoder, audio or engine connections."""
import math
import time

from PySide6.QtCore import Qt, QTimer, QEvent, QPoint, QObject
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPixmap, QPolygon
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout)

from build_up_fx import BuildUp, FLASH_MODE, RANDOM_OPTIONS, apply_strength, random_pool
from i18n import T, Tf


def _poster():
    """A fixed, asymmetric test card with high-contrast edges and depth cues."""
    image = QImage(320, 180, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(image)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        sky = QLinearGradient(0, 0, 0, 180)
        for y, col in [(0, "#0c1237"), (.46, "#7c308a"), (.65, "#ff576e"), (1, "#140e38")]:
            sky.setColorAt(y, QColor(col))
        p.fillRect(image.rect(), sky)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffb469"))
        p.drawEllipse(193, 18, 77, 77)
        for i in range(44):
            p.fillRect((i*79)%320, (i*47)%74, 2, 1, QColor("#e8d9ff"))
        p.setBrush(QColor("#17153c"))
        p.setPen(QPen(QColor("#57eefa"), 1))
        p.drawPolygon(QPolygon([QPoint(x, y) for x, y in [
            (-2, 73), (43, 34), (100, 94), (123, 80), (162, 111), (219, 79),
            (241, 91), (301, 42), (322, 69), (322, 182), (-2, 182)]]))
        for i in range(-7, 8):
            p.drawLine(160+i*5, 111, 160+i*46, 180)
        for y in (111, 115, 121, 131, 147, 173):
            p.drawLine(0, y, 320, y)
        p.setFont(QFont("Arial", 34, QFont.Black))
        for x, y, color in [(85, 94, "#f73991"), (81, 90, "#faf7ff")]:
            p.setPen(QColor(color))
            p.drawText(x, y, "AVJ")
    finally:
        p.end()
    return image


class EffectHover(QObject):
    """One non-interactive card per picker or combo popup."""
    def __init__(self, parent, combo=None, *, cfg=None):
        super().__init__(parent)
        self.cfg = cfg
        self.combo = combo
        self.current = None
        self.card = None
        self.timer = QTimer(self)
        self.timer.setInterval(67)
        self.timer.timeout.connect(self._frame)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self._show)
        self.rows = {}
        self.viewport = None
        parent.installEventFilter(self)
        if combo is not None:
            view = combo.view()
            view.setMouseTracking(True)
            self.viewport = view.viewport()
            self.viewport.installEventFilter(self)
            view.installEventFilter(self)

    def bind(self, check, code):
        self.rows[check] = code
        check.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Hide, QEvent.Leave):
            if kind == QEvent.Hide or obj in self.rows or obj is self.viewport:
                self.stop()
        elif kind == QEvent.Enter and obj in self.rows:
            self.start(self.rows[obj], obj)
        elif (kind == QEvent.MouseMove and self.combo is not None
              and obj is self.viewport):
            index = self.combo.view().indexAt(event.position().toPoint())
            code = index.data(Qt.UserRole) if index.isValid() else None
            if code in dict(RANDOM_OPTIONS):
                self.start(code, obj)
            else:
                self.stop()
        return False

    def start(self, code, anchor):
        if self.current == code:
            return
        self.stop()
        self.current = code
        self.anchor = anchor
        self.delay.start(200)

    def stop(self):
        self.current = None
        self.delay.stop()
        self.timer.stop()
        if self.card is not None:
            self.card.hide()

    def _show(self):
        if not self.current or not self.anchor.isVisible():
            self.stop()
            return
        if self.card is None:
            self.card = QFrame(self.parent(), Qt.ToolTip | Qt.FramelessWindowHint |
                               Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
            self.card.setObjectName("buildUpDemo")
            self.card.setAttribute(Qt.WA_ShowWithoutActivating)
            self.card.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.card.setStyleSheet("#buildUpDemo{background:#101622;border:1px solid #44556b;}"
                                    "QLabel{color:#edf6ff;background:transparent;}")
            layout = QVBoxLayout(self.card)
            self.pic = QLabel()
            self.pic.setFixedSize(320, 180)
            self.caption = QLabel()
            self.caption.setFixedWidth(320)
            self.caption.setWordWrap(True)
            layout.addWidget(self.pic)
            layout.addWidget(self.caption)
            self.image = _poster()
        self.driver = BuildUp()
        self.started = time.monotonic()
        self._frame()
        self.card.adjustSize()
        rect = self.anchor.screen().availableGeometry()
        pos = self.anchor.mapToGlobal(QPoint(0, 0))
        x = pos.x() + self.anchor.width() + 10
        if x + self.card.width() > rect.right():
            x = pos.x() - self.card.width() - 10
        y = min(pos.y(), rect.bottom() - self.card.height())
        self.card.move(max(rect.left(), x), max(rect.top(), y))
        self.card.show()
        if self.current != "flash":
            self.timer.start()

    def _frame(self):
        from cpu_build_up import filtered
        if not self.current:
            return
        if self.current == "flash":
            # A single still depicts the white overlay without auto-flashing.
            plan = (FLASH_MODE, 0, .55)
            text = T("经典闪白 · 仅展示静态示意")
        else:
            beat = ((time.monotonic() - self.started) * 5.) % 32.
            ramp = beat / 32.
            kick = math.exp(-5. * (beat % 1.))
            snap = dict(level=.85, energy=.35+.65*ramp, bass=.16+.82*kick,
                        high=.2+.7*ramp, mid=.55, onset_density=2.+6.*ramp)
            plan = self.driver.sample(0, self.current, beat, snap)
            text = Tf("{} · 加速预览 · 第 {} / 32 拍", T(dict(RANDOM_OPTIONS)[self.current]), int(beat)+1)
        if self.cfg is not None:
            plan = apply_strength(plan, self.cfg.data)
        self.caption.setText(text)
        self.pic.setPixmap(QPixmap.fromImage(filtered(self.image, plan)))


class BuildUpPicker(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(T("选择随机效果"))
        self.cfg = cfg
        self.hover = EffectHover(self, cfg=cfg)
        self.checks = {}
        layout = QVBoxLayout(self)
        intro = QLabel(T("悬停预览。每段随机选一种，所有屏幕同步。"))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        pool = random_pool(cfg.data.get("build_up_random"))
        for code, name in RANDOM_OPTIONS:
            check = QCheckBox(T(name))
            check.setObjectName("random_" + code)
            check.setChecked(code in pool)
            self.checks[code] = check
            self.hover.bind(check, code)
            layout.addWidget(check)
        self.status = QLabel()
        layout.addWidget(self.status)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        for label, slot in ((T("恢复默认"), self.defaults), (T("清空"), self.clear),
                            (T("取消"), self.reject), (T("保存"), self.save)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            button.setAutoDefault(False)
            bar.addWidget(button)
        self.save_button = button
        self.save_button.setObjectName("saveRandomEffects")
        for check in self.checks.values():
            check.toggled.connect(self._update)
        self._update()
        self.setMinimumWidth(350)

    def defaults(self):
        pool = random_pool()
        for code, check in self.checks.items():
            check.setChecked(code in pool)

    def clear(self):
        for check in self.checks.values():
            check.setChecked(False)

    def _update(self):
        count = sum(check.isChecked() for check in self.checks.values())
        self.save_button.setEnabled(count > 0)
        self.status.setText(Tf("已选 {} 种 · 下一段生效", count) if count else T("请至少选择一种效果"))

    def save(self):
        selected = [code for code, check in self.checks.items() if check.isChecked()]
        if not selected:
            return
        self.cfg["build_up_random"] = selected
        self.cfg.request_save()
        self.accept()
