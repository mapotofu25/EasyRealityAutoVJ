"""Real settings controls, compact page sizing and non-blocking state persistence."""
import threading
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QScrollArea

import theme
from i18n import lang, retranslate, set_lang
from ui_widgets import SettingsPanel

pytestmark = pytest.mark.gui


class SettingsHost:
    def __init__(self, cfg):
        self.cfg = cfg
        self.engine = SimpleNamespace(kv_layer=lambda: None)

    def _params_target_screen(self):
        return None

    def __getattr__(self, name):
        # These unrelated audio/render signal targets are not activated by layout tests.
        return lambda *args: None


@pytest.fixture
def settings_view(qtbot, qapp, config_factory):
    cfg = config_factory()
    cfg.data["ui"]["sections"] = {"演出行为": True, "画面效果": True,
                                   "逐拍交替（仅前景 · 仅 Drop）": True}
    panel = SettingsPanel(SettingsHost(cfg))
    panel.sync_kv_section()
    panel.perf_section.hide()  # Single-screen mode places this below the settings scroll area.
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    scroll.setWidget(panel)
    qtbot.addWidget(scroll)
    previous = lang(), theme.current(), qapp.font()
    qapp.setFont(QFont("Microsoft YaHei", 9))
    yield scroll, panel, cfg
    set_lang(previous[0])
    theme.apply(qapp, previous[1])
    qapp.setFont(previous[2])


def test_switch_controls_keep_legacy_preference_out_of_the_panel(settings_view):
    _, panel, cfg = settings_view
    cfg["mode"]["sensitivity"] = 2
    assert not hasattr(panel, "sens")
    for control in (panel.mode_combo, panel.chk_beat_grid, panel.bpm_sync, panel.energy_map):
        assert control.toolTip()
    for i in (1, 5, 0):
        panel.mode_combo.setCurrentIndex(i)
    assert cfg["mode"]["sensitivity"] == 2
    set_lang("en")
    retranslate(panel)
    assert panel.energy_map.text() == "Match clips to music energy"
    assert panel.bpm_sync.text() == "Match video speed to tempo"


