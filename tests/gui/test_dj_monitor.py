from types import SimpleNamespace
import socket

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QPushButton, QWidget, QHBoxLayout
from dj_monitor import Controls
from dj.transport import pack
from dj_live import LiveInput

pytestmark = pytest.mark.gui


def test_conditional_button_and_receiver_lifetime(qtbot):
    win = QMainWindow()
    qtbot.addWidget(win)
    win.engine = SimpleNamespace()
    win.cfg = SimpleNamespace(data={})
    win.setCentralWidget(QWidget())
    bar = QHBoxLayout(win.centralWidget())
    win.btn_audio = QPushButton()
    bar.addWidget(win.btn_audio)
    ctrl = Controls(win, bar)
    win.show()
    assert ctrl.button.isHidden()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
        tx.bind(("127.0.0.1", 0))
        port = tx.getsockname()[1]
    ctrl.apply({"mode": "lan", "address": "127.0.0.1", "port": port})
    source = ctrl.source
    try:
        ctrl.button.click()
        assert ctrl.monitor.isVisible()
        assert len(ctrl.monitor.cards) == 4
        for box, *_ in ctrl.monitor.cards.values():
            assert not box.findChildren(QPushButton)
        assert len(ctrl.monitor.findChildren(QPushButton)) == 1  # Refresh library
        flags = ctrl.monitor.windowFlags()
        assert flags & Qt.WindowCloseButtonHint
        assert not flags & (Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
        qtbot.waitUntil(lambda: source.latest is not None, timeout=5000)
        deck = {"id": 1, "revision": 1, "pos": 21, "loaded": True,
                "playing": True, "loop": {"on": True, "beats": 4}, "fader": .8, "filter": .65, "bpm": 132}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for kind, fields in [("state", dict(deck=deck)), ("text", dict(deck=1,
                    revision=1, track={"title": "Local test", "duration": 210}))]:
                sender.sendto(pack(kind, 21, 1, dict(schema="ersnd.dj/1", session="abc", **fields)),
                              ("127.0.0.1", port))
        qtbot.waitUntil(lambda: "Local test" in ctrl.monitor.cards[1][1].text(), timeout=2000)
        assert "Loop 4" in ctrl.monitor.cards[1][0].title()
        assert not hasattr(ctrl.monitor, "record")
        assert bar.indexOf(ctrl.button) == bar.indexOf(win.btn_audio) + 1
        ctrl.apply(dict(source.settings, offset_enabled=False))
        assert not source.settings["offset_enabled"] and source.thread.is_alive()
        ctrl.apply(dict(source.settings, offset_ms=-120))
        assert ctrl.source is source and ctrl.monitor.isVisible()
        assert source.settings["offset_ms"] == -120 and not source.settings["offset_enabled"]
        snap = win.engine.dj_clock.merge({})
        assert snap["bpm"] == 132 and snap["dj_filter_position"] == .65
        ctrl.monitor.close()
        assert not ctrl.button.isChecked() and source.thread.is_alive()
        ctrl.button.click()
        assert ctrl.monitor.isVisible()
    finally:
        ctrl.apply({"mode": "off"})
        qtbot.waitUntil(lambda: not source.thread.is_alive(), timeout=3000)
    assert ctrl.button.isHidden() and win.engine.dj_clock is None


@pytest.mark.parametrize("mode", ["virtualdj", "djay"])
def test_direct_worker_can_shutdown_without_hardware(qtbot, mode, monkeypatch):
    from dj.adapters import virtualdj
    # No queries to an actual workstation during this probe.
    monkeypatch.setattr(virtualdj.VirtualDjAdapter, "_http_loop", lambda self: None)
    monkeypatch.setattr(virtualdj.VirtualDjAdapter, "_send_query", lambda *a: None)
    monkeypatch.setattr(virtualdj.VirtualDjAdapter, "_send_subscriptions", lambda *a: None)
    source = LiveInput({"mode": mode, "port": 0, "back": 0}, {})
    source.start()
    try:
        qtbot.waitUntil(lambda: source.latest is not None or bool(source.error), timeout=5000)
        assert source.status == "waiting" and not source.error
    finally:
        source.stop()
        qtbot.waitUntil(lambda: not source.thread.is_alive(), timeout=5000)


def test_cover_pixmap_reads_png_and_large_artwork(qtbot):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage
    from dj_monitor import cover_pixmap
    for fmt, size in (("JPEG", 200), ("PNG", 200), ("JPEG", 700), ("PNG", 700)):
        image = QImage(size, size, QImage.Format_RGB32)
        image.fill(QColor("red"))
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        assert image.save(buf, fmt)
        assert not cover_pixmap(bytes(buf.data())).isNull()


def test_source_dialog_preserves_legacy_assignment(qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QComboBox, QDialog
    from dj_monitor import settings_dialog
    win = QMainWindow()
    qtbot.addWidget(win)
    def confirm():
        dialog = win.findChild(QDialog)
        assert len(dialog.findChildren(QComboBox)) == 1
        dialog.accept()
    QTimer.singleShot(0, confirm)
    settings = settings_dialog(win, {"mode": "lan", "xf_sides": {"1": "left"}})
    assert settings["xf_sides"] == {"1": "left"}
    assert settings["port"] == 47812
