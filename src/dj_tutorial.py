# -*- coding: utf-8 -*-
"""DJ 软件连接教程（移植自 Easy Reality Send 1.6）：每个 DJ 软件一套步骤和截图。"""

import os
import sys

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from i18n import T, Tf, retranslate as i18n_retranslate
import theme

DEFAULT_APP = "virtualdj"
APP_LABELS = (("virtualdj", "VirtualDJ"), ("djay", "djay Pro"))
TUTORIAL_IMAGES = ("vdj_network_control.png", "dashboard.png",
                   "djay_osc.png", "djay_dashboard.png")

TUTORIALS = {
    "virtualdj": {
        "title": "VirtualDJ 连接教程",
        "steps": [
            {
                "title": "1. 安装 Network Control（HTTP）",
                "body": "VDJ 打开设置 → 左侧「扩展插件」→ 搜索 Network Control。\n"
                        "按钮是「安装」就点安装；显示「卸载」说明已经装好。\n"
                        "装好后直接可用，默认 HTTP 80，不需要改端口或其他设置。\n"
                        "直接连接：在 AutoVJ 的「音频与 DJ」→右栏「DJ 数据源」选择「VirtualDJ / OSC」，HTTP 端口保持默认值 80。\n"
                        "经 Easy Reality Send 转发：在 AutoVJ 左侧「音源类型」选择「Easy Reality Send（SND）」接收音频；右栏「DJ 数据源」选择「Easy Reality Send（SND）」（DJ 接收端口默认 47812，与发送端一致）。\n"
                        "VDJ 不能联网时：先完全退出 VDJ，运行 VDJ_NetworkControl_离线安装\\install_network_control.bat；\n"
                        "再启动 VDJ。脚本只写本地配置，不需要联网。",
                "image": "vdj_network_control.png",
            },
            {
                "title": "2. 仪表盘 / 接收验证",
                "body": "直接连接：在 AutoVJ 的「音频与 DJ」→右栏「DJ 数据源」选择「VirtualDJ / OSC」，端口默认 40100（OSC Back 40101，HTTP 80），点「应用」。\n"
                        "经 Easy Reality Send 转发：在 AutoVJ 右栏「DJ 数据源」选择「Easy Reality Send（SND）」，DJ 数据接收端口与发送端保持一致（默认 47812）；左侧「音源类型」选择「Easy Reality Send（SND）」接收音频（默认 47811）。\n"
                        "连接成功后，AutoVJ 会接收四路 deck、loop 和 EQ 等实时数据；可用「测量音频与 DJ 偏差」验证数据是否到达。",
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
                "body": "直接连接：在 AutoVJ 的「音频与 DJ」→右栏「DJ 数据源」选择「djay Pro / OSC」，端口默认 10000，点「应用」。\n"
                        "经 Easy Reality Send 转发：在 AutoVJ 右栏「DJ 数据源」选择「Easy Reality Send（SND）」，DJ 数据接收端口与发送端保持一致（默认 47812）；左侧「音源类型」选择「Easy Reality Send（SND）」接收音频（默认 47811）。\n"
                        "连接成功后，AutoVJ 会接收四路 deck、BPM/RATE、时间、Fader、EQ、Filter、Loop、Neural Mix 和 FX 等实时数据。\n"
                        "没有数据时，先确认 djay 的 Enable OSC 已打开且端口是 10000；经 Easy Reality Send 转发时再确认两端的 47812 端口一致。",
                "image": "djay_dashboard.png",
            },
        ],
    },
}

GENERIC = {
    "title": "DJ 软件连接教程",
    "steps": [
        {
            "title": "该软件教程待补充",
            "body": "当前软件没有专用教程。\n"
                    "请按该软件的官方说明配置独立输入，再在 AutoVJ 的「音频与 DJ」→右栏「DJ 数据源」选择对应来源，或选择「Easy Reality Send（SND）」经转发接收。",
            "image": "",
        }
    ],
}


