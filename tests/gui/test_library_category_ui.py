"""素材库「分类」下拉在演出台/全屏素材库的控件、筛选与共享状态测试。"""
from types import SimpleNamespace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QWidget

from tags_def import DYNAMIC_LOW
from ui_workers import LIB_CATEGORY_LABELS

pytestmark = pytest.mark.gui


def make_item(path, *, kind="video", scanned=True, tags=(), excluded=False,
              fg=False, bg=True):
    tags = list(tags)
    return SimpleNamespace(
        path=str(path), name=Path(path).name, kind=kind, scanned=scanned,
        tags=tags, score=None, excluded=excluded,
        roles={"fg": fg, "bg": bg},
        all_tags=lambda: list(tags),
        icon_cached=lambda *args: QIcon(),
    )


def layout_widgets(layout):
    out = []
    for i in range(layout.count()):
        item = layout.itemAt(i)
        w = item.widget()
        if w is not None:
            out.append(w)
        elif item.layout() is not None:
            out.extend(layout_widgets(item.layout()))
    return out


@pytest.fixture
def lib_window(qtbot, tmp_path, config_factory):
    from i18n import lang, set_lang
    from ui_main import MainWindow

    class LocalLibraryWindow(MainWindow):
        def closeEvent(self, event):
            QMainWindow.closeEvent(self, event)

    previous = lang()
    set_lang("zh")
    cfg = config_factory()
    paths = {name: tmp_path / name for name in
             ("ready.mov", "excluded.mov", "unscanned.mov", "missing.mov",
              "image.png", "extra.mov")}
    for path in paths.values():
        if path.name != "missing.mov":
            path.write_bytes(b"category fixture")

    win = LocalLibraryWindow.__new__(LocalLibraryWindow)
    QMainWindow.__init__(win)
    win.cfg = cfg
    win.library = {}
    win.kind_filter = win.role_filter = win.dyn_filter = win.cat_filter = 0
    win.lib_kw = ""
    win.lib_favorite_paths = None
    cfg.data["ui"]["favorites"] = [
        {"id": "f1", "name": "A",
         "clips": [str(paths["ready.mov"]), str(paths["missing.mov"])]},
        {"id": "f2", "name": "B", "clips": [str(paths["unscanned.mov"])]},
    ]
    cfg.data["ui"]["active_favorite"] = "f1"
    win.library_panel = win._build_library()
    win.library_page = win._build_library_page()
    win.library_panel.setParent(win)
    win.library_page.setParent(win)
    qtbot.addWidget(win)

    items = [
        make_item(paths["ready.mov"], tags=[DYNAMIC_LOW], fg=True, bg=False),
        make_item(paths["excluded.mov"], scanned=False, excluded=True),
        make_item(paths["unscanned.mov"], scanned=False),
        make_item(paths["missing.mov"], excluded=True),
        make_item(paths["image.png"], kind="image", scanned=False),
    ]
    win.library = {it.path: it for it in items}
    win.refresh_grid()
    yield win, cfg, paths, items
    try:
        set_lang(previous)
    finally:
        card = getattr(win, "_preview_card", None)
        if card is not None:
            card.shutdown()
        win.hide()


def visible_paths(grid):
    return {grid.item(i).data(Qt.UserRole).path for i in range(grid.count())
            if not grid.item(i).isHidden()}


def populate_both(win):
    win._populate_grid(win.grid, win.lbl_lib_count)
    win._populate_grid(win.grid_full, win.lbl_lib_count2)


def test_category_combos_order_counts_and_dynamic_items(lib_window):
    win, cfg, paths, items = lib_window
    for combo in (win.cat_combo, win.cat_combo2):
        assert [combo.itemText(i) for i in range(combo.count())] == [
            "全部 (5)", "已扫描 (2)", "排除扫描 (1)", "未扫描 (1)", "文件丢失 (1)"]
    for combo in (win.dyn_combo, win.dyn_combo2):
        assert combo.count() == 5
        texts = [combo.itemText(i) for i in range(combo.count())]
        assert texts == ["全部", DYNAMIC_LOW, "中动态", "高动态", "频闪"]
        assert "排除扫描" not in texts and "未扫描" not in texts
    # 下拉顺序：分类 → 动态 → 角色（两页一致）
    for panel in (win.library_panel, win.library_page):
        widgets = layout_widgets(panel.layout())
        order = [widgets.index(w) for w in
                 (win.cat_combo if panel is win.library_panel else win.cat_combo2,
                  win.dyn_combo if panel is win.library_panel else win.dyn_combo2,
                  win.role_combo if panel is win.library_panel else win.role_combo2)]
        assert order == sorted(order)
    assert "文件丢失" in win.cat_combo.toolTip()
    assert "已扫描" in win.cat_combo.toolTip()
    assert "排除扫描" in win.cat_combo.toolTip()
    assert "排除扫描" not in win.dyn_combo.toolTip()
    assert "未扫描" in win.cat_combo.toolTip()


