"""Actual status widgets: language switching, themes, stale input and narrow layouts."""
import os
from dataclasses import asdict
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMainWindow, QStatusBar

from i18n import lang, retranslate, set_lang
from live_section import SectionEstimate
from live_section_status import LiveSectionLabel
import theme


pytestmark = pytest.mark.gui


@pytest.fixture(params=[("zh", "dark"), ("en", "light")])
def section_window(request, qtbot, qapp):
    previous_lang, previous_theme = lang(), theme.current()
    language, colors = request.param
    set_lang(language)
    theme.apply(qapp, colors)
    window = QMainWindow()
    status = QStatusBar(window)
    window.setStatusBar(status)
    label = LiveSectionLabel()
    label.setStyleSheet(f"background:{theme.V('pill_bg')};color:{theme.V('text')};padding:2px 8px;")
    for widget in (QLabel("Ready"), label, QLabel("BPM 154"), QLabel("CPU 10%")):
        status.addPermanentWidget(widget)
    window.resize(640, 120)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(window.isVisible)
    yield window, label, language, colors
    set_lang(previous_lang)
    theme.apply(qapp, previous_theme)


def test_status_is_live_display_only_and_clears_stale_or_stopped_input(section_window, qtbot):
    window, label, language, colors = section_window
    prefix = "段落：" if language == "zh" else "Section: "
    snapshot = {"running": True, "display_section": asdict(SectionEstimate("drop", 100))}
    label.update_audio(snapshot, now=100.5)
    assert label.text() == ("估计：Drop" if language == "zh" else "Est. Drop")
    assert label.objectName() == "currentSectionStatus"
    assert label.textFormat() == Qt.PlainText and label.property("_i18nDynamic")
    qtbot.waitUntil(lambda: label.width() >= label.sizeHint().width())
    assert window.statusBar().rect().contains(label.geometry())
    folder = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
    folder.mkdir(exist_ok=True)
    assert window.grab().save(str(folder / f"live-section-{language}-{colors}.png"))
    for name in ("build", "breakdown", "unknown", "silent"):
        snapshot["display_section"] = asdict(SectionEstimate(name, 101))
        label.update_audio(snapshot, now=101)
        assert label.text() != ("估计：Drop" if language == "zh" else "Est. Drop")
    label.update_audio({"running": True, "display_section": asdict(SectionEstimate("drop", 100))}, now=103)
    assert label.text() == prefix + ("输入中断" if language == "zh" else "Input interrupted")
    label.update_audio({"running": False, "display_section": asdict(SectionEstimate("drop", 100))}, now=100)
    assert label.text() == prefix + ("未采集" if language == "zh" else "not capturing")


def test_stored_section_takes_priority_over_live_estimate(section_window):
    window, label, language, _ = section_window
    prefix = "段落：" if language == "zh" else "Section: "
    snapshot = {"running": True, "display_section": asdict(SectionEstimate("drop", 100))}
    label.update_audio(snapshot, now=100.5, section_info={
        "state": "ok", "type": "breakdown", "name": "Breakdown 3"})
    assert label.text() == prefix + "Breakdown 3"
    # No stored type (old library) -> live estimate remains the fallback.
    label.update_audio(snapshot, now=100.5, section_info={"state": "ok"})
    assert label.text() == ("估计：Drop" if language == "zh" else "Est. Drop")


def test_language_switch_does_not_restore_old_dynamic_label(section_window):
    window, label, _, _ = section_window
    snapshot = {"running": True, "display_section": asdict(SectionEstimate("build", 100))}
    for language in ("en", "zh", "en"):
        set_lang(language)
        retranslate(window)
        label.update_audio(snapshot, now=100)
        assert label.text() == ("估计：Build Up" if language == "zh" else "Est. Build Up")
        assert ("Live audio estimate" in label.toolTip()) == (language == "en")


def test_standard_labels_preserve_custom_titles(section_window):
    _, label, _, _ = section_window
    for source, expected in (("drop 2", "Drop 2"), ("Jump", "Drop"),
                             ("Build-up 1", "Build Up 1"), ("Jump Around", "Jump Around")):
        info = dict(state="ok", type="drop", name=source)
        label.update_audio({}, section_info=info)
        assert label.text().endswith(expected)
        assert info["name"] == source
