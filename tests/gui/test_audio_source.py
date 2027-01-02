from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QWidget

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


def test_dj_tab_offset_apply_cancel_and_no_audio_restart(audio_host, qtbot):
    from i18n import lang

    host = audio_host
    old = dict(mode="lan", port=47812, offset_ms=-123, offset_enabled=False,
               xf_sides={"1": "right"}, audio_first=True, unknown=15)
    host.cfg.data["dj_input"] = old
    applied = []
    host._dj_controls = SimpleNamespace(source=SimpleNamespace(settings=old, latest=None),
                                        apply=applied.append)
    dialog = AudioSourceDialog(host, dj=True)
    qtbot.addWidget(dialog)
    dialog.show()
    ready(qtbot, dialog)
    page = dialog.dj_page
    assert dialog.windowTitle() == ("音频与 DJ" if lang() == "zh" else "Audio & DJ")
    assert page.slider.isVisible() and page.slider.value() == -123
    assert page.effective() == 0 and "0 ms" in page.hint.text()
    qtbot.mouseClick(page.measure, Qt.LeftButton)
    assert page.result.text() and not page.timer.isActive()
    assert page.mode.isVisible() and page.mode.currentIndex() == 3
    assert dialog.ersnd.dj.isChecked() and page.lan_port.isVisible()
    page.mode.setCurrentIndex(0)
    assert not dialog.ersnd.dj.isChecked() and not page.lan_port.isVisible()
    assert not page.slider.isVisible() and not page.delay.isVisible()
    page.mode.setCurrentIndex(2)
    assert page.port.value() == 10000 and not page.ip.isVisible()
    assert not page.offset_on.isChecked()
    page.offset_on.click()
    assert page.settings()["offset_enabled"] and not old["offset_enabled"]
    page.slider.setValue(350)
    assert page.delay.text() == "+350 ms"
    qtbot.mouseClick(page.zero, Qt.LeftButton)
    assert page.slider.value() == 0 and page.delay.text() == "+0 ms"
    qtbot.mouseClick(dialog._btnbox.button(QDialogButtonBox.Cancel), Qt.LeftButton)
    assert host.cfg.data["dj_input"] == old and not applied and not host.starts
    dialog = open_dialog(qtbot, host)
    dialog.tabs.setCurrentWidget(dialog.dj_page)
    dialog.dj_page.slider.setValue(170)
    assert dialog.dj_page.delay.text() == "+170 ms"
    qtbot.mouseClick(dialog._btnbox.button(QDialogButtonBox.Apply), Qt.LeftButton)
    assert not host.starts and len(applied) == 1
    assert applied[0] == host.cfg.data["dj_input"]
    assert applied[0]["offset_ms"] == 170 and not applied[0]["offset_enabled"]
    assert applied[0]["unknown"] == 15 and applied[0]["xf_sides"] == old["xf_sides"]
    assert not applied[0]["audio_first"] and not applied[0]["dj_only"]


