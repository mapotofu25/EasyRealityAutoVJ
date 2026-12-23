"""Preview-only overlays, no video output device required."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from panels import PreviewPanel
from output_studio import OutputStudio
from ui_main import MainWindow


@pytest.mark.gui
def test_build_up_overlay_follows_the_hud_in_both_layouts(qtbot):
    main = NS(cfg={"ui": {}}, engine=NS(running=True), _hud_base="HUD")
    panel = main.preview_panel = PreviewPanel(main)
    qtbot.addWidget(panel)
    panel.view.resize(640, 360)

    class Studio(QWidget):
        set_hud = OutputStudio.set_hud
        layout_output_hud = OutputStudio.layout_output_hud

    studio = main.output_studio = Studio()
    qtbot.addWidget(studio)
    studio.cfg = NS(data=main.cfg)
    studio.preview = QWidget(studio)
    studio.preview.resize(640, 360)
    studio.hud = QLabel(studio.preview)
    studio.show()
    for right in (False, True):
        panel.set_hud_align(right)
        for count in (155, 16, 1, 0, None):
            MainWindow._refresh_build_up_hud(main, {"build_up_cd": count}, force=True)
            assert panel.hud.text() == studio.hud.text()
            assert ("Build Up" in panel.hud.text()) == (count is not None)
            assert panel.beatbar.y() == panel.hud.y() + panel.hud.height() + 4
            assert panel.hud.x() == (panel.view.width() - panel.hud.width() - 8 if right else 8)
            assert studio.hud.x() + studio.hud.width() == 632
    panel.chk_hud.setChecked(False)
    main.cfg["ui"]["hud"] = False
    MainWindow._refresh_build_up_hud(main, {"build_up_cd": 8})
    assert panel.hud.isHidden() and studio.hud.isHidden()
