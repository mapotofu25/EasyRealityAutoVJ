"""Output routing must not recreate full-screen windows during normal refresh."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage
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


def test_gpu_display_follows_gpu_acceleration_toggle(qtbot, config_factory):
    from PySide6.QtGui import QImage
    cfg = config_factory()
    cfg['output']['gpu_display'] = False
    cfg['perf']['gpu_decode'] = False
    window = OutputWindow(cfg)
    qtbot.addWidget(window)
    window._gl_view = object()
    window._img = QImage(640, 360, QImage.Format_RGB32)
    window.resize(1920, 1080)
    assert window._want_gpu() is False
    cfg['perf']['gpu_decode'] = True
    assert window._want_gpu() is True


def test_hidden_fullscreen_output_stays_hidden_when_always_top_changes(
        qtbot, config_factory, monkeypatch):
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    cfg = config_factory()
    cfg['output']['always_top'] = True
    window = OutputWindow(cfg)
    qtbot.addWidget(window)
    window.show_fullscreen_on(QGuiApplication.primaryScreen())
    window.hide()
    assert window._borderless_full
    assert not window.isVisible()
    window.set_always_top(False)
    assert not window.isVisible()
    window.set_always_top(True)
    assert not window.isVisible()


def test_fullscreen_output_stays_visible_when_dialog_toggles_always_top(
        qtbot, config_factory, monkeypatch):
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    cfg = config_factory()
    cfg['output']['always_top'] = True
    window = OutputWindow(cfg)
    qtbot.addWidget(window)
    window.show_fullscreen_on(QGuiApplication.primaryScreen())
    assert window.isVisible() and window.is_output_fullscreen()
    window.set_always_top(False)
    assert window.isVisible() and window.is_output_fullscreen()
    window.set_always_top(True)
    assert window.isVisible() and window.is_output_fullscreen()
    assert not (window.windowFlags() & Qt.WindowStaysOnTopHint)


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




def _split_plan(screens=None):
    return dict(mode='multi', screens=screens if screens is not None else [
        dict(id='scr_main', type='main', display=-2),
        dict(id='scr_dj', type='independent', display=-2),
        dict(id='scr_logo', type='split', source_id='scr_main', display=0,
             width=359, height=124, uv=[0.3562, 0.0, 0.6364, 0.1716]),
    ])


def _output_host(cfg, routes, out_win=None, native=False, render_active=False,
                 out_wins=None):
    return SimpleNamespace(
        cfg=cfg,
        engine=SimpleNamespace(gpu_native_display=lambda: native,
                               render_process_active=lambda: render_active,
                               set_single_out_full=lambda on: None,
                               set_display_routes=lambda ids: routes.append(set(ids))),
        out_win=out_win if out_win is not None else OutputWindow(cfg),
        out_wins={} if out_wins is None else out_wins,
        _out_win_state={},
        _sync_frame_consumers=lambda: None)


def test_split_output_window_uses_the_same_fullscreen_branch_as_other_screens(
        qtbot, config_factory, monkeypatch):
    """切分屏绑定显示器后必须与主屏/独立屏走**同一条**全屏创建分支。

    ★ 2026-12-01（用户现场）：切分屏没有原生 GLFW 窗，只能由这条 Qt 窗路径
    创建；它铺在该显示器上、**不置顶、不抢前台**，否则主程序会被压在下面且
    切不回前台（用户只能到任务栏把 logo 窗关掉）。
    """
    import output_model
    import settings_output_controller

    cfg = config_factory()
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    plan = _split_plan()
    monkeypatch.setattr(output_model, 'active_config', lambda data: plan)
    calls = []

    class Window(OutputWindow):
        def show_fullscreen_on(self, screen, topmost=None):
            calls.append(('full', screen, topmost))
            super().show_fullscreen_on(screen, topmost)

    monkeypatch.setattr(settings_output_controller, 'OutputWindow', Window)
    routes = []
    host = _output_host(cfg, routes)
    ctrl = SettingsOutputController(host)
    try:
        ctrl._ensure_multi_output_windows()
        logo = host.out_wins['scr_logo']
        assert logo._sid_type == 'split'
        # 与另外两块屏同一条创建分支（全屏铺满目标显示器）
        assert logo.isVisible() and logo.is_output_fullscreen()
        assert [c[0] for c in calls] == ['full']
        assert calls[0][2] is False, '切分屏必须不置顶'
        assert logo.screen() is calls[0][1]
        # 非置顶 + 不接收焦点/不抢前台
        assert not (logo.windowFlags() & Qt.WindowStaysOnTopHint)
        assert logo.windowFlags() & Qt.WindowDoesNotAcceptFocus
        assert logo.testAttribute(Qt.WA_ShowWithoutActivating)
        # 全屏铺满目标显示器（帧内容才是 359x124 的裁剪，窗口尺寸跟随显示器）
        assert logo.geometry() == calls[0][1].geometry()
        assert routes[-1] == {'scr_logo'}
        # 状态没变 ⇒ 不重复 show（避免每次 tick 抢前台/重排几何）
        for _ in range(5):
            ctrl._ensure_multi_output_windows()
        assert len(calls) == 1
    finally:
        ctrl._hide_extra_output_windows()


def test_main_and_independent_output_windows_keep_default_call_signature(
        qtbot, config_factory, monkeypatch):
    """main / independent 的 Qt 输出窗仍按原签名调用（topmost 参数不传）。

    证明本次改动没有触及另外两类屏的输出行为：只有 split 传 topmost=False。
    """
    import output_model
    import settings_output_controller

    cfg = config_factory()
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    plan = _split_plan([
        dict(id='scr_main', type='main', display=0),
        dict(id='scr_dj', type='independent', display=1),
        dict(id='scr_logo', type='split', source_id='scr_main', display=2,
             width=359, height=124, uv=[0.3562, 0.0, 0.6364, 0.1716]),
    ])
    monkeypatch.setattr(output_model, 'active_config', lambda data: plan)
    screen = QGuiApplication.primaryScreen()
    calls = []

    class Window(OutputWindow):
        def show_fullscreen_on(self, screen, topmost=None):
            calls.append((self._sid_type, topmost))
            super().show_fullscreen_on(screen, topmost)

    monkeypatch.setattr(settings_output_controller, 'OutputWindow', Window)
    routes = []
    main_window = Window(cfg)
    main_window._sid_type = 'main'
    qtbot.addWidget(main_window)
    host = _output_host(cfg, routes, out_win=main_window)
    # ensure 内部用 QGuiApplication.screens()；用同一块真实屏重复三次模拟三台显示器
    monkeypatch.setattr(settings_output_controller, 'QGuiApplication',
                        SimpleNamespace(screens=lambda: [screen, screen, screen]))
    ctrl = SettingsOutputController(host)
    try:
        ctrl._ensure_multi_output_windows()
        kinds = dict(calls)
        assert set(kinds) == {'main', 'independent', 'split'}
        assert kinds['main'] is None, 'main 必须沿用原调用（不传 topmost）'
        assert kinds['independent'] is None, 'independent 必须沿用原调用（不传 topmost）'
        assert kinds['split'] is False
        assert host.out_wins['scr_dj'].is_output_fullscreen()
        assert host.out_wins['scr_logo'].is_output_fullscreen()
        assert main_window.is_output_fullscreen()
        assert not (host.out_wins['scr_logo'].windowFlags() & Qt.WindowStaysOnTopHint)
    finally:
        ctrl._hide_extra_output_windows()


def test_single_main_output_stays_on_cpu_view_at_1to1(qtbot, config_factory, monkeypatch):
    import output_model
    import settings_output_controller
    cfg = config_factory()
    cfg['perf']['gpu_decode'] = True
    cfg['output']['gpu_display'] = True
    plan = _split_plan([dict(id='scr_main', type='main', display=0)])
    monkeypatch.setattr(output_model, 'active_config', lambda data: plan)
    main_window = OutputWindow(cfg)
    qtbot.addWidget(main_window)
    host = _output_host(cfg, [], out_win=main_window)
    ctrl = SettingsOutputController(host)
    try:
        ctrl._ensure_multi_output_windows()
        assert main_window._force_gl is False
        main_window._img = QImage(1920, 1080, QImage.Format_ARGB32_Premultiplied)
        main_window.resize(1920, 1080)
        assert main_window._want_gpu() is False
    finally:
        ctrl._hide_extra_output_windows()


def test_primary_fullscreen_ignores_always_top(qtbot, config_factory, monkeypatch):
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    cfg = config_factory()
    cfg['output']['always_top'] = True
    cfg['output']['borderless'] = True
    cfg['output']['screen'] = 0
    window = OutputWindow(cfg)
    qtbot.addWidget(window)
    window.show_fullscreen_on(QGuiApplication.primaryScreen())
    assert window.isVisible() and window.is_output_fullscreen()
    assert not (window.windowFlags() & Qt.WindowStaysOnTopHint)
    assert not window.testAttribute(Qt.WA_QuitOnClose)
    window.close()


def test_alt_f4_and_close_hide_fullscreen_output_without_closing_main(
        qtbot, config_factory, monkeypatch):
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    cfg = config_factory()
    cfg['output']['always_top'] = True
    cfg['output']['borderless'] = True
    cfg['output']['screen'] = 0
    main = QWidget()
    qtbot.addWidget(main)
    main.show()
    window = OutputWindow(cfg)
    qtbot.addWidget(window)
    primary = QGuiApplication.primaryScreen()

    window.show_fullscreen_on(primary)
    qtbot.keyClick(window, Qt.Key_Escape)
    assert window.isVisible(), 'Esc 不能误触关闭输出窗'

    qtbot.keyClick(window, Qt.Key_F4, Qt.AltModifier)
    assert not window.isVisible()
    assert main.isVisible()

    window.show_fullscreen_on(primary)
    assert window.close()
    assert not window.isVisible()
    assert main.isVisible()


def test_windowed_always_top_survives_primary_fullscreen_roundtrip(
        qtbot, config_factory, monkeypatch):
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    cfg = config_factory()
    cfg['output']['always_top'] = True
    window = OutputWindow(cfg)
    qtbot.addWidget(window)
    window.show_windowed()
    assert window.isVisible()
    assert window.windowFlags() & Qt.WindowStaysOnTopHint

    window.show_fullscreen_on(QGuiApplication.primaryScreen())
    assert not (window.windowFlags() & Qt.WindowStaysOnTopHint)

    window.show_windowed()
    assert window.isVisible()
    assert window.windowFlags() & Qt.WindowStaysOnTopHint
    window.set_always_top(False)
    assert not (window.windowFlags() & Qt.WindowStaysOnTopHint)
    window.set_always_top(True)
    assert window.windowFlags() & Qt.WindowStaysOnTopHint
    window.close()


def test_closed_multi_output_window_stays_hidden_across_display_ticks(
        qtbot, config_factory, monkeypatch):
    import output_model
    import settings_output_controller

    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    cfg = config_factory()
    cfg['output']['always_top'] = True
    plan = dict(mode='multi', screens=[dict(id='side', type='independent', display=0)])
    monkeypatch.setattr(output_model, 'active_config', lambda data: plan)
    calls = []

    class Window(OutputWindow):
        def show_fullscreen_on(self, screen, topmost=None):
            calls.append((screen, topmost))
            super().show_fullscreen_on(screen, topmost)

    monkeypatch.setattr(settings_output_controller, 'OutputWindow', Window)
    host = _output_host(cfg, [])
    ctrl = SettingsOutputController(host)
    try:
        ctrl._ensure_multi_output_windows()
        win = host.out_wins['side']
        assert win.isVisible() and len(calls) == 1
        assert not (win.windowFlags() & Qt.WindowStaysOnTopHint)
        qtbot.keyClick(win, Qt.Key_F4, Qt.AltModifier)
        assert not win.isVisible()
        for _ in range(5):
            ctrl._on_display_windows_tick()
        assert not win.isVisible()
        assert len(calls) == 1
    finally:
        ctrl._hide_extra_output_windows()


def test_apply_output_screen_keeps_split_window_when_main_is_native(qtbot, config_factory,
                                                                   monkeypatch):
    """主屏走原生 GLFW 窗时，切分屏的输出窗仍要能打开（以前被一起藏掉）。"""
    import output_model
    import settings_output_controller

    cfg = config_factory()
    monkeypatch.setenv('AUTOVJ_FORCE_CPU_VIEW', '1')
    plan = _split_plan([
        dict(id='scr_main', type='main', display=-2),
        dict(id='scr_dj', type='independent', display=-2),
        dict(id='scr_logo', type='split', source_id='scr_main', display=0,
             width=359, height=124, uv=[0.3562, 0.0, 0.6364, 0.1716]),
    ])
    monkeypatch.setattr(output_model, 'active_config', lambda data: plan)
    routes = []
    main_window = QWidget()
    main_window._sid_type = 'main'
    qtbot.addWidget(main_window)
    main_window.show()
    host = _output_host(cfg, routes, out_win=main_window, native=True, render_active=True)
    ctrl = SettingsOutputController(host)
    # MainWindow 在这两处是转调给控制器自身的（见 ui_main 的 _ensure... / _hide... 包装），
    # 测试替身需要补上同样的转调，否则 apply_output_screen 的兜底分支会 AttributeError。
    host._ensure_multi_output_windows = ctrl._ensure_multi_output_windows
    host._hide_extra_output_windows = ctrl._hide_extra_output_windows
    try:
        ctrl.apply_output_screen()
        assert not main_window.isVisible()
        logo = host.out_wins['scr_logo']
        assert logo.isVisible() and logo.is_output_fullscreen()
        assert not (logo.windowFlags() & Qt.WindowStaysOnTopHint)
        assert routes and routes[-1] == {'scr_logo'}
    finally:
        ctrl._hide_extra_output_windows()
