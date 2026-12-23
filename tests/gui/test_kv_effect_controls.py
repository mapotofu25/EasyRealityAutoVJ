"""Standby is not a performance target, including legacy/synthetic role flags."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMainWindow, QLabel
from engine import Layer
from panels import LayerStackPanel
from ui_main import MainWindow
from ui_widgets import SettingsPanel

pytestmark = pytest.mark.gui


def test_standby_controls_never_reappear_on_header_refresh(qtbot):
    layer = Layer("Standby")
    layer.is_kv = layer.build_up_enabled = layer.auto_mode = True
    layer.role = "fg"
    host = SimpleNamespace(engine=SimpleNamespace(layers=[layer]), cfg={"ui": {}},
                           clips_dropped_to_layer=Mock(), clips_reordered=Mock(),
                           clips_cross_moved=Mock(), clip_menu=Mock(), save_layers=Mock())
    panel = LayerStackPanel(host)
    qtbot.addWidget(panel)
    panel.rebuild()
    header = panel.rows[0][0]
    for height in (50, 58):
        panel.apply_row_height(height, save=False)
        panel.refresh_header(0)
        assert header._btn_lock.isHidden()
        assert header._btn_role is None
        assert not header._op.isHidden()


def test_standby_menu_has_no_performance_actions(qapp):
    main = MainWindow.__new__(MainWindow)
    QMainWindow.__init__(main)
    kv = Layer("Standby")
    kv.is_kv = kv.build_up_enabled = True
    main.engine = SimpleNamespace(layers=[kv, Layer("Manual")])
    for index in (0, 1):
        menu = main.layer_menu(index, None, _no_exec=True)
        names = {action.objectName() for action in menu.actions()}
        assert ("layerBuildUp" in names) == bool(index)
        assert any("Build Up" in action.toolTip() for action in menu.actions()) == bool(index)
    main.deleteLater()


def test_drop_scope_skips_stale_kv_fg_role(qtbot, config_factory):
    from PySide6.QtWidgets import QCheckBox
    from i18n import Tf
    kv = Layer("Standby")
    kv.is_kv = kv.auto_mode = True
    kv.role = "fg"
    host = SimpleNamespace(cfg=config_factory(), engine=SimpleNamespace(layers=[kv]),
                           _params_target_screen=lambda: dict(type="independent", name="Stage", layers=[kv.lid]))
    scope = QLabel()
    qtbot.addWidget(scope)
    toggle = QCheckBox()
    qtbot.addWidget(toggle)
    panel = SimpleNamespace(main=host, lbl_beat_scope=scope, chk_beat_alt=toggle)
    SettingsPanel.sync_beat_section(panel)
    empty = Tf("「{}」没有自动前景图层，Drop 段交替不会生效。", "Stage")
    assert scope.text() == empty
    kv.is_kv = False
    SettingsPanel.sync_beat_section(panel)
    assert scope.text() == Tf("当前屏幕「{}」，自动前景图层 {} 个。", "Stage", 1)
    kv.auto_mode = False
    SettingsPanel.sync_beat_section(panel)
    assert scope.text() == empty
