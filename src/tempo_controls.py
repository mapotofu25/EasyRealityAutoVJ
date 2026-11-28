"""Compact performance tempo controls and optional MIDI learning UI."""
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QComboBox,
                               QPushButton, QDoubleSpinBox, QLabel, QDialog,
                               QCheckBox, QDialogButtonBox)

from i18n import T, Tf, retranslate
from midi_tap import MidiTapInput
from tap_tempo import MODES, MIN_BPM, MAX_BPM, TapEstimator, TempoRequest, valid_bpm


class TempoControls(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.settings = window.cfg["audio"].setdefault("tempo", {})
        self.estimator = TapEstimator()
        self.midi = MidiTapInput()
        self.dialog = None
        self.devices = []
        self.connected = False
        self.status_message = ("MIDI 未启用", ())
        self.midi_status = T("MIDI 未启用")
        self.setObjectName("tempoControls")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.mode = QComboBox()
        self.mode.setObjectName("tempoMode")
        self.mode.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.mode.setMinimumWidth(140)
        for label, key in zip(("自动 BPM", "手动 BPM", "混合 BPM"), MODES):
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(self.settings.get("mode", "auto"))))
        self.mode.setToolTip("自动分析；手动敲拍；混合敲拍校正后跟随缓慢变速")
        layout.addWidget(self.mode)
        self.button = QPushButton("敲拍")
        self.button.setObjectName("tapTempo")
        self.button.setProperty("_i18nDynamic", True)
        self.button.setToolTip("跟随每拍连续敲击至少四次；自动模式下敲拍会切到混合模式。快捷键可在设置中修改。")
        self.button.clicked.connect(self.tap)
        layout.addWidget(self.button)
        self.bpm = QDoubleSpinBox()
        self.bpm.setObjectName("manualBpm")
        self.bpm.setRange(MIN_BPM, MAX_BPM)
        self.bpm.setDecimals(1)
        self.bpm.setSuffix(" BPM")
        self.bpm.setValue(valid_bpm(self.settings.get("manual_bpm")) or 120.0)
        self.bpm.setToolTip("手动输入速度会切到手动模式；不改变歌曲或码表的位置")
        self.bpm.setMaximumWidth(114)
        layout.addWidget(self.bpm)
        self.midi_button = QPushButton("MIDI")
        self.midi_button.setObjectName("midiTapSettings")
        self.midi_button.setMaximumWidth(60)
        self.midi_button.clicked.connect(self.show_midi)
        layout.addWidget(self.midi_button)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.bpm.valueChanged.connect(self._number_changed)
        self._send()
        self.poll = QTimer(self)
        self.poll.setInterval(20)
        self.poll.timeout.connect(self._poll_midi)
        # No device enumeration or polling while MIDI is unused.
        if self.settings.get("midi_enabled"):
            self._select_midi()
        retranslate(self)

    def _save(self):
        self.settings.update(mode=self.mode.currentData(), manual_bpm=self.bpm.value())
        self.window.cfg.request_save()

    def _send(self, tap=None, sync_at=0.0):
        self.window.engine.request_tempo(TempoRequest(self.mode.currentData(), self.bpm.value(), tap, sync_at))

    def _mode_changed(self):
        self.estimator.reset()
        self._send()
        self._save()
        self.button.setText(T("敲拍"))

    def _number_changed(self):
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData("manual"))
        self.mode.blockSignals(False)
        self.estimator.reset()
        self.button.setText(T("敲拍"))
        self._send()
        self._save()

    def tap(self, at=None):
        # clicked(bool) supplies False; MIDI supplies monotonic capture seconds.
        at = time.perf_counter() if at is None or isinstance(at, bool) else at
        result = self.estimator.tap(at)
        if result is None:
            return
        if self.mode.currentData() == "auto":
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(self.mode.findData("hybrid"))
            self.mode.blockSignals(False)
            self._send()
            self._save()
        if result.bpm:
            self.bpm.blockSignals(True)
            self.bpm.setValue(result.bpm)
            self.bpm.blockSignals(False)
            self._send(result)
            self._save()
            self.button.setText(Tf("敲拍 {}", result.count))
        else:
            self.button.setText(Tf("敲拍 {}/4", min(result.count, 3)))

    def sync(self):
        active = (self.window.engine.ui_snapshot() or {}).get("tempo", {}).get("active")
        if self.mode.currentData() == "manual" or active:
            self.estimator.reset()
            self.button.setText(T("敲拍"))
            self._send(sync_at=time.perf_counter())
            return True
        return False

    def show_midi(self):
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return
        dialog = QDialog(self.window)
        self.dialog = dialog
        dialog.setWindowTitle("MIDI 敲拍设置")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        self.midi_enabled = QCheckBox("启用 MIDI 敲拍")
        self.midi_enabled.setChecked(bool(self.settings.get("midi_enabled")))
        layout.addWidget(self.midi_enabled)
        self.device_combo = QComboBox()
        self.device_combo.setObjectName("midiTapDevice")
        layout.addWidget(self.device_combo)
        refresh = QPushButton("刷新 MIDI 设备")
        refresh.clicked.connect(lambda: self.midi.command("scan"))
        layout.addWidget(refresh)
        self.learn_button = QPushButton("学习敲拍按键")
        self.learn_button.setObjectName("midiTapLearn")
        self.learn_button.clicked.connect(self._learn)
        layout.addWidget(self.learn_button)
        self.binding_label = QLabel()
        self.binding_label.setProperty("_i18nDynamic", True)
        layout.addWidget(self.binding_label)
        self.status_label = QLabel(self.midi_status)
        self.status_label.setWordWrap(True)
        self.status_label.setProperty("_i18nDynamic", True)
        layout.addWidget(self.status_label)
        hint = QLabel('选择 MIDI 输入设备，再学习 Note 或 CC 敲拍按键。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dialog.close)
        layout.addWidget(close)
        self.midi_enabled.toggled.connect(self._midi_changed)
        self.device_combo.currentIndexChanged.connect(self._midi_changed)
        dialog.finished.connect(self._dialog_closed)
        self._fill_devices()
        self._binding_text()
        self.learn_button.setEnabled(self.connected)
        self.poll.start()
        self.midi.command("scan")
        dialog.resize(420, 280)
        retranslate(dialog)
        dialog.show()

    def _fill_devices(self):
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItem(T("请选择 MIDI 输入设备"), None)
        wanted = self.settings.get("midi_device")
        if not isinstance(wanted, (tuple, list)) or len(wanted) != 2:
            wanted = None
        for device in self.devices:
            self.device_combo.addItem(device[1], list(device))
        index = self.device_combo.findData(wanted)
        if index < 0 and wanted:
            self.device_combo.addItem(Tf("设备不可用：{}", wanted[1]), wanted)
            index = self.device_combo.count()-1
        self.device_combo.setCurrentIndex(max(0, index))
        self.device_combo.blockSignals(False)

    def _midi_changed(self):
        self.settings["midi_enabled"] = self.midi_enabled.isChecked()
        self.settings["midi_device"] = self.device_combo.currentData()
        self._save()
        self._select_midi()

    def _select_midi(self):
        self.connected = False
        if self.dialog is not None:
            self.learn_button.setEnabled(False)
        self.poll.start()
        enabled = self.settings.get("midi_enabled")
        self.midi.command("bind", self.settings.get("midi_binding"))
        self.midi.command("select", self.settings.get("midi_device") if enabled else None)
        if not enabled:
            self._status("MIDI 未启用")

    def _learn(self):
        self.midi.command("learn", True)
        self._status("等待按下控制器的 Note 或 CC 按钮…")

    def _binding_text(self):
        binding = self.settings.get("midi_binding")
        self.binding_label.setText(Tf("已绑定：{}，通道 {}，编号 {}", binding[0], binding[1]+1, binding[2])
                                  if binding else T("尚未绑定敲拍按键"))

    def _status(self, template, *args):
        self.status_message = (template, args)
        text = Tf(template, *args)
        self.midi_status = text
        self.midi_button.setToolTip(text)
        if self.dialog is not None:
            self.status_label.setText(text)

    def _poll_midi(self):
        for kind, value in self.midi.drain():
            if kind == "tap":
                # Never replay a backlog as new beats after a modal or stalled GUI.
                if self.settings.get("midi_enabled") and self.connected and 0 <= time.perf_counter()-value < .5:
                    self.tap(value)
            elif kind == "devices":
                self.devices = value
                if self.dialog is not None:
                    self._fill_devices()
                if not value:
                    self._status("未发现 MIDI 输入设备；可继续使用键盘敲拍")
            elif kind == "learned":
                self.settings["midi_binding"] = list(value)
                self._save()
                if self.dialog is not None:
                    self._binding_text()
                self._status("MIDI 敲拍按键已绑定")
            elif kind == "connected":
                self.connected = True
                if self.dialog is not None:
                    self.learn_button.setEnabled(True)
                self._status("MIDI 已连接：{}", value)
            elif kind == "error":
                self.connected = False
                if self.dialog is not None:
                    self.learn_button.setEnabled(False)
                self._status("MIDI 输入失败：{}；请检查设备后刷新并重新选择", value)
        if not self.settings.get("midi_enabled") and self.dialog is None:
            self.poll.stop()

    def _dialog_closed(self):
        self.midi.command("learn", False)
        self.dialog = None

    def retranslate(self):
        count = self.estimator.count
        self.button.setText(Tf("敲拍 {}", count) if count >= 4 else
                            Tf("敲拍 {}/4", count) if count else T("敲拍"))
        if self.dialog is not None:
            retranslate(self.dialog)
            self._binding_text()
        self._status(self.status_message[0], *self.status_message[1])

    def stop(self):
        self.poll.stop()
        if self.dialog is not None:
            self.dialog.close()
        return self.midi.stop()
