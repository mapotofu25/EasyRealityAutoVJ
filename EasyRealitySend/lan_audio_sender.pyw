# -*- coding: utf-8 -*-
r"""ERSND —— Easy Reality Send（音频源 / DJ软件实时数据，A 机独立小 exe + 界面）。

⚠ 原入口 `lan_audio_sender.pyw` 曾经丢失（git 从未跟踪），导致：
   · `tools/build_sender_exe.py` 无法打包；
   · `dist_icon2\EasyReality_发送端.exe` 停在上一个版本，
     **不含 2026-10-18 的「自回声 P0 修复」**（发送端会把自己广播的回声学成对端，
      音频只发回本机、对端收不到，界面却显示"已握手"）。
本文件按 `src/lan_audio_send.py` 的公开接口重建，只做三件事：
   ① 选采集设备 / 采样率 / 端口（可选手填对端 IP）；
   ② 起停 `Sender`（采集 + 发送都在它自己的线程里）；
   ③ 每秒刷新一行状态：模式 / 对端 / 包率 / 丢包 / 错误。

**新增入口脚本必须立刻 `git add`** —— 这是第二次丢入口了。
"""

import os
import sys
import uuid

if not getattr(sys, "frozen", False):
    _here = os.path.dirname(os.path.abspath(__file__))
    _src = os.path.join(_here, "src")
    if os.path.isdir(_src) and _src not in sys.path:
        sys.path.insert(0, _src)

from PySide6.QtCore import QRectF, Qt, QTimer                     # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap               # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication,     # noqa: E402
                               QComboBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton,
                               QSizePolicy, QSpinBox, QVBoxLayout,
                               QWidget)

import lan_audio as LA                                          # noqa: E402
import lan_audio_send as LS                                     # noqa: E402
from ersnd_log import log, log_dir                              # noqa: E402
from dj_config import config_dir                                # noqa: E402

from sender_brand import APP_TITLE                               # noqa: E402
# ★ 2026-12-07：1.6
APP_CHANNEL = "1.6"


def _ensure_device_property_size():
    """SoundCard 0.4.6 的声明少了 PROPVARIANT 联合体的第二个指针宽度。"""
    if sys.platform != "win32":
        return
    from soundcard import mediafoundation as mf
    ffi = mf._ffi
    size = 8 + 2 * ffi.sizeof("void *")
    if ffi.sizeof("PROPVARIANT") >= size or getattr(mf._PropVariant, "_ersnd_sized", False):
        return

    class DeviceProperty(mf._PropVariant):
        _ersnd_sized = True

        def __init__(self):
            # 保持原有 ptr 接口和 PropVariantClear，底层缓冲由 CFFI 持有并清零。
            self._storage = ffi.new("char[]", size)
            self.ptr = ffi.cast("PROPVARIANT *", self._storage)

    mf._PropVariant = DeviceProperty


class ToggleSwitch(QAbstractButton):
    """简洁的发送开关：开=青色轨道，关=深色轨道。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedSize(52, 28)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        on = self.isChecked()
        enabled = self.isEnabled()
        track = QColor("#5eead4") if on else QColor("#26364c")
        if not enabled:
            track = QColor("#1d3b3a") if on else QColor("#1b2838")
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 14, 14)

        knob = QColor("#06111f") if on else QColor("#dbe7f5")
        if not enabled:
            knob = QColor("#6f819b")
        side = self.height() - 6
        x = self.width() - side - 3 if on else 3
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, 3, side, side))

        if self.hasFocus():
            p.setPen(QColor("#38bdf8"))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2),
                              13, 13)


class SenderWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("%s · %s" % (APP_TITLE, APP_CHANNEL))
        log.info("start %s %s", APP_TITLE, APP_CHANNEL)
        self.resize(980, 620)
        self.setMinimumSize(880, 560)
        try:
            from PySide6.QtGui import QIcon
            _p = _icon_path()
            if _p:
                self.setWindowIcon(QIcon(_p))
        except Exception:                                        # noqa: BLE001
            pass
        self.snd = None
        self._devs = []
        self.dj_hub = None
        self.dj_adapter = None
        self.dj_tx = None
        self.dj_dash = None
        self.dj_app = None
        self._status = {"audio": "音频：未开始", "dj": "DJ 数据：未开始"}

        self.setStyleSheet("""
