"""Status-bar presentation of the current section.

Priority:
  1. The recognized song's stored section table (``type`` + ``name``), which is
     the same data used by the engine and ERLIB.
  2. The live audio estimate, only when there is no stored type/position.
"""
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from i18n import T, Tf
from waveform_mark import section_label

#: Stored section type -> short status label. Names from sections._renumber_names
#: already include the type and an index, so they are preferred when present.
_TYPE_LABELS = {
    "intro": "Intro",
    "outro": "Outro",
    "build": "Build Up",
    "drop": "Drop",
    "jump": "Drop",
    "breakdown": "Breakdown",
    "break": "Break",
    "groove": "Groove",
    "verse": "Verse",
    "chorus": "Chorus",
}


class LiveSectionLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("currentSectionStatus")
        self.setProperty("_i18nDynamic", True)
        self.setTextFormat(Qt.PlainText)
        self.update_audio({})

    def update_audio(self, snapshot, *, now=None, section_info=None):
        now = time.perf_counter() if now is None else now
        snapshot = snapshot or {}
        lib_name = ""
        if (isinstance(section_info, dict) and section_info.get("state") == "ok"
                and ("sid" not in section_info or
                     section_info["sid"] == snapshot.get("recognized_song_id", -1))):
            typ = str(section_info.get("type") or "").strip().lower()
            if typ:
                lib_name = (str(section_info.get("name") or "").strip()
                            or _TYPE_LABELS.get(typ, typ.title()))
        if lib_name:
            lib_name = T(section_label(lib_name))
            following = _TYPE_LABELS.get(section_info.get("next_type"))
            if (following and not snapshot.get("dj_loop") and snapshot.get("dj_action") != "fade"
                    and not lib_name.lower().startswith(following.lower())):
                lib_name += " → " + following
            text = Tf("段落：{}", lib_name)
            tip = T("优先显示曲库段落表；没有段表或位置时回退到实时音源估计。"
                    "此提示不控制素材切换或效果。")
        else:
            estimate = snapshot.get("display_section")
            if snapshot.get("dj_header") and (not snapshot.get("running") or
                                               snapshot.get("dj_action") == "fade"):
                name = T("无段落数据")
            elif not snapshot.get("running"):
                name = T("未采集")
            elif not isinstance(estimate, dict) or not estimate.get("updated_at"):
                name = T("判断中")
            elif now - estimate["updated_at"] > 2.0 or now < estimate["updated_at"]:
                name = T("输入中断")
            else:
                name = {"build": "Build Up", "drop": "Drop", "breakdown": "Breakdown",
                        "steady": T("常规段"), "silent": T("静音")}.get(
                            estimate.get("label"), T("判断中"))
            text = Tf("段落：{}", name)
            if name in ("Build Up", "Drop", "Breakdown", T("常规段")):
                text = Tf("估计：{}", name)
            tip = T("实时音源估计，仅用于状态显示。确认需要数秒；叠歌或跳段可能存在歧义，"
                    "证据不足时显示判断中。此提示不控制素材切换或效果。")
        if self.text() != text:
            self.setText(text)
        self.setToolTip(tip)
