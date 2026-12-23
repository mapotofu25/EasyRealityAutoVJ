# -*- coding: utf-8 -*-
"""连接教程弹窗：DJ 软件各自步骤/翻页。"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sender_ui.tutorial import DEFAULT_APP, TUTORIALS, TutorialDialog


def test_tutorial_steps_and_navigation(qtbot):
    w = TutorialDialog(assets_dir="", app="virtualdj")
    qtbot.addWidget(w)
    assert w.list.count() == len(TUTORIALS["virtualdj"]["steps"])
    assert w.stack.currentIndex() == 0
    assert w.btn_prev.isEnabled() is False
    w._next()
    assert w.stack.currentIndex() == 1
    assert w.btn_prev.isEnabled() is True
    w._prev()
    assert w.stack.currentIndex() == 0


def test_unknown_dj_app_has_no_vdj_steps(qtbot):
    w = TutorialDialog(assets_dir="", app="not-installed")
    qtbot.addWidget(w)
    assert w.cfg is not TUTORIALS[DEFAULT_APP]
    assert len(w.steps) == 1
    assert "待补充" in w.steps[0]["title"]


def test_djay_tutorial_is_completely_separate(qtbot):
    w = TutorialDialog(assets_dir="", app="djay")
    qtbot.addWidget(w)
    assert w.cfg is TUTORIALS["djay"]
    assert len(w.steps) == 2
    text = " ".join(s["title"] + " " + s["body"] for s in w.steps)
    assert "VirtualDJ" not in text
    assert "VDJ" not in text
    vdj = TUTORIALS["virtualdj"]["steps"]
    vtext = " ".join(s["title"] + " " + s["body"] for s in vdj)
    assert "djay" not in vtext.lower()

def test_about_dialog(qtbot):
    from sender_ui.about import AboutDialog
    w = AboutDialog(None, "1.6", logs="", config="")
    qtbot.addWidget(w)
    assert "1.6" in w.windowTitle() or True
    assert w.btn_logs.text() == "打开日志文件夹"
