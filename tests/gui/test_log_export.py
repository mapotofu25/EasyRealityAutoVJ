import zipfile

import pytest
from PySide6.QtWidgets import QWidget, QPushButton


@pytest.mark.gui
def test_export_logs_from_main_window(qtbot, monkeypatch, tmp_path):
    import ui_main
    w = QWidget()
    qtbot.addWidget(w)
    w.act_export_logs = QPushButton(w)
    selected = tmp_path / "safe.zip"
    (tmp_path / "capture.log").write_text("device=ShouldNeverAppear", encoding="utf-8")
    monkeypatch.setattr(ui_main, "CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setattr(ui_main, "data_root", lambda: tmp_path)
    monkeypatch.setattr(ui_main.QFileDialog, "getSaveFileName", lambda *args: (str(selected), ""))
    shown = []
    monkeypatch.setattr(ui_main.QMessageBox, "information", lambda *args: shown.append(True))
    monkeypatch.setattr(ui_main.QMessageBox, "warning", lambda *args: shown.append(False))
    ui_main.MainWindow.export_logs(w)
    assert not w.act_export_logs.isEnabled()
    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    assert shown == [True] and w.act_export_logs.isEnabled()
    with zipfile.ZipFile(selected) as z:
        assert b"ShouldNeverAppear" not in z.read("logs1/capture.log")
