# -*- coding: utf-8 -*-
"""关于 / 日志 / 版本信息。"""

import os

from sender_brand import APP_TITLE

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout)

CHANGELOG = """1.6
- 音频与 DJ 数据同屏显示，各自独立发送开关
- VirtualDJ Network Control HTTP（默认 80）
- Stem pad / 音量 / 电平；黄色亮条
- 连接教程（按 DJ 软件分套）
- 修复无回包时轮询停摆，横推约 100ms
- 日志、版本、关于

1.1
- DJ 数据：四路 deck / loop / EQ / stem
- 独立 DJ 仪表盘

1.0
- WASAPI 音频发送端"""


class AboutDialog(QDialog):
    def __init__(self, parent=None, version="1.6", logs="", config=""):
        super().__init__(parent)
        self.logs = logs
        self.config = config
        self.setWindowTitle("关于 " + APP_TITLE)
        self.resize(560, 520)
        self.setStyleSheet("""
QDialog { background:#070d18; }
QLabel { color:#e6edf7; background:transparent; }
QPushButton#primary { background:#5eead4; color:#06111f; border:0;
    border-radius:8px; padding:7px 16px; font-weight:600; }
QPushButton#ghost { background:transparent; color:#a9b8cc;
    border:1px solid #2a3b52; border-radius:8px; padding:7px 14px; }
QPushButton#ghost:hover { border-color:#5eead4; color:#e6edf7; }
""")
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        title = QLabel(APP_TITLE)
        title.setStyleSheet("color:#f8fafc;font-size:18pt;font-weight:700;")
        ver = QLabel("版本 %s" % version)
        ver.setStyleSheet("color:#5eead4;font-size:10pt;font-weight:600;")
        desc = QLabel(
            "可向 Easy Reality AutoVJ 单独发送音频、DJ 数据，或同步双发。\n"
            "DJ 数据支持 VirtualDJ 和 djay Pro。VDJ stem pad 通过 Network Control HTTP 读取。")
        desc.setWordWrap(True)
        desc.setStyleSheet("color:#b6c3d6;font-size:9.5pt;")
        v.addWidget(title)
        v.addWidget(ver)
        v.addWidget(desc)

        log_title = QLabel("更新日志")
        log_title.setStyleSheet("color:#8fa0b8;font-size:9pt;font-weight:600;")
        v.addWidget(log_title)
        log = QLabel(CHANGELOG)
        log.setWordWrap(True)
        log.setStyleSheet("color:#94a3b8;font-size:8.5pt;")
        v.addWidget(log, 1)

        row = QHBoxLayout()
        self.btn_logs = QPushButton("打开日志文件夹")
        self.btn_logs.setObjectName("primary")
        self.btn_config = QPushButton("打开配置文件夹")
        self.btn_config.setObjectName("ghost")
        close = QPushButton("关闭")
        close.setObjectName("ghost")
        self.btn_logs.clicked.connect(self._open_logs)
        self.btn_config.clicked.connect(self._open_config)
        close.clicked.connect(self.accept)
        row.addWidget(self.btn_logs)
        row.addWidget(self.btn_config)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)

    def _open(self, path):
        if not path:
            return
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_logs(self):
        self._open(self.logs)

    def _open_config(self):
        self._open(self.config)