@pytest.mark.parametrize("enabled", [True, False])
def test_measurement_uses_active_offset_and_adopts_without_saving(audio_host, qtbot, monkeypatch, enabled):
    from dj_identity import VersionMatch
    import dj_source_settings
    from PySide6.QtWidgets import QLabel

    host = audio_host
    current = dict(mode="virtualdj", port=40100, offset_ms=100, offset_enabled=enabled)
    host.cfg.data["dj_input"] = current
    source = SimpleNamespace(settings=current.copy(), latest=None)
    applied = []
    host._dj_controls = SimpleNamespace(source=source, apply=applied.append)
    dialog = open_dialog(qtbot, host)
    dialog.tabs.setCurrentWidget(dialog.dj_page)
    page = dialog.dj_page
    assert isinstance(page.delay, QLabel)
    frame = SimpleNamespace(route=object(), selection=SimpleNamespace(action="follow", deck_id=1))
    monkeypatch.setattr(dj_source_settings, "time", SimpleNamespace(
        monotonic=lambda: 100 + elapsed, perf_counter=lambda: 20 + elapsed))
    host.audio.state.snapshot = lambda: dict(running=True, level=.4, recognized_t=20+elapsed,
        recognized_rate=1., recognized_votes=20, recognized_song_id=42, recognized_offset=32.25+elapsed)
    for i in range(5):
        elapsed = .5*i
        deck = dict(id=1, playing=True, pos=32+elapsed, rate=1.)
        source.latest = (100+elapsed, frame, (42, 32.1+elapsed), deck, (deck,),
                         {1: ("key", VersionMatch("exact", 42, 180))})
        if not i:
            qtbot.mouseClick(page.measure, Qt.LeftButton)
            page.slider.setValue(710)
        else:
            page.poll()
    assert page.use_suggestion.isVisible()
    assert ("+100 ms" if enabled else "+0 ms") in page.active.text()
    assert ("+150 ms" if enabled else "+250 ms") in page.result.text()
    assert "+710 ms" not in page.result.text()
    qtbot.mouseClick(page.use_suggestion, Qt.LeftButton)
    assert page.slider.value() == 250 and page.delay.text() == "+250 ms"
    assert host.cfg.data["dj_input"]["offset_ms"] == 100 and not applied
    qtbot.mouseClick(dialog._btnbox.button(QDialogButtonBox.Apply), Qt.LeftButton)
    assert applied[0]["offset_ms"] == 250 and applied[0]["offset_enabled"] == enabled


def test_ersnd_combinations_and_restore(audio_host, qtbot, monkeypatch):
    from i18n import lang
    host = audio_host
    host.cfg["audio"].update(source_type="linein", device_name="Line In USB")
    host.cfg.data["dj_input"] = dict(mode="virtualdj", port=40200, back=40201,
                                     offset_ms=77, offset_enabled=True)
    changes = []
    host._dj_controls = SimpleNamespace(source=None, apply=changes.append)

    def show():
        dlg = open_dialog(qtbot, host)
        assert dlg.tabs.count() == 3 and dlg.tabs.tabText(2) == "Easy Reality Send"
        assert dlg.source.count() == 6 and dlg.dj_page.mode.count() == 5
        assert "HTTP" in dlg.source.itemText(4)
        assert "Easy Reality Send" in dlg.source.itemText(5)
        assert "Easy Reality Send" in dlg.dj_page.mode.itemText(3)
        return dlg

    def apply(dlg):
        ready(qtbot, dlg)
        qtbot.mouseClick(dlg._btnbox.button(QDialogButtonBox.Apply), Qt.LeftButton)
        assert dlg.result() == QDialog.DialogCode.Accepted

    dlg = show()
    assert dlg.source.currentIndex() == 2 and dlg.dj_page.mode.currentIndex() == 1
    assert dlg.ersnd.audio_port.value() == 47811 and dlg.ersnd.dj_port.value() == 47812
    assert not dlg.lbl_lan_port.isVisible() and not dlg.dj_page.lan_port.isVisible()
    dlg.dj_page.mode.setCurrentIndex(3)
    assert dlg.dj_page.lan_port.isVisible() and dlg.ersnd.dj_ip.isVisible()
    assert dlg.ersnd.dj_port.isEnabled()
    dlg.dj_page.lan_port.setValue(47912)
    dlg.ersnd.dj_ip.setText("192.0.2.7")
    dlg.tabs.setCurrentIndex(1)
    apply(dlg)
    assert not host.starts and host.cfg["audio"]["source_type"] == "linein"
    assert changes[-1]["mode"] == "lan" and changes[-1]["port"] == 47912
    assert changes[-1]["address"] == "192.0.2.7" and changes[-1]["offset_ms"] == 77
    assert changes[-1]["local_mode"] == "virtualdj" and changes[-1]["local_port"] == 40200

    dlg = show()
    dlg.source.setCurrentIndex(dlg._lan_idx)
    assert dlg.ersnd.audio.isChecked() and dlg.ersnd.audio_port.isVisible()
    assert dlg.ersnd.audio_port.isEnabled() and not dlg.device.isVisible()
    dlg.ersnd.audio_port.setValue(47911)
    dlg.ersnd.audio_ip.setText("192.0.2.8")
    dlg.tabs.setCurrentIndex(0)
    apply(dlg)
    assert host.starts[-1][0][:2] == ("lan", "192.0.2.8:47911")
    assert host.cfg["audio"]["source_type"] == "lan"
    assert host.cfg["audio"]["local_source"] == "linein"
    assert len(changes) == 1

    dlg = show()
    assert dlg.source.currentIndex() == dlg._lan_idx and dlg.dj_page.mode.currentIndex() == 3
    assert dlg.ersnd.audio.isChecked() and dlg.ersnd.dj.isChecked()
    assert dlg.ersnd.audio_port.value() == 47911 and dlg.ersnd.dj_port.value() == 47912
    dlg.dj_page.mode.setCurrentIndex(1)
    dlg.tabs.setCurrentIndex(1)
    apply(dlg)
    assert changes[-1]["mode"] == "virtualdj" and changes[-1]["port"] == 40200
    assert len(host.starts) == 1
    assert host.cfg["audio"]["source_type"] == "lan"

    dlg = show()
    def delayed_scan():
        dlg._scanning = True
        dlg.device.clear()
        dlg.device.addItem("Scanning…")
    monkeypatch.setattr(dlg, "scan_devices", delayed_scan)
    dlg.source.setCurrentIndex(2)
    dlg.tabs.setCurrentIndex(0)
    qtbot.mouseClick(dlg._btnbox.button(QDialogButtonBox.Apply), Qt.LeftButton)
    assert dlg.result() == QDialog.DialogCode.Accepted
    assert host.starts[-1][0][:2] == ("linein", "Line In USB")
    assert len(changes) == 2


