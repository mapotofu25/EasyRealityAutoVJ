import copy
from collections import deque
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QAbstractEventDispatcher, Qt
from PySide6.QtWidgets import QMainWindow, QWidget, QVBoxLayout, QLineEdit, QPushButton, QKeySequenceEdit

from config import DEFAULTS, DEFAULT_HOTKEYS
from hotkeys import HotkeyManager
from i18n import T, Tf, lang, set_lang, retranslate
from tap_tempo import PerformanceTempo
from tempo_controls import TempoControls
from ui_main import MainWindow


pytestmark = pytest.mark.gui


class Config(dict):
    def save(self):
        raise AssertionError("Tap callbacks must not write configuration on the GUI thread")

    def request_save(self):
        self.pending = True


class TapWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = Config(audio=copy.deepcopy(DEFAULTS["audio"]),
                          hotkeys={k: copy.deepcopy(DEFAULT_HOTKEYS[k]) for k in ("tap_bpm", "toggle_run", "sync_beat")})
        self.requests = []
        self.actions = []
        self.engine = SimpleNamespace(request_tempo=self.requests.append, ui_snapshot=lambda: {})
        root = QWidget()
        layout = QVBoxLayout(root)
        self.controls = TempoControls(self)
        layout.addWidget(self.controls)
        self.edit = QLineEdit()
        layout.addWidget(self.edit)
        self.key_edit = QKeySequenceEdit()
        layout.addWidget(self.key_edit)
        self.other = QPushButton("Focus target")
        layout.addWidget(self.other)
        self.setCentralWidget(root)
        self.hotkeys = HotkeyManager(self, {"tap_bpm": self.controls.tap,
                                            "toggle_run": lambda: self.actions.append("run"),
                                            "sync_beat": lambda: self.actions.append("sync")}, self.cfg)

    def closeEvent(self, event):
        self.controls.stop()
        self.hotkeys.global_hk.clear()
        QAbstractEventDispatcher.instance().removeNativeEventFilter(self.hotkeys.global_hk._filter)
        super().closeEvent(event)


@pytest.fixture
def window(qtbot):
    win = TapWindow()
    qtbot.addWidget(win)
    with qtbot.waitExposed(win):
        win.show()
        win.activateWindow()
    qtbot.waitUntil(win.isActiveWindow)
    yield win
    win.close()


def test_default_space_does_not_steal_typing_or_modified_shortcuts(window, qtbot):
    window.other.setFocus()
    qtbot.keyClick(window.other, Qt.Key_Space)
    assert window.controls.estimator.count == 1
    assert window.controls.mode.currentData() == "hybrid"
    assert not window.hotkeys.shortcuts[0].autoRepeat()
    window.edit.setFocus()
    qtbot.keyClicks(window.edit, "hello world")
    assert window.edit.text() == "hello world"
    assert window.controls.estimator.count == 1
    window.other.setFocus()
    qtbot.keyClick(window.other, Qt.Key_Space, Qt.ControlModifier)
    qtbot.keyClick(window.other, Qt.Key_Space, Qt.ControlModifier | Qt.ShiftModifier)
    assert window.actions == ["run", "sync"]
    assert window.controls.estimator.count == 1


def test_configurable_tap_key_and_shortcut_editor(window, qtbot):
    window.cfg["hotkeys"]["tap_bpm"]["key"] = "T"
    window.hotkeys.apply()
    window.other.setFocus()
    qtbot.keyClick(window.other, Qt.Key_T)
    assert window.controls.estimator.count == 1


    window.edit.setFocus()
    qtbot.keyClicks(window.edit, "test")
    assert window.edit.text() == "test"
    assert window.controls.estimator.count == 1
    window.key_edit.setFocus()
    qtbot.keyClick(window.key_edit, Qt.Key_T)
    assert window.controls.estimator.count == 1


def test_space_taps_after_selecting_a_mode(window, qtbot):
    window.controls.mode.setCurrentIndex(1)
    window.controls.mode.setFocus()
    qtbot.keyClick(window.controls.mode, Qt.Key_Space)
    assert window.controls.estimator.count == 1


@pytest.mark.parametrize("language", ["zh", "en"])
def test_toolbar_confirmation_manual_entry_sync_and_language(window, language, qtbot, tmp_path):
    previous = lang()
    try:
        set_lang(language)
        retranslate(window)
        window.controls.retranslate()
        control = window.controls
        assert control.mode.itemText(0) == T("自动 BPM")
        for i in range(4):
            control.tap(100 + i*60/220)
        request = window.requests[-1]
        assert request.mode == "hybrid" and request.tap.bpm == pytest.approx(220)
        assert control.button.text() == Tf("敲拍 {}", 4)
        clock = PerformanceTempo()
        snap, _ = clock.update({"bpm": 140}, request, request.tap.at)
        assert MainWindow._bpm_text(SimpleNamespace(), snap) == "BPM 220.0"
        assert MainWindow._rate_text(None, dict(snap, recognized_rate=1.2)) == ""
        control.bpm.setValue(128)
        assert window.requests[-1].mode == "manual" and window.requests[-1].bpm == 128
        assert control.sync() and window.requests[-1].sync_at > 0
        assert control.estimator.count == 0
        control.mode.setCurrentIndex(0)
        assert window.requests[-1].mode == "auto"
        window.grab().save(str(tmp_path / f"tap-toolbar-{language}.png"))
    finally:
        set_lang(previous)


def test_midi_dialog_learns_and_routes_to_the_same_estimator(window, qtbot, tmp_path):
    control = window.controls
    commands = []
    events = deque()
    control.midi = SimpleNamespace(command=lambda *args: commands.append(args),
                                   drain=lambda: [events.popleft() for _ in range(len(events))],
                                   stop=lambda: True)
    control.show_midi()
    control.midi_enabled.setChecked(True)
    events.extend([("devices", [(1, "Example controller")]), ("connected", "Example controller")])
    control._poll_midi()
    assert control.learn_button.isEnabled()
    control._learn()
    assert commands[-1] == ("learn", True)
    events.append(("learned", ("note", 2, 36)))
    control._poll_midi()
    assert control.settings["midi_binding"] == ["note", 2, 36]
    assert "36" in control.binding_label.text()
    import time
    events.append(("tap", time.perf_counter()))
    control._poll_midi()
    assert control.estimator.count == 1
    control.dialog.grab().save(str(tmp_path / "midi-learning.png"))
    control.dialog.close()


def test_disabled_midi_does_not_replay_a_queued_press(window):
    import time
    events = [("tap", time.perf_counter())]
    window.controls.midi = SimpleNamespace(drain=lambda: events, stop=lambda: True)
    window.controls.connected = True
    window.controls.settings["midi_enabled"] = False
    window.controls._poll_midi()
    assert window.controls.estimator.count == 0
