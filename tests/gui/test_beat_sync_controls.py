import copy
from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import QAbstractEventDispatcher, Qt
from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton

from audio_engine import AudioEngine, AudioState
from config import DEFAULT_HOTKEYS
from i18n import T, lang, set_lang
from ui_main import MainWindow
from ui_widgets import HotkeyDialog


pytestmark = pytest.mark.gui


class SyncWindow(MainWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self.setCentralWidget(QPushButton("Audio test"))
        self._preview_views = {}
        self.switches = []
        self.engine = SimpleNamespace(next_scene=lambda: self.switches.append(True),
                                      manual_transition=lambda: None)
        self.out_win = SimpleNamespace(toggle_fullscreen=lambda: None)
        self.audio = SimpleNamespace(state=AudioState())
        self.audio.sync_beat = MethodType(AudioEngine.sync_beat, self.audio)
        self.cfg = {"hotkeys": {"sync_beat": copy.deepcopy(DEFAULT_HOTKEYS["sync_beat"])}}
        self._build_hotkeys()
        QApplication.instance().installEventFilter(self)
        self.resize(520, 140)

    def closeEvent(self, event):
        QApplication.instance().removeEventFilter(self)
        self.hotkeys.global_hk.clear()
        QAbstractEventDispatcher.instance().removeNativeEventFilter(self.hotkeys.global_hk._filter)
        QMainWindow.closeEvent(self, event)


@pytest.mark.parametrize("language", ["zh", "en"])
def test_real_shortcut_requests_sync_without_switching_material(language, qtbot):
    previous = lang()
    set_lang(language)
    window = SyncWindow()
    qtbot.addWidget(window)
    with qtbot.waitExposed(window):
        window.show()
        window.activateWindow()
    try:
        qtbot.waitUntil(window.isActiveWindow)
        window.centralWidget().setFocus()
        assert not window.hotkeys.shortcuts[0].autoRepeat()
        window.audio.state.running = True
        qtbot.keyClick(window, Qt.Key_Space, Qt.ControlModifier | Qt.ShiftModifier)
        qtbot.waitUntil(lambda: window.audio.state.beat_sync_request > 0)
        assert not window.switches
        assert window.statusBar().currentMessage() == T("已请求同步到第一拍")
        window.audio.state.running = False
        window.audio.state.beat_sync_request = 0
        qtbot.keyClick(window, Qt.Key_Space, Qt.ControlModifier | Qt.ShiftModifier)
        assert window.audio.state.beat_sync_request == 0
        assert window.statusBar().currentMessage() == T("音源未运行，请先启用音频输入后再同步")
    finally:
        window.close()
        set_lang(previous)


def test_global_sync_disables_native_key_repeat(monkeypatch, qtbot):
    import hotkeys

    registrations = []
    native = SimpleNamespace(
        RegisterHotKey=lambda hwnd, key, mods, vk: registrations.append((mods, vk)) or True,
        UnregisterHotKey=lambda *a: True)
    monkeypatch.setattr(hotkeys.ctypes, "windll", SimpleNamespace(user32=native))
    window = SyncWindow()
    qtbot.addWidget(window)
    try:
        window.cfg["hotkeys"]["sync_beat"]["global"] = True
        window.hotkeys.apply()
        assert registrations == [(hotkeys.MOD_CTRL | hotkeys.MOD_SHIFT | 0x4000, 0x20)]
    finally:
        window.close()


@pytest.mark.parametrize("language", ["zh", "en"])
def test_sync_is_discoverable_in_the_hotkey_settings(language, qtbot, tmp_path):
    previous = lang()
    set_lang(language)
    window = SyncWindow()
    qtbot.addWidget(window)
    dialog = HotkeyDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        rows = [row for row in range(dialog.table.rowCount())
                if dialog.table.item(row, 0).text() == T("同步到第一拍")]
        assert len(rows) == 1
        assert dialog.table.item(rows[0], 1).text() == "Ctrl+Shift+Space"
        assert dialog.table.cellWidget(rows[0], 2).currentIndex() == 1
        if language == "en":
            assert T("同步到第一拍") == "Sync to first beat"
        dialog.grab().save(str(tmp_path / f"beat-sync-hotkeys-{language}.png"))
    finally:
        dialog.close()
        window.close()
        set_lang(previous)
