from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QWidget

from panels import AudioSourceDialog
from ui_main import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture(params=["zh", "en"])
def audio_host(request, qtbot, config_factory):
    from i18n import lang, set_lang

    previous = lang()
    set_lang(request.param)

    class Host(QWidget):
        start_audio = MainWindow.start_audio
        apply_audio_settings = MainWindow.apply_audio_settings

        def __init__(self):
            super().__init__()
            self.cfg = config_factory()
            self.starts = []
            self.devices = {"system": ["Speakers USB"],
                            "mic": ["Microphone USB", "Line In USB"], "asio": []}
            self.audio = SimpleNamespace(
                start=lambda *args, **kwargs: self.starts.append((args, kwargs)),
                set_input_gain=lambda *args: None,
                list_devices=lambda: self.devices.copy(),
                state=SimpleNamespace(snapshot=lambda: {}))

    host = Host()
    qtbot.addWidget(host)
    yield host
    set_lang(previous)


def ready(qtbot, dialog):
    qtbot.waitUntil(lambda: not dialog._scanning and
                   (dialog._scanner is None or not dialog._scanner.isRunning()), timeout=5000)


def open_dialog(qtbot, host):
    dialog = AudioSourceDialog(host)
    qtbot.addWidget(dialog)
    dialog.show()
    ready(qtbot, dialog)
    return dialog


def test_linein_apply_persist_restart_and_reopen(audio_host, qtbot, config_factory):
    host = audio_host
    host.cfg["audio"].update({"source_type": "mic", "device_name": "Microphone USB",
        "device_by_source": {"mic": "Microphone USB", "linein": "Line In USB"},
        "gain_by_device": {"mic|Microphone USB": {"enabled": True, "db": 2},
                           "linein|Line In USB": {"enabled": True, "db": 7}}})
    dialog = open_dialog(qtbot, host)
    assert dialog._src_key() == "mic"
    assert dialog.device.currentText() == "Microphone USB"
    dialog.source.setCurrentIndex(2)
    ready(qtbot, dialog)
    assert dialog._src_key() == "linein"
    assert dialog.device.currentText() == "Line In USB"
    assert dialog.gain.value() == 7
    qtbot.mouseClick(dialog._btnbox.button(QDialogButtonBox.Apply), Qt.LeftButton)
    assert host.starts[-1][0][:2] == ("linein", "Line In USB")
    assert host.cfg["audio"]["source_type"] == "linein"
    assert host.cfg["audio"]["device_by_source"]["mic"] == "Microphone USB"
    assert host.cfg["audio"]["gain_by_device"]["mic|Microphone USB"]["db"] == 2
    host.cfg.flush()
    host.cfg.quiesce()
    host.cfg.companions.stop()
    host.cfg = config_factory()
    assert host.cfg["audio"]["source_type"] == "linein"
    host.start_audio(silent=True)
    assert host.starts[-1][0][:2] == ("linein", "Line In USB")
    assert host.cfg["audio"]["source_type"] == "linein"
    reopened = open_dialog(qtbot, host)
    assert reopened.source.currentIndex() == 2
    assert reopened.device.currentText() == "Line In USB"
    assert reopened.gain.value() == 7
    reopened.reject()


def test_missing_linein_device_keeps_source_type_and_warning(audio_host, qtbot):
    from i18n import Tf

    host = audio_host
    host.cfg["audio"].update({"source_type": "linein", "device_name": "Removed interface",
        "device_by_source": {"linein": "Removed interface", "mic": "Microphone USB"}})
    dialog = open_dialog(qtbot, host)
    assert dialog.source.currentIndex() == 2
    assert dialog.device.currentText() == "Line In USB"
    assert dialog.lbl_hint.text() == Tf(
        "本类型上次使用的设备「{}」已不可用（可能被拔出），请重新选择后点「应用」。",
        "Removed interface")
    assert host.cfg["audio"]["source_type"] == "linein"
    dialog.source.setCurrentIndex(1)
    ready(qtbot, dialog)
    assert dialog.device.currentText() == "Microphone USB"
    assert not dialog.lbl_hint.text()
    dialog.source.setCurrentIndex(2)
    ready(qtbot, dialog)
    qtbot.mouseClick(dialog._btnbox.button(QDialogButtonBox.Apply), Qt.LeftButton)
    assert host.cfg["audio"]["source_type"] == "linein"
    assert host.cfg["audio"]["device_by_source"] == {
        "linein": "Line In USB", "mic": "Microphone USB"}
