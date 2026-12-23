"""Offline end-to-end switch tests, without WASAPI or network output."""
from unittest.mock import Mock, patch

import pytest

from test_sender_mode import _window


def _mock_channels(monkeypatch, app):
    import lan_audio_send
    from dj.adapters import virtualdj, djay
    from dj import transport

    snd, adapter, tx = Mock(), Mock(), Mock()
    snd.start.return_value = True
    snd.snapshot.return_value = {"running": True, "pps": 90}
    tx.start.return_value = True
    tx.running = True
    tx.stats = {"packets": 9}
    adapter.start.return_value = True
    adapter.status.return_value = {"running": True, "osc": {"ok": True}}
    monkeypatch.setattr(lan_audio_send, "Sender", Mock(return_value=snd))
    monkeypatch.setattr(transport, "DjTx", Mock(return_value=tx))
    if app == "virtualdj":
        monkeypatch.setattr(virtualdj, "VirtualDjAdapter", Mock(return_value=adapter))
    else:
        monkeypatch.setattr(djay, "DjayAdapter", Mock(return_value=adapter))
    return snd, adapter, tx


@pytest.mark.parametrize("app", ["virtualdj", "djay"])
def test_two_switches_send_independently(qtbot, monkeypatch, app):
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    w.cmb_dev.addItem("[系统声音] Test", "Test")
    w.cmb_dj_app.setCurrentIndex(w.cmb_dj_app.findData(app))
    snd, adapter, tx = _mock_channels(monkeypatch, app)

    # 先开音频
    w.sw_audio.click()
    assert w.snd is snd and w.dj_adapter is None
    assert w.timer.isActive() and not w.dj_timer.isActive()
    assert w.sw_audio.isChecked() is True
    assert w.sw_dj.isChecked() is False
    assert w.dj_status.text() == "DJ 数据：未开始"

    # 再开 DJ，两路同时发送
    w.sw_dj.click()
    snd.start.assert_called_once()
    tx.start.assert_called_once()
    adapter.start.assert_called_once()
    assert w.dj_adapter is adapter
    assert w.sw_dj.isChecked() is True
    assert w.timer.isActive() and w.dj_timer.isActive()
    assert "DJ 软件实时数据已启动" in w.dj_status.text()

    w.refresh_status()
    w.refresh_dj()
    assert "90.0" in w.audio_status.text()
    assert "9 包" in w.dj_status.text()
    assert w.dj_hub.snapshot()["source"]["connected"]

    adapter.status.return_value = {"running": True, "osc": {"ok": False}}
    w.refresh_dj()
    assert not w.dj_hub.snapshot()["source"]["connected"]
    assert w.snd is snd and "90.0" in w.audio_status.text()

    # 只关音频，DJ 继续发送
    w.sw_audio.click()
    snd.stop.assert_called_once()
    assert w.snd is None and w.dj_adapter is adapter
    assert w.sw_audio.isChecked() is False
    assert w.sw_dj.isChecked() is True
    assert not w.timer.isActive() and w.dj_timer.isActive()
    adapter.stop.assert_not_called()
    tx.stop.assert_not_called()

    # 再关 DJ
    w.sw_dj.click()
    adapter.stop.assert_called_once()
    tx.stop.assert_called_once()
    assert w.dj_adapter is None and w.dj_tx is None
    assert w.sw_dj.isChecked() is False
    assert not w.timer.isActive() and not w.dj_timer.isActive()


def test_failure_rolls_back_only_own_switch(qtbot, monkeypatch):
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    w.cmb_dev.addItem("[系统声音] Test", "Test")
    snd, adapter, tx = _mock_channels(monkeypatch, "virtualdj")
    w.sw_audio.click()
    assert w.snd is snd

    # DJ 发送端口绑定失败：只回滚 DJ 开关，音频不受影响
    tx.start.return_value = False
    with patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
        w.sw_dj.click()
        assert warn.call_count == 1
    assert w.dj_adapter is None and w.dj_tx is None
    assert w.sw_dj.isChecked() is False
    assert w.snd is snd and w.sw_audio.isChecked() is True
    tx.stop.assert_called_once()
    snd.stop.assert_not_called()

    # DJ 输出端口和正在发送的音频端口相同：启动前拦截
    w.sp_dj_port.setValue(w.sp_port.value())
    with patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
        w.sw_dj.click()
        assert warn.call_count == 1
    assert w.sw_dj.isChecked() is False and w.snd is snd

    # 音频启动失败：只回滚音频开关，DJ 仍可独立启动
    w.sp_dj_port.setValue(47812)
    snd.start.return_value = False
    snd.error = "端口占用"
    with patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
        w.sw_audio.click()          # 关掉当前音频
        tx.start.return_value = True
        w.sw_dj.click()             # 启动 DJ
        w.sw_audio.click()          # 音频启动失败
        assert warn.call_count == 1
    assert w.snd is None and w.sw_audio.isChecked() is False
    assert "音频发送未启动" in w.audio_status.text()
    assert w.dj_adapter is adapter and w.sw_dj.isChecked() is True
    w.sw_dj.click()


def test_runtime_failure_resets_only_own_switch(qtbot, monkeypatch):
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    w.cmb_dev.addItem("[系统声音] Test", "Test")
    snd, adapter, tx = _mock_channels(monkeypatch, "virtualdj")
    w.sw_audio.click()
    w.sw_dj.click()

    snd.snapshot.return_value = {"running": False}
    w.refresh_status()
    assert w.snd is None and w.sw_audio.isChecked() is False
    assert "发送已停止" in w.audio_status.text()
    assert w.dj_adapter is adapter and w.sw_dj.isChecked() is True

    adapter.status.return_value = {"running": False}
    w.refresh_dj()
    assert w.dj_adapter is None and w.sw_dj.isChecked() is False
    assert "发送已停止" in w.dj_status.text()


def test_close_confirms_when_any_channel_is_sending(qtbot, monkeypatch):
    with patch("soundcard.all_microphones", return_value=[]):
        w = _window()
    qtbot.addWidget(w)
    w.cmb_dev.addItem("[系统声音] Test", "Test")
    snd, adapter, tx = _mock_channels(monkeypatch, "virtualdj")
    w.sw_audio.click()

    with patch.object(w, "_confirm_stop", return_value=False) as confirm:
        assert w.close() is False
        assert confirm.call_count == 1
        assert w.snd is snd and w.sw_audio.isChecked() is True

    with patch.object(w, "_confirm_stop", return_value=True):
        assert w.close() is True
    snd.stop.assert_called_once()
    assert w.snd is None
    assert w.sw_audio.isChecked() is False
