from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QLabel, QPushButton, QWidget
import pytest

from i18n import lang, set_lang
from output_studio import _screen_color_dialog


@pytest.mark.gui
def test_picker_localized_and_cancel_does_not_select(qtbot, qapp):
    owner = QWidget()
    qtbot.addWidget(owner)
    previous = lang()
    try:
        for code in ["zh", "en", "zh"]:
            set_lang(code)
            labels = []
            def inspect():
                dlg = qapp.activeModalWidget()
                labels.extend(w.text().replace("&", "") for w in dlg.findChildren(QWidget)
                              if isinstance(w, (QLabel, QPushButton)))
                dlg.setCurrentColor(QColor("#4128fc"))
                dlg.accept() if code == "zh" else dlg.reject()
            QTimer.singleShot(25, inspect)
            result = _screen_color_dialog(QColor("red"), owner)
            text = " ".join(labels)
            if code == "zh":
                assert all(word in text for word in ("基本颜色", "自定义颜色", "拾取屏幕颜色",
                                                     "色相", "饱和度", "明度", "确定", "取消"))
                assert result.name() == "#4128fc"
            else:
                assert "Basic colors" in text and "Cancel" in text and not result.isValid()
    finally:
        set_lang(previous)
