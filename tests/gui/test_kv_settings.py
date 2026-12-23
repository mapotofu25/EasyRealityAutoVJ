"""Exercise the actual KV controls with isolated settings and no audio devices."""
from copy import deepcopy
import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt

from i18n import retranslate, set_lang
from settings_output_controller import SettingsOutputController
from test_settings_layout import settings_view


@pytest.mark.gui
@pytest.mark.parametrize("language", ["zh", "en"])
def test_kv_advanced_toggle_preserves_transitions(settings_view, qtbot, language):
    scroll, panel, cfg = settings_view
    host = panel.main
    host.engine.kv_layer = lambda: object()
    host.settings = panel
    host.kv_cfg = Mock()
    panel.sync_kv_section()
    set_lang(language)
    retranslate(panel)
    for section in panel._sections.values():
        section.retranslate()
    scroll.resize(320, 800)
    scroll.show()
    qtbot.waitUntil(panel.btn_kv_adv.isVisible)
    if language == "en":
        assert panel.btn_kv_adv.text() == "Silence and transitions"
        assert panel.kv_db.toolTip().isascii()
    assert panel.kv_adv.isHidden()
    assert all(w.isVisible() for w in (panel.kv_silent, panel.kv_resume, panel.kv_switch))
    assert (cfg["kv"]["in_dur"], cfg["kv"]["out_dur"]) == (2.0, 1.0)
    assert (panel.kv_in_dur.value(), panel.kv_out_dur.value()) == (20, 10)
    cfg["kv"].update(in_trans="glitch", out_trans="zoom", in_dur=2.2, out_dur=1.4)
    expected = deepcopy(cfg["kv"])
    SettingsOutputController(host)._reload_screen_params_ui()
    qtbot.mouseClick(panel.btn_kv_adv, Qt.LeftButton)
    qtbot.waitUntil(panel.kv_adv.isVisible)
    assert panel.btn_kv_adv.arrowType() == Qt.DownArrow
    assert (panel.kv_in_trans.currentIndex(), panel.kv_out_trans.currentIndex()) == (2, 2)
    assert (panel.kv_in_dur.value(), panel.kv_out_dur.value()) == (22, 14)
    assert panel.kv_db.isVisible() and panel.btn_noise_floor.isVisible()
    qtbot.waitUntil(lambda: panel.width() == scroll.viewport().width()
                    and panel.kv_adv.height() >= panel.kv_adv.minimumSizeHint().height()
                    and panel.kv_out_dur.height() >= panel.kv_out_dur.minimumSizeHint().height())
    screenshots = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
    screenshots.mkdir(exist_ok=True)
    assert scroll.grab().save(str(screenshots / f"kv-{language}.png"))
    qtbot.mouseClick(panel.btn_kv_adv, Qt.LeftButton)
    qtbot.waitUntil(panel.kv_adv.isHidden)
    assert panel.btn_kv_adv.arrowType() == Qt.RightArrow
    assert cfg["kv"] == expected
    host.kv_cfg.assert_not_called()
    panel.kv_silent.setValue(31)
    host.kv_cfg.assert_called_with("silent_delay", 3.1)
