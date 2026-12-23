"""在独立 Qt 进程中模拟常用 Windows 缩放，覆盖负坐标屏幕与紧凑布局。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run():
    from PySide6.QtCore import Qt, QRect
    from PySide6.QtTest import QTest
    from ercue.main import build_app, build_window
    from ercue.ui.display import bounded_frame, initial_size
    app = build_app([])
    assert app.applicationVersion() == "1.6"
    for area in [QRect(-1280, 32, 1280, 680), QRect(1920, -100, 960, 500)]:
        assert area.size().expandedTo(initial_size(area)) == area.size()
        assert area.contains(bounded_frame(QRect(-2300, -380, 1650, 990), area))
        inside = QRect(area.x()+10, area.y()+10, 700, 420)
        assert bounded_frame(inside, area) == inside
    w = build_window()
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w._interactive = False
    try:
        w.show()
        QTest.qWait(200)
        area = w.screen().availableGeometry()
        print("DPR", w.devicePixelRatioF(), "desktop", area.getRect(), "window", w.frameGeometry().getRect())
        if app.platformName() == "windows":
            assert area.contains(w.frameGeometry())
        for width, height in [(1240, 800), (936, 480), (800, 420), (1240, 800)]:
            from PySide6.QtCore import QSize
            w._adapt_controls(QSize(width, height))
            w.resize(width, height)
            QTest.qWait(100)
            assert w.width() <= width and w.height() <= height
            assert not w.track_panel.btn_import.visibleRegion().isEmpty()
            assert w.guide_action.isVisible() and w.tabs._secs[0].header.isVisible()
            assert w.txt.isHidden() and w.log_button.isVisible()
            w.tabs._secs[0].header.click()
            assert w.pkg_panel.isVisible()
            w.tabs._secs[0].header.click()
            assert w.inspector.isVisible() == (width < 1120)
            if w.inspector.isVisible():
                w.inspector.click()
                assert w.props_stack.isVisible() and not w.preview_area.isVisible()
                w.inspector.click()
                assert w.preview_area.isVisible()
            else:
                assert w.props_stack.isVisible() and w.preview_area.isVisible()
    finally:
        w.close()


if __name__ == "__main__":
    if "--child" in sys.argv:
        run()
    else:
        for factor in ("1", "1.25", "1.5", "1.75", "2"):
            root = tempfile.mkdtemp(prefix="ercue_display_")
            env = dict(os.environ, LOCALAPPDATA=root, ERCUE_NO_AUTOSAVE="1",
                       QT_QPA_PLATFORM="windows" if os.name == "nt" else "offscreen",
                       QT_SCALE_FACTOR=factor, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            subprocess.run([sys.executable, __file__, "--child"], env=env, check=True, timeout=40)
