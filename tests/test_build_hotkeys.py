from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QTableWidgetItem, QWidget

from hotkeys import HotkeyManager
from hotkey_capture import ShortcutTable


@pytest.fixture
def keys(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    log = []
    cfg = {"hotkeys": {n: {"key": k} for n, k in (
        ("mark_build", "B+N"), ("unmark_build", "Ctrl+B+N"), ("blackout", "Ctrl+B"))}}
    callbacks = {name: lambda n=name: log.append(n) for name in cfg["hotkeys"]}
    manager = HotkeyManager(window, callbacks, cfg)
    window.hotkeys = manager
    return NS(w=window, log=log, manager=manager, bindings=cfg["hotkeys"])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("ctrl", [False, True])
def test_overlapping_keys_only_once(keys, reverse, ctrl):
    first, second = (Qt.Key_N, Qt.Key_B) if reverse else (Qt.Key_B, Qt.Key_N)
    mods = Qt.ControlModifier if ctrl else Qt.NoModifier
    QTest.keyPress(keys.w, first, mods)
    assert keys.log == []
    QTest.keyPress(keys.w, second, mods)
    expected = ["unmark_build" if ctrl else "mark_build"]
    assert keys.log == expected
    for kind in (QEvent.KeyRelease, QEvent.KeyPress):
        QApplication.sendEvent(keys.w, QKeyEvent(kind, second, mods, "", True))
    QTest.keyRelease(keys.w, second, mods)
    QTest.keyRelease(keys.w, first, mods)
    assert keys.log == expected


def test_blackout_alone_and_sequential_typing(keys):
    QTest.keyClick(keys.w, Qt.Key_B, Qt.ControlModifier)
    QTest.keyClicks(keys.w, "bn")
    assert keys.log == ["blackout"]


def test_editor_ignores_chords(keys, qtbot):
    field = QLineEdit(keys.w)
    field.show()
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)
    for mods in (Qt.NoModifier, Qt.ControlModifier):
        QTest.keyPress(field, Qt.Key_B, mods)
        QTest.keyPress(field, Qt.Key_N, mods)
        QTest.keyRelease(field, Qt.Key_B, mods)
        QTest.keyRelease(field, Qt.Key_N, mods)
    assert field.text() == "bn"
    assert keys.log == []


def test_capture_normalizes_reverse(keys, qtbot):
    table = ShortcutTable(keys.w)
    qtbot.addWidget(table)
    table.setRowCount(1)
    table.setItem(0, 1, QTableWidgetItem())
    table.show()
    table.begin(0, 1)
    QTest.keyPress(table, Qt.Key_N, Qt.ControlModifier)
    QTest.keyPress(table, Qt.Key_B, Qt.ControlModifier)
    QTest.keyRelease(table, Qt.Key_N, Qt.ControlModifier)
    QTest.keyRelease(table, Qt.Key_B, Qt.ControlModifier)
    assert table.item(0, 1).text() == "Ctrl+B+N"
    assert keys.log == []

def test_defaults_and_dialog_round_trip(keys, qtbot):
    from config import DEFAULT_HOTKEYS
    from ui_widgets import HotkeyDialog
    from hotkeys import canonical_hotkey

    assert canonical_hotkey("ctrl+n+b") == "Ctrl+B+N"
    assert canonical_hotkey("n+b") == "B+N"
    assert canonical_hotkey("Ctrl+Shift+F") == "Ctrl+Shift+F"
    for name in ("mark_build", "unmark_build"):
        assert DEFAULT_HOTKEYS[name] == dict(keys.bindings[name], enabled=True, **{"global": False})

    class Store(dict):
        def save(self):
            self.saved = True

    keys.w.cfg = Store(hotkeys=keys.bindings)
    dialog = HotkeyDialog(keys.w)
    qtbot.addWidget(dialog)
    assert dialog._collect()["unmark_build"]["key"] == "Ctrl+B+N"
    assert dialog._apply()
    assert keys.w.cfg.saved and keys.bindings["mark_build"]["key"] == "B+N"
    assert keys.bindings["unmark_build"]["key"] == "Ctrl+B+N"


def test_toggle_and_focus_cancellation(keys):
    QTest.keyPress(keys.w, Qt.Key_B, Qt.ControlModifier)
    QApplication.sendEvent(keys.w, QEvent(QEvent.WindowDeactivate))
    QTest.keyRelease(keys.w, Qt.Key_B, Qt.ControlModifier)
    assert keys.log == []
    keys.bindings["mark_build"]["enabled"] = False
    keys.manager.apply()
    QTest.keyPress(keys.w, Qt.Key_B)
    QTest.keyPress(keys.w, Qt.Key_N)
    QTest.keyRelease(keys.w, Qt.Key_N)
    QTest.keyRelease(keys.w, Qt.Key_B)
    assert keys.log == []
    keys.bindings["unmark_build"]["key"] = "Ctrl+Shift+F"
    keys.manager.apply()
    QTest.keyClick(keys.w, Qt.Key_F, Qt.ControlModifier | Qt.ShiftModifier)
    assert keys.log == ["unmark_build"]


