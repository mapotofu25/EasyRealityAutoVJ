"""Exercise selection and explicit ownership through the production UI controller."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton, QTreeWidget

from media_import import ImportWorker
from media_workflows import MediaWorkflowController
from proxy_plan import build_plan
from proxy_policy import may_replace, remember_import, restore_imports


@pytest.mark.gui
@pytest.mark.parametrize("choice", ["仅打标", "转码选中", "取消"])
def test_select_uhd_batch(qtbot, tmp_path, choice):
    win = QMainWindow()
    qtbot.addWidget(win)
    controller = MediaWorkflowController(win)
    items = [NS(path=str(tmp_path / f"{i}.mp4"), kind="video",
                _proxy_meta=dict(codec="h264", pf="yuv420p", w=3840, h=2160, dur=2., fps=30.))
             for i in range(59)]
    plan = build_plan(items, "QA")
    def click():
        dlg = QApplication.activeModalWidget()
        try:
            tree = dlg.findChild(QTreeWidget)
            group = tree.topLevelItem(0)
            assert group.childCount() == 59
            group.child(0).setCheckState(0, Qt.Unchecked)
            button = next(b for b in dlg.findChildren(QPushButton) if b.text().startswith(choice))
            button.click()
        finally:
            if dlg.isVisible():
                dlg.reject()
    QTimer.singleShot(0, click)
    action = controller._ask_proxy_plan(plan)
    assert action == {"仅打标":"tag", "转码选中":"convert", "取消":"cancel"}[choice]
    assert win._proxy_selected == [item.path for item in items[1:]]


@pytest.mark.gui
def test_explicit_reference_inside_library_survives_reopen(qtbot, tmp_path):
    path = tmp_path / "link.mp4"
    path.write_bytes(b"test")
    worker = ImportWorker([str(path)], strategy="link")
    items = []
    worker.batch.connect(items.extend)
    worker.run()
    assert len(items) == 1
    data = {}
    remember_import(data, items[0])
    restored = NS(path=str(path))
    restore_imports(data, {str(path): restored})
    assert not may_replace(restored, str(path), str(tmp_path), lambda _: False)
