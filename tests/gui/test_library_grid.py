from types import SimpleNamespace
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyleOptionViewItem
from shiboken6 import isValid

from library_grid import synchronize

pytestmark = pytest.mark.gui


def media(index):
    return SimpleNamespace(path=f"clip-{index}.mov", name=f"Clip {index}", fg=index % 2 == 0)


def update(row, item):
    row.setText(item.name)


def test_625_rows_filter_without_reset_deletion_or_stale_selection(qtbot):
    grid = QListWidget()
    qtbot.addWidget(grid)
    items = [media(index) for index in range(625)]
    assert synchronize(grid, items, lambda item: True, update) == 625
    original = {grid.item(index).data(Qt.UserRole).path: grid.item(index) for index in range(grid.count())}
    reset, removed = QSignalSpy(grid.model().modelReset), QSignalSpy(grid.model().rowsRemoved)
    original[items[0].path].setSelected(True)
    for _ in range(20):
        assert synchronize(grid, items, lambda item: not item.fg, update) == 312
        assert not grid.selectedItems()
        assert synchronize(grid, items, lambda item: item.fg, update) == 313
        assert synchronize(grid, items, lambda item: True, update) == 625
        assert all(isValid(row) and grid.item(index) is row for index, row in enumerate(original.values()))
    assert reset.count() == removed.count() == 0
    assert grid.count() == 625


def test_removed_rows_release_media_and_are_reused_without_growth(qtbot):
    grid = QListWidget()
    qtbot.addWidget(grid)
    items = [media(index) for index in range(25)]
    synchronize(grid, items, lambda item: True, update)
    first = grid.item(0)
    first.setSelected(True)
    reset, removed = QSignalSpy(grid.model().modelReset), QSignalSpy(grid.model().rowsRemoved)
    for batch in range(10):
        new = [media(100 + batch * 25 + index) for index in range(25)]
        synchronize(grid, [], lambda item: True, update)
        assert all(grid.item(index).data(Qt.UserRole) is None and grid.item(index).isHidden()
                   for index in range(grid.count()))
        assert not grid.selectedItems()
        synchronize(grid, new, lambda item: True, update)
        assert grid.count() == 25
        assert {grid.item(index).data(Qt.UserRole).path for index in range(25)} == {item.path for item in new}
    assert isValid(first)
    assert reset.count() == removed.count() == 0


def test_incremental_import_updates_only_new_rows_and_keeps_filter(qtbot):
    grid = QListWidget()
    qtbot.addWidget(grid)
    items = [media(index) for index in range(10)]
    synchronize(grid, items, lambda item: item.fg, update)
    changed = []
    replacement = media(0)
    replacement.name = "Updated"
    items[0] = replacement
    extra = media(10)
    items.append(extra)
    count = synchronize(grid, items, lambda item: item.fg,
        lambda row, item: (changed.append(item.path), update(row, item)), updated_paths={extra.path})
    assert count == 6
    assert changed == [replacement.path, extra.path]
    assert grid.count() == 11
    assert grid.item(0).text() == "Updated"


def text_rect(grid, row):
    option = QStyleOptionViewItem()
    grid.initViewItemOption(option)
    grid.itemDelegate().initStyleOption(option, grid.indexFromItem(row))
    option.rect = grid.visualItemRect(row)
    return grid.style().subElementRect(QStyle.SE_ItemViewItemText, option, grid)


@pytest.mark.parametrize("size", [0, 1, 2])
@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("appearance", ["dark", "light"])
def test_missing_thumbnails_reserve_space_before_and_after_backfill(qtbot, qapp, tmp_path,
                                                                  monkeypatch, config_factory, size,
                                                                  language, appearance):
    import media_manager as mm
    from i18n import lang, set_lang
    from panels import LibraryGrid
    import theme

    previous = lang(), theme.current(), qapp.font()
    qapp.setFont(QFont("Microsoft YaHei UI", 9))
    set_lang(language)
    theme.apply(qapp, appearance)
    cache = tmp_path / "thumbs"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    host = SimpleNamespace(cfg=config_factory(), refresh_grid=lambda **kwargs: None)
    grid = LibraryGrid(host)
    qtbot.addWidget(grid)
    grid.apply_thumb_size(size)
    grid.resize(grid.gridSize().width() * 3 + 40, grid.gridSize().height() * 2 + 45)
    rows = []
    # Pending/missing cache, corrupt cache, landscape and portrait thumbnails.
    for number in range(4):
        item = mm.MediaItem(str(tmp_path / f"clip-{number}.mov"))
        if number == 1:
            Path(item.thumb).write_bytes(b"incomplete thumbnail")
        elif number >= 2:
            pixmap = QPixmap(160, 90) if number == 2 else QPixmap(45, 90)
            pixmap.fill(QColor(50, 130, 180))
            assert pixmap.save(item.thumb, "JPG")
        icon = item.icon_cached(grid.iconSize().width(), grid.iconSize().height())
        assert icon.isNull() == (number < 2)
        label = "低动态·局部" if language == "zh" else "Low motion / partial"
        row = QListWidgetItem(icon, label, grid)
        row.setData(Qt.UserRole, item)
        rows.append(row)
    try:
        grid.show()
        qtbot.waitUntil(lambda: grid.visualItemRect(rows[0]).height() > 0)
        def offsets():
            return [text_rect(grid, row).top() - grid.visualItemRect(row).top() for row in rows]
        baseline = offsets()
        assert len(set(baseline)) == 1, baseline
        assert baseline[0] >= grid.iconSize().height()
        rows[0].setSelected(True)
        qtbot.mouseClick(grid.viewport(), Qt.LeftButton, pos=grid.visualItemRect(rows[0]).center())
        assert rows[0].isSelected()
        changed = rows[0].data(Qt.UserRole)
        pixmap = QPixmap(grid.iconSize())
        pixmap.fill(QColor(170, 90, 40))
        assert pixmap.save(changed.thumb, "JPG")
        changed.drop_icon_cache()
        rows[0].setIcon(changed.icon_cached(grid.iconSize().width(), grid.iconSize().height()))
        assert not rows[0].icon().isNull()
        qapp.processEvents()
        assert offsets() == baseline
        rows[0].setIcon(QIcon())  # Cache cleanup must keep the same caption position too.
        qapp.processEvents()
        assert offsets() == baseline
        artifacts = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
        artifacts.mkdir(exist_ok=True)
        assert grid.grab().save(str(artifacts / f"library-slots-{appearance}-{language}-{size}.png"))
    finally:
        set_lang(previous[0])
        theme.apply(qapp, previous[1])
        qapp.setFont(previous[2])
