"""Capture one keyboard chord only while the user edits a shortcut cell."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QLabel, QTableWidget
from i18n import T


# Action, visible label, explanation. Keep IDs stable for existing profiles.
ACTIONS = (
    ("toggle_run", "开始或停止 VJ", "开始演出。停止前会再次确认。"),
    ("mark_build", "标记演出段落", "标记当前或下一个 Build Up 演出段落并保存到曲库。"),
    ("unmark_build", "取消演出标记", "取消当前或下一个演出标记并保存到曲库。"),
    ("blackout", "黑场", "将输出切为黑色，再按一次恢复。"),
    ("freeze", "冻结", "停在当前画面，再按一次恢复播放。"),
    ("pause_auto", "暂停自动切换", "暂停自动换素材，当前视频继续播放。"),
    ("next_scene", "下一素材", "切换到下一组素材，从当前拍重新计时。"),
    ("manual_transition", "下一素材（备用键）", "和下一素材相同，可额外设置一组按键。"),
    ("sync_beat", "同步到第一拍", "听到第一拍时按下，校准实时节拍。"),
    ("toggle_beat_mode", "开关 Drop 段交替", "让前景素材在 Drop 段按节拍交替。"),
    ("toggle_order_mode", "交替顺序或随机", "只改变 Drop 段交替的选材顺序。"),
    ("intensity_up", "增大跟拍缩放", "画面随低频节拍放大的幅度增加一档，后期效果强度不变。"),
    ("intensity_down", "减小跟拍缩放", "画面随低频节拍放大的幅度减少一档，最低可关闭。"),
    ("color_bypass", "切换原色和调色", "在素材原色和调色后的画面之间切换。"),
    ("output_fullscreen", "输出窗口全屏", "切换输出窗口的全屏和窗口显示。"),
    ("toggle_ui", "最小化或恢复主窗口", "仅窗口快捷键在最小化后不可用，可从任务栏恢复。"),
    ("panic_reset", "重置软件设置和图层", "确认后恢复默认设置，清空图层和素材库列表，保留磁盘文件。"),
)


class ShortcutTable(QTableWidget):
    def __init__(self, window):
        super().__init__(0, 4)
        self.window = window
        self.recording = None
        self.pending = None
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionMode(QTableWidget.SingleSelection)
        self.cellClicked.connect(self.begin)

    def begin(self, row, column):
        self.cancel()
        if column != 1:
            return
        self.setCurrentCell(row, column)
        self.setFocus()
        manager = getattr(self.window, "hotkeys", None)
        if hasattr(manager, "pause_capture"):
            manager.pause_capture()
        self.recording = row
        prompt = QLabel(T("请按键…  Esc 取消"))
        prompt.setAlignment(Qt.AlignCenter)
        prompt.setStyleSheet("background:#135e86;color:white;font-weight:600;")
        prompt.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setCellWidget(row, 1, prompt)

    def cancel(self):
        row = self.recording
        if row is None:
            return
        self.recording = self.pending = None
        self.cellWidget(row, 1).hide()
        self.removeCellWidget(row, 1)
        manager = getattr(self.window, "hotkeys", None)
        if hasattr(manager, "resume_capture"):
            manager.resume_capture()

    def event(self, ev):
        kind = ev.type()
        if getattr(self, "recording", None) is not None:
            if kind in (QEvent.FocusOut, QEvent.Hide, QEvent.WindowDeactivate):
                self.cancel()
            elif kind == QEvent.ShortcutOverride:
                ev.accept()
                return True
            elif kind in (QEvent.KeyPress, QEvent.KeyRelease):
                ev.accept()
                key = ev.key()
                if ev.isAutoRepeat():
                    return True
                if kind == QEvent.KeyRelease:
                    if self.pending and key == self.pending[0]:
                        self.item(self.recording, 1).setText(self.pending[1])
                        self.cancel()
                elif key == Qt.Key_Escape:
                    self.cancel()
                elif (self.pending and {self.pending[0], key} == {Qt.Key_B, Qt.Key_N}
                      and ev.modifiers() in (Qt.NoModifier, Qt.ControlModifier)):
                    text = "Ctrl+B+N" if ev.modifiers() == Qt.ControlModifier else "B+N"
                    self.pending = self.pending[0], text
                    self.cellWidget(self.recording, 1).setText(text)
                elif not self.pending and key not in (
                        Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift, Qt.Key_Meta,
                        Qt.Key_AltGr, Qt.Key_unknown):
                    text = QKeySequence(ev.keyCombination()).toString(QKeySequence.PortableText)
                    if text:
                        self.pending = key, text
                        self.cellWidget(self.recording, 1).setText(text)
                return True
        return super().event(ev)

