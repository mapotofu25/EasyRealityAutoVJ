# -*- coding: utf-8 -*-
"""BPM 倍频修正控件（本分支的精简版）。

朋友提交 c58e6fe 把「倍频修正」挂在完整的 performance tempo 面板上（自动 /
手动 / 混合 / MIDI / 敲拍）。本分支按要求移除了那一整套子系统，只保留倍频：

* 「倍频修正」开关：把自动识别到的**原始 BPM** 折算到常用范围（÷2 / ×2）
* 箭头菜单「设置 BPM 范围…」：下限 / 上限（40–300 BPM）
* 状态标签：等待 BPM / 确认中 / ÷2 → 140.0 / ×2 → … / 范围外

折算逻辑全部在引擎线程（`src/tempo_octave.py` 的 `OctaveCorrection`，由
`Engine._octave_snapshot` 每 tick 调用）；这里只读写配置、显示状态 —— GUI 线程
不参与音频热路径，也不去抢渲染锁（`ui_snapshot()` 是无锁快照）。
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QLabel, QMenu,
                               QToolButton, QVBoxLayout, QWidget)

from i18n import T, Tf, retranslate
import theme
from tempo_octave import bpm_range

MIN_BPM, MAX_BPM = 40.0, 300.0


class OctaveControls(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.settings = window.cfg["audio"].setdefault("tempo", {})
        self.status = {}
        self.range_dialog = None
        self.setObjectName("tempoOctave")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.button = QToolButton(self)
        self.button.setObjectName("tempoOctaveCorrection")
        self.button.setText("倍频修正")
        self.button.setCheckable(True)
        self.button.setChecked(bool(self.settings.get("octave_enabled", False)))
        self.button.setPopupMode(QToolButton.MenuButtonPopup)
        self.button.setMinimumHeight(32)
        self.button.setToolTip("只对自动识别的 BPM 尝试 ÷2 或 ×2；箭头可设置常用范围。")
        menu = QMenu(self.button)
        menu.addAction("设置 BPM 范围…", self.show_range)
        self.button.setMenu(menu)
        self.button.toggled.connect(self._changed)
        layout.addWidget(self.button)

        self.label = QLabel(self)
        self.label.setObjectName("tempoOctaveStatus")
        self.label.setProperty("_i18nDynamic", True)
        layout.addWidget(self.label)

        self._style()
        theme.register(self, self._style)
        retranslate(self)
        self._push()
        self.update_status({})

    # ---- 样式 -------------------------------------------------------------
    def _style(self):
        v = theme.V
        self.button.setStyleSheet(
            f"QToolButton{{background:{v('btn')};color:{v('text')};border:1px solid {v('border')};"
            "border-radius:6px;padding:4px 8px;min-height:26px;}"
            f"QToolButton:checked{{background:{v('accent_soft')};color:{v('accent_text')};"
            f"border-color:{v('accent_border')};}}")
        self.label.setStyleSheet(f"color:{v('muted')};")

    # ---- 配置读写 ---------------------------------------------------------
    def _save(self):
        self.settings["octave_enabled"] = bool(self.button.isChecked())
        try:
            self.window.cfg.request_save()
        except Exception:                                     # noqa: BLE001
            pass

    def _push(self):
        """把当前配置交给引擎（不可变小对象；引擎线程下一 tick 自然读取）。"""
        engine = getattr(self.window, "engine", None)
        push = getattr(engine, "request_octave", None)
        if push is None:
            return
        try:
            push(dict(self.settings))
        except Exception:                                     # noqa: BLE001
            pass

    def _changed(self, checked):
        self._save()
        self._push()
        self.update_status({})

    # ---- 状态显示 ---------------------------------------------------------
    def update_status(self, status):
        """`status` 来自 `engine.ui_snapshot()["octave"]`（引擎线程算好，无锁读）。"""
        self.status = dict(status or {})
        enabled = bool(self.button.isChecked())
        self.label.setVisible(enabled)
        if not enabled:
            return
        low, high = bpm_range(self.settings.get("octave_low", 100),
                              self.settings.get("octave_high", 180))
        # ★ 2026-11-29（用户）：倍频只对曲库识别不到的曲目生效；识别到曲库曲目
        #   时用曲库预分析的 BPM，界面明说「不折算」，免得以为开关坏了。
        if self.status.get("state") == "library":
            self.label.setText(T("曲库曲目 · 不折算"))
            try:
                _sid = int(self.status.get("song_id", -1) or -1)
            except (TypeError, ValueError):
                _sid = -1
            self.label.setToolTip(
                Tf("曲库已识别（ID {}）：使用曲库预分析的 BPM，倍频修正只对识别不到的曲目生效。", _sid))
            return
        raw = self.status.get("raw_bpm")
        bpm = self.status.get("effective_bpm")
        factor = self.status.get("factor", 1.0)
        if raw is None or bpm is None:
            text = T("等待 BPM")
        else:
            factor = float(factor or 1.0)
            head = "÷2" if factor == 0.5 else ("×2" if factor == 2.0 else "×1")
            text = "%s → %.1f" % (head, float(bpm))
            if self.status.get("state") == "pending":
                text += " · " + T("确认中")
            elif not (low <= float(bpm) <= high):
                text += " · " + T("范围外")
        self.label.setText(text)
        if raw is not None:
            self.label.setToolTip(
                Tf("原始 BPM：{:.1f}；常用范围：{:g}–{:g} BPM", float(raw), low, high))
        else:
            self.label.setToolTip("")

    # ---- BPM 常用范围对话框 ----------------------------------------------
    def _range_parent(self):
        # 控件会被摆进「音频与 DJ」对话框；范围窗口必须归当前顶层窗口所有，
        # 否则作为主窗口子窗口会被模态的「音频与 DJ」盖住/挡住输入。
        parent = self.parentWidget()
        return parent.window() if parent is not None else self.window

    def show_range(self):
        if self.range_dialog is not None:
            self.range_dialog.show()
            self.range_dialog.raise_()
            self.range_dialog.activateWindow()
            return
        dialog = QDialog(self._range_parent())
        dialog.setObjectName("tempoOctaveRange")
        dialog.setWindowTitle("BPM 倍频修正范围")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModal)
        self.range_dialog = dialog
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        low, high = bpm_range(self.settings.get("octave_low", 100),
                              self.settings.get("octave_high", 180))
        self.range_low, self.range_high = QDoubleSpinBox(), QDoubleSpinBox()
        for name, spin, value in (("tempoOctaveLow", self.range_low, low),
                                  ("tempoOctaveHigh", self.range_high, high)):
            spin.setObjectName(name)
            spin.setRange(MIN_BPM, MAX_BPM)
            spin.setDecimals(1)
            spin.setValue(value)
            spin.setSuffix(" BPM")
        form.addRow("下限", self.range_low)
        form.addRow("上限", self.range_high)
        layout.addLayout(form)
        hint = QLabel("仅选择原速、÷2、×2；都不在范围内时保留原速。真实高速曲目也可能被折半。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.range_error = QLabel()
        self.range_error.setProperty("_i18nDynamic", True)
        layout.addWidget(self.range_error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.setObjectName("tempoOctaveRangeButtons")
        buttons.accepted.connect(self._apply_range)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.finished.connect(self._range_closed)
        dialog.destroyed.connect(lambda *_, d=dialog: self._range_destroyed(d))
        dialog.resize(380, 180)
        retranslate(dialog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _apply_range(self):
        low, high = self.range_low.value(), self.range_high.value()
        if low >= high:
            self.range_error.setText(T("下限必须小于上限"))
            return
        self.settings["octave_low"] = float(low)
        self.settings["octave_high"] = float(high)
        self._save()
        self._push()
        self.update_status({})
        if self.range_dialog is not None:
            self.range_dialog.accept()

    def _range_closed(self):
        self.range_dialog = None

    def _range_destroyed(self, dialog):
        if self.range_dialog is dialog:
            self.range_dialog = None
