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
    beat = panel._sections["逐拍交替（仅前景 · 仅 Drop）"]
    tabs = panel._fx_tabs
    qtbot.waitUntil(lambda: tabs.height() < 230)
    assert tabs.height() == pytest.approx(tabs.sizeHint().height(), abs=2)
    assert tabs.height() < tabs.widget(2).sizeHint().height()
    assert tabs.mapTo(panel, QPoint()).x() == effects.btn.mapTo(panel, QPoint()).x()
    assert tabs.width() == effects.btn.width()
    pages = [behavior.body.layout().itemAt(0).widget().layout().itemAt(0).widget(),
             tabs.widget(0), beat.body.layout().itemAt(0).widget()]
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
    qtbot.waitUntil(lambda: tabs.height() < 230)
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
