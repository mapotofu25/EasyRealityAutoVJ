# -*- coding: utf-8 -*-
"""DJ 软件连接教程：每个 DJ 软件一套步骤，图片来自 assets/tutorial。"""

import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget,
                               QPushButton, QStackedWidget, QVBoxLayout,
                               QWidget)

TUTORIALS = {
    "virtualdj": {
        "title": "VirtualDJ 连接教程",
        "steps": [
            {
                "title": "1. 安装 Network Control（HTTP）",
                "body": "VDJ 打开设置 → 左侧「扩展插件」→ 搜索 Network Control。\n"
                        "按钮是「安装」就点安装；显示「卸载」说明已经装好。\n"
                        "装好后直接可用，默认 HTTP 80，不需要改端口或其他设置。\n"
                        "Easy Reality Send 中的 HTTP 端口保持默认值 80。\n"
                        "VDJ 不能联网时：先完全退出 VDJ，运行 VDJ_NetworkControl_离线安装\\install_network_control.bat；\n"
                        "再启动 VDJ。脚本只写本地配置，不需要联网。",
                "image": "vdj_network_control.png",
            },
            {
                "title": "2. 仪表盘 / 接收验证",
                "body": "在 Easy Reality Send 中打开「DJ 软件实时数据」的发送开关，再点「打开 DJ 仪表盘」查看四路 deck、loop 和 EQ。\n"
                        "在 Easy Reality AutoVJ 中接收 DJ 数据，两端的传输端口需一致，默认为 47812。",
                "image": "dashboard.png",
            },
        ],
    },
    "djay": {
        "title": "djay Pro 连接教程",
        "steps": [
            {
                "title": "1. djay Pro 6 开启 OSC",
                "body": "需要 djay Pro 订阅（播放器硬件只解锁部分功能，不含 OSC）。\n"
                        "打开 djay → 左上菜单 ≡ → 设置 → 高级设置 → 启用 OSC。\n"
                        "目标 IP 填 127.0.0.1，接收端口填 10000，再打开 OSC 开关。",
                "image": "djay_osc.png",
            },
            {
                "title": "2. 仪表盘验证",
                "body": "在 Easy Reality Send 中打开「DJ 软件实时数据」的发送开关，再点「打开 DJ 仪表盘」查看四路 deck、BPM/RATE、时间、\n"
                        "Fader、EQ、Filter、Loop、Neural Mix 和 FX。\n"
                        "没有数据时，先确认 djay 的 Enable OSC 已打开且端口是 10000。",
                "image": "djay_dashboard.png",
            },
        ],
    },
}

DEFAULT_APP = "virtualdj"
GENERIC = {
    "title": "DJ 软件连接教程",
    "steps": [
        {
            "title": "该软件教程待补充",
            "body": "当前软件没有专用教程。\n"
                    "请按该软件的官方说明配置独立输入，再用 Easy Reality Send 的 DJ 数据发送开关发送。",
            "image": "",
        }
    ],
}


class TutorialDialog(QDialog):
    def __init__(self, parent=None, assets_dir="", app=DEFAULT_APP):
        super().__init__(parent)
        self.assets_dir = assets_dir
        self.cfg = TUTORIALS.get(app) or GENERIC
        self.steps = self.cfg["steps"]
        self.setWindowTitle(self.cfg["title"])
        self.resize(940, 720)
        self.setMinimumSize(820, 620)
        self.setStyleSheet("""
QDialog { background:#070d18; }
QLabel { color:#e6edf7; background:transparent; }
QListWidget { background:#0d1726; border:1px solid #1f2d40; border-radius:8px;
              padding:6px; outline:0; }
QListWidget::item { padding:9px 8px; border-radius:6px; color:#a9b8cc; }
QListWidget::item:selected { background:#14363a; color:#f8fafc; }
QPushButton#primary { background:#5eead4; color:#06111f; border:0;
    border-radius:8px; padding:7px 18px; font-weight:600; }
QPushButton#ghost { background:transparent; color:#a9b8cc;
    border:1px solid #2a3b52; border-radius:8px; padding:7px 14px; }
QPushButton#ghost:hover { border-color:#5eead4; color:#e6edf7; }
""")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)
        head = QVBoxLayout()
        head.setSpacing(2)
        title = QLabel(self.cfg["title"])
        title.setStyleSheet("color:#f8fafc;font-size:16pt;font-weight:700;")
        sub = QLabel("仅用于 DJ软件实时数据；按步骤操作，截图里的红框就是要点")
        sub.setStyleSheet("color:#8fa0b8;font-size:9pt;")
        head.addWidget(title)
        head.addWidget(sub)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(12)
        self.list = QListWidget()
        self.list.setFixedWidth(200)
        for step in self.steps:
            self.list.addItem(step["title"])
        body.addWidget(self.list)
        self.stack = QStackedWidget()
        for step in self.steps:
            self.stack.addWidget(self._page(step))
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        foot = QHBoxLayout()
        self.btn_prev = QPushButton("上一步")
        self.btn_prev.setObjectName("ghost")
        self.btn_next = QPushButton("下一步")
        self.btn_next.setObjectName("primary")
        close = QPushButton("关闭")
        close.setObjectName("ghost")
        self.btn_prev.clicked.connect(self._prev)
        self.btn_next.clicked.connect(self._next)
        close.clicked.connect(self.accept)
        foot.addWidget(self.btn_prev)
        foot.addWidget(self.btn_next)
        foot.addStretch(1)
        foot.addWidget(close)
        root.addLayout(foot)

        self.list.currentRowChanged.connect(self._show)
        self.list.setCurrentRow(0)
        QTimer.singleShot(0, lambda: self.list.setCurrentRow(0))

    def showEvent(self, ev):
        super().showEvent(ev)
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            value = ctypes.c_int(1)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:                                        # noqa: BLE001
            pass

    def _page(self, step):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(4, 2, 4, 2)
        v.setSpacing(6)
        title = QLabel(step["title"])
        title.setStyleSheet("color:#f8fafc;font-size:13pt;font-weight:600;")
        body = QLabel(step["body"])
        body.setWordWrap(True)
        body.setStyleSheet("color:#b6c3d6;font-size:9.5pt;")
        v.addWidget(title)
        v.addWidget(body)
        if step.get("image"):
            img = QLabel()
            img.setAlignment(Qt.AlignCenter)
            img.setMinimumHeight(260)
            img.setStyleSheet("background:#0b1424;border:1px solid #1f2d40;"
                              "border-radius:8px;")
            path = os.path.join(self.assets_dir, "tutorial", step["image"])
            pix = QPixmap(path)
            if pix.isNull():
                img.setText("截图缺失：%s" % step["image"])
                img.setStyleSheet("color:#6f819b;background:#0b1424;"
                                  "border:1px solid #1f2d40;border-radius:8px;")
            else:
                img.setPixmap(pix.scaled(600, 420, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
            v.addWidget(img, 1)
        return page

    def _show(self, row):
        if row < 0:
            return
        self.stack.setCurrentIndex(row)
        self.btn_prev.setEnabled(row > 0)
        self.btn_next.setEnabled(row < len(self.steps) - 1)
        self.list.setCurrentRow(row)

    def _prev(self):
        row = max(0, self.list.currentRow() - 1)
        self.list.setCurrentRow(row)

    def _next(self):
        row = min(len(self.steps) - 1, self.list.currentRow() + 1)
        self.list.setCurrentRow(row)
