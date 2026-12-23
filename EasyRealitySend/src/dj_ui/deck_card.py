# -*- coding: utf-8 -*-
"""DJ 仪表盘：仅渲染 Hub 快照，不直接访问网络/VDJ。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QProgressBar, QSizePolicy, QVBoxLayout, QWidget)

ACCENTS = {1: "#5eead4", 2: "#fbbf24", 3: "#f472b6", 4: "#60a5fa"}
DASH = "—"


def _fnum(v, fmt="%.1f"):
    try:
        return fmt % float(v)
    except (TypeError, ValueError):
        return DASH


def _ftime(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return DASH
    if v < 0:
        return DASH
    m, s = divmod(v, 60.0)
    return "%d:%04.1f" % (int(m), s)


def _pct(v):
    try:
        return "%.0f%%" % (max(0.0, min(1.0, float(v))) * 100.0)
    except (TypeError, ValueError):
        return DASH


class _Bar(QWidget):
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self._color = color
        self._on = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.name = QLabel("")
        self.name.setFixedWidth(36)
        self.name.setStyleSheet("color:#94a3b8;font-size:9px;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(7)
        self.bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.bar.setStyleSheet(
            "QProgressBar{background:#1e293b;border:0;border-radius:3px;}"
            "QProgressBar::chunk{background:%s;border-radius:3px;}" % color)
        self.value = QLabel(DASH)
        self.value.setFixedWidth(42)
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.value.setStyleSheet("color:#cbd5e1;font-size:9px;")
        self.pad = QLabel("●")
        self.pad.setFixedWidth(10)
        self.pad.setStyleSheet("color:#facc15;font-size:8px;")
        self.pad.hide()
        lay.addWidget(self.name)
        lay.addWidget(self.bar, 1)
        lay.addWidget(self.pad)
        lay.addWidget(self.value)

    def set_text(self, text):
        self.name.setText(text)

    def set_on(self, on):
        """stem 开关：亮=未静音，暗/按下去=静音；电平仍保留。"""
        self._on = on
        if on is False:
            self.name.setStyleSheet("color:#64748b;font-size:9px;")
            self.value.setStyleSheet("color:#8293aa;font-size:9px;")
            self.bar.setStyleSheet(
                "QProgressBar{background:#111c2b;border:0;border-radius:3px;}"
                "QProgressBar::chunk{background:#334155;border-radius:3px;}")
        else:
            self.name.setStyleSheet("color:#a9b8cc;font-size:9px;")
            self.value.setStyleSheet("color:#fde047;font-size:9px;")
            self.bar.setStyleSheet(
                "QProgressBar{background:#1e293b;border:0;border-radius:3px;}"
                "QProgressBar::chunk{background:%s;border-radius:3px;}"
                % self._color)

    def set_pad(self, pad):
        """pad 状态：True=开（黄灯），False=关（灰），None=未知。"""
        if pad is None:
            self.pad.hide()
            return
        self.pad.show()
        self.pad.setStyleSheet(
            "color:%s;font-size:8px;" % ("#facc15" if pad else "#475569"))
        self.pad.setToolTip("Pad 开" if pad else "Pad 关")

    def set_value(self, value, text=None):
        if value is None:
            self.bar.setValue(0)
            self.value.setText(DASH)
            return
        try:
            v = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            self.bar.setValue(0)
            self.value.setText(DASH)
            return
        self.bar.setValue(int(round(v * 1000)))
        self.value.setText(text if text is not None else _pct(v))


class DeckCard(QFrame):
    def __init__(self, deck_id, parent=None):
        super().__init__(parent)
        self.deck_id = int(deck_id)
        self.accent = ACCENTS.get(self.deck_id, "#94a3b8")
        self.setObjectName("deckCard")
        self.setStyleSheet(
            "#deckCard{background:#0b1424;border:1px solid #233247;"
            "border-radius:10px;}")

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(8)
        badge = QLabel(str(self.deck_id))
        badge.setFixedSize(24, 24)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(
            "background:%s;color:#06111f;border-radius:6px;"
            "font-weight:700;font-size:12px;" % self.accent)
        head.addWidget(badge)

        names = QVBoxLayout()
        names.setSpacing(0)
        self.title_label = QLabel(DASH)
        self.title_label.setStyleSheet(
            "color:#f8fafc;font-size:12px;font-weight:600;")
        self.title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.artist_label = QLabel(DASH)
        self.artist_label.setStyleSheet("color:#94a3b8;font-size:9px;")
        self.artist_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        names.addWidget(self.title_label)
        names.addWidget(self.artist_label)
        head.addLayout(names, 1)

        self.state_label = QLabel(DASH)
        self.state_label.setStyleSheet(
            "color:%s;font-size:9px;font-weight:700;" % self.accent)
        head.addWidget(self.state_label)
        root.addLayout(head)

        info = QHBoxLayout()
        info.setSpacing(10)
        self.bpm_label = QLabel(DASH)
        self.rate_label = QLabel(DASH)
        self.key_label = QLabel(DASH)
        self.pos_label = QLabel(DASH)
        for lab in (self.bpm_label, self.rate_label, self.key_label,
                    self.pos_label):
            lab.setStyleSheet("color:#cbd5e1;font-size:9px;")
        info.addWidget(QLabel("BPM"))
        info.addWidget(self.bpm_label)
        info.addWidget(QLabel("RATE"))
        info.addWidget(self.rate_label)
        info.addWidget(self.key_label)
        info.addStretch(1)
        info.addWidget(self.pos_label)
        root.addLayout(info)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(1)
        self.fader = _Bar(self.accent)
        self.trim = _Bar("#a3e635")
        self.eq_low = _Bar("#38bdf8")
        self.eq_mid = _Bar("#38bdf8")
        self.eq_high = _Bar("#38bdf8")
        self.filter = _Bar("#c084fc")
        rows = (("FADER", self.fader), ("TRIM", self.trim),
                ("HIGH", self.eq_high), ("MID", self.eq_mid),
                ("LOW", self.eq_low), ("FILTER", self.filter))
        for i, (name, bar) in enumerate(rows):
            bar.set_text(name)
            grid.addWidget(bar, i, 0)
        root.addLayout(grid)

        stem_wrap = QHBoxLayout()
        stem_wrap.setSpacing(4)
        stem_caption = QLabel("STEMS")
        stem_caption.setFixedWidth(36)
        stem_caption.setStyleSheet("color:#94a3b8;font-size:9px;")
        stem_wrap.addWidget(stem_caption, 0, Qt.AlignTop)
        stem_grid = QGridLayout()
        stem_grid.setContentsMargins(0, 0, 0, 0)
        stem_grid.setHorizontalSpacing(6)
        stem_grid.setVerticalSpacing(1)
        self.stem_bars = {}
        for i, key in enumerate(("v", "m", "b", "d")):
            b = _Bar("#facc15")
            b.set_text(key.upper())
            b.name.setFixedWidth(12)
            b.value.setFixedWidth(34)
            self.stem_bars[key] = b
            stem_grid.addWidget(b, i // 2, i % 2)
        stem_wrap.addLayout(stem_grid, 1)
        root.addLayout(stem_wrap)

        loop_row = QHBoxLayout()
        loop_row.setSpacing(6)
        self.loop_label = QLabel("LOOP —")
        self.loop_label.setStyleSheet("color:#94a3b8;font-size:9px;")
        self.loop_bar = QProgressBar()
        self.loop_bar.setRange(0, 1000)
        self.loop_bar.setTextVisible(False)
        self.loop_bar.setFixedHeight(5)
        self.loop_bar.setStyleSheet(
            "QProgressBar{background:#1e293b;border:0;border-radius:2px;}"
            "QProgressBar::chunk{background:#f97316;border-radius:2px;}")
        loop_row.addWidget(self.loop_label)
        loop_row.addWidget(self.loop_bar, 1)
        root.addLayout(loop_row)

        self.fx_label = QLabel("FX —")
        self.fx_label.setStyleSheet("color:#64748b;font-size:9px;")
        self.fx_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        root.addWidget(self.fx_label)

    def update_state(self, deck, caps=None):
        deck = deck or {}
        track = deck.get("track") or {}
        self.title_label.setText(track.get("title") or DASH)
        self.artist_label.setText(track.get("artist") or DASH)
        if deck.get("playing"):
            self.state_label.setText("PLAYING")
        elif deck.get("loaded"):
            self.state_label.setText("PAUSED")
        else:
            self.state_label.setText(DASH)

        self.bpm_label.setText(_fnum(deck.get("bpm")))
        rate = deck.get("rate")
        self.rate_label.setText(("%.2f×" % float(rate)) if rate is not None else DASH)
        self.key_label.setText(("KEY " + str(track.get("key"))) if track.get("key") else DASH)
        dur = track.get("duration")
        self.pos_label.setText(_ftime(deck.get("pos")) +
                               (("/" + _ftime(dur)) if dur else ""))

        self.fader.set_value(deck.get("fader"))
        self.trim.set_value(deck.get("trim"))
        eq = deck.get("eq") or {}
        for bar, key in ((self.eq_low, "low"), (self.eq_mid, "mid"),
                         (self.eq_high, "high")):
            v = eq.get(key)
            if v is None:
                bar.set_value(None)
            else:
                bar.set_value((float(v) + 1.0) / 2.0, "%.2f" % float(v))
        self.filter.set_value(deck.get("filter"))
        stems = deck.get("stems")
        stems_on = deck.get("stems_on") or {}
        stems_pad = deck.get("stems_pad") or {}
        stems_vol = deck.get("stems_vol") or {}
        has_stem_data = (isinstance(stems, dict) or bool(stems_on)
                         or bool(stems_pad) or bool(stems_vol))
        for key, bar in self.stem_bars.items():
            level = stems.get(key) if isinstance(stems, dict) else None
            mute = stems_on.get(key) if has_stem_data else None
            pad = stems_pad.get(key) if has_stem_data else None
            vol = stems_vol.get(key) if has_stem_data else None
            if key == "d" and has_stem_data:
                if "k" in stems_pad or "h" in stems_pad:
                    pk = stems_pad.get("k")
                    ph = stems_pad.get("h")
                    known = [x for x in (pk, ph) if x is not None]
                    pad = all(known) if known else None
                if "k" in stems_vol or "h" in stems_vol:
                    kvol = stems_vol.get("k")
                    hvol = stems_vol.get("h")
                    known = [x for x in (kvol, hvol) if x is not None]
                    vol = min(known) if known else None
                if "k" in stems_on or "h" in stems_on:
                    k_on = stems_on.get("k")
                    h_on = stems_on.get("h")
                    known = [x for x in (k_on, h_on) if x is not None]
                    mute = all(known) if known else None
            flags = []
            if pad is not None:
                flags.append(bool(pad))
            if mute is not None:
                flags.append(bool(mute))
            if vol is not None:
                flags.append(float(vol) > 0.02)
            # 任意一个已知条件为假 -> 灭；全真才亮。
            on = all(flags) if flags else None
            shown = None
            if vol is not None or level is not None:
                shown = max(float(vol or 0.0), float(level or 0.0))
            bar.set_value(shown)
            bar.set_on(on)
            bar.set_pad(pad)

        loop = deck.get("loop") or {}
        if loop.get("on"):
            self.loop_label.setText(
                "LOOP %s · i%s · s%s" % (
                    loop.get("beats") if loop.get("beats") is not None else "?",
                    loop.get("iter") if loop.get("iter") is not None else "?",
                    loop.get("step") if loop.get("step") is not None else "?"))
            self.loop_bar.setValue(int(round((loop.get("pos") or 0.0) * 1000)))
        else:
            self.loop_label.setText("LOOP OFF")
            self.loop_bar.setValue(0)

        fx = deck.get("effects") or {}
        names = []
        filt = (fx.get("filter") or {}).get("name")
        if filt:
            names.append("FILTER " + str(filt))
        for slot in (fx.get("fx") or {}).get("slots") or []:
            if slot.get("name"):
                names.append(str(slot["name"]))
        self.fx_label.setText("FX " + (" · ".join(names) if names else DASH))
