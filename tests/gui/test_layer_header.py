"""Actual single and filtered layer headers at both density settings."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyle, QStyleOptionSlider

from engine import Layer
from i18n import lang, set_lang, retranslate
from panels import LayerStackPanel
import theme


@pytest.mark.gui
@pytest.mark.parametrize("filtered,language,appearance", [(False, "zh", "dark"), (True, "en", "light")])
def test_header_icons_and_opacity(qapp, qtbot, filtered, language, appearance):
    old_lang, old_theme = lang(), theme.current()
    set_lang(language)
    theme.apply(qapp, appearance)
    try:
        layers = [Layer("First"), Layer("Second")]
        def noop(*args, **kwargs):
            pass

        host = SimpleNamespace(engine=SimpleNamespace(layers=layers), cfg={"ui": {}},
                               clips_dropped_to_layer=noop, clips_reordered=noop,
                               clips_cross_moved=noop, clip_menu=noop, save_layers=noop)
        panel = LayerStackPanel(host, [layers[1].lid] if filtered else None)
        qtbot.addWidget(panel)
        panel.rebuild()
        panel.resize(600, 280)
        panel.show()
        retranslate(panel)
        assert len(panel.rows) == (1 if filtered else 2)
        header = panel.rows[-1][0]
        eye, pin, slider = header._btn_vis, header._btn_lock, header._op
        assert eye.text().startswith("👁") and pin.text() == "📌"
        qtbot.mouseClick(eye, Qt.LeftButton)
        assert eye.text() == "◌" and not layers[1].visible and layers[0].visible
        layers[1].visible = True
        panel.refresh_header(1)
        assert eye.text().startswith("👁")
        qtbot.mouseClick(pin, Qt.LeftButton)
        assert layers[1].lock_motion and not layers[0].lock_motion
        for height in (50, 58):
            panel.apply_row_height(height, save=False)
            qapp.processEvents()
            for value in (0, 50, 100):
                slider.setValue(value)
                assert layers[1].opacity == value / 100
                option = QStyleOptionSlider()
                slider.initStyleOption(option)
                handle = slider.style().subControlRect(
                    QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider)
                assert slider.rect().contains(handle)
            output = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
            output.mkdir(exist_ok=True)
            assert header.grab().save(str(output / f"layer-{language}-{height}.png"))
    finally:
        set_lang(old_lang)
        theme.apply(qapp, old_theme)
