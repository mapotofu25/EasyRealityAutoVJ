"""Actual Qt row scrolling follows playback without consuming user selection."""
import os
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QVBoxLayout, QWidget

from engine import Layer
from i18n import lang, set_lang
from panels import ClipRow, LayerStackPanel, PLAY_ROLE
import theme


pytestmark = pytest.mark.gui


@pytest.fixture(params=[("zh", "dark"), ("en", "dark"), ("zh", "light"), ("en", "light")])
def stack(request, qapp, qtbot):
    old_lang, old_theme = lang(), theme.current()
    language, colors = request.param
    set_lang(language)
    theme.apply(qapp, colors)
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    layers, rows = [], []
    picture = QPixmap(96, 48)
    picture.fill(QColor(30, 130, 180))
    icon = QIcon(picture)
    for index in range(2):
        layer = Layer(f"Layer {index}")
        layer.auto_mode = True
        layer.clips = [SimpleNamespace(path=f"clip-{index}-{i}.mov", name=str(i),
                       icon_cached=lambda *args: icon) for i in range(279)]
        layers.append(layer)
        row = ClipRow(index)
        layout.addWidget(row)
        rows.append((None, row))
    panel = SimpleNamespace(main=SimpleNamespace(engine=SimpleNamespace(layers=layers)),
                            rows=rows, cell_h=58, _row_sig={},
                            _pos_of=lambda i: i, _idx_of=lambda i: i)
    panel.refresh_playing = MethodType(LayerStackPanel.refresh_playing, panel)
    panel.fill = MethodType(LayerStackPanel._fill_row, panel)
    for i in range(2):
        panel.fill(i, layers[i])
    window.resize(570, 190)
    window.show()
    qtbot.waitUntil(lambda: all(row.horizontalScrollBar().maximum() > 0 for _, row in rows))
    yield panel, window, language, colors
    window.close()
    set_lang(old_lang)
    theme.apply(qapp, old_theme)


def visible(row, index):
    item_rect = row.visualItemRect(row.item(index))
    viewport = row.viewport().rect()
    return (not item_rect.isEmpty() and item_rect.left() >= viewport.left() - 2
            and item_rect.right() <= viewport.right() + 2)


def test_current_clip_follows_in_both_directions_without_selecting_or_following_previous(stack, qtbot):
    panel, window, language, colors = stack
    layer, other = panel.main.engine.layers
    row, other_row = [r for _, r in panel.rows]
    row.setCurrentRow(1)
    layer.cur, other.cur = 0, 0
    panel.refresh_playing()
    other_position = other_row.horizontalScrollBar().value()
    layer.cur, layer.prev_idx, layer.trans_active = 250, 0, True
    panel.refresh_playing(only_idx=[0])
    qtbot.waitUntil(lambda: visible(row, 250))
    assert row.horizontalScrollBar().value() > 0
    assert row.item(250).data(PLAY_ROLE) and row.item(0).data(PLAY_ROLE)
    assert row.currentRow() == 1
    assert other_row.horizontalScrollBar().value() == other_position
    target = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
    target.mkdir(exist_ok=True)
    assert window.grab().save(str(target / f"follow-{language}-{colors}.png"))
    layer.cur, layer.prev_idx = 2, 250
    panel.refresh_playing()
    qtbot.waitUntil(lambda: visible(row, 2))


def test_manual_scroll_is_not_undone_until_playback_changes(stack, qtbot):
    panel, _, _, _ = stack
    layer = panel.main.engine.layers[0]
    row = panel.rows[0][1]
    layer.cur = 250
    panel.refresh_playing()
    qtbot.waitUntil(lambda: visible(row, 250))
    row.horizontalScrollBar().setValue(0)
    for _ in range(10):
        panel.refresh_playing()
    assert row.horizontalScrollBar().value() == 0
    layer.cur = 180
    panel.refresh_playing()
    qtbot.waitUntil(lambda: visible(row, 180))
    position = row.horizontalScrollBar().value()
    layer.cur = 179  # Already visible: no unnecessary jump or centering.
    panel.refresh_playing()
    qtbot.wait(30)
    assert row.horizontalScrollBar().value() == position


def test_rebuilt_row_follows_same_clip_again_and_empty_layer_is_safe(stack, qtbot):
    panel, _, _, _ = stack
    layer = panel.main.engine.layers[0]
    row = panel.rows[0][1]
    layer.cur = 250
    panel.refresh_playing()
    qtbot.waitUntil(lambda: visible(row, 250))
    panel.fill(0, layer)
    row.horizontalScrollBar().setValue(0)
    panel.refresh_playing()
    qtbot.waitUntil(lambda: visible(row, 250))
    layer.clips, layer.cur = [], -1
    panel.fill(0, layer)
    panel.refresh_playing()
    assert row.count() == 0


def test_queued_switches_and_row_rebuild_discard_old_targets(stack, qtbot):
    panel, _, _, _ = stack
    layer = panel.main.engine.layers[0]
    row = panel.rows[0][1]
    layer.cur = 250
    panel.refresh_playing()
    layer.cur = 2
    panel.refresh_playing()
    qtbot.wait(160)
    assert visible(row, 2)
    layer.cur = 250
    panel.refresh_playing()
    layer.clips, layer.cur = [], -1
    panel.fill(0, layer)
    panel.refresh_playing()
    qtbot.wait(160)
    assert row.count() == 0