def test_cards_side_by_side_snd_selector_and_theme_switch(audio_host, qtbot, qapp):
    from i18n import lang
    import theme

    host = audio_host
    dialog = open_dialog(qtbot, host)
    assert dialog.audio_card.objectName() == "sndCard"
    assert dialog.dj_card.objectName() == "sndCard"
    assert not hasattr(dialog, "snd_card") and not hasattr(dialog, "snd_toggle")
    qtbot.waitUntil(lambda: dialog.dj_card.x() > dialog.audio_card.x())
    assert dialog.dj_card.y() == dialog.audio_card.y()
    assert dialog.audio_page.isVisible() and dialog.dj_page.isVisible()
    assert dialog.lbl_audio_title.text() == ("音频源" if lang() == "zh" else "Audio source")
    assert dialog.lbl_dj_title.text() == ("DJ 数据源" if lang() == "zh" else "DJ source")
    assert dialog.source.itemText(dialog._lan_idx) == (
        "Easy Reality Send（SND）" if lang() == "zh" else "Easy Reality Send (SND)")
    assert dialog.dj_page.mode.itemText(3) == (
        "Easy Reality Send（SND）" if lang() == "zh" else "Easy Reality Send (SND)")

    # Local source: SND fields hidden; selecting SND in the source type list shows them.
    assert not dialog.lbl_lan_port.isVisible() and not dialog.ersnd.audio_port.isVisible()
    assert not dialog.lbl_lan_ip.isVisible() and not dialog.ersnd.audio_ip.isVisible()
    assert dialog.device.isVisible() and dialog.btn_rescan.isVisible()
    dialog.source.setCurrentIndex(dialog._lan_idx)
    assert dialog._src_key() == "lan" and dialog.ersnd.audio.isChecked()
    assert dialog.source.isVisible() and dialog.lbl_source.isVisible()
    assert dialog.lbl_lan_port.isVisible() and dialog.ersnd.audio_port.isVisible()
    assert dialog.lbl_lan_ip.isVisible() and dialog.ersnd.audio_ip.isVisible()
    assert dialog.ersnd.audio_port.isEnabled() and dialog.ersnd.audio_ip.isEnabled()
    assert not dialog.device.isVisible() and not dialog.btn_rescan.isVisible()
    assert not dialog.lbl_device.isVisible()

    dialog.dj_page.mode.setCurrentIndex(3)
    assert dialog.ersnd.dj.isChecked() and dialog.dj_page.lan_port.isVisible()
    assert dialog.ersnd.dj_ip.isVisible() and dialog.ersnd.dj_port.isEnabled()

    dialog.source.setCurrentIndex(0)
    dialog.dj_page.mode.setCurrentIndex(0)
    assert not dialog.ersnd.audio.isChecked() and dialog.device.isVisible()
    assert not dialog.lbl_lan_port.isVisible()
    assert not dialog.ersnd.dj.isChecked() and not dialog.dj_page.lan_port.isVisible()
    ready(qtbot, dialog)

    previous = theme.current()
    try:
        for name in ("light", "dark"):
            theme.apply(qapp, name)
            assert "sndCard" in dialog.styleSheet()
    finally:
        theme.apply(qapp, previous)
    assert dialog.tabs.count() == 3 and dialog.tabs.tabText(2) == "Easy Reality Send"
    dialog.reject()