def check_basic_tab(panel, qtbot):
    tabs = panel._fx_tabs
    # The separate spectrum group was moved here from post-processing.
    visual = panel.spectrum_on.parentWidget()
    qtbot.waitUntil(lambda: abs(tabs.height() - tabs.sizeHint().height()) <= 2)
    assert visual.isVisible() and visual.parentWidget() is tabs.currentWidget()
    assert visual.geometry().bottom() < tabs.currentWidget().height()
    assert tabs.height() - visual.sizeHint().height() < 230
    assert not panel.spectrum_on.isChecked() and panel.spectrum_level.isHidden()


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_spectrum_toggle_on_source_screen(qtbot, config_factory, mode):
    from settings_output_controller import SettingsOutputController
    import output_model as om
    cfg = config_factory()
    cfg.data["ui"]["sections"] = {"画面效果": True}
    plan = om.new_config("Demo")
    plan["mode"] = mode
    main = om.main_screen(plan)
    side = om._new_screen("Side", "independent", 640, 360, "#123456")
    split = om._new_screen("Split", "split", 320, 180, "#123456", side["id"])
    plan["screens"].extend([side, split])
    cfg["output"].update(configs=[plan], active_config=plan["id"], multi_enabled=True)
    host = SettingsHost(cfg)
    host.output_studio = SimpleNamespace(selected_id=main["id"])
    host.engine.set_output_config = lambda plan: None
    ctrl = SettingsOutputController(host)
    host.set_postfx = ctrl.set_postfx
    host._params_target_screen = ctrl._params_target_screen
    host._multi_ui_active = ctrl._multi_ui_active
    host._sync_multi_right = ctrl._reload_screen_params_ui
    panel = host.settings = SettingsPanel(host)
    qtbot.addWidget(panel)
    panel.show()
    ctrl._reload_screen_params_ui()
    box, slider = panel.spectrum_on, panel.spectrum_level
    global_fx = dict(cfg["postfx"]["effects"]["spectrum"])
    assert not global_fx["on"] and not box.isChecked()
    # Main screen now has its own override in multi-screen params; global stays untouched.
    qtbot.mouseClick(box, Qt.LeftButton, pos=QPoint(8, box.height() // 2))
    assert box.isChecked() and slider.isVisible()
    assert cfg["postfx"]["effects"]["spectrum"] == global_fx
    assert om.effective_params(cfg.data, main)["postfx"]["effects"]["spectrum"]["on"] is True
    slider.setValue(71)
    assert om.effective_params(cfg.data, main)["postfx"]["effects"]["spectrum"]["level"] == 71
    # Independent side screen does NOT inherit main's override.
    host.output_studio.selected_id = side["id"]
    ctrl._reload_screen_params_ui()
    assert not box.isChecked() and slider.isHidden()
    qtbot.mouseClick(box, Qt.LeftButton, pos=QPoint(8, box.height() // 2))
    assert box.isChecked() and slider.isVisible()
    slider.setValue(24)
    # Toggling side off keeps main enabled and leaves global unchanged.
    qtbot.mouseClick(box, Qt.LeftButton, pos=QPoint(8, box.height() // 2))
    assert not box.isChecked() and slider.isHidden()
    assert om.effective_params(cfg.data, main)["postfx"]["effects"]["spectrum"]["on"] is True
    assert cfg["postfx"]["effects"]["spectrum"] == global_fx
    host.output_studio.selected_id = split["id"]
    ctrl._reload_screen_params_ui()
    assert not box.isChecked() and not box.isEnabled()
    host.output_studio.selected_id = main["id"]
    ctrl._reload_screen_params_ui()
    assert box.isChecked() and slider.value() == 71
    qtbot.mouseClick(box, Qt.LeftButton, pos=QPoint(8, box.height() // 2))
    ctrl._reload_screen_params_ui()
    assert not box.isChecked() and slider.isHidden()
    assert cfg["postfx"]["effects"]["spectrum"] == global_fx
    cfg.quiesce()
    saved = config_factory()
    restored = om.screen_by_id(om.active_config(saved), side["id"])
    restored_main = om.main_screen(om.active_config(saved))
    assert saved["postfx"]["effects"]["spectrum"] == global_fx
    assert om.effective_params(saved, restored)["postfx"]["effects"]["spectrum"]["on"] is False
    assert om.effective_params(saved, restored)["postfx"]["effects"]["spectrum"]["level"] == 24
    assert om.effective_params(saved, restored_main)["postfx"]["effects"]["spectrum"]["level"] == 71


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_bpm_speed_sync_is_per_screen_including_main(qtbot, config_factory, mode):
    from settings_output_controller import SettingsOutputController
    import output_model as om
    cfg = config_factory()
    plan = om.new_config("Demo")
    plan["mode"] = mode
    main = om.main_screen(plan)
    side = om._new_screen("Side", "independent", 640, 360, "#123456")
    plan["screens"].append(side)
    cfg["output"].update(configs=[plan], active_config=plan["id"], multi_enabled=True)
    global_before = bool(cfg["auto"].get("bpm_speed_sync", True))
    host = SettingsHost(cfg)
    host.output_studio = SimpleNamespace(selected_id=main["id"])
    host.engine.set_output_config = lambda plan: None
    ctrl = SettingsOutputController(host)
    for key in ("_params_target_screen", "_multi_ui_active", "engine_cfg", "store_screen_param"):
        setattr(host, key, getattr(ctrl, key))
    host.engine_cfg("auto", "bpm_speed_sync", not global_before)
    assert bool(om.effective_params(cfg.data, main)["auto"]["bpm_speed_sync"]) is (not global_before)
    assert bool(cfg["auto"].get("bpm_speed_sync", True)) is global_before
    # Side still inherits global, unaffected by main's override.
    assert bool(om.effective_params(cfg.data, side)["auto"]["bpm_speed_sync"]) is global_before
    host.output_studio.selected_id = side["id"]
    host.engine_cfg("auto", "bpm_speed_sync", not global_before)
    assert bool(om.effective_params(cfg.data, side)["auto"]["bpm_speed_sync"]) is (not global_before)
    assert bool(om.effective_params(cfg.data, main)["auto"]["bpm_speed_sync"]) is (not global_before)
    assert bool(cfg["auto"].get("bpm_speed_sync", True)) is global_before


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("width", [300, 410])
@pytest.mark.parametrize("appearance", ["dark", "light"])
def test_folded_and_open_sections_align_without_tallest_page_gap(settings_view, qapp, qtbot,
                                                               language, width, appearance):
    scroll, panel, cfg = settings_view
    set_lang(language)
    theme.apply(qapp, appearance)
    retranslate(panel)
    for section in panel._sections.values():
        section.retranslate()
    scroll.resize(width, 850)
    scroll.show()
    qtbot.waitUntil(lambda: panel.width() == scroll.viewport().width())
    behavior = panel._sections["演出行为"]
    effects = panel._sections["画面效果"]
    beat = panel._sections["段落演出"]
    tabs = panel._fx_tabs
    check_basic_tab(panel, qtbot)
    assert tabs.height() == pytest.approx(tabs.sizeHint().height(), abs=2)
    assert tabs.height() < tabs.widget(2).sizeHint().height()
    assert tabs.mapTo(panel, QPoint()).x() == effects.btn.mapTo(panel, QPoint()).x()
    assert tabs.width() == effects.btn.width()
    pages = [behavior.body.layout().itemAt(0).widget().layout().itemAt(0).widget(),
             tabs.widget(0), panel._section_tabs.currentWidget()]
    lefts = [page.layout().itemAtPosition(0, 0).widget().mapTo(panel, QPoint()).x() for page in pages]
    assert max(lefts) - min(lefts) <= 1
    header_text, icon_size = behavior.btn.text(), behavior.btn.iconSize()
    bounds = [(section.btn.mapTo(panel, QPoint()).x(), section.btn.width())
              for section in (behavior, effects, beat)]
    assert len(set(bounds)) == 1
    original_width = panel.width()
    for section in (behavior, effects, beat, beat, effects, behavior):
        scroll.ensureWidgetVisible(section.btn)
        qtbot.mouseClick(section.btn, Qt.LeftButton)
        qtbot.waitUntil(lambda: section.body.isVisible() == section.btn.isChecked())
        qapp.processEvents()
        assert panel.width() == original_width
        if not section.btn.isChecked():
            qtbot.waitUntil(lambda: section.height() == section.btn.height())
        assert all(current.btn.width() == behavior.btn.width() for current in (effects, beat))
    assert behavior.btn.text() == header_text and behavior.btn.iconSize() == icon_size
    assert not behavior.btn.icon().isNull()
    image = behavior.btn.icon().pixmap(icon_size).toImage()
    pixels = [image.pixelColor(x, y) for y in range(image.height()) for x in range(image.width())
              if image.pixelColor(x, y).alpha() > 128]
    expected = QColor(theme.V("text")).getRgb()[:3]
    # Partially transparent pixels round during premultiplied-alpha conversion.
    assert pixels and all(max(abs(a - b) for a, b in zip(pixel.getRgb()[:3], expected)) <= 2
                          for pixel in pixels)
    artifacts = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
    artifacts.mkdir(exist_ok=True)
    assert scroll.grab().save(str(artifacts / f"settings-{language}-{appearance}-{width}.png"))


def test_tabs_resize_on_page_and_advanced_content_changes(settings_view, qtbot):
    scroll, panel, _ = settings_view
    scroll.resize(410, 900)
    scroll.show()
    tabs = panel._fx_tabs
    check_basic_tab(panel, qtbot)
    basic_height = tabs.height()
    tabs.setCurrentIndex(1)
    qtbot.waitUntil(lambda: tabs.height() > basic_height + 30)
    color_height = tabs.height()
    scroll.ensureWidgetVisible(panel.btn_color_adv)
    qtbot.mouseClick(panel.btn_color_adv, Qt.LeftButton)
    qtbot.waitUntil(lambda: panel.color_adv.isVisible() and tabs.height() > color_height + 70)
    qtbot.mouseClick(panel.btn_color_adv, Qt.LeftButton)
    qtbot.waitUntil(lambda: tabs.height() == color_height)
    tabs.setCurrentIndex(2)
    qtbot.waitUntil(lambda: tabs.height() > color_height)
    tabs.setCurrentIndex(0)
    qtbot.waitUntil(lambda: tabs.height() == basic_height)


def test_fold_callback_never_saves_project_on_gui_and_last_state_reloads(settings_view,
                                                                     qtbot, monkeypatch):
    from state_store import StateStore
    scroll, panel, cfg = settings_view
    cfg.flush()
    observed, saved = [], threading.Event()
    original = cfg._store.save
    def write(snapshot):
        observed.append(threading.current_thread() is threading.main_thread())
        result = original(snapshot)
        saved.set()
        return result
    monkeypatch.setattr(cfg._store, "save", write)
    cfg._last_write_t = 0  # Exercise the first click outside the old coalescing interval.
    section = panel._sections["演出行为"]
    for _ in range(3):
        section.btn.click()
    assert not observed
    assert cfg.data["ui"]["sections"]["演出行为"] is False
    qtbot.waitUntil(lambda: saved.is_set() and not cfg._dirty, timeout=5000)
    assert observed == [False]
    assert StateStore(cfg._store.root.parent).load()["ui"]["sections"]["演出行为"] is False


def test_new_request_during_slow_write_is_not_lost(config_factory, qtbot, monkeypatch):
    cfg = config_factory()
    cfg.flush()
    entered, release = threading.Event(), threading.Event()
    states = []
    original = cfg._store.save
    def write(snapshot):
        states.append(snapshot["ui"]["sections"]["演出行为"])
        if len(states) == 1:
            entered.set()
            assert release.wait(4)
        return original(snapshot)
    monkeypatch.setattr(cfg._store, "save", write)
    cfg.data["ui"]["sections"] = {"演出行为": True}
    cfg.request_save()
    try:
        qtbot.waitUntil(entered.is_set, timeout=5000)
        cfg.data["ui"]["sections"]["演出行为"] = False
        cfg.request_save()
    finally:
        release.set()
    qtbot.waitUntil(lambda: states == [True, False] and not cfg._dirty, timeout=5000)


def test_close_flushes_deferred_state_and_failed_flush_keeps_retry(config_factory, monkeypatch):
    from state_store import StateStore
    cfg = config_factory()
    cfg.data["ui"]["sections"] = {"画面效果": False}
    cfg.request_save()
    def fail(snapshot):
        raise OSError("write failure fixture")
    with monkeypatch.context() as patch:
        patch.setattr(cfg._store, "save", fail)
        with pytest.raises(OSError, match="write failure fixture"):
            cfg.flush()
        assert cfg._dirty
    cfg.quiesce()
    assert cfg._pending_timer is None and not cfg._dirty
    assert StateStore(cfg._store.root.parent).load()["ui"]["sections"]["画面效果"] is False


@pytest.mark.parametrize("mode", ["multi", "single"])
def test_build_up_layer_scope_follows_selected_screen(settings_view, qtbot, mode):
    from PySide6.QtWidgets import QCheckBox, QLabel
    from ui_widgets import BuildUpLayersDialog
    from engine import Layer
    from build_up_fx import OPTIONS
    from unittest.mock import Mock
    scroll, panel, cfg = settings_view
    main = panel.main
    main.save_layers = Mock()
    main.engine.layers = layers = [Layer(n) for n in ("Main", "Side1", "Side2", "Side3")]
    layers[2].lock_motion = True
    screens = [
        dict(id="A", type="main", name="Stage A", layers=[layers[0].lid]),
        dict(id="B", type="independent", name="Stage B", layers=[l.lid for l in layers[1:]]),
        dict(id="C", type="split", name="Crop", source_id="B"),
        dict(id="D", type="copy", name="Mirror", source_id="A"),
        dict(id="E", type="independent", name="Empty", layers=[]),
    ]
    plan = dict(id="live", screens=screens, mode=mode)
    cfg.data["output"].update(multi_enabled=True, configs=[plan], active_config="live")
    main.output_studio = SimpleNamespace(selected_id="B")
    combo = panel.build_up_effect
    assert [combo.itemData(i) for i in range(combo.count())] == [code for code, _ in OPTIONS]
    assert panel._sections["段落演出"].isAncestorOf(combo)
    group = panel._section_tabs
    assert [group.tabText(i) for i in range(group.count())] == ["Build Up", "Drop"]
    assert group.currentIndex() == 1  # previous Drop section open
    assert group.widget(1).isAncestorOf(panel.chk_beat_alt)
    before = panel.chk_beat_alt.isChecked()
    group.setCurrentIndex(0)
    assert group.currentWidget().isAncestorOf(combo)
    assert panel.chk_beat_alt.isChecked() == before
    assert panel.build_up_switch.isChecked()
    assert combo.currentData() == "energy"
    assert panel.build_up_random.isHidden()
    for value in ("flash", "random", "pulse"):
        assert panel.build_up_layers.isEnabled()
        combo.setCurrentIndex(combo.findData(value))
        assert cfg.data["build_up_effect"] == value

    panel.build_up_switch.click()
    assert cfg.data["build_up_effect"] == "off" and not combo.isEnabled()
    panel.build_up_switch.click()
    assert cfg.data["build_up_effect"] == "pulse" and combo.isEnabled()

    def open_for(sid, names):
        main.output_studio.selected_id = sid
        panel.build_up_layers.click()
        box = next(d for d in panel.findChildren(BuildUpLayersDialog) if d.isVisible())
        checks = box.findChildren(QCheckBox)
        assert len(checks) == len(names)
        assert all(n in c.text() for n, c in zip(names, checks))
        return box, checks

    box, checks = open_for("B", ["Side1", "Side2", "Side3"])
    assert "Stage B" in box.windowTitle()
    assert not checks[1].isEnabled() and checks[1].toolTip()
    checks[2].click()
    main.save_layers.assert_called_once_with(refresh_playing=False)
    assert [l.build_up_enabled for l in layers] == [None, None, None, True]
    box.accept()
    for sid in ("A", "D", "removed"):
        box, _ = open_for(sid, ["Main"])
        box.accept()
    box, checks = open_for("C", ["Side1", "Side2", "Side3"])
    assert checks[2].isChecked()
    assert any("Stage B" in label.text() for label in box.findChildren(QLabel))
    box.accept()
    layers[1].is_kv = layers[1].build_up_enabled = True
    for sid in ("B", "C"):
        box, _ = open_for(sid, ["Side2", "Side3"])
        box.accept()
    layers[1].is_kv = False
    box, _ = open_for("E", [])
    box.accept()
    cfg.data["output"]["multi_enabled"] = False
    screens[0].pop("layers")
    box, _ = open_for("B", ["Main"])
    box.accept()
    layers[0].is_kv = True
    box, _ = open_for("B", [])
    box.accept()


def test_random_picker_and_hover_do_not_change_live_effect(settings_view, qtbot):
    from PySide6.QtCore import QEvent, QCoreApplication
    from build_up_picker import BuildUpPicker
    from state_store import StateStore
    scroll, panel, cfg = settings_view
    combo = panel.build_up_effect
    combo.setCurrentIndex(combo.findData("pulse"))
    assert panel.build_up_random.isHidden()
    combo.setCurrentIndex(combo.findData("random"))
    assert not panel.build_up_random.isHidden()
    panel.build_up_random.click()
    dialog = panel.findChild(BuildUpPicker)
    assert dialog.isVisible()
    defaults = ["energy", "pulse", "shake", "prism", "tear", "flash"]
    assert [k for k, c in dialog.checks.items() if c.isChecked()] == defaults
    assert "6/11" in panel.build_up_random.text()
    hover = dialog.hover
    check = dialog.checks["pulse"]
    QCoreApplication.sendEvent(check, QEvent(QEvent.Enter))
    qtbot.waitUntil(lambda: hover.timer.isActive(), timeout=2000)
    assert hover.card.isVisible() and hover.pic.pixmap().width() == 320
    first = hover.pic.pixmap().cacheKey()
    qtbot.waitUntil(lambda: hover.pic.pixmap().cacheKey() != first)
    QCoreApplication.sendEvent(check, QEvent(QEvent.Leave))
    assert not hover.card.isVisible() and not hover.timer.isActive()
    hover.start("flash", dialog.checks["flash"])
    qtbot.waitUntil(lambda: hover.card.isVisible())
    assert not hover.timer.isActive()
    dialog.clear()
    assert not dialog.save_button.isEnabled()
    assert not cfg.data.get("build_up_random")
    check.click()
    dialog.save_button.click()
    assert not hover.card.isVisible()
    assert cfg.data["build_up_random"] == ["pulse"]
    assert "1/11" in panel.build_up_random.text()
    assert combo.currentData() == "random"
    cfg.flush()
    assert StateStore(cfg._store.root.parent).load()["build_up_random"] == ["pulse"]
    panel.build_up_random.click()
    dialog = next(d for d in panel.findChildren(BuildUpPicker) if d.isVisible())
    assert [k for k, c in dialog.checks.items() if c.isChecked()] == ["pulse"]
    dialog.defaults()
    assert [k for k, c in dialog.checks.items() if c.isChecked()] == defaults
    dialog.reject()
    assert cfg.data["build_up_random"] == ["pulse"]


def test_build_up_combo_hovers_without_selecting(settings_view, qtbot):
    from PySide6.QtCore import QPointF, QEvent, QCoreApplication
    from PySide6.QtGui import QMouseEvent
    scroll, panel, cfg = settings_view
    scroll.show()
    combo = panel.build_up_effect
    before = combo.currentData()
    combo.showPopup()
    view = combo.view()
    qtbot.waitUntil(view.isVisible)
    index = combo.model().index(combo.findData("pulse"), 0)
    pos = view.visualRect(index).center()
    move = QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                       Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    QCoreApplication.sendEvent(view.viewport(), move)
    hover = panel.build_up_hover
    qtbot.waitUntil(hover.timer.isActive, timeout=2000)
    assert hover.current == "pulse" and combo.currentData() == before
    combo.hidePopup()
    assert not hover.timer.isActive() and not hover.card.isVisible()


@pytest.mark.parametrize("saved,enabled,effect", [
    ({}, True, "energy"),
    ({"build_up_effect": "random"}, True, "random"),
    ({"build_up_effect": "off"}, False, "energy"),
    ({"build_up_effect": "off", "build_up_last_effect": "tile"}, False, "tile"),
])
def test_build_up_initial_state_and_saved_choices(qtbot, config_factory, saved, enabled, effect):
    from config import DEFAULTS
    assert DEFAULTS["build_up_effect"] == DEFAULTS["build_up_last_effect"] == "energy"
    cfg = config_factory()
    for key in ("build_up_effect", "build_up_last_effect"):
        cfg.data.pop(key, None)
    cfg.data.update(saved)
    panel = SettingsPanel(SettingsHost(cfg))
    qtbot.addWidget(panel)
    assert panel.build_up_switch.isChecked() == enabled
    assert panel.build_up_effect.currentData() == effect
    if not enabled:
        panel.build_up_switch.click()
        assert cfg.data["build_up_effect"] == effect


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_section_tabs_follow_drop_source_without_cross_screen_writes(qtbot, config_factory, mode):
    from settings_output_controller import SettingsOutputController
    from ui_main import MainWindow
    import output_model as om
    cfg = config_factory()
    plan = om.new_config("Live")
    plan["mode"] = mode
    main = om.main_screen(plan)
    side = om._new_screen("Side", "independent", 640, 360, "#123456")
    crop = om._new_screen("Crop", "split", 320, 180, "#123456", side["id"])
    copy = om._new_screen("Copy", "copy", 640, 360, "#123456", side["id"])
    plan["screens"].extend([side, crop, copy])
    main["layers"], side["layers"] = ["A"], ["B"]
    cfg["output"].update(configs=[plan], active_config=plan["id"], multi_enabled=True)
    cfg["beat"].update(enabled=False, interval_beats=1)
    host = SettingsHost(cfg)
    host.output_studio = SimpleNamespace(selected_id=main["id"])
    host.engine.set_output_config = lambda plan: None
    host.engine.layers = [SimpleNamespace(lid=lid, role="fg", auto_mode=True) for lid in ("A", "B")]
    ctrl = SettingsOutputController(host)
    for key in ("_params_target_screen", "_multi_ui_active", "engine_cfg", "beat_cfg", "store_screen_param"):
        setattr(host, key, getattr(ctrl, key))
    host._sync_multi_right = ctrl._reload_screen_params_ui
    panel = host.settings = SettingsPanel(host)
    qtbot.addWidget(panel)
    panel.show()
    def select(sc):
        host.output_studio.selected_id = sc["id"]
        ctrl._reload_screen_params_ui()
        panel._section_tabs.setCurrentIndex(1)
    select(side)
    panel.chk_beat_alt.click()
    panel.beat_interval.setCurrentIndex(4)
    assert side["params"]["beat"]["enabled"]
    assert side["params"]["beat"]["interval_beats"] == 4
    assert not cfg["beat"]["enabled"]
    for screen in (crop, copy):
        select(screen)
        assert not panel.chk_beat_alt.isEnabled() and panel.chk_beat_alt.isChecked()
        assert panel.beat_interval.currentIndex() == 4 and not panel.beat_interval.isEnabled()
        assert "Side" in panel.lbl_beat_scope.text()
        MainWindow.toggle_beat_mode(host)
        MainWindow.toggle_order_mode(host)
        ctrl.beat_cfg("enabled", False)
        assert not screen.get("params", {}).get("beat")
        assert panel.chk_beat_alt.isChecked() and not cfg["beat"]["enabled"]
        assert panel.build_up_switch.isEnabled()
    select(main)
    assert panel.chk_beat_alt.isEnabled() and not panel.chk_beat_alt.isChecked()
    assert panel.beat_interval.currentIndex() == 2
    select(side)
    assert panel.chk_beat_alt.isEnabled() and panel.beat_interval.isEnabled()
    assert panel.beat_interval.currentIndex() == 4
    cfg["output"]["multi_enabled"] = False
    ctrl._reload_screen_params_ui()
    assert not panel.chk_beat_alt.isChecked() and panel.beat_interval.currentIndex() == 2


def test_build_up_strength_is_global_and_persisted(settings_view, qtbot, monkeypatch):
    import cpu_build_up
    from build_up_picker import BuildUpPicker
    from state_store import StateStore
    scroll, panel, cfg = settings_view
    combo = panel.build_up_strength
    assert panel._section_tabs.widget(0).isAncestorOf(combo)
    assert combo.currentData() == "standard"
    before = cfg.data.get("build_up_effect")
    combo.setCurrentIndex(combo.findData("strong"))
    assert cfg.data.get("build_up_effect") == before
    panel.build_up_switch.click()
    assert not combo.isEnabled()
    panel.build_up_switch.click()
    assert combo.isEnabled() and combo.currentData() == "strong"
    cfg.flush()
    assert StateStore(cfg._store.root.parent).load()["build_up_strength"] == "strong"
    plans = []
    def capture(image, plan):
        plans.append(plan)
        return image
    monkeypatch.setattr(cpu_build_up, "filtered", capture)
    panel.build_up_effect.setCurrentIndex(panel.build_up_effect.findData("random"))
    panel.build_up_random.click()
    picker = panel.findChild(BuildUpPicker)
    hover = picker.hover
    hover.start("flash", picker.checks["flash"])
    qtbot.waitUntil(lambda: bool(plans))
    assert plans[-1][2] > .55
    assert not hover.timer.isActive()
    picker.reject()
    combo.setCurrentIndex(combo.findData("soft"))
    assert cfg.data["build_up_strength"] == "soft"
    assert panel.build_up_hover.cfg is cfg
    assert cfg.data["build_up_effect"] == "random"
