"""Control surface for local DJ connections and the independent four-deck monitor."""
import time

from PySide6.QtCore import Qt, QTimer, QBuffer, QIODevice
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
    QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QProgressBar, QPushButton, QVBoxLayout)

from dj_clock import Clock
from dj_live import LiveInput
from dj_receiver import numeric
from i18n import T

from dj_source_settings import DJSourceSettings, MODES

MATCH = dict(exact="精确匹配", unknown="未匹配", candidate="疑似匹配", conflict="版本冲突",
             partial="局部匹配", ambiguous="多个候选")


def settings_dialog(window, current):
    """Compatibility entry point for standalone hosts."""
    dlg = QDialog(window)
    dlg.setWindowTitle(T("DJ 数据源…"))
    layout = QVBoxLayout(dlg)
    page = DJSourceSettings(window, current)
    layout.addWidget(page)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    layout.addWidget(buttons)
    buttons.rejected.connect(dlg.reject)
    buttons.accepted.connect(lambda: dlg.accept() if page.validated() else None)
    if dlg.exec():
        return page.validated()


def label():
    widget = QLabel()
    widget.setTextFormat(Qt.PlainText)
    return widget


def cover_pixmap(raw):
    source = QBuffer()
    source.setData(raw)
    source.open(QIODevice.ReadOnly)
    reader = QImageReader(source)
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 16_777_216:
        return QPixmap()
    if max(size.width(), size.height()) > 256:
        size.scale(256, 256, Qt.KeepAspectRatio)
        reader.setScaledSize(size)
    image = reader.read()
    return QPixmap() if image.isNull() else QPixmap.fromImage(image)


def fmt(value, suffix=""):
    return f"{value:.2f}{suffix}" if numeric(value) else "—"


def loop_label(deck):
    loop = deck.get("loop") or {}
    if not deck.get("loaded") or type(loop.get("on")) is not bool:
        return "Loop —"
    if not loop["on"]:
        return "Loop " + T("关")
    beats = loop.get("beats")
    if numeric(beats) and beats > 0:
        return f"Loop {beats:g} " + T("拍")
    return "Loop " + T("开")