def test_category_filter_shared_across_both_pages(lib_window, qtbot):
    win, cfg, paths, items = lib_window
    # 在全屏页下拉切到「排除扫描」，演出台的下拉和共享状态同步
    win.cat_combo2.setCurrentIndex(2)
    qtbot.waitUntil(lambda: win.cat_filter == 2, timeout=1000)
    assert win.cat_combo.currentIndex() == 2
    assert win.cat_combo2.currentIndex() == 2
    assert win.dyn_combo.currentIndex() == 0
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["excluded.mov"])}
    assert visible_paths(win.grid_full) == {str(paths["excluded.mov"])}

    # 已扫描 ∩ 动态（低动态）∩ 角色（前景）∩ 类型（视频）∩ 搜索
    win.set_cat_filter(1)
    win.set_dyn_filter(1)
    win.set_role_filter(1)
    win.kind_filter = 2
    win.lib_kw = "ready"
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["ready.mov"])}
    assert visible_paths(win.grid_full) == {str(paths["ready.mov"])}

    # 切回全部，筛选清零
    win.set_cat_filter(0)
    win.set_dyn_filter(0)
    win.set_role_filter(0)
    win.set_kind_filter(0)
    win.lib_kw = ""
    populate_both(win)
    assert len(visible_paths(win.grid)) == 5
    assert len(visible_paths(win.grid_full)) == 5


def test_category_filters_scanned_missing_unscanned_and_legacy_dyn_indices(lib_window):
    win, cfg, paths, items = lib_window
    win.set_cat_filter(1)   # 已扫描：ready + image（图片视为就绪）
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["ready.mov"]), str(paths["image.png"])}
    win.set_cat_filter(3)   # 未扫描：图片不算未扫描，只显示未扫描视频
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["unscanned.mov"])}
    win.set_cat_filter(4)   # 文件丢失
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["missing.mov"])}

    # 旧的 set_dyn_filter(5/6) 兼容：映射到新分类并清零动态档
    win.set_dyn_filter(5)
    assert win.cat_filter == 2 and win.dyn_filter == 0
    assert win.cat_combo.currentIndex() == 2 and win.cat_combo2.currentIndex() == 2
    assert win.dyn_combo.currentIndex() == 0
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["excluded.mov"])}
    win.set_dyn_filter(6)
    assert win.cat_filter == 3 and win.dyn_filter == 0
    assert win.cat_combo.currentIndex() == 3 and win.cat_combo2.currentIndex() == 3


def test_counts_update_on_file_loss_scan_state_and_language_switch(lib_window):
    win, cfg, paths, items = lib_window
    # 文件丢失：清理存在性缓存模拟 30 秒后刷新，计数与两页文案更新
    Path(paths["ready.mov"]).unlink()
    win._exists_cache.clear()
    win.refresh_grid()
    assert win.cat_combo.itemText(0) == "全部 (5)"
    assert win.cat_combo.itemText(1) == "已扫描 (1)"
    assert win.cat_combo.itemText(2) == "排除扫描 (1)"
    assert win.cat_combo.itemText(4) == "文件丢失 (2)"
    assert win.cat_combo2.itemText(4) == "文件丢失 (2)"

    # 扫描状态变化：unscanned -> scanned
    items[2].scanned = True
    win.refresh_grid()
    assert win.cat_combo.itemText(1) == "已扫描 (2)"
    assert win.cat_combo.itemText(3) == "未扫描 (0)"
    items[2].scanned = False
    win.refresh_grid()
    assert win.cat_combo.itemText(1) == "已扫描 (1)"

    # 英文：i18n.retranslate 后显式重建带数量的分类文案，切回中文恢复
    from i18n import retranslate, set_lang
    set_lang("en")
    retranslate(win)
    win._apply_lib_category_labels()
    assert [win.cat_combo.itemText(i) for i in range(5)] == [
        "All (5)", "Scanned (1)", "Excluded from Scan (1)", "Unscanned (1)", "Missing File (2)"]
    assert [win.cat_combo2.itemText(i) for i in range(5)] == [
        "All (5)", "Scanned (1)", "Excluded from Scan (1)", "Unscanned (1)", "Missing File (2)"]
    set_lang("zh")
    retranslate(win)
    win._apply_lib_category_labels()
    assert win.cat_combo.itemText(0) == "全部 (5)"
    assert win.cat_combo.itemText(1) == "已扫描 (1)"


def test_scanned_bucket_excludes_others_and_combines_with_favorite_only(lib_window):
    win, cfg, paths, items = lib_window
    win.set_cat_filter(1)  # 已扫描 = ready + image
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["ready.mov"]), str(paths["image.png"])}
    win.set_cat_filter(4)
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["missing.mov"])}
    # 「只看收藏夹」仍可与分类叠加（不使用旧的常用分类）
    win.set_cat_filter(1)
    win.lib_favorite_paths = {str(paths["ready.mov"])}
    populate_both(win)
    assert visible_paths(win.grid) == {str(paths["ready.mov"])}
