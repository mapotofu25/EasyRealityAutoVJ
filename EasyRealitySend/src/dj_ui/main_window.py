# -*- coding: utf-8 -*-
"""DJ 只读仪表盘窗口：2×2 deck + mixer strip。"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QGridLayout, QLabel, QMainWindow, QVBoxLayout,
                               QWidget)

from dj.model import empty_state
from sender_brand import APP_TITLE
from .deck_card import DeckCard
from .mixer_strip import MixerStrip


class DjMainWindow(QMainWindow):
    def __init__(self, hub=None, adapter=None, tx=None):
        super().__init__()
        self.setWindowTitle(APP_TITLE + " · DJ 数据")
        self.resize(900, 620)
        self.setMinimumSize(760, 560)
        self.setStyleSheet(
            "QMainWindow{background:#060d18;}"
            "QLabel{color:#e2e8f0;}"
            "QToolTip{background:#0f172a;color:#e2e8f0;}")
        self.hub = None
        self.adapter = None
        self.tx = None

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(7)

        head = QGridLayout()
        head.setContentsMargins(2, 0, 2, 0)
        title = QLabel("DJ 数据 · 实时")
        title.setStyleSheet("color:#f8fafc;font-size:15px;font-weight:700;")
        self.source_label = QLabel("未连接")
        self.source_label.setStyleSheet("color:#94a3b8;font-size:10px;")
        self.detail_label = QLabel("")
        self.detail_label.setStyleSheet("color:#64748b;font-size:9px;")
        head.addWidget(title, 0, 0)
        head.addWidget(self.source_label, 0, 1)
        head.addWidget(self.detail_label, 1, 0, 1, 2)
        root.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.cards = []
        for i in range(4):
            card = DeckCard(i + 1)
            self.cards.append(card)
            grid.addWidget(card, i // 2, i % 2)
        root.addLayout(grid, 1)

        self.mixer = MixerStrip()
        root.addWidget(self.mixer)

        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self._last_status = {}
        self._last_tx = {}
        self.set_state(empty_state("", "—"))
        if hub is not None:
            self.attach_hub(hub, adapter, tx)

    def set_state(self, state):
        state = state or empty_state("", "—")
        decks = state.get("decks") or []
        caps = state.get("caps") or {}
        for i, card in enumerate(self.cards):
            card.update_state(decks[i] if i < len(decks) else {}, caps)
        self.mixer.update_state(state)
        src = state.get("source") or {}
        mode = src.get("mode") or ""
        connected = bool(src.get("connected"))
        if connected:
            self.source_label.setText(
                "%s · %s · %s" % (state.get("app") or "?", mode or "已连接",
                                  state.get("session") or ""))
        else:
            self.source_label.setText("等待数据 · %s" % (state.get("app") or "?"))
        self._refresh_detail()

    def set_status(self, status=None, tx=None):
        self._last_status = status or {}
        self._last_tx = tx or {}
        self._refresh_detail()

    def _refresh_detail(self):
        st = self._last_status or {}
        osc = st.get("osc") or {}
        http = st.get("http") or {}
        tx = self._last_tx or {}
        parts = []
        if osc:
            parts.append("OSC %s/%d包" % (
                "OK" if osc.get("ok") else "—", int(osc.get("packets") or 0)))
        if http:
            parts.append("HTTP %s/%d" % (
                "OK" if http.get("ok") else "—", int(http.get("packets") or 0)))
        if tx:
            parts.append("TX %d包" % int(tx.get("packets") or 0))
        err = int(st.get("errors") or 0) + int(tx.get("errors") or 0)
        if err:
            parts.append("错误 %d" % err)
        self.detail_label.setText(" · ".join(parts))

    def attach_hub(self, hub, adapter=None, tx=None):
        self.hub = hub
        self.adapter = adapter
        self.tx = tx
        self.timer.start()
        self._tick()

    def detach(self):
        self.timer.stop()
        self.hub = None
        self.adapter = None
        self.tx = None
        self.source_label.setText("未连接")

    def _tick(self):
        if self.hub is None:
            return
        try:
            self.set_state(self.hub.snapshot())
        except Exception:                                        # noqa: BLE001
            return
        status = None
        if self.adapter is not None:
            try:
                status = self.adapter.status()
            except Exception:                                    # noqa: BLE001
                status = None
        if status is not None or self.tx is not None:
            self.set_status(status or self._last_status,
                            self.tx.stats if self.tx is not None else None)

    def closeEvent(self, ev):
        self.timer.stop()
        super().closeEvent(ev)