class Monitor(QDialog):
    def __init__(self, window, source):
        super().__init__(window, Qt.Window | Qt.CustomizeWindowHint | Qt.WindowTitleHint
                         | Qt.WindowSystemMenuHint | Qt.WindowCloseButtonHint)
        self.setWindowTitle(T("DJ 数据监视器"))
        self.resize(870, 426)
        self.source = source
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.status = label()
        bar.addWidget(self.status, 1)
        self.lock = QComboBox()
        self.lock.addItem(T("自动跟随"), None)
        for i in range(1, 5):
            self.lock.addItem(f"Deck {i}", i)
        self.lock.setCurrentIndex(source.locked or 0)
        self.lock.currentIndexChanged.connect(self.lock_changed)
        bar.addWidget(self.lock)
        refresh = QPushButton(T("刷新曲库"))
        refresh.clicked.connect(lambda: setattr(self.source, "refresh", True))
        bar.addWidget(refresh)
        grid = QGridLayout()
        layout.addLayout(grid)
        self.cards, self.art_keys = {}, {}
        for i in range(1, 5):
            box = QGroupBox(f"Deck {i}")
            grid.addWidget(box, (i-1)//2, (i-1)%2)
            stack = QVBoxLayout(box)
            line = QHBoxLayout()
            stack.addLayout(line)
            art = label()
            art.setFixedSize(88, 88)
            art.setAlignment(Qt.AlignCenter)
            line.addWidget(art)
            title = label()
            title.setWordWrap(True)
            line.addWidget(title, 1)
            progress = QProgressBar()
            progress.setRange(0, 1000)
            progress.setTextVisible(False)
            stack.addWidget(progress)
            info = label()
            stack.addWidget(info)
            self.cards[i] = box, title, art, info, progress
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(150)
        self.refresh()

    def lock_changed(self):
        self.source.locked = self.lock.currentData()

    def refresh(self):
        if not self.isVisible():
            return
        src = self.source
        text = dict(starting="正在连接", waiting="等待 DJ 数据", connected="已连接",
                    error="检查端口和数据源", invalid="读取失败")
        self.status.setText(f"{src.settings['mode']}   {T(text[src.status])}  {src.error}")
        packet = src.latest
        fresh = packet and time.monotonic() - packet[0] < 1.6 and src.status == "connected"
        rows = {d["id"]: d for d in packet[4]} if fresh else {}
        for n, (box, title, art, info, progress) in self.cards.items():
            d = rows.get(n, {})
            tr = d.get("track") or {}
            selected = fresh and packet[1].selection.deck_id == n
            badge = {"follow":"当前演出", "fade":"已暂停", "hold":"保持"}
            valid = d.get("valid") or {}
            fader = d.get("fader") if valid.get("fader", True) else None
            knob = d.get("filter") if valid.get("filter", True) else None
            labels = []
            if src.locked == n:
                labels.append(T("已锁定"))
            if selected:
                labels.append(T(badge[packet[1].selection.action]))
            elif d.get("playing") and ((numeric(fader) and fader <= .01)
                                       or (valid.get("audible") and d.get("audible") is False)):
                labels.append(T("未送主输出"))
            restricted = (not numeric(d.get("pos")) if src.settings.get("mode") == "prodjlink"
                          else (not numeric(fader) or not numeric(knob) or not numeric(d.get("pos"))))
            if d.get("loaded") and restricted:
                labels.append(T("数据受限"))
            labels.append(loop_label(d))
            box.setTitle(f"Deck {n}   " + " · ".join(labels))
            pos, dur = d.get("pos"), tr.get("duration")
            progress.setValue(int(1000 * min(1, max(0, pos/dur))) if numeric(pos) and numeric(dur) and dur > 0 else 0)
            match = T(MATCH[packet[5][n][1].status]) if d.get("loaded") and n in rows else ""
            title.setText(f"{str(tr.get('title') or T('未加载'))[:60]}\n{str(tr.get('artist') or '')[:40]}\n"
                          f"{fmt(d.get('bpm'))} BPM   {fmt(pos)} / {fmt(dur, ' s')}   {match}")
            eq = d.get("eq") or {}
            info.setText("EQ  " + " / ".join(fmt(eq.get(k)) for k in ("low","mid","high")) +
                         f"    Fader  {fmt(fader)}    Filter  {fmt(knob)}")
            raw = d.get("art")
            if self.art_keys.get(n, False) != raw:
                self.art_keys[n] = raw
                art.setText("♫")
                if isinstance(raw, bytes):
                    pix = cover_pixmap(raw)
                    if not pix.isNull():
                        art.setPixmap(pix.scaled(88, 88, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class Controls:
    def __init__(self, window, toolbar):
        self.window, self.source, self.monitor = window, None, None
        self.button = QPushButton()
        self.button.setProperty("_i18nDynamic", True)
        self.button.setCheckable(True)
        self.button.setMinimumHeight(32)
        self.button.toggled.connect(self.show_monitor)
        toolbar.insertWidget(toolbar.indexOf(window.btn_audio) + 1, self.button)
        self.apply(window.cfg.data.get("dj_input") or {})

    def retranslate(self):
        self.button.setText(T("DJ 数据监视器"))

    def shutdown(self):
        if self.source:
            self.source.stop()
            self.previous_thread = self.source.thread
            self.source = None
        self.window.engine.dj_clock = None
        if self.monitor:
            self.monitor.close()
            self.monitor.deleteLater()
            self.monitor = None

    def apply(self, settings):
        enabled = settings.get("mode") in MODES[1:]
        # Fine-tuning sync must not tear down the receiver or reset a locked deck.
        if enabled and self.source is not None:
            old = self.source.settings
            defaults = dict(port=None, back=40101, http=80, address="", mode=None,
                            dj_only=False, audio_first=False, xf_sides={})
            if all(old.get(k, v) == settings.get(k, v) for k, v in defaults.items()) and (
                    old.get("offset_ms", 0) != settings.get("offset_ms", 0)
                    or old.get("offset_enabled", True) != settings.get("offset_enabled", True)):
                self.source.settings = dict(settings)
                return
        self.shutdown()
        self.button.setVisible(enabled)
        if enabled:
            source = LiveInput(settings, self.window.cfg.data)
            self.source = source
            self.window.engine.dj_clock = Clock(source)
            source.start(getattr(self, "previous_thread", None))
        self.retranslate()

    def show_monitor(self, checked):
        if checked and self.source:
            if self.monitor is None:
                self.monitor = Monitor(self.window, self.source)
                self.monitor.finished.connect(lambda _: self.button.setChecked(False))
            self.monitor.show()
            self.monitor.raise_()
        elif self.monitor:
            self.monitor.hide()