def test_analysis_panel_grouping_and_dj_source_hints(audio_host, qtbot):
    from i18n import T
    host = audio_host
    dialog = open_dialog(qtbot, host)
    assert dialog.audio_status_box.objectName() == "statusBox"
    for widget in (dialog.chk_mono, dialog.chk_gain, dialog.gain, dialog.lbl_gain_val,
                   dialog.bars["level"], dialog.bars["bass"], dialog.lbl_peak, dialog.lbl_dev):
        assert dialog.audio_status_box.isAncestorOf(widget)
    assert not dialog.snd_audio_box.isVisible()
    assert dialog.dj_page.mode.currentIndex() == 0
    assert dialog.dj_page.mode_hint.text() == T(
        "仅使用左侧音频信号；需要跟随 DJ 软件或 Easy Reality Send 时选择来源。")

    dialog.source.setCurrentIndex(dialog._lan_idx)
    assert dialog.dj_page.mode.currentIndex() == 3 and dialog.ersnd.dj.isChecked()
    assert dialog.snd_audio_box.isVisible()
    assert dialog.dj_page.mode_hint.text() == T(
        "从 Easy Reality Send 接收 DJ 数据；端口需与发送端一致（默认 47812）。")
    dialog.source.setCurrentIndex(0)
    assert dialog.dj_page.mode.currentIndex() == 0
    ready(qtbot, dialog)

    dialog.dj_page.mode.setCurrentIndex(1)
    assert dialog.dj_page.mode_hint.text() == T(
        "VirtualDJ 直连需要 HTTP 端口与 OSC 发送/接收端口，保持默认即可。")
    assert dialog.dj_page.port.isVisible() and dialog.dj_page.back.isVisible()
    assert dialog.dj_page.http.isVisible()
    dialog.dj_page.mode.setCurrentIndex(2)
    assert dialog.dj_page.mode_hint.text() == T(
        "djay Pro 只需一个 OSC 接收端口（默认 10000）。")
    assert dialog.dj_page.port.isVisible() and not dialog.dj_page.back.isVisible()
    assert not dialog.dj_page.http.isVisible()
    dialog.dj_page.mode.setCurrentIndex(4)
    assert dialog.dj_page.settings()["mode"] == "prodjlink"
    assert not dialog.dj_page.port.isVisible() and not dialog.dj_page.back.isVisible()
    assert not dialog.btn_tutorial.isVisible()

    # Switching right-side DJ options must not move the left-side layout.
    from PySide6.QtCore import QPoint
    dialog.layout().activate()
    left_top = dialog.source.mapTo(dialog, QPoint(0, 0)).y()
    left_x = dialog.audio_card.x()
    for index in (1, 2, 3, 4, 0):
        dialog.dj_page.mode.setCurrentIndex(index)
        dialog.layout().activate()
        assert dialog.source.mapTo(dialog, QPoint(0, 0)).y() == left_top
        assert dialog.audio_card.x() == left_x
    dialog.reject()


def test_octave_controls_placed_in_audio_card_header(audio_host, qtbot):
    from PySide6.QtCore import QPoint
    from tempo_octave_controls import OctaveControls

    host = audio_host
    dialog = open_dialog(qtbot, host)
    controls = OctaveControls(host)
    controls.show()
    dialog.add_octave_controls(controls)
    assert dialog.octave_slot.itemAt(0).widget() is controls
    assert controls.parentWidget() is dialog.audio_card
    dialog.layout().activate()
    qtbot.waitUntil(lambda: controls.x() > dialog.lbl_audio_title.x())
    controls_y = controls.mapTo(dialog, QPoint(0, 0)).y()
    source_y = dialog.source.mapTo(dialog, QPoint(0, 0)).y()
    assert controls_y < source_y
    assert controls.button.height() == dialog.btn_tutorial.height() == 36
    dialog.reject()