QWidget { font-family:"Microsoft YaHei UI"; font-size:10pt; color:#e6edf7; }
QMainWindow { background:#070d18; }
QWidget#root { background:#070d18; }
QLabel { background:transparent; }
QFrame#card { background:#0d1726; border:1px solid #1f2d40; border-radius:12px; }
QLabel#caption { color:#8fa0b8; font-size:9pt; font-weight:600; }
QLabel#sectionTitle { color:#f8fafc; font-size:12pt; font-weight:700; }
QLabel#hint { color:#6f819b; font-size:9pt; }
QLabel#status { background:#0b1424; border:1px solid #1f2d40; border-radius:8px;
                padding:8px 10px; color:#a9b8cc; font-size:9pt; }
QLabel#chip { background:#102a30; border:1px solid #245a56; border-radius:9px;
              color:#5eead4; padding:2px 8px; font-size:8pt; font-weight:600; }
QComboBox, QSpinBox, QLineEdit {
    background:#0b1424; border:1px solid #26364c; border-radius:7px;
    padding:5px 8px; color:#e6edf7; min-height:24px;
    selection-background-color:#14363a; selection-color:#f8fafc; }
QComboBox:hover, QSpinBox:hover, QLineEdit:hover { border:1px solid #3a4f68; }
QComboBox:focus, QSpinBox:focus, QLineEdit:focus { border:1px solid #5eead4; }
QComboBox::drop-down { border:0; width:20px; }
QComboBox QAbstractItemView { background:#0d1726; border:1px solid #2a3b52;
    selection-background-color:#14363a; selection-color:#f8fafc;
    outline:0; padding:4px; }
QSpinBox::up-button, QSpinBox::down-button { background:#0d1726; border:0; width:16px; }
QPushButton#ghost { background:transparent; color:#a9b8cc; border:1px solid #2a3b52;
                    border-radius:8px; padding:7px 14px; }
QPushButton#ghost:hover { border-color:#5eead4; color:#e6edf7; }
QPushButton#ghost:disabled { color:#4b5b70; border-color:#1b2838; }
QToolTip { background:#0d1726; color:#e6edf7; border:1px solid #2a3b52; }
""")

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        badge = QLabel()
        badge.setObjectName("brandLogo")
        badge.setFixedSize(46, 46)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet("background:transparent;")
        _logo_path = _icon_path()
        _logo = QPixmap(_logo_path) if _logo_path else QPixmap()
        if not _logo.isNull():
            badge.setPixmap(_logo.scaled(46, 46, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
        else:
            badge.setText("ER")
            badge.setStyleSheet("color:#5eead4;font-size:14pt;font-weight:800;")
        header.addWidget(badge)
        titles = QVBoxLayout()
        titles.setSpacing(1)
        title = QLabel(APP_TITLE)
        title.setStyleSheet("color:#f8fafc;font-size:17pt;font-weight:700;")
        subtitle = QLabel("局域网音频与 DJ 实时数据发送端")
        subtitle.setObjectName("productSubtitle")
        subtitle.setStyleSheet("color:#8fa0b8;font-size:9pt;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        version = QLabel("v" + APP_CHANNEL)
        version.setObjectName("chip")
        version.setAlignment(Qt.AlignCenter)
        header.addWidget(version, 0, Qt.AlignTop)
        self.btn_about = QPushButton("关于")
        self.btn_about.setObjectName("ghost")
        self.btn_about.setFixedHeight(28)
        self.btn_about.setCursor(Qt.PointingHandCursor)
        self.btn_about.clicked.connect(self.open_about)
        header.addWidget(self.btn_about, 0, Qt.AlignTop)
        v.addLayout(header)

        content = QHBoxLayout()
        content.setSpacing(12)

        # ---------------- 音频源卡片 ----------------
        audio_card = QFrame()
        audio_card.setObjectName("card")
        self.audio_card = audio_card
        audio_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        audio_v = QVBoxLayout(audio_card)
        audio_v.setContentsMargins(14, 12, 14, 12)
        audio_v.setSpacing(8)

        audio_head = QHBoxLayout()
        audio_head.setSpacing(8)
        audio_title = QLabel("音频源")
        audio_title.setObjectName("sectionTitle")
        audio_head.addWidget(audio_title)
        audio_head.addStretch(1)
        self.audio_state = QLabel("未发送")
        audio_head.addWidget(self.audio_state)
        audio_switch_label = QLabel("发送")
        audio_switch_label.setObjectName("hint")
        audio_head.addWidget(audio_switch_label)
        self.sw_audio = ToggleSwitch()
        self.sw_audio.setToolTip("打开或关闭音频源发送")
        self.sw_audio.setAccessibleName("音频源发送开关")
        self.sw_audio.toggled.connect(self._toggle_audio)
        audio_head.addWidget(self.sw_audio)
        audio_v.addLayout(audio_head)

        audio_sub = QLabel("本机声音 / 麦克风")
        audio_sub.setObjectName("hint")
        audio_v.addWidget(audio_sub)

        self.audio_status = QLabel(self._status["audio"])
        self.audio_status.setObjectName("status")
        self.audio_status.setWordWrap(True)
        self.audio_status.setMinimumHeight(46)
        self.audio_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        audio_v.addWidget(self.audio_status)

        form_labels = []

        def form_row(layout, text, field):
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            layout.addRow(lbl, field)
            form_labels.append(lbl)
            field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            return lbl

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        self.cmb_dev = QComboBox()
        self.cmb_dev.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_dev.setMinimumContentsLength(8)
        self.cmb_dev.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        form_row(form, "采集设备", self.cmb_dev)

        self.cmb_sr = QComboBox()
        self.cmb_sr.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_sr.setMinimumContentsLength(6)
        for sr in (48000, 44100):
            self.cmb_sr.addItem("%d Hz" % sr, sr)
        form_row(form, "采样率", self.cmb_sr)

        self.sp_port = QSpinBox()
        self.sp_port.setRange(1024, 65535)
        self.sp_port.setValue(int(getattr(LA, "DEFAULT_PORT", 47811)))
        form_row(form, "端口", self.sp_port)

        self.ed_peer = QLineEdit()
        self.ed_peer.setPlaceholderText("留空 = 自动发现；也可填对端 IP")
        form_row(form, "对端 IP", self.ed_peer)
        self.audio_form = form
        audio_v.addLayout(form)
        audio_hint = QLabel("音频和 DJ 数据需使用不同的 UDP 端口。")
        audio_hint.setObjectName("hint")
        audio_hint.setWordWrap(True)
        audio_v.addWidget(audio_hint)
        audio_v.addStretch(1)

        # ---------------- DJ 数据卡片 ----------------
        dj_card = QFrame()
        dj_card.setObjectName("card")
        self.dj_card = dj_card
        dj_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        dj_v = QVBoxLayout(dj_card)
        dj_v.setContentsMargins(14, 12, 14, 12)
        dj_v.setSpacing(8)

        dj_head = QHBoxLayout()
        dj_head.setSpacing(8)
        dj_title = QLabel("DJ 软件实时数据")
        dj_title.setObjectName("sectionTitle")
        dj_head.addWidget(dj_title)
        dj_head.addStretch(1)
        self.dj_state = QLabel("未发送")
        dj_head.addWidget(self.dj_state)
        dj_switch_label = QLabel("发送")
        dj_switch_label.setObjectName("hint")
        dj_head.addWidget(dj_switch_label)
        self.sw_dj = ToggleSwitch()
        self.sw_dj.setToolTip("打开或关闭 DJ 数据发送")
        self.sw_dj.setAccessibleName("DJ 数据发送开关")
        self.sw_dj.toggled.connect(self._toggle_dj)
        dj_head.addWidget(self.sw_dj)
        dj_v.addLayout(dj_head)

        dj_sub = QLabel("VirtualDJ / djay Pro · 四路 deck")
        dj_sub.setObjectName("hint")
        dj_v.addWidget(dj_sub)

        self.dj_status = QLabel(self._status["dj"])
        self.dj_status.setObjectName("status")
        self.dj_status.setWordWrap(True)
        self.dj_status.setMinimumHeight(46)
        self.dj_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dj_v.addWidget(self.dj_status)

        dj_form = QFormLayout()
        self.dj_form = dj_form
        dj_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        dj_form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        dj_form.setHorizontalSpacing(10)
        dj_form.setVerticalSpacing(8)
        self.cmb_dj_app = QComboBox()
        self.cmb_dj_app.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_dj_app.setMinimumContentsLength(8)
        self.cmb_dj_app.addItem("VirtualDJ", "virtualdj")
        self.cmb_dj_app.addItem("djay Pro", "djay")
        form_row(dj_form, "数据源", self.cmb_dj_app)

        self.sp_osc = QSpinBox()
        self.sp_osc.setRange(1024, 65535)
        self.sp_osc.setValue(40100)
        # OSC 端口保留默认 40100 供底层兜底，HTTP 全量时界面不暴露
        self.sp_http = QSpinBox()
        self.sp_http.setRange(1, 65535)
        self.sp_http.setValue(80)
        form_row(dj_form, "VDJ HTTP 端口", self.sp_http)

        self.sp_djay = QSpinBox()
        self.sp_djay.setRange(1024, 65535)
        self.sp_djay.setValue(10000)
        form_row(dj_form, "djay OSC 接收端口", self.sp_djay)
        self.cmb_dj_app.currentIndexChanged.connect(self._sync_dj_source_fields)

        self.sp_dj_port = QSpinBox()
        self.sp_dj_port.setRange(1024, 65535)
        self.sp_dj_port.setValue(47812)
        form_row(dj_form, "数据输出端口", self.sp_dj_port)

        self.ed_dj_dest = QLineEdit()
        self.ed_dj_dest.setPlaceholderText("留空 = 广播；也可填对端 IP:端口")
        form_row(dj_form, "对端", self.ed_dj_dest)
        # 两侧表单共用同一标签列宽，输入框宽度随窗口缩放保持一致。
        label_w = max(lbl.sizeHint().width() for lbl in form_labels)
        for lbl in form_labels:
            lbl.setFixedWidth(label_w)
        self._sync_dj_source_fields()
        dj_v.addLayout(dj_form)

        dj_bottom = QHBoxLayout()
        dj_bottom.setSpacing(8)
        dj_hint = QLabel("DJ 数据只读，不控制播放。")
        dj_hint.setObjectName("hint")
        dj_hint.setWordWrap(True)
        dj_bottom.addWidget(dj_hint)
        dj_bottom.addStretch(1)
        self.btn_tutorial = QPushButton("连接教程")
        self.btn_tutorial.setObjectName("ghost")
        self.btn_tutorial.clicked.connect(self.open_tutorial)
        dj_bottom.addWidget(self.btn_tutorial)
        self.btn_dj_dash = QPushButton("打开 DJ 仪表盘")
        self.btn_dj_dash.setObjectName("ghost")
        self.btn_dj_dash.clicked.connect(self.open_dj_dashboard)
        dj_bottom.addWidget(self.btn_dj_dash)
        dj_v.addLayout(dj_bottom)
        dj_v.addStretch(1)

        content.addWidget(audio_card, 1)
        content.addWidget(dj_card, 1)
        v.addLayout(content, 1)

        self.dj_timer = QTimer(self)
        self.dj_timer.setInterval(1000)
        self.dj_timer.timeout.connect(self.refresh_dj)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh_status)

        self.reload_devices()
        self._update_buttons()

    # ------------------------------------------------------------------
    def reload_devices(self):
        self.cmb_dev.clear()
        self._devs = []
        try:
            import soundcard as sc
            _ensure_device_property_size()
            mics = sc.all_microphones(include_loopback=True)
        except Exception as e:                                   # noqa: BLE001
            self._show_status("audio", "读取采集设备失败：%s" % e)
            return
        for m in mics:
            self._devs.append(m)
            # ★★ 与旧版（2026.10.08.2）一致：系统声音条目带前缀，
            #    `is_loopback` 由这个前缀决定 —— 见 start_send()。
            _is_loop = bool(getattr(m, "isloopback", False))
            self.cmb_dev.addItem(("[系统声音] " if _is_loop else "") + m.name, m.name)
        # 默认选中第一个"系统声音"（现场绝大多数就是要发系统声音）
        for i in range(self.cmb_dev.count()):
            if self.cmb_dev.itemText(i).startswith("[系统声音]"):
                self.cmb_dev.setCurrentIndex(i)
                break

    def _dest(self):
        ip = (self.ed_peer.text() or "").strip()
        if not ip:
            return None
        return (ip, int(self.sp_port.value()))

    def _sending(self):
        return self.snd is not None or self.dj_adapter is not None

    def _confirm_stop(self, action, question):
        if not self._sending():
            return True
        box = QMessageBox(self)
        box.setWindowTitle(action)
        box.setText("正在发送中。%s" % question)
        confirm = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        confirm.setObjectName("stopAction")
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setStyleSheet("""
            QMessageBox { background: #0d1726; }
            QLabel { color: #f1f5f9; padding: 6px 0 10px; }
            QPushButton {
                background: #20334b; color: #ffffff; border: 1px solid #54708e;
                border-radius: 6px; padding: 7px 14px; min-width: 68px;
            }
            QPushButton:hover { background: #304966; }
            QPushButton:pressed { background: #142337; }
            QPushButton#stopAction { background: #a12639; border-color: #e56476; }
            QPushButton#stopAction:hover { background: #be3146; }
            QPushButton#stopAction:pressed { background: #801b2d; }
            QPushButton:focus, QPushButton#stopAction:focus { border-color: #5eead4; }
        """)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        self._apply_dark_titlebar(box)
        box.exec()
        accepted = box.clickedButton() == confirm
        box.deleteLater()
        return accepted

    def _sync_switch(self, switch, on):
        if switch.isChecked() != bool(on):
            switch.blockSignals(True)
            switch.setChecked(bool(on))
            switch.blockSignals(False)

    def _set_state_label(self, label, active):
        label.setText("发送中" if active else "未发送")
        color = "#5eead4" if active else "#6f819b"
        label.setStyleSheet("color:%s;font-size:9pt;font-weight:600;" % color)

    def _update_buttons(self):
        audio_active = self.snd is not None
        dj_active = self.dj_adapter is not None
        self._sync_switch(self.sw_audio, audio_active)
        self._sync_switch(self.sw_dj, dj_active)
        self._set_state_label(self.audio_state, audio_active)
        self._set_state_label(self.dj_state, dj_active)
        for control in (self.cmb_dev, self.cmb_sr, self.sp_port, self.ed_peer):
            control.setEnabled(not audio_active)
        for control in (self.cmb_dj_app, self.sp_http, self.sp_djay,
                        self.sp_dj_port, self.ed_dj_dest):
            control.setEnabled(not dj_active)

    def _show_status(self, channel, message):
        self._status[channel] = message
        label = self.audio_status if channel == "audio" else self.dj_status
        label.setText(message)

    def _toggle_audio(self, checked):
        if checked:
            if self.snd is not None:
                return
            try:
                self.start_send()
            except Exception as exc:                             # noqa: BLE001
                self._update_buttons()
                self._show_status("audio", "音频发送未启动：%s" % exc)
                QMessageBox.warning(self, APP_TITLE, self.audio_status.text())
        else:
            if self.snd is not None:
                self.stop_send()
            else:
                self._update_buttons()

    def _toggle_dj(self, checked):
        if checked:
            if self.dj_adapter is not None:
                return
            try:
                self.start_dj()
            except Exception as exc:                             # noqa: BLE001
                self.stop_dj()
                self._show_status("dj", "DJ 数据发送未启动：%s" % exc)
                QMessageBox.warning(self, APP_TITLE, self.dj_status.text())
        else:
            if self.dj_adapter is not None:
                self.stop_dj()
            else:
                self._update_buttons()

    def start_send(self):
        if self.snd is not None:
            return
        # ★★★ 与旧版逐参数对齐（从可用 exe 反解出来的）：
        #   is_loopback = "选中的是不是 [系统声音] 条目"，**绝不能用默认值/写死**。
        #   实测教训：默认 True 且名字对不上 ⇒ 一个 DATA 都没有；
        #             写死 False ⇒ 抓真麦克风 ⇒ 有包但全是静音。
        is_loop = self.cmb_dev.currentText().startswith("[系统声音]")
        dev = self.cmb_dev.currentData()          # 真实设备名（字符串）
        sr = int(self.cmb_sr.currentData() or 48000)
        if not dev:
            raise ValueError("请先选择可用的音频设备")
        if (self.dj_adapter is not None and
                int(self.sp_port.value()) == int(self.sp_dj_port.value())):
            raise ValueError("音频和 DJ 数据不能共用同一个 UDP 端口")
        sender = LS.Sender(device=dev, sr=sr, port=int(self.sp_port.value()),
                           dest=self._dest(), is_loopback=is_loop)
        if not sender.start():
            raise RuntimeError(getattr(sender, "error", "") or "音频启动失败")
        self.snd = sender
        self.timer.start()
        self._show_status("audio", "音频源已开始，正在等对端…")
        self._update_buttons()
        log.info("audio start port=%s", self.sp_port.value())

    def stop_send(self):
        self.timer.stop()
        had_sender = self.snd is not None
        if self.snd is not None:
            try:
                self.snd.stop()
            except Exception:                                    # noqa: BLE001
                log.error("stop failed")
            self.snd = None
        self._update_buttons()
        if had_sender:
            self._show_status("audio", "音频：已停止")
        log.info("audio stop")

    def _fail_audio(self, message):
        self.stop_send()
        self._show_status("audio", message)

    def refresh_status(self):
        if self.snd is None:
            return
        try:
            s = self.snd.snapshot()
        except Exception as e:                                   # noqa: BLE001
            self._show_status("audio", "音频状态读取失败：%s" % e)
            return
        if s.get("running") is False:
            self._fail_audio("发送已停止：音频线程异常退出")
            return
        mode = s.get("mode") or "—"
        peer = s.get("peer") or "（还没握手）"
        pps = s.get("pps") or 0
        lost = s.get("dropped") or 0
        err = s.get("error") or ""
        txt = ("模式：%s ｜ 对端：%s ｜ 包率：%.1f 包/秒 ｜ 丢：%d"
               % (mode, peer, float(pps), int(lost)))
        if err:
            txt += "\n⚠ %s" % err
        self._show_status("audio", "音频 · " + txt)

    def _sync_dj_source_fields(self):
        app = self.cmb_dj_app.currentData() or "virtualdj"
        is_djay = app == "djay"
        try:
            self.dj_form.setRowVisible(self.sp_http, not is_djay)
            self.dj_form.setRowVisible(self.sp_djay, is_djay)
        except AttributeError:
            self.sp_http.setVisible(not is_djay)
            self.sp_djay.setVisible(is_djay)

    def start_dj(self):
        if self.dj_adapter is not None:
            return
        from dj.hub import DjHub
        from dj.adapters.virtualdj import VirtualDjAdapter
        from dj.adapters.djay import DjayAdapter
        from dj.transport import DjTx
        dest = None
        app = self.cmb_dj_app.currentData() or "virtualdj"
        if app not in ("virtualdj", "djay"):
            raise ValueError("未支持的 DJ 软件")
        if (self.snd is not None and
                int(self.sp_dj_port.value()) == int(self.sp_port.value())):
            raise ValueError("音频和 DJ 数据不能共用同一个 UDP 端口")
        listen = 40101 if app == "virtualdj" else self.sp_djay.value()
        if listen == self.sp_dj_port.value() or (self.snd and listen == self.sp_port.value()):
            raise ValueError("DJ 软件接收端口与输出端口冲突")
        txt = (self.ed_dj_dest.text() or "").strip()
        if txt:
            host, _, port = txt.partition(":")
            try:
                dest = (host, int(port or self.sp_dj_port.value()))
            except ValueError:
                raise ValueError("对端格式应为 IP:端口") from None
            if not host or not 1 <= dest[1] <= 65535:
                raise ValueError("对端格式应为 IP:端口")
            if self.snd and dest[1] == self.sp_port.value():
                raise ValueError("DJ 对端端口和音频端口不能相同")
        app_name = "djay Pro" if app == "djay" else app
        hub = DjHub(uuid.uuid4().hex[:8], app_name)
        caps = dict(eq=True, filter=True, fx=True, stems=True, loop=True,
                    level=True, mix_weight=True)
        if app == "virtualdj":
            caps.update(path=True, trim=True, art=True)
        else:
            caps.update(path=False, trim=False)
        hub.set_caps(**caps)
        tx = DjTx(port=self.sp_dj_port.value(), rate_hz=30, dest=dest)
        if not tx.start(hub):
            try:
                tx.stop()
            except Exception:                                    # noqa: BLE001
                pass
            raise RuntimeError("DJ 数据端口 %d 无法绑定" % self.sp_dj_port.value())
        if app == "virtualdj":
            adapter = VirtualDjAdapter(
                hub, osc_port=self.sp_osc.value(),
                http_port=self.sp_http.value(), listen_port=40101,
                start_http=True)
        else:
            adapter = DjayAdapter(hub, listen_port=self.sp_djay.value())
        try:
            started = adapter.start()
        except Exception:
            try:
                adapter.stop()
            except Exception:                                    # noqa: BLE001
                pass
            try:
                tx.stop()
            except Exception:                                    # noqa: BLE001
                pass
            raise
        if not started:
            try:
                adapter.stop()
            except Exception:                                    # noqa: BLE001
                pass
            try:
                tx.stop()
            except Exception:                                    # noqa: BLE001
                pass
            raise RuntimeError("DJ 数据源未能启动")
        self.dj_tx, self.dj_hub, self.dj_adapter = tx, hub, adapter
        self.dj_app = app
        self.dj_timer.start()
        log.info("DJ data start app=%s djay_port=%s out=%s",
                 app, self.sp_djay.value(), self.sp_dj_port.value())
        self._show_status("dj", "DJ 软件实时数据已启动，等待数据…")
        self._update_buttons()
        if self.dj_dash is not None:
            self.dj_dash.attach_hub(hub, adapter, tx)

    def stop_dj(self):
        self.dj_timer.stop()
        had_dj = self.dj_adapter is not None
        if self.dj_adapter is not None:
            try:
                self.dj_adapter.stop()
            except Exception:                                    # noqa: BLE001
                log.error("stop failed")
            self.dj_adapter = None
        if self.dj_tx is not None:
            try:
                self.dj_tx.stop()
            except Exception:                                    # noqa: BLE001
                log.error("stop failed")
            self.dj_tx = None
        self.dj_hub = None
        self.dj_app = None
        self._update_buttons()
        if had_dj:
            self._show_status("dj", "DJ 数据：已停止")
        log.info("DJ data stop")
        if self.dj_dash is not None:
            self.dj_dash.detach()

    def _fail_dj(self, message):
        self.stop_dj()
        self._show_status("dj", message)

    def refresh_dj(self):
        if self.dj_adapter is None or self.dj_hub is None:
            return
        try:
            st = self.dj_adapter.status()
            snap = self.dj_hub.snapshot()
        except Exception as e:                                   # noqa: BLE001
            self._show_status("dj", "状态读取失败：%s" % e)
            return
        if st.get("running") is False or self.dj_tx.running is False:
            self._fail_dj("发送已停止：DJ 线程异常退出")
            return
        osc = st.get("osc") or {}
        http = st.get("http") or {}
        # Keep LAN receivers aware of a lost DJ source even while our UDP sender is alive.
        self.dj_hub.set_source(connected=bool(osc.get("ok") or http.get("ok")),
                               osc=osc.get("ok", False), http=http.get("ok", False))
        mix = snap.get("mix") or {}
        tx = self.dj_tx.stats if self.dj_tx is not None else {}
        mode = "OSC" if osc.get("ok") else ("HTTP" if http.get("ok") else "无数据")
        if not osc.get("ok") and not http.get("ok"):
            if self.dj_app == "djay":
                self._show_status("dj",
                    "DJ 源：无数据 · 请确认 djay 已启用 OSC，"
                    "目标地址填 127.0.0.1:%d" % self.sp_djay.value())
            else:
                self._show_status("dj",
                    "DJ 源：无数据 · 请确认 VDJ 已放歌；扩展插件装好 "
                    "Network Control（默认 HTTP 80）；仍无回包就重启 VDJ")
            return
        self._show_status("dj",
            "DJ 源：%s ｜ 可听：%s ｜ 主：%s ｜ 发送：%d 包 ｜ 错误：%d"
            % (mode, mix.get("audible"), mix.get("dominant"),
               int(tx.get("packets", 0)),
               int(st.get("errors", 0)) + int(tx.get("errors", 0))))

    def _asset_dir(self):
        bases = []
        if getattr(sys, "frozen", False):
            bases.append(getattr(sys, "_MEIPASS",
                                 os.path.dirname(sys.executable)))
        bases.append(os.path.dirname(os.path.abspath(__file__)))
        for base in bases:
            path = os.path.join(base, "assets")
            if os.path.isdir(path):
                return path
        return ""

    def open_about(self):
        try:
            from sender_ui.about import AboutDialog
            dlg = AboutDialog(self, APP_CHANNEL, log_dir(), config_dir())
            dlg.exec()
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, APP_TITLE, "关于窗口不可用：%s" % e)

    def open_tutorial(self):
        try:
            from sender_ui.tutorial import TutorialDialog
            app = self.cmb_dj_app.currentData() or "virtualdj"
            dlg = TutorialDialog(self, self._asset_dir(), app=app)
            dlg.exec()
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, APP_TITLE, "连接教程不可用：%s" % e)

    def open_dj_dashboard(self):
        try:
            from dj_ui.main_window import DjMainWindow
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, APP_TITLE, "DJ 仪表盘不可用：%s" % e)
            return
        if self.dj_dash is None:
            self.dj_dash = DjMainWindow()
        if self.dj_hub is not None:
            self.dj_dash.attach_hub(self.dj_hub, self.dj_adapter, self.dj_tx)
        self.dj_dash.show()
        self.dj_dash.raise_()
        self.dj_dash.activateWindow()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._apply_dark_titlebar()

    def _apply_dark_titlebar(self, window=None):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int((window or self).winId())
            value = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:                                        # noqa: BLE001
            pass

    def closeEvent(self, ev):
        if not self._confirm_stop("停止并退出", "确定停止发送并退出程序吗？"):
            ev.ignore()
            return
        log.info("close")
        self.stop_send()
        self.stop_dj()
        if self.dj_dash is not None:
            self.dj_dash.close()
            self.dj_dash = None
        super().closeEvent(ev)


def _icon_path():
    """发送端图标：源码运行取 assets/send.ico；打包后取 _MEIPASS/assets/send.ico。"""
    bases = []
    if getattr(sys, "frozen", False):
        bases.append(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    for base in bases:
        for rel in (("assets", "send.png"), ("send.png",),
                    ("assets", "send.ico"), ("send.ico",)):
            p = os.path.join(base, *rel)
            if os.path.isfile(p):
                return p
    return ""


def main():
    from diagnostic_privacy import protect_console
    protect_console()
    try:
        # 任务栏分组/图标必须在创建 QApplication 之前设置
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "EasyReality.Sender.1.6")
    except Exception:                                            # noqa: BLE001
        pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    try:
        from PySide6.QtGui import QIcon
        p = _icon_path()
        if not p:
            import appicon
            p = appicon.icon_path("send")
        if p:
            app.setWindowIcon(QIcon(p))
    except Exception:                                            # noqa: BLE001
        pass
    w = SenderWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