def tutorial_asset_roots(assets_dir=None):
    """按优先级返回可能存放 assets/tutorial 的目录列表。

    打包后资源由 PyInstaller 解到 ``sys._MEIPASS/assets/tutorial``；源码运行从
    项目根 ``assets/tutorial`` 读取。``config.app_base_dir()`` 是用户数据目录，
    不用于随包静态资源。显式传入的 ``assets_dir`` 优先（兼容 SND 的 assets 根目录）。
    """
    roots = []

    def add(path):
        if not path:
            return
        path = os.path.abspath(path)
        if path not in roots:
            roots.append(path)

    if assets_dir:
        add(assets_dir)
        add(os.path.join(assets_dir, "tutorial"))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        add(os.path.join(meipass, "assets"))
        add(os.path.join(meipass, "assets", "tutorial"))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        add(os.path.join(exe_dir, "_internal", "assets"))
        add(os.path.join(exe_dir, "_internal", "assets", "tutorial"))
        add(os.path.join(exe_dir, "assets"))
        add(os.path.join(exe_dir, "assets", "tutorial"))
    here = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(here)
    add(os.path.join(project_root, "assets"))
    add(os.path.join(project_root, "assets", "tutorial"))
    return roots


def find_tutorial_image(filename, assets_dir=None):
    """返回教程截图绝对路径；找不到返回 None。"""
    if not filename:
        return None
    if os.path.isabs(filename) and os.path.isfile(filename):
        return filename
    for root in tutorial_asset_roots(assets_dir):
        path = os.path.join(root, filename)
        if os.path.isfile(path):
            return path
    return None


def tutorial_app_for_mode(mode):
    """当前 DJ 来源模式 → 默认教程；off / lan（SND）按约定默认 VirtualDJ。"""
    return "djay" if str(mode or "").lower() == "djay" else DEFAULT_APP


