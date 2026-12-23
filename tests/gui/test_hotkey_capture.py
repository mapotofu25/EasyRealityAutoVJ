from copy import deepcopy
import os
from pathlib import Path
from unittest.mock import Mock
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget, QMessageBox
from ui_widgets import HotkeyDialog
from hotkeys import HotkeyManager
from hotkey_capture import ACTIONS
from config import DEFAULT_HOTKEYS
from i18n import lang, set_lang, retranslate

pytestmark = pytest.mark.gui


@pytest.mark.parametrize("language", ["zh", "en"])
def test_capture_shortcuts(qtbot, config_factory, monkeypatch, language):
    old = lang()
    set_lang(language)
    win = QWidget()
    qtbot.addWidget(win)
    win.cfg = config_factory()
    for spec in win.cfg["hotkeys"].values():
        spec["global"] = False
    actions = {key: Mock() for key in DEFAULT_HOTKEYS}
    win.hotkeys = HotkeyManager(win, actions, win.cfg)
    win.show()
    d = HotkeyDialog(win)
    qtbot.addWidget(d)
    d.setFont(QFont("Microsoft YaHei", 9))
    d.show()
    d.activateWindow()
    qtbot.waitExposed(d)
    table = d.table
    def click(row):
        rect = table.visualItemRect(table.item(row, 1))
        qtbot.mouseClick(table.viewport(), Qt.LeftButton, pos=rect.center())
        assert table.recording == row
        assert not any(s.isEnabled() for s in win.hotkeys.shortcuts)
    try:
        assert {a[0] for a in ACTIONS} == set(DEFAULT_HOTKEYS)
        assert "lock_clip" not in DEFAULT_HOTKEYS
        assert "pause_auto" in DEFAULT_HOTKEYS
        assert all(table.item(i, 0).toolTip() for i in range(table.rowCount()))
        before = deepcopy(win.cfg['hotkeys'])
        click(0)
        qtbot.keyClick(table, Qt.Key_Control)
        assert table.recording == 0
        qtbot.keyClick(table, Qt.Key_Escape)
        assert not d._dirty and d.isVisible() and table.recording is None
        assert table.item(0,1).text() == "Ctrl+Space"
        for row, key, mods, expected in (
            (0, Qt.Key_K, Qt.ControlModifier | Qt.ShiftModifier, "Ctrl+Shift+K"),
            (1, Qt.Key_F9, Qt.NoModifier, "F9"),
            (2, Qt.Key_B, Qt.NoModifier, "B"),
            (3, Qt.Key_Right, Qt.AltModifier, "Alt+Right"),
            (5, Qt.Key_Return, Qt.ControlModifier, "Ctrl+Return"),
            (6, Qt.Key_Tab, Qt.ControlModifier, "Ctrl+Tab"),
            (7, Qt.Key_Space, Qt.ControlModifier, "Ctrl+Space"),
        ):
            click(row)
            qtbot.keyClick(table, key, mods)
            assert table.item(row, 1).text() == expected
            assert table.recording is None
        assert all(not f.called for f in actions.values())
        assert all(s.isEnabled() for s in win.hotkeys.shortcuts)
        assert win.cfg['hotkeys'] == before
        click(2)
        qtbot.keyClick(table, Qt.Key_F9)
        ask = Mock(return_value=QMessageBox.No)
        monkeypatch.setattr(QMessageBox, "question", ask)
        d._apply_clicked()
        assert ask.called and d._dirty and win.cfg['hotkeys'] == before
        qtbot.mouseClick(d.clear_key, Qt.LeftButton)
        assert not table.item(2, 1).text()
        d._apply_clicked()
        assert not d._dirty
        win.cfg.flush()
        assert win.cfg['hotkeys']['toggle_run']['key']=="Ctrl+Shift+K"
        assert win.cfg['hotkeys']['freeze']['key']==""
        from state_store import StateStore
        saved = StateStore(win.cfg._store.root.parent).load()
        assert saved['hotkeys']['toggle_run']['key'] == 'Ctrl+Shift+K'
        assert saved['hotkeys']['freeze']['key'] == ''
        d._reset()
        assert d._collect() == DEFAULT_HOTKEYS
        d._fill()
        click(2)
        d.grab().save(str(Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / ("keys-"+language+".png")))
        qtbot.keyClick(table, Qt.Key_Escape)
        d._dirty = False
        d.close()
        assert not d.isVisible()
        d.show()
        assert table.item(0,1).text() == "Ctrl+Shift+K"
        d.close()
        win.activateWindow()
        qtbot.waitUntil(win.isActiveWindow)
        qtbot.keyClick(win, Qt.Key_K, Qt.ControlModifier | Qt.ShiftModifier)
        actions["toggle_run"].assert_called_once()
    finally:
        d._dirty = False
        d.close()
        set_lang(old)