def test_octave_range_dialog_stays_above_audio_dialog(audio_host, qtbot):
    from tempo_octave_controls import OctaveControls

    host = audio_host
    dialog = open_dialog(qtbot, host)
    controls = OctaveControls(host)
    dialog.add_octave_controls(controls)
    controls.show()
    controls.show_range()
    qtbot.waitUntil(lambda: controls.range_dialog is not None and controls.range_dialog.isVisible())
    range_dialog = controls.range_dialog
    assert range_dialog.parent() is dialog
    assert range_dialog.windowModality() == Qt.WindowModal
    controls.show_range()
    assert controls.range_dialog is range_dialog
    range_dialog.reject()
    qtbot.waitUntil(lambda: controls.range_dialog is None)
    dialog.reject()


def test_ersnd_old_ip_only_conflict_cancel(audio_host, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    host = audio_host
    host.cfg["audio"].update(source_type="lan", device_name="192.0.2.2")
    host.cfg.data["dj_input"] = dict(mode="lan", port=47812)
    dialog = open_dialog(qtbot, host)
    assert dialog.source.currentIndex() == dialog._lan_idx
    assert dialog.dj_page.mode.currentIndex() == 3
    assert dialog.ersnd.audio_ip.text() == "192.0.2.2"
    assert dialog.ersnd.audio_port.value() == 47811
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(args[2]))
    dialog.ersnd.dj_port.setValue(47811)
    dialog.apply()
    assert len(messages) == 1 and dialog.isVisible()
    dialog.ersnd.dj_port.setValue(47812)
    dialog.ersnd.audio_ip.setText("invalid")
    dialog.apply()
    assert len(messages) == 2 and dialog.isVisible()
    dialog.reject()
    assert host.cfg["audio"]["device_name"] == "192.0.2.2" and not host.starts
    assert host.cfg.data["dj_input"] == dict(mode="lan", port=47812)


def test_dj_tutorial_button_opens_matching_tutorial_without_changes(
        audio_host, qtbot, monkeypatch):
    import dj_tutorial
    from i18n import lang

    host = audio_host
    host.cfg.data["dj_input"] = dict(mode="off", port=40100, offset_ms=55, unknown=9)
    opened = []

    class FakeTutorialDialog:
        def __init__(self, parent=None, assets_dir=None, app="virtualdj"):
            self.app = app

        def exec(self):
            opened.append(self.app)
            return 0

        def deleteLater(self):
            pass

    monkeypatch.setattr(dj_tutorial, "TutorialDialog", FakeTutorialDialog)
    dialog = open_dialog(qtbot, host)
    assert dialog.btn_tutorial.text() == (
        "连接教程" if lang() == "zh" else "Connection Guide")
    assert dialog.btn_tutorial.isVisible()
    qtbot.mouseClick(dialog.btn_tutorial, Qt.LeftButton)
    assert opened[-1] == "virtualdj"

    dialog.dj_page.mode.setCurrentIndex(2)
    qtbot.mouseClick(dialog.btn_tutorial, Qt.LeftButton)
    assert opened[-1] == "djay"

    dialog.dj_page.mode.setCurrentIndex(1)
    qtbot.mouseClick(dialog.btn_tutorial, Qt.LeftButton)
    assert opened[-1] == "virtualdj"

    dialog.dj_page.mode.setCurrentIndex(3)
    assert dialog.ersnd.dj.isChecked()
    assert dialog.dj_page.settings()["mode"] == "lan"
    qtbot.mouseClick(dialog.btn_tutorial, Qt.LeftButton)
    assert opened[-1] == "virtualdj"
    assert host.cfg.data["dj_input"] == dict(
        mode="off", port=40100, offset_ms=55, unknown=9)
    assert not host.starts
    dialog.reject()