class TutorialDialog(QDialog):
    def __init__(self, parent=None, assets_dir=None, app=DEFAULT_APP):
        super().__init__(parent)
        self.assets_dir = assets_dir
        self.app = app if app in TUTORIALS else DEFAULT_APP
        self.cfg = TUTORIALS[self.app]
        self.steps = self.cfg["steps"]
        self._image_labels = []
        self._setup_ui()
        self._build_steps()
        self._apply_style()
        theme.register(self, self._apply_style)

    def _setup_ui(self):
        self.setWindowTitle(T(self.cfg["title"]))
        self.resize(980, 740)
        self.setMinimumSize(860, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title_label = QLabel(T(self.cfg["title"]))
        self.title_label.setObjectName("cardTitle")
        self.title_label.setProperty("_i18nDynamic", True)
        self.subtitle_label = QLabel(T("仅用于 DJ 软件实时数据；按步骤操作，截图里的红框就是要点"))
        self.subtitle_label.setObjectName("cardSubtitle")
        self.subtitle_label.setWordWrap(True)
        titles.addWidget(self.title_label)
        titles.addWidget(self.subtitle_label)
        head.addLayout(titles, 1)

        self.app_group = QButtonGroup(self)
        self.app_group.setExclusive(True)
        self.app_buttons = {}
        switch = QHBoxLayout()
        switch.setSpacing(6)
        for key, label in APP_LABELS:
            button = QPushButton(label)
            button.setObjectName("segmentButton")
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setChecked(key == self.app)
            button.setToolTip(T("切换查看 VirtualDJ / djay Pro 教程"))
            button.clicked.connect(lambda _checked=False, k=key: self.set_app(k))
            self.app_group.addButton(button)
            self.app_buttons[key] = button
            switch.addWidget(button)
        head.addLayout(switch, 0)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(12)

        list_card = QFrame()
        list_card.setObjectName("sndCard")
        list_card.setFixedWidth(280)
        list_lay = QVBoxLayout(list_card)
        list_lay.setContentsMargins(14, 12, 14, 12)
        list_lay.setSpacing(8)
        list_title = QLabel(T("步骤"))
        list_title.setObjectName("cardCaption")
        list_lay.addWidget(list_title)
        self.list = QListWidget()
        self.list.setObjectName("stepList")
        list_lay.addWidget(self.list, 1)
        body.addWidget(list_card)

        content_card = QFrame()
        content_card.setObjectName("sndCard")
        content_lay = QVBoxLayout(content_card)
        content_lay.setContentsMargins(14, 12, 14, 12)
        content_lay.setSpacing(8)
        self.stack = QStackedWidget()
        content_lay.addWidget(self.stack, 1)
        body.addWidget(content_card, 1)
        root.addLayout(body, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.step_label = QLabel("")
        self.step_label.setObjectName("cardSubtitle")
        self.step_label.setProperty("_i18nDynamic", True)
        foot.addWidget(self.step_label)
        foot.addStretch(1)
        self.btn_prev = QPushButton(T("上一步"))
        self.btn_prev.setObjectName("ghostButton")
        self.btn_prev.setAutoDefault(False)
        self.btn_next = QPushButton(T("下一步"))
        self.btn_next.setObjectName("primaryButton")
        self.btn_next.setAutoDefault(False)
        self.close_btn = QPushButton(T("关闭"))
        self.close_btn.setObjectName("ghostButton")
        self.close_btn.setAutoDefault(False)
        self.btn_prev.clicked.connect(self._prev)
        self.btn_next.clicked.connect(self._next)
        self.close_btn.clicked.connect(self.accept)
        foot.addWidget(self.btn_prev)
        foot.addWidget(self.btn_next)
        foot.addWidget(self.close_btn)
        root.addLayout(foot)

        self.list.currentRowChanged.connect(self._show)

    def _build_steps(self):
        self.cfg = TUTORIALS.get(self.app) or GENERIC
        self.steps = self.cfg["steps"]
        self.setWindowTitle(T(self.cfg["title"]))
        self.title_label.setText(T(self.cfg["title"]))
        self.list.blockSignals(True)
        self.list.clear()
        while self.stack.count():
            page = self.stack.widget(0)
            self.stack.removeWidget(page)
            page.setParent(None)
            page.deleteLater()
        self._image_labels = []
        for step in self.steps:
            item = QListWidgetItem(T(step["title"]))
            item.setSizeHint(QSize(0, 34))
            self.list.addItem(item)
            self.stack.addWidget(self._page(step))
        self.list.blockSignals(False)
        if self.list.count():
            self.list.setCurrentRow(0)
            self._show(0)

    def _page(self, step):
        page = QWidget()
        page.setObjectName("tutorialPage")
        v = QVBoxLayout(page)
        v.setContentsMargins(2, 2, 2, 2)
        v.setSpacing(8)
        title = QLabel(T(step["title"]))
        title.setObjectName("tutorialStepTitle")
        title.setProperty("_i18nDynamic", True)
        body = QLabel(T(step["body"]))
        body.setObjectName("tutorialStepBody")
        body.setProperty("_i18nDynamic", True)
        body.setWordWrap(True)
        v.addWidget(title)
        v.addWidget(body)
        if step.get("image"):
            img = QLabel()
            img.setObjectName("tutorialImage")
            img.setProperty("tutorialImage", step["image"])
            img.setAlignment(Qt.AlignCenter)
            img.setWordWrap(True)
            img.setMinimumHeight(260)
            path = find_tutorial_image(step["image"], self.assets_dir)
            pix = QPixmap(path) if path else QPixmap()
            if pix.isNull():
                img.setText(Tf("截图缺失：{}", step["image"]))
            else:
                img.setPixmap(pix.scaled(620, 440, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
            v.addWidget(img, 1)
            self._image_labels.append(img)
        return page

    def set_app(self, app):
        app = app if app in TUTORIALS else DEFAULT_APP
        for key, button in self.app_buttons.items():
            button.blockSignals(True)
            button.setChecked(key == app)
            button.blockSignals(False)
        if app == self.app and self.steps:
            if self.list.count():
                self.list.setCurrentRow(0)
            return
        self.app = app
        self._build_steps()

    def _show(self, row):
        if row < 0 or row >= len(self.steps):
            return
        if self.stack.currentIndex() != row:
            self.stack.setCurrentIndex(row)
        if self.list.currentRow() != row:
            self.list.setCurrentRow(row)
        self.btn_prev.setEnabled(row > 0)
        self.btn_next.setEnabled(row < len(self.steps) - 1)
        self.step_label.setText(Tf("步骤 {} / {}", row + 1, len(self.steps)))

    def _prev(self):
        row = max(0, self.list.currentRow() - 1)
        self.list.setCurrentRow(row)

    def _next(self):
        row = min(len(self.steps) - 1, self.list.currentRow() + 1)
        self.list.setCurrentRow(row)

    def _apply_style(self):
        v = theme.V
        self.setStyleSheet(f"""
QDialog {{ background: {v('bg')}; }}
QFrame#sndCard {{ background: {v('card')}; border: 1px solid {v('card_border')}; border-radius: 12px; }}
QLabel#cardTitle {{ color: {v('text')}; font-size: 14pt; font-weight: 700; background: transparent; }}
QLabel#cardSubtitle {{ color: {v('muted')}; font-size: 9pt; background: transparent; }}
QLabel#cardCaption {{ color: {v('muted')}; font-size: 9pt; font-weight: 600; background: transparent; }}
QWidget#tutorialPage {{ background: transparent; }}
QListWidget#stepList {{
    background: {v('panel2')}; border: 1px solid {v('border')}; border-radius: 8px;
    padding: 6px; outline: 0; color: {v('text')};
}}
QListWidget#stepList::item {{ padding: 9px 8px; border-radius: 6px; color: {v('muted')}; }}
QListWidget#stepList::item:selected {{ background: {v('accent_soft')}; color: {v('accent_text')}; }}
QLabel#tutorialStepTitle {{ color: {v('text')}; font-size: 12pt; font-weight: 700; background: transparent; }}
QLabel#tutorialStepBody {{ color: {v('text')}; font-size: 9.5pt; background: transparent; }}
QLabel#tutorialImage {{
    background: {v('panel2')}; border: 1px solid {v('border')}; border-radius: 8px;
    color: {v('muted')}; padding: 4px;
}}
QPushButton#segmentButton {{
    background: transparent; color: {v('muted')}; border: 1px solid {v('border')};
    border-radius: 8px; padding: 5px 12px; min-height: 24px;
}}
QPushButton#segmentButton:hover {{ color: {v('text')}; border-color: {v('accent_border')}; }}
QPushButton#segmentButton:checked {{
    background: {v('accent_soft')}; color: {v('accent_text')};
    border-color: {v('accent_border')}; font-weight: 600;
}}
QPushButton#primaryButton {{
    background: {v('accent_soft')}; color: {v('accent_text')}; border: 1px solid {v('accent_border')};
    border-radius: 8px; padding: 6px 16px; min-height: 28px; font-weight: 600;
}}
QPushButton#primaryButton:hover {{ background: {v('accent_border')}; color: {v('bg')}; }}
QPushButton#primaryButton:disabled {{ color: {v('muted')}; border-color: {v('border')}; background: transparent; }}
QPushButton#ghostButton {{
    background: transparent; color: {v('text')}; border: 1px solid {v('border')};
    border-radius: 8px; padding: 6px 16px; min-height: 28px;
}}
QPushButton#ghostButton:hover {{ border-color: {v('accent_border')}; }}
QPushButton#ghostButton:disabled {{ color: {v('muted')}; border-color: {v('border')}; }}
""")

    def showEvent(self, ev):
        try:
            i18n_retranslate(self)
        except Exception:                                        # noqa: BLE001
            pass
        super().showEvent(ev)
        try:
            theme.apply_titlebar(self)
        except Exception:                                        # noqa: BLE001
            pass