def test_windows_registered_recapture_and_cancel(qtbot, config_factory, monkeypatch):
    import sys
    if sys.platform != "win32":
        pytest.skip("Windows global shortcut")
    win = QWidget()
    qtbot.addWidget(win)
    win.cfg = config_factory()
    spec = win.cfg["hotkeys"]["next_scene"]
    spec.update(key="Ctrl+Alt+Shift+F11", enabled=True, **{"global": True})
    action = Mock()
    win.hotkeys = manager = HotkeyManager(win, {"next_scene": action}, win.cfg)
    d = HotkeyDialog(win)
    qtbot.addWidget(d)
    d.show()
    qtbot.waitExposed(d)
    table = d.table
    r = next(i for i in range(table.rowCount()) if table.item(i, 0).data(Qt.UserRole)=="next_scene")
    try:
        assert len(manager.global_hk.callbacks) == 1
        table.begin(r,1)
        assert not manager.global_hk.callbacks
        qtbot.keyClick(table, Qt.Key_Escape)
        assert len(manager.global_hk.callbacks)==1
        table.begin(r,1)
        qtbot.keyClick(table, Qt.Key_F11, Qt.ControlModifier|Qt.ShiftModifier|Qt.AltModifier)
        assert table.item(r,1).text()=="Ctrl+Alt+Shift+F11"
        assert len(manager.global_hk.callbacks)==1
        assert not manager.global_failed and not action.called
        table.begin(r,1)
        qtbot.keyClick(table, Qt.Key_F10, Qt.ControlModifier|Qt.ShiftModifier|Qt.AltModifier)
        monkeypatch.setattr(d, "_confirm_save", lambda: True)
        d.close()
        assert spec["key"]=="Ctrl+Alt+Shift+F10" and len(manager.global_hk.callbacks)==1
        assert not manager.global_failed and not action.called
    finally:
        table.cancel()
        d._dirty=False
        d.close()
        manager.global_hk.clear()


def test_actual_action_handlers(qtbot, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QComboBox, QCheckBox
    from ui_main import MainWindow
    host = QWidget()
    qtbot.addWidget(host)
    intensity = QComboBox(host)
    intensity.addItems(["off","low","medium","high","highest"])
    intensity.setCurrentIndex(1)
    order = QComboBox(host)
    order.addItems(["sequential","random"])
    enabled = QCheckBox(host)
    enabled.setChecked(True)
    host.settings = SimpleNamespace(intensity=intensity,beat_pick=order,chk_beat_alt=enabled)
    host.cfg = Mock()
    host.statusBar = Mock()
    host.beat_cfg = Mock()
    MainWindow._nudge_intensity(host,1)
    assert intensity.currentIndex()==2
    MainWindow._nudge_intensity(host,-1)
    assert intensity.currentIndex()==1
    for mode in ("rand", "seq"):
        MainWindow.toggle_order_mode(host)
        host.beat_cfg.assert_called_with("pick_mode", mode)
    monkeypatch.setattr(QMessageBox,"warning",lambda *args: QMessageBox.No)
    MainWindow.panic_reset(host)
    host.cfg.reset.assert_not_called()
