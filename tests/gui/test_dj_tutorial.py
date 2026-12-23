from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel

from dj_tutorial import (TUTORIAL_IMAGES, TUTORIALS, TutorialDialog,
                         find_tutorial_image, tutorial_app_for_mode)

pytestmark = pytest.mark.gui


def test_tutorial_images_load_from_source_assets(qapp):
    root = Path(__file__).resolve().parents[2]
    tutorial_dir = (root / "assets" / "tutorial").resolve()
    images = {step["image"] for cfg in TUTORIALS.values()
              for step in cfg["steps"] if step.get("image")}
    assert set(TUTORIAL_IMAGES) <= images
    for name in TUTORIAL_IMAGES:
        path = find_tutorial_image(name)
        assert path and Path(path).resolve().is_relative_to(tutorial_dir)
        assert not QPixmap(path).isNull()
        assert find_tutorial_image(name, str(root / "assets")) == path
        assert find_tutorial_image(name, str(tutorial_dir)) == path
    assert find_tutorial_image("missing_tutorial_image.png") is None


@pytest.mark.parametrize("language", ["zh", "en"])
def test_tutorial_dialog_navigation_switch_and_images(qtbot, qapp, language):
    import theme
    from i18n import lang, set_lang

    previous = lang(), theme.current()
    set_lang(language)
    theme.apply(qapp, previous[1])
    try:
        dialog = TutorialDialog(app="virtualdj")
        qtbot.addWidget(dialog)
        dialog.show()
        assert dialog.app == "virtualdj"
        assert dialog.list.count() == 2
        assert dialog.stack.count() == 2
        assert dialog.windowTitle() == (
            "VirtualDJ 连接教程" if language == "zh" else "VirtualDJ Connection Guide")
        assert dialog.btn_prev.text() == ("上一步" if language == "zh" else "Previous")
        assert dialog.btn_next.text() == ("下一步" if language == "zh" else "Next")
        assert dialog.close_btn.text() == ("关闭" if language == "zh" else "Close")
        assert not dialog.btn_prev.isEnabled() and dialog.btn_next.isEnabled()
        assert dialog.list.currentRow() == 0 and dialog.stack.currentIndex() == 0

        qtbot.mouseClick(dialog.btn_next, Qt.LeftButton)
        assert dialog.list.currentRow() == 1 and dialog.stack.currentIndex() == 1
        assert dialog.btn_prev.isEnabled() and not dialog.btn_next.isEnabled()
        qtbot.mouseClick(dialog.btn_prev, Qt.LeftButton)
        assert dialog.list.currentRow() == 0 and dialog.stack.currentIndex() == 0

        images = dialog.findChildren(QLabel, "tutorialImage")
        assert len(images) == 2
        assert all(not image.pixmap().isNull() for image in images)
        assert {image.property("tutorialImage") for image in images} == {
            "vdj_network_control.png", "dashboard.png"}

        qtbot.mouseClick(dialog.app_buttons["djay"], Qt.LeftButton)
        assert dialog.app == "djay"
        assert dialog.list.count() == 2 and dialog.list.currentRow() == 0
        assert dialog.app_buttons["djay"].isChecked()
        assert not dialog.app_buttons["virtualdj"].isChecked()
        assert dialog.windowTitle() == (
            "djay Pro 连接教程" if language == "zh" else "djay Pro Connection Guide")
        images = dialog.findChildren(QLabel, "tutorialImage")
        assert {image.property("tutorialImage") for image in images} == {
            "djay_osc.png", "djay_dashboard.png"}
        assert all(not image.pixmap().isNull() for image in images)

        qtbot.mouseClick(dialog.app_buttons["virtualdj"], Qt.LeftButton)
        assert dialog.app == "virtualdj" and dialog.list.count() == 2
        dialog.close_btn.click()
        assert dialog.result() == TutorialDialog.DialogCode.Accepted
    finally:
        set_lang(previous[0])
        theme.apply(qapp, previous[1])


def test_tutorial_dialog_missing_assets_fallback(qtbot, monkeypatch):
    import dj_tutorial

    monkeypatch.setattr(dj_tutorial, "find_tutorial_image", lambda *a, **k: None)
    dialog = TutorialDialog(app="djay")
    qtbot.addWidget(dialog)
    dialog.show()
    images = dialog.findChildren(QLabel, "tutorialImage")
    assert len(images) == 2
    assert all(image.pixmap().isNull() for image in images)
    assert all("djay_" in image.text() for image in images)
    dialog.reject()


def test_tutorial_app_for_mode_mapping():
    assert tutorial_app_for_mode("djay") == "djay"
    assert tutorial_app_for_mode("DJAY") == "djay"
    assert tutorial_app_for_mode("virtualdj") == "virtualdj"
    assert tutorial_app_for_mode("lan") == "virtualdj"
    assert tutorial_app_for_mode("off") == "virtualdj"
    assert tutorial_app_for_mode("") == "virtualdj"