def test_global_pair_opt_in_only(keys, monkeypatch):
    import hotkeys
    pair = keys.manager._build_keys
    assert not pair.timer.isActive()
    keys.bindings["unmark_build"]["global"] = True
    keys.manager.apply()
    assert pair.timer.isActive()
    held = set()
    user32 = NS(GetAsyncKeyState=lambda vk: 0x8000 if vk in held else 0)
    monkeypatch.setattr(hotkeys, "ctypes", NS(windll=NS(user32=user32)))
    monkeypatch.setattr(QApplication, "activeWindow", lambda: None)
    pair.poll_global()
    held.update([ord("B"), ord("N")])
    pair.poll_global()
    assert keys.log == []
    held.clear()
    pair.poll_global()
    held.update([ord("N"), 0x11])
    pair.poll_global()
    held.add(ord("B"))
    pair.poll_global()
    pair.poll_global()
    held.clear()
    pair.poll_global()
    assert keys.log == ["unmark_build"]
    keys.manager.pause_capture()
    assert not pair.timer.isActive()
    keys.manager.resume_capture()
    assert pair.timer.isActive()

def test_focus_change_while_pair_is_held(keys, monkeypatch):
    import hotkeys
    keys.bindings["mark_build"]["global"] = True
    keys.manager.apply()
    pair = keys.manager._build_keys
    held = {ord("B"), ord("N")}
    user32 = NS(GetAsyncKeyState=lambda vk: 0x8000 if vk in held else 0)
    monkeypatch.setattr(hotkeys, "ctypes", NS(windll=NS(user32=user32)))
    QTest.keyPress(keys.w, Qt.Key_B)
    QTest.keyPress(keys.w, Qt.Key_N)
    QApplication.sendEvent(keys.w, QEvent(QEvent.WindowDeactivate))
    monkeypatch.setattr(QApplication, "activeWindow", lambda: None)
    pair.poll_global()
    assert keys.log == ["mark_build"]
    held.clear()
    pair.poll_global()
    held.update([ord("B"), ord("N")])
    pair.poll_global()
    assert keys.log == ["mark_build", "mark_build"]


def test_upgrade_blackout_without_overwriting_custom_keys():
    from config import _migrate_hotkeys
    for old, new in [("Ctrl+B", "Ctrl+Shift+B"), ("Alt+Q", "Alt+Q"), ("B", "B")]:
        spec = {"key": old, "global": False, "enabled": True}
        data = {"hotkeys": {"blackout": spec}, "_hotkey_ver": 2}
        _migrate_hotkeys(data)
        assert spec["key"] == new
        spec["key"] = "Ctrl+B"
        assert not _migrate_hotkeys(data)
        assert spec["key"] == "Ctrl+B"
    keys = {"blackout": {"key": "Ctrl+B"}, "freeze": {"key": "Shift+Ctrl+B"}}
    _migrate_hotkeys({"hotkeys": keys, "_hotkey_ver": 2})
    assert keys["blackout"]["key"] == "Ctrl+B"


def test_default_blackout_independent_of_cancel(keys):
    from config import DEFAULT_HOTKEYS
    keys.bindings["blackout"] = dict(DEFAULT_HOTKEYS["blackout"])
    keys.manager.apply()
    QTest.keyClick(keys.w, Qt.Key_B, Qt.ControlModifier)
    QTest.keyClick(keys.w, Qt.Key_N, Qt.ControlModifier)
    assert keys.log == []
    QTest.keyPress(keys.w, Qt.Key_B, Qt.ControlModifier)
    QTest.keyClick(keys.w, Qt.Key_N, Qt.ControlModifier)
    QTest.keyRelease(keys.w, Qt.Key_B, Qt.ControlModifier)
    assert keys.log == ["unmark_build"]
    mods = Qt.ControlModifier | Qt.ShiftModifier
    QTest.keyPress(keys.w, Qt.Key_B, mods)
    QApplication.sendEvent(keys.w, QKeyEvent(QEvent.KeyPress, Qt.Key_B, mods, "", True))
    QTest.keyRelease(keys.w, Qt.Key_B, mods)
    assert keys.log == ["unmark_build", "blackout"]
