"""Output routing must not recreate full-screen windows during normal refresh."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QMenu, QWidget

from output_window import OutputWindow
from settings_output_controller import SettingsOutputController
from ui_main import MainWindow
from ui_widgets import OutputPanel, _FloatingLibraryWindow


pytestmark = pytest.mark.gui


class PanelHost(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def _multi_ui_active(self):
        return bool(self.cfg['output'].get('multi_enabled'))

    def __getattr__(self, name):
        if name.startswith(('set_', 'show_', 'reset_', '_on_')):
            return lambda *args: None
        raise AttributeError(name)


def test_fullscreen_refresh_does_not_recreate_or_reactivate_window(qtbot, config_factory, monkeypatch):
    import output_model
    import settings_output_controller
    cfg = config_factory()
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    plan = dict(mode='multi', screens=[dict(id='side', type='independent', display=0)])
    monkeypatch.setattr(output_model, 'active_config', lambda data: plan)
    calls = []

    class Window(OutputWindow):
        def show_fullscreen_on(self, screen):
            calls.append(screen)
            super().show_fullscreen_on(screen)

    monkeypatch.setattr(settings_output_controller, 'OutputWindow', Window)
    primary = QWidget()
    qtbot.addWidget(primary)
    host = SimpleNamespace(cfg=cfg, engine=SimpleNamespace(gpu_native_display=lambda: False,
        render_process_active=lambda: False, set_display_routes=lambda ids: None),
        out_win=primary, out_wins={}, _out_win_state={}, _sync_frame_consumers=lambda: None)
    ctrl = SettingsOutputController(host)
    try:
        for _ in range(30):
            ctrl._ensure_multi_output_windows()
        assert len(calls) == 1
        assert host.out_wins['side'].is_output_fullscreen()
    finally:
        ctrl._hide_extra_output_windows()


def test_physical_fullscreen_output_does_not_start_left_button_drag(qtbot, config_factory, monkeypatch):
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    window = OutputWindow(config_factory())
    qtbot.addWidget(window)
    window.show_windowed()
    window.show_fullscreen_on(QGuiApplication.primaryScreen())
    geometry = list(window._win_geom)
    qtbot.mousePress(window, Qt.LeftButton)
    assert window._drag_pos is None
    qtbot.mouseRelease(window, Qt.LeftButton)
    assert window.close()
    assert window.cfg['output']['geometry'] == geometry
    assert not window.isVisible()


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_multi_screen_picker_has_only_closed_and_monitor_destinations(qtbot, config_factory, mode):
    host = PanelHost(config_factory())
    qtbot.addWidget(host)
    host.cfg['output']['multi_enabled'] = True
    panel = OutputPanel(host)
    qtbot.addWidget(panel)
    panel.set_mode(mode)
    values = [panel.screen_combo.itemData(i) for i in range(panel.screen_combo.count())]
    assert values == [-2] + list(range(len(QGuiApplication.screens())))
    panel.set_screen(dict(id='main', type='main', display=0), mode=mode)
    assert panel.screen_combo.currentData() == 0
    from i18n import lang, set_lang
    original_language = lang()
    try:
        for language in ('en', 'zh'):
            set_lang(language)
            panel.retranslate()
            assert panel.screen_combo.currentData() == 0
            assert -1 not in [panel.screen_combo.itemData(i)
                              for i in range(panel.screen_combo.count())]
    finally:
        set_lang(original_language)
    panel.set_screen(dict(id='main', type='main', display=-1), mode=mode)
    assert panel.screen_combo.currentData() == -2
    assert panel.btn_show_out.isHidden()


def test_stage_mode_restores_all_output_controls_on_cold_start(qtbot, config_factory):
    host = PanelHost(config_factory())
    qtbot.addWidget(host)
    panel = OutputPanel(host)
    qtbot.addWidget(panel)
    panel.set_mode('stage')
    for control in (panel.resolution, panel.btn_show_out, panel.chk_aspect,
                    panel.chk_border, panel.chk_top, panel.btn_reset_win):
        assert not control.isHidden()
    assert -1 in [panel.screen_combo.itemData(i) for i in range(panel.screen_combo.count())]


def test_floating_library_is_owned_regular_window_and_survives_other_windows(qtbot):
    main = QWidget()
    main._save_library_float = lambda visible: None
    main._restore_library_from_float = lambda: None
    qtbot.addWidget(main)
    library = _FloatingLibraryWindow(main)
    qtbot.addWidget(library)
    assert library.windowType() == Qt.Window
    assert library.parentWidget() is main
    main.show()
    library.show()
    popup = QWidget(main, Qt.ToolTip)
    qtbot.addWidget(popup)
    popup.show()
    qtbot.wait(30)
    assert library.isVisible()
    popup.close()
    assert library.isVisible()
    for popup in (QDialog(main), QMenu(library)):
        qtbot.addWidget(popup)
        popup.setWindowModality(Qt.ApplicationModal if isinstance(popup, QDialog)
                                else Qt.NonModal)
        popup.show()
        qtbot.wait(30)
        assert library.isVisible()
        popup.close()
        assert library.isVisible()


def test_shutdown_closes_every_output_window_once_and_stops_dispatch(qtbot):
    from PySide6.QtCore import QTimer
    closed = []
    class Window(QWidget):
        def closeEvent(self, event):
            closed.append(self)
            super().closeEvent(event)
    windows = [Window() for _ in range(3)]
    for window in windows:
        window.show()
    timer = QTimer()
    timer.start(40)
    host = SimpleNamespace(out_win=windows[0], out_wins=dict(main=windows[0], a=windows[1], b=windows[2]),
        _display_timer=timer, _log_ui_error=lambda *args: pytest.fail(str(args)))
    MainWindow._close_output_windows(host)
    assert len(closed) == 3 and len({id(w) for w in closed}) == 3
    assert all(not w.isVisible() for w in windows)
    assert not timer.isActive() and not host.out_wins and host.out_win is None
