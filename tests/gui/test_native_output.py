"""Native display focus and Qt/GPU output ownership regressions."""
import sys
import time
from types import SimpleNamespace

import glfw
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from gpu_stage_mgl import SceneStage
from settings_output_controller import SettingsOutputController


pytestmark = pytest.mark.gui


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows native output')
def test_native_output_keeps_monitor_mode_and_picture_when_operator_takes_focus():
    stage = SceneStage()
    operator = None
    try:
        assert stage.ensure(640, 360, native=True, monitor=0), stage.last_error
        monitor = glfw.get_monitors()[0]
        size = glfw.get_video_mode(monitor).size
        assert not glfw.get_window_monitor(stage._window)
        assert glfw.get_framebuffer_size(stage._window) == (size.width, size.height)
        assert glfw.get_window_pos(stage._window) == glfw.get_monitor_pos(monitor)
        img = QImage(64, 36, QImage.Format_RGB32)
        img.fill(0xff6080a0)
        scene = dict(w=64, h=36, display=True, layers=[dict(img=img, slot='input')])
        stage.compose(scene, readback=False)
        glfw.window_hint(glfw.DECORATED, glfw.TRUE)
        glfw.window_hint(glfw.FOCUSED, glfw.TRUE)
        operator = glfw.create_window(160, 90, 'AutoVJ operator focus test', None, None)
        assert operator
        glfw.focus_window(operator)
        deadline = time.monotonic() + 1.0
        while not glfw.get_window_attrib(operator, glfw.FOCUSED) and time.monotonic() < deadline:
            glfw.poll_events()
            time.sleep(.01)
        assert glfw.get_window_attrib(operator, glfw.FOCUSED)
        for _ in range(3):
            glfw.poll_events()
            frame = stage.compose(scene)
            assert frame is not None, stage.last_error
            assert frame.pixelColor(32, 18).getRgb() == (96, 128, 160, 255)
            assert not glfw.get_window_attrib(stage._window, glfw.ICONIFIED)
            assert glfw.get_framebuffer_size(stage._window) == (size.width, size.height)
    finally:
        if operator:
            glfw.destroy_window(operator)
        stage.close()


def test_independent_native_screen_has_no_duplicate_qt_window_and_cpu_fallback_restores_it(qtbot, monkeypatch):
    import output_model
    import settings_output_controller
    plan = dict(mode='multi', screens=[
        dict(id='main', type='main', display=-2),
        dict(id='side', type='independent', display=0),
    ])
    monkeypatch.setattr(output_model, 'active_config', lambda cfg: plan)
    created, shown = [], []

    class Window(QWidget):
        def __init__(self, cfg):
            super().__init__()
            qtbot.addWidget(self)
            created.append(self)

        def show_fullscreen_on(self, screen):
            self.show()  # exercise ownership without changing this test's monitor mode

    monkeypatch.setattr(settings_output_controller, 'OutputWindow', Window)
    engine = SimpleNamespace(render_process_active=lambda: True,
                             gpu_native_display=lambda: False,
                             set_display_routes=lambda ids: shown.append(ids))
    main = QWidget()
    qtbot.addWidget(main)
    host = SimpleNamespace(cfg=SimpleNamespace(data={}), engine=engine, out_win=main,
                           out_wins={}, _out_win_state={}, _sync_frame_consumers=lambda: None)
    controller = SettingsOutputController(host)
    controller._ensure_multi_output_windows()
    assert not created and not host.out_wins
    assert shown[-1] == set()
    engine.render_process_active = lambda: False
    controller._ensure_multi_output_windows()
    assert len(created) == 1 and host.out_wins['side'].isVisible()
    assert shown[-1] == {'side'}
    engine.render_process_active = lambda: True
    controller._ensure_multi_output_windows()
    assert not created[0].isVisible() and not host.out_wins
    assert shown[-1] == set()
