"""Use actual project/state storage and independent screen bindings."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from dj_filter_widget import DjFilterWidget
import output_model as om
from settings_output_controller import SettingsOutputController
from ui_widgets import POSTFX_CN


@pytest.mark.gui
@pytest.mark.parametrize("mode", ["single", "multi"])
def test_filter_settings_persist_and_scope(qtbot, config_factory, mode):
    cfg = config_factory()
    plan = om.new_config("Test")
    plan["mode"] = mode
    primary = om.main_screen(plan)
    side = om._new_screen("Side", "independent", 640, 360, "#123456")
    split = om._new_screen("Split", "split", 320, 180, "#123456", side["id"])
    plan["screens"].extend([side, split])
    cfg.data["output"].update(configs=[plan], active_config=plan["id"], multi_enabled=True)
    main = SimpleNamespace(cfg=cfg, engine=SimpleNamespace(set_output_config=Mock()),
                           output_studio=SimpleNamespace(selected_id=primary["id"]),
                           _sync_multi_right=Mock(), _log_ui_error=Mock())
    ctrl = SettingsOutputController(main)
    main.store_screen_param = ctrl.store_screen_param
    main._params_target_screen = ctrl._params_target_screen
    main._multi_ui_active = ctrl._multi_ui_active
    widget = DjFilterWidget(main, POSTFX_CN)
    qtbot.addWidget(widget)
    assert widget.mode.currentData() == "random"
    assert widget.count.currentData() == 2
    assert widget.count.count() == len(POSTFX_CN)
    assert all(field.toolTip() for field in (widget.mode, widget.count,
                                             widget.pool_button, *widget.sides.values()))
    assert widget._pool == list(POSTFX_CN)
    widget.mode.setCurrentIndex(widget.mode.findData("fixed"))
    assert widget.count.isHidden()
    assert cfg["postfx"]["dj_filter_mode"] == "fixed"
    ctrl.set_postfx_global(0)
    main.output_studio.selected_id = side["id"]
    widget.reload_target()
    assert widget.mode.currentData() == "fixed"
    right = widget.sides["dj_filter_right"]
    right.setCurrentIndex(right.findData("monochrome"))
    widget.mode.setCurrentIndex(widget.mode.findData("random"))
    assert not widget.count.isHidden()
    widget.count.setCurrentIndex(widget.count.findData(4))
    widget._store("dj_filter_pool", ["zoom_blur"])
    assert cfg["postfx"]["dj_filter_right"] == "chromatic"
    assert main.engine.set_output_config.call_count == 4
    main.output_studio.selected_id = split["id"]
    widget.reload_target()
    assert not widget.isEnabled() and widget.mode.currentData() == "random"
    assert widget.count.currentData() == 4
    main.output_studio.selected_id = primary["id"]
    widget.reload_target()
    assert widget.isEnabled() and widget.mode.currentData() == "fixed"
    assert widget.count.currentData() == 2
    assert right.currentData() == "chromatic"
    assert not main._log_ui_error.called
    cfg.quiesce()
    saved = config_factory()
    assert saved["postfx"]["global_level"] == 0
    assert saved["postfx"]["dj_filter_mode"] == "fixed"
    restored = om.screen_by_id(om.active_config(saved), side["id"])
    assert restored["params"]["postfx"] == {
        "dj_filter_mode": "random", "dj_filter_right": "monochrome",
        "dj_filter_pool": ["zoom_blur"], "dj_filter_count": 4}
