"""DJ source page shared with the audio input dialog."""
import ipaddress
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSlider, QSpinBox, QWidget)

from dj_live import offset_seconds
from dj_offset import OffsetMeasurement
from dj_receiver import numeric
from i18n import T, lang

MODES = ("off", "virtualdj", "djay", "lan", "prodjlink")
PORTS = (0, 40100, 10000, 47812, 0)


def text(zh, en):
    return en if lang() == "en" else zh


class ERSNDSettings(QWidget):
    """Widgets shared by the audio source selector and the DJ source selector."""
    def __init__(self, audio, dj):
        super().__init__()
        from lan_audio import DEFAULT_PORT

        target = (audio.get("device_by_source") or {}).get("lan")
        if audio.get("source_type") == "lan":
            target = audio.get("device_name") or target
        host, sep, raw = str(target or "").strip().rpartition(":")
        if not sep and not raw.isdecimal():
            host, raw = raw, ""
        try:
            host = str(ipaddress.IPv4Address(host))
        except ValueError:
            host = ""
        audio_port = int(raw) if raw.isdecimal() and len(raw) <= 5 else DEFAULT_PORT
        dj_port = dj.get("port") if dj.get("mode") == "lan" else dj.get("ersnd_port")

        self.setObjectName("ersndSettings")
        self.audio = QCheckBox(text("接收音频", "Receive audio"))
        self.audio.setChecked(audio.get("source_type") == "lan")
        self.audio.hide()
        self.audio_port = QSpinBox()
        self.audio_port.setFixedWidth(120)
        self.audio_port.setRange(1, 65535)
        self.audio_port.setValue(int(audio_port) if numeric(audio_port) and 1 <= audio_port <= 65535 else DEFAULT_PORT)
        self.audio_ip = QLineEdit(host)
        self.audio_ip.setMinimumWidth(180)
        self.dj = QCheckBox(text("接收 DJ 数据", "Receive DJ data"))
        self.dj.setChecked(dj.get("mode") == "lan")
        self.dj.hide()
        self.dj_port = QSpinBox()
        self.dj_port.setFixedWidth(120)
        self.dj_port.setRange(1, 65535)
        self.dj_port.setValue(int(dj_port) if numeric(dj_port) and 1 <= dj_port <= 65535 else PORTS[3])
        self.dj_ip = QLineEdit(str(dj.get("address") or ""))
        for check, fields in ((self.audio, (self.audio_port, self.audio_ip)),
                              (self.dj, (self.dj_port, self.dj_ip))):
            for field in fields:
                field.setEnabled(check.isChecked())
            check.toggled.connect(lambda on, fs=fields: [f.setEnabled(on) for f in fs])
        self.initial_audio = self.audio_target()

    def audio_target(self):
        if not self.audio.isChecked():
            return None
        host = self.audio_ip.text().strip()
        port = self.audio_port.value()
        return f"{host}:{port}" if host else str(port)

    def valid(self, local_dj):
        for enabled, field in ((self.audio, self.audio_ip), (self.dj, self.dj_ip)):
            if enabled.isChecked() and field.text().strip():
                try:
                    ipaddress.IPv4Address(field.text().strip())
                except ValueError:
                    QMessageBox.warning(self, "IP", T("请填写有效的 IPv4 地址"))
                    field.setFocus()
                    return False
        # VirtualDJ OSC sends to port and listens on back. djay and Easy Reality Send listen on port.
        listen = {"virtualdj": local_dj["back"], "djay": local_dj["port"],
                  "lan": self.dj_port.value()}.get(local_dj["mode"])
        if self.audio.isChecked() and self.audio_port.value() == listen:
            QMessageBox.warning(self, "Easy Reality Send", text("音频与 DJ 接收端口不能相同。",
                                                   "Audio and DJ must listen on different UDP ports."))
            return False
        return True


