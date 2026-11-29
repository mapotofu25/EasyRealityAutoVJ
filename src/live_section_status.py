"""Status-bar presentation of the separate live audio section estimate."""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from i18n import T, Tf


class LiveSectionLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("currentSectionStatus")
        self.setProperty("_i18nDynamic", True)
        self.setTextFormat(Qt.PlainText)
        self.update_audio({})

    def update_audio(self, snapshot, *, now=None):
        now = time.perf_counter() if now is None else now
        estimate = snapshot.get("display_section")
        if not snapshot.get("running"):
            name = T("未采集")
        elif not isinstance(estimate, dict) or not estimate.get("updated_at"):
            name = T("判断中")
        elif now - estimate["updated_at"] > 2.0 or now < estimate["updated_at"]:
            name = T("输入中断")
        else:
            name = {"build": "Build-up", "drop": "Drop", "breakdown": "Breakdown",
                    "steady": T("常规段"), "silent": T("静音")}.get(estimate.get("label"), T("判断中"))
        text = Tf("段落：{}", name)
        if self.text() != text:
            self.setText(text)
        self.setToolTip(T("实时音源估计，仅用于状态显示。确认需要数秒；叠歌或跳段可能存在歧义，证据不足时显示判断中。此提示不控制素材切换或效果。"))
