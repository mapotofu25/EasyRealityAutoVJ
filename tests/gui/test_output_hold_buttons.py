"""Persistent blackout/freeze feedback through real toolbar, keys and theme QSS."""
import os
from pathlib import Path
import threading
from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import QAbstractEventDispatcher, Qt
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QWidget

from engine import AutoVJEngine
from i18n import lang, set_lang, tr
import theme
from ui_main import MainWindow


pytestmark = pytest.mark.gui


class HoldWindow(MainWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self.engine = SimpleNamespace(blackout=False, freeze=False, pause_auto=False,
            _tick_lock=threading.RLock(), _set_players_active=lambda active: None,
            next_scene=lambda: None, manual_transition=lambda: None)
        for key in ("blackout", "freeze", "pause_auto"):
            setattr(self.engine, "set_" + key, MethodType(getattr(AutoVJEngine, "set_" + key), self.engine))
        self.out_win = SimpleNamespace(toggle_fullscreen=lambda: None)
        self.cfg = {"hotkeys": {
            "blackout": {"key": "Ctrl+B", "global": False},
            "freeze": {"key": "Ctrl+Shift+F", "global": False}}}
        content = QWidget()
        self.setCentralWidget(content)
        self._build_playback_controls(QHBoxLayout(content))
        self._build_hotkeys()
        self.resize(330, 74)

    def closeEvent(self, event):
        QMainWindow.closeEvent(self, event)


@pytest.fixture(params=[("zh", "dark"), ("en", "dark"), ("zh", "light"), ("en", "light")])
def holds(request, qapp, qtbot):
    previous_lang, previous_theme = lang(), theme.current()
    language, colors = request.param
    set_lang(language)
    theme.apply(qapp, colors)
    window = HoldWindow()
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    yield window, language, colors
    window.hotkeys.global_hk.clear()
    QAbstractEventDispatcher.instance().removeNativeEventFilter(window.hotkeys.global_hk._filter)
    window.close()
    set_lang(previous_lang)
    theme.apply(qapp, previous_theme)


def test_show_exit_requires_explicit_confirmation(holds, qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QCloseEvent
    from i18n import T

    window, _, _ = holds
    window.engine.running = False
    assert window._confirm_show_exit()
    window.engine.running = True
    observed = []

    def respond(action):
        prompt = window._exit_prompt
        observed.append((prompt.text(), prompt.defaultButton().text(), prompt.escapeButton().text()))
        if action == "confirm":
            next(b for b in prompt.buttons() if b.text() == T("确认退出")).click()
        elif action == "cancel":
            prompt.escapeButton().click()
        elif action == "close":
            prompt.close()
        else:
            qtbot.keyClick(prompt, action)

    for action in (Qt.Key_Escape, Qt.Key_Return, "close", "cancel"):
        QTimer.singleShot(0, lambda: respond(action))
        window.toggle_run()
        assert window.engine.running and window._exit_prompt is None
    event = QCloseEvent()
    QTimer.singleShot(0, lambda: respond("cancel"))
    MainWindow.closeEvent(window, event)
    assert not event.isAccepted() and window.engine.running
    assert not getattr(window, "_closing", False)
    QTimer.singleShot(0, lambda: respond("confirm"))
    assert window._confirm_show_exit()
    assert observed == [(T("软件正在运行，是否确认退出？"), T("取消"), T("取消"))] * 6


def test_click_and_real_shortcuts_keep_independent_persistent_states(holds, qtbot):
    window, _, _ = holds
    black, freeze = window.btn_blackout, window.btn_freeze
    qtbot.mouseClick(window.btn_pause_auto, Qt.LeftButton)
    assert window.engine.pause_auto and window.btn_pause_auto.isChecked()
    window.toggle_pause_auto()
    assert not window.engine.pause_auto and not window.btn_pause_auto.isChecked()
    assert black.text() == tr("blackout") and freeze.text() == tr("freeze")
    assert not black.isChecked() and not freeze.isChecked()
    qtbot.mouseClick(black, Qt.LeftButton)
    qtbot.mouseClick(freeze, Qt.LeftButton)
    assert black.isChecked() and freeze.isChecked()
    assert window.engine.blackout and window.engine.freeze
    qtbot.keyClick(window, Qt.Key_B, Qt.ControlModifier)
    qtbot.waitUntil(lambda: not black.isChecked())
    assert not window.engine.blackout and freeze.isChecked()
    qtbot.keyClick(window, Qt.Key_F, Qt.ControlModifier | Qt.ShiftModifier)
    qtbot.waitUntil(lambda: not freeze.isChecked())
    assert not window.engine.freeze


def test_status_refresh_uses_engine_state_and_rejected_change_is_not_active(holds, qtbot):
    window, _, _ = holds
    window.engine.set_blackout(True)
    window.engine.set_freeze(True)
    # Exercise the real status refresh even when expensive hidden HUD updates skip.
    window._covered_by_output = lambda: True
    window._update_status()
    assert window.btn_blackout.isChecked() and window.btn_freeze.isChecked()
    window.engine.set_blackout(False)
    window.engine.set_freeze(False)
    window._update_status()
    assert not window.btn_blackout.isChecked() and not window.btn_freeze.isChecked()
    window.engine.set_blackout = lambda enabled: None  # e.g. render lock timeout
    qtbot.mouseClick(window.btn_blackout, Qt.LeftButton)
    assert not window.engine.blackout and not window.btn_blackout.isChecked()


def test_active_styles_remain_visible_after_mouse_leaves_and_theme_changes(holds, qtbot, qapp):
    window, language, colors = holds
    buttons = (window.btn_blackout, window.btn_freeze)
    def background(button):
        return button.grab().toImage().pixelColor(6, button.height() // 2)
    inactive = [background(b).name() for b in buttons]
    for button in buttons:
        qtbot.mouseClick(button, Qt.LeftButton)
    qtbot.mouseMove(window, window.rect().bottomRight())
    qtbot.waitUntil(lambda: all(background(b).name() != old for b, old in zip(buttons, inactive)))
    assert background(buttons[0]).red() > background(buttons[0]).blue()
    assert background(buttons[1]).blue() > background(buttons[1]).red()
    target = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
    target.mkdir(exist_ok=True)
    assert window.grab().save(str(target / f"hold-buttons-{language}-{colors}.png"))
    theme.apply(qapp, "light" if colors == "dark" else "dark")
    assert all(b.isChecked() for b in buttons)
    assert background(buttons[0]).red() > background(buttons[0]).blue()
    assert background(buttons[1]).blue() > background(buttons[1]).red()