class DJSourceSettings(QWidget):
    def __init__(self, main, current, ersnd=None):
        super().__init__()
        self.main = main
        self.current = current
        form = QFormLayout(self)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        self.mode = QComboBox()
        self.ersnd = ersnd
        self.mode.addItems([T("仅音频"), "VirtualDJ / OSC", "djay Pro / OSC"])
        self.mode.addItem(text("Easy Reality Send（SND）", "Easy Reality Send (SND)") if ersnd is not None
                          else "Easy Reality Send / UDP")
        self.mode.addItem(text("ProDJ Link（CDJ / XDJ）", "ProDJ Link (CDJ / XDJ)"))
        original = current.get("mode", "off")
        self._local_mode = "off"
        self._local_port = PORTS[0]
        if original == "lan":
            local = current.get("local_mode", "off")
            self._local_mode = local if local in MODES[:3] else "off"
            lp = current.get("local_port")
            self._local_port = int(lp) if numeric(lp) and 1 <= lp <= 65535 else PORTS[MODES.index(self._local_mode)]
            selected_index = MODES.index("lan")
        else:
            selected_index = MODES.index(original) if original in MODES else 0
            self._local_mode = MODES[selected_index] if selected_index in (1, 2) else "off"
            p = current.get("port")
            default_port = PORTS[selected_index] or 40100
            self._local_port = int(p) if numeric(p) and 1 <= p <= 65535 else default_port
        self.mode.setCurrentIndex(selected_index)
        form.addRow(T("来源"), self.mode)
        self.mode_hint = QLabel()
        self.mode_hint.setObjectName("cardHint")
        self.mode_hint.setWordWrap(True)
        self.mode_hint.setProperty("_i18nDynamic", True)
        form.addRow(self.mode_hint)

        def spin(label, key, default):
            box = QSpinBox()
            box.setFixedWidth(110)
            box.setRange(1, 65535)
            value = current.get(key)
            box.setValue(int(value) if numeric(value) and 1 <= value <= 65535 else default)
            form.addRow(label, box)
            return box

        self.port = spin(text("OSC 端口", "OSC port") if ersnd is not None else T("端口"),
                         "port", 40100)
        self.back = spin(text("OSC Back 端口", "OSC Back port"), "back", 40101)
        self.http = spin(text("HTTP 端口", "HTTP port"), "http", 80)
        if ersnd is None:
            self.ip = QLineEdit(str(current.get("address") or ""))
        else:
            self.ip = ersnd.dj_ip
            self.lan_port = ersnd.dj_port
            form.addRow(text("DJ 数据接收端口", "DJ data receive port"), self.lan_port)
        self.ip.setMinimumWidth(180)
        form.addRow(T("发送端 IP（可留空）"), self.ip)
        self.delay = QLabel()
        self.delay.setProperty("_i18nDynamic", True)
        self.delay.setMinimumWidth(self.delay.fontMetrics().horizontalAdvance("−2000 ms"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(-2000, 2000)
        self.slider.setPageStep(50)
        self.slider.setValue(round(offset_seconds({**current, "offset_enabled": True}) * 1000))
        self.zero = QPushButton(text("回零", "Reset"))
        self.zero.setAutoDefault(False)
        self.zero.clicked.connect(lambda: self.slider.setValue(0))
        self.row = row = QHBoxLayout()
        row.addWidget(self.slider, 1)
        row.addWidget(self.delay)
        row.addWidget(self.zero)
        self.offset_on = QCheckBox(T("时间偏移（正值提前）"))
        self.offset_on.setChecked(bool(current.get("offset_enabled", True)))
        form.addRow(self.offset_on, row)
        self.active = QLabel()
        self.active.setObjectName("djStatus")
        self.active.setProperty("_i18nDynamic", True)
        self.active.setWordWrap(True)
        form.addRow(self.active)
        self.slider.valueChanged.connect(self.show_values)
        self.hint = QLabel()
        self.hint.setObjectName("cardHint")
        self.hint.setWordWrap(True)
        self.hint.setProperty("_i18nDynamic", True)
        form.addRow(self.hint)
        self.measure = QPushButton(text("测量音频与 DJ 偏差", "Measure audio / DJ offset"))
        self.measure.setAutoDefault(False)
        self.measure.clicked.connect(self.start)
        form.addRow(self.measure)
        self.result = QLabel()
        self.result.setObjectName("cardHint")
        self.result.setProperty("_i18nDynamic", True)
        self.result.setWordWrap(True)
        form.addRow(self.result)
        self.use_suggestion = QPushButton(text("采用建议值", "Use suggestion"))
        self.use_suggestion.setAutoDefault(False)
        self.use_suggestion.clicked.connect(lambda: self.slider.setValue(self.suggestion))
        form.addRow(self.use_suggestion)
        self.timer = QTimer(self)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.poll)
        self.ports = list(PORTS)
        if ersnd is not None and original == "lan":
            self.ports[MODES.index(self._local_mode)] = int(self._local_port)
        elif selected_index != 3:
            self.ports[selected_index] = int(self._local_port)
        self.mode.currentIndexChanged.connect(self.show_rows)
        self.show_rows(self.mode.currentIndex())
        self.initial = self.settings()
        for spinbox in (self.port, self.back, self.http):
            spinbox.valueChanged.connect(self.reset)
        self.ip.textChanged.connect(self.reset)
        if ersnd is not None:
            ersnd.audio.toggled.connect(self.reset)
            ersnd.audio_port.valueChanged.connect(self.reset)
            ersnd.audio_ip.textChanged.connect(self.reset)
            ersnd.dj_port.valueChanged.connect(self.reset)

    def show_rows(self, i):
        form = self.layout()
        if hasattr(self, "previous"):
            p = self.previous
            if p is not None and p not in (3, 4):
                self.ports[p] = self.port.value()
                self._local_mode = MODES[p]
                self._local_port = self.port.value()
        self.previous = i
        lan = i == 3
        remote_lan = lan and self.ersnd is not None
        if self.ersnd is not None:
            self.ersnd.dj.setChecked(lan)
        form.setRowVisible(self.mode, True)
        hints = {
            0: text("仅使用左侧音频信号；需要跟随 DJ 软件或 Easy Reality Send 时选择来源。",
                    "Uses the audio source on the left only. Select a source to follow DJ software or Easy Reality Send."),
            1: text("VirtualDJ 直连需要 HTTP 端口与 OSC 发送/接收端口，保持默认即可。",
                    "VirtualDJ direct needs HTTP plus OSC send/receive ports; defaults usually work."),
            2: text("djay Pro 只需一个 OSC 接收端口（默认 10000）。",
                    "djay Pro only needs one OSC receive port (default 10000)."),
            3: (text("从 Easy Reality Send 接收 DJ 数据；端口需与发送端一致（默认 47812）。",
                     "Receive DJ data from Easy Reality Send; match the sender's port (default 47812).")
                if self.ersnd is not None else
                text("Easy Reality Send / UDP 接收端口（默认 47812）。",
                     "Easy Reality Send / UDP receive port (default 47812).")),
            4: text("只读接入同一局域网内的 CDJ / XDJ。请退出 rekordbox 或占用 UDP 50000–50002 的软件；播放器首次可能提示确认未加密连接。",
                    "Read-only hot-plug into CDJ / XDJ players on the same LAN. Close rekordbox or other software using UDP 50000–50002; players may first ask to confirm an unencrypted connection."),
        }
        self.mode_hint.setText(hints.get(i, ""))
        form.setRowVisible(self.mode_hint, True)
        for widget in (self.row, self.active, self.hint, self.measure, self.result):
            form.setRowVisible(widget, i != 0)
        form.setRowVisible(self.port, i != 0 and not remote_lan and i != 4)
        if getattr(self, "lan_port", None) is not None:
            form.setRowVisible(self.lan_port, remote_lan)
        form.setRowVisible(self.ip, lan)
        for widget in (self.http, self.back):
            form.setRowVisible(widget, i == 1)
        if i and not remote_lan and i != 4:
            self.port.setValue(self.ports[i])
        self.reset()

    def source(self):
        return getattr(getattr(self.main, "_dj_controls", None), "source", None)

    def effective(self):
        settings = getattr(self.source(), "settings", {})
        return round(offset_seconds(settings)*1000) if self.current.get("offset_enabled", True) else 0

    def show_values(self):
        value = self.slider.value()
        self.delay.setText(f"{value:+d} ms")
        effective = self.effective()
        self.active.setText(text(f"当前生效 {effective:+d} ms。点击「应用」后保存滑条值。",
                                 f"Active offset: {effective:+d} ms. Click Apply to save the slider value."))

    def reset(self):
        self.timer.stop()
        self.measure.setEnabled(True)
        self.result.clear()
        self.suggestion = None
        self.layout().setRowVisible(self.use_suggestion, False)
        self.show_values()
        active = getattr(self.source(), "settings", self.current)
        self.hint.setText(text("偏移已关闭，当前按 0 ms 测量。勾选时间偏移后点「应用」即可开启。",
                               "Offset disabled. Measuring with 0 ms. Check the offset box and click Apply to enable it.")
                          if not self.current.get("offset_enabled", True) or not active.get("offset_enabled", True)
                          else text("请用当前已应用的音源和 DJ 来源连续播放同一版本，等待音频指纹识别。",
                                    "Play the same edit on the applied audio and DJ inputs until fingerprint recognition locks."))

    def settings(self):
        i = self.mode.currentIndex()
        if self.ersnd is not None and i == 3:
            local_mode = self._local_mode if self._local_mode in MODES[:3] else "off"
            local_port = int(self._local_port) if numeric(self._local_port) else self.ports[MODES.index(local_mode)]
            return dict(mode="lan", port=self.ersnd.dj_port.value(),
                        back=self.back.value(), http=self.http.value(),
                        address=self.ersnd.dj_ip.text().strip(),
                        offset_enabled=self.offset_on.isChecked(),
                        offset_ms=self.slider.value(), audio_first=False, dj_only=False,
                        ersnd_port=self.ersnd.dj_port.value(),
                        local_mode=local_mode, local_port=local_port)
        values = dict(mode=MODES[i], port=self.port.value(),
                    back=self.back.value(), http=self.http.value(),
                    address=self.ip.text().strip(),
                    offset_enabled=self.offset_on.isChecked(), offset_ms=self.slider.value(),
                    audio_first=False, dj_only=False)
        if self.ersnd is not None:
            values["ersnd_port"] = self.ersnd.dj_port.value()
        return values

    def validated(self):
        settings = self.settings()
        if settings["mode"] == "lan" and settings["address"]:
            try:
                ipaddress.IPv4Address(settings["address"])
            except ValueError:
                QMessageBox.warning(self, "IP", T("请填写有效的 IPv4 地址"))
                return None
        return {**self.current, **settings}

    def start(self):
        self.reset()
        if self.ersnd is not None and self.ersnd.audio_target() != self.ersnd.initial_audio:
            self.result.setText(text("请先应用音源设置，再打开此页测量。",
                                     "Apply the audio settings first, then reopen this page."))
            return
        if self.source() is None or any(self.settings()[k] != self.initial[k]
                                        for k in ("mode", "port", "back", "http", "address")):
            self.result.setText(text("请先应用 DJ 来源，再打开此页测量。", "Apply the DJ source first, then reopen this page."))
            return
        self.session = OffsetMeasurement()
        self.started = time.monotonic()
        self.measure.setEnabled(False)
        self.timer.start()
        self.poll()

    def poll(self):
        src = self.source()
        audio = self.main.audio.state.snapshot()
        now = time.monotonic()
        status, ms = self.session.observe(getattr(src, "latest", None), audio, now=now, perf=time.perf_counter())
        details = ""
        if self.session.reading:
            a, d, ar, dr = self.session.reading
            details = text(f"音频 {a:.3f} 秒（估速 ×{ar:.3f}） · DJ {d:.3f} 秒（×{dr:.3f}）",
                           f"Audio {a:.3f} s (est. ×{ar:.3f}) · DJ {d:.3f} s (×{dr:.3f})") + "\n"
        retry = status in ("sampling", "unstable", "speed", "audio") and now-self.started < 12
        if not retry:
            self.timer.stop()
            self.measure.setEnabled(True)
        if ms is not None:
            self.suggestion = ms
            self.layout().setRowVisible(self.use_suggestion, True)
            effective = self.effective()
            remaining = ms - effective
            self.result.setText(details + text(f"以生效偏移 {effective:+d} ms 计算，音频 − DJ 约 {remaining:+d} ms。建议设为 {ms:+d} ms。",
                                     f"At the active offset of {effective:+d} ms, audio − DJ ≈ {remaining:+d} ms. Suggested setting: {ms:+d} ms."))
            return
        reasons = {
            "dj": text("没有实时 DJ 播放位置，请正常播放并关闭循环。", "No live DJ position. Play continuously without loops."),
            "audio": text("缺少独立音频指纹定位，请检查采集和曲库识别。", "No independent fingerprint position. Check audio capture and recognition."),
            "version": text("音频与 DJ 未精确匹配同一版本。", "Audio and DJ are not matched to the same edit."),
            "speed": text("两路进度变化不一致，请保持当前速度连续播放。", "Play at a steady speed. The two playheads are drifting."),
            "sampling": text("正在核对两路进度。" if retry else "有效采样不足，请连续播放后重试。",
                             "Comparing positions." if retry else "Not enough samples. Keep playing and retry."),
            "range": text("偏差超出 ±2000 ms 范围。", "Offset exceeds ±2000 ms."),
        }
        progress = ""
        if retry:
            n = min(len(self.session.samples), self.session.count-1)
            progress = text("测量中", "Measuring") + f" {n}/{self.session.count} · "
        self.result.setText(details + progress + reasons.get(status, text(
            "定位有波动，请保持播放。", "Position fluctuating. Keep playing.")))
