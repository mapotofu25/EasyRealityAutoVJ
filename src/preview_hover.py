# -*- coding: utf-8 -*-
"""Hover card displaying a silent live video; images/GIF retain static icons."""
from __future__ import annotations

import logging
import shutil
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from app_paths import runtime_root, storage_join
from live_preview import LivePreview

#: 悬停后多久没收到新帧就重发一次预览请求；解码线程卡在原生调用里时 take_frame
#: 永远为空，只能靠重发让 LivePreview 换掉卡死的线程。
FRAME_WAIT = 2.5
#: 重发上限，避免素材本身无法预览时每 2.5 秒无限重试。
MAX_PREVIEW_RETRY = 3


def clear_previews():
    """Explicit cleanup of legacy filmstrip caches; live preview creates none."""
    shutil.rmtree(storage_join(str(runtime_root()), "previews"), ignore_errors=True)


class PreviewHoverCard(QWidget):
    """无焦点悬浮卡；视频解码由独立后台服务负责。"""
    def __init__(self, parent=None):
        super().__init__(parent, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setObjectName("previewHover")
        self.setStyleSheet(
            "#previewHover{background:#141a20;border:1px solid #39516a;"
            "border-radius:8px;}"
            "QLabel{color:#dfe8f2;background:transparent;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        self.pic = QLabel(self)
        self.pic.setAlignment(Qt.AlignCenter)
        self._max_w = 192
        self._max_h = 108
        self.pic.setMinimumSize(self._max_w, self._max_h)
        self.pic.setMaximumSize(self._max_w, self._max_h)
        self.pic.setStyleSheet("background:#0d1218;border-radius:4px;")
        lay.addWidget(self.pic)
        self.info = QLabel(self)
        self.info.setWordWrap(True)
        self.info.setMaximumWidth(self._max_w)
        lay.addWidget(self.info)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self._decoder = LivePreview()
        self._token = None
        self._path = None
        self._retry = 0
        self._wait_since = time.monotonic()
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self._item = None
        self._dpr = 1.0
        self.hide()

    def _set_pix(self, pm):
        if pm is None or pm.isNull():
            return
        dpr = float(getattr(self, "_dpr", 1.0) or 1.0)
        tw = max(1, int(round(self._max_w * dpr)))
        th = max(1, int(round(self._max_h * dpr)))
        if pm.width() > tw or pm.height() > th:
            pm = pm.scaled(tw, th, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        self.pic.setPixmap(pm)

    def _static_icon(self, item):
        try:
            ic = item.icon_cached(192, 108)
            pm = ic.pixmap(192, 108) if hasattr(ic, "pixmap") else ic
            return pm
        except Exception:                                      # noqa: BLE001
            return None

    def show_for(self, item, detail, global_pos, thumb_w=0, thumb_h=0):
        if item is None:
            self.hide_card()
            return
        try:
            scr = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
            self._dpr = float(scr.devicePixelRatio() or 1.0) if scr is not None else 1.0
        except Exception:
            self._dpr = 1.0
        if thumb_w and thumb_h:
            self._max_w = max(120, int(round(float(thumb_w) * 1.2)))
            self._max_h = max(68, int(round(float(thumb_h) * 1.2)))
        else:
            self._max_w, self._max_h = 192, 108
        self.pic.setMinimumSize(self._max_w, self._max_h)
        self.pic.setMaximumSize(self._max_w, self._max_h)
        self.info.setMaximumWidth(self._max_w)
        self._item = item
        self.info.setText(detail or "")
        self.timer.stop()
        self._decoder.request()
        self.pic.clear()
        self._set_pix(self._static_icon(item))
        self._path = None
        self._retry = 0
        self._wait_since = time.monotonic()
        if getattr(item, "kind", "") == "video":
            try:
                path = getattr(item, "playback_path", None)
                path = path() if callable(path) else (path or item.path)
                self._path = str(path)
                self._token = self._decoder.request(path)
                self.timer.start()
            except (OSError, ValueError, RuntimeError):
                logging.getLogger(__name__).exception("Cannot start hover preview: %s", item.path)
        self.adjustSize()
        self.move(self._best_pos(global_pos))
        self.show()
        self.raise_()

    def _best_pos(self, pos):
        try:
            scr = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
            g = scr.availableGeometry()
            w, h = self.width(), self.height()
            x = pos.x() + 16
            y = pos.y() + 16
            if x + w > g.right():
                x = pos.x() - w - 12
            if y + h > g.bottom():
                y = g.bottom() - h - 8
            return pos.__class__(max(g.left(), x), max(g.top(), y))
        except Exception:                                      # noqa: BLE001
            return pos

    def _tick(self):
        result = self._decoder.take_frame()
        if result and result[0] == self._token and self.isVisible():
            self._retry = 0
            self._wait_since = time.monotonic()
            self._set_pix(QPixmap.fromImage(result[1]))
            return
        if self._decoder.idle:
            self.timer.stop()
            return
        # 扫描等重负载可能让解码线程卡在原生 FFmpeg 调用里，这时 take_frame 永远
        # 为空；重发请求会让 LivePreview 换掉卡死的线程，预览随即恢复。
        if self._path and time.monotonic() - self._wait_since > FRAME_WAIT:
            self._retry += 1
            self._wait_since = time.monotonic()
            if self._retry > MAX_PREVIEW_RETRY:
                self.timer.stop()
                return
            logging.getLogger(__name__).warning(
                "Hover preview produced no frame for %.1fs, retry %d: %s",
                FRAME_WAIT, self._retry, self._path)
            self._token = self._decoder.request(self._path)

    def recover(self):
        """后台重负载（扫描/打标）结束后自检，避免要重启软件预览才恢复。"""
        self._retry = 0
        self._wait_since = time.monotonic()
        return self._decoder.ensure_healthy()

    def hide_card(self):
        self.timer.stop()
        self._token = None
        self._item = None
        self._path = None
        self._retry = 0
        self._decoder.request()
        self.hide()

    def hideEvent(self, event):
        self.timer.stop()
        self._token = None
        self._path = None
        self._retry = 0
        self._decoder.request()
        super().hideEvent(event)

    def shutdown(self):
        self.hide_card()
        return self._decoder.close()
