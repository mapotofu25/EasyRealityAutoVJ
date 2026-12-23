# -*- coding: utf-8 -*-
"""发送端主窗口：音频源与 DJ 数据同屏，各自独立发送开关。"""

import importlib.util
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "src"))


def _window():
    spec = importlib.util.spec_from_file_location(
        "sender_entry", os.path.join(_ROOT, "lan_audio_sender.pyw"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SenderWindow()


def test_product_name_and_receiver_in_user_facing_windows(qtbot):
    from PySide6.QtWidgets import QLabel
    from sender_ui.about import AboutDialog
    from sender_ui.tutorial import TUTORIALS, GENERIC
    from dj_ui.main_window import DjMainWindow
    w = _window()
    about = AboutDialog(w)
    dashboard = DjMainWindow()
    qtbot.addWidget(w)
    qtbot.addWidget(dashboard)
    assert w.windowTitle() == "Easy Reality Send · 1.6"
    assert about.windowTitle() == "关于 Easy Reality Send"
    assert dashboard.windowTitle() == "Easy Reality Send · DJ 数据"
    for widget in (w, about):
        assert "Easy Reality Send" in [label.text() for label in widget.findChildren(QLabel)]
    text = "\n".join(step["body"] for tutorial in [*TUTORIALS.values(), GENERIC]
                     for step in tutorial["steps"])
    assert "Easy Reality Send" in text and "Easy Reality AutoVJ" in text
    assert "ERSND" not in text


def test_single_interface_shows_both_receivers(qtbot):
    from unittest.mock import patch
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    # 不再有模式选择/分页，两个接收区同屏显示。
    assert not hasattr(w, "cmb_mode")
    assert not hasattr(w, "stack")
    assert not hasattr(w, "both_page")
    assert w.sw_audio.isChecked() is False
    assert w.sw_dj.isChecked() is False
    assert w.audio_status.text() == "音频：未开始"
    assert w.dj_status.text() == "DJ 数据：未开始"
    assert w.sw_audio.toolTip() == "打开或关闭音频源发送"
    assert w.sw_dj.toolTip() == "打开或关闭 DJ 数据发送"
    subtitle = [label.text() for label in w.findChildren(type(w.audio_state))
                if label.objectName() == "productSubtitle"]
    assert subtitle == ["局域网音频与 DJ 实时数据发送端"]
    logo = [label for label in w.findChildren(type(w.audio_state))
            if label.objectName() == "brandLogo"]
    assert len(logo) == 1 and logo[0].pixmap() is not None
    assert not logo[0].pixmap().isNull()


def test_panels_and_fields_stay_equal_when_window_resizes(qtbot):
    from PySide6.QtCore import QPoint
    from unittest.mock import patch
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    # 真实机器上的采集设备名很长，不能把左侧面板撑宽。
    w.cmb_dev.addItem("[系统声音] 扬声器 (Numark Party Mix III Audio)", "Test")
    w.show()
    for width, height in ((880, 560), (980, 620), (1200, 700), (1600, 800)):
        w.resize(width, height)
        qtbot.wait(10)
        assert w.audio_card.width() == w.dj_card.width()
        ax = w.audio_card.mapTo(w, QPoint(0, 0)).x()
        dx = w.dj_card.mapTo(w, QPoint(0, 0)).x()
        assert dx - (ax + w.audio_card.width()) == 12
        assert w.cmb_dev.width() == w.cmb_dj_app.width()
        assert w.sp_port.width() == w.sp_dj_port.width()
        assert w.ed_peer.width() == w.ed_dj_dest.width()


def test_switches_control_only_their_own_channel(qtbot):
    from unittest.mock import patch
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)

    w.snd = object()
    w._update_buttons()
    assert w.sw_audio.isChecked() is True
    assert w.sw_dj.isChecked() is False
    assert w.cmb_dev.isEnabled() is False
    assert w.sp_port.isEnabled() is False
    assert w.cmb_dj_app.isEnabled() is True
    assert w.sp_dj_port.isEnabled() is True

    w.snd = None
    w.dj_adapter = object()
    w._update_buttons()
    assert w.sw_audio.isChecked() is False
    assert w.sw_dj.isChecked() is True
    assert w.cmb_dev.isEnabled() is True
    assert w.sp_port.isEnabled() is True
    assert w.cmb_dj_app.isEnabled() is False
    assert w.sp_dj_port.isEnabled() is False

    w.dj_adapter = None
    w._update_buttons()
    assert w.sw_audio.isChecked() is False
    assert w.sw_dj.isChecked() is False
    assert w.cmb_dev.isEnabled() is True
    assert w.cmb_dj_app.isEnabled() is True


def test_audio_switch_starts_and_stops_audio_only(qtbot, monkeypatch):
    import lan_audio_send
    from unittest.mock import Mock, patch
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    w.cmb_dev.addItem("[系统声音] Test", "Test")
    snd = Mock()
    snd.start.return_value = True
    snd.snapshot.return_value = {"running": True, "mode": "LANPCM", "peer": "B",
                                 "pps": 90, "dropped": 0}
    sender_cls = Mock(return_value=snd)
    monkeypatch.setattr(lan_audio_send, "Sender", sender_cls)

    w.sw_audio.click()
    sender_cls.assert_called_once()
    snd.start.assert_called_once()
    assert w.snd is snd
    assert w.timer.isActive() and not w.dj_timer.isActive()
    assert w.sw_audio.isChecked() is True
    assert "音频源已开始" in w.audio_status.text()
    assert w.dj_status.text() == "DJ 数据：未开始"

    w.sw_audio.click()
    snd.stop.assert_called_once()
    assert w.snd is None
    assert not w.timer.isActive()
    assert w.sw_audio.isChecked() is False
    assert w.audio_status.text() == "音频：已停止"
