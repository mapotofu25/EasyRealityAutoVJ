"""Build Up labels on the real AVJ library table with a temporary import DB."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt

import config
import imported_lib
from i18n import Tf
from panels import MusicLibraryPanel

pytestmark = pytest.mark.gui


@pytest.fixture
def library(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "app_base_dir", lambda: str(tmp_path))
    for method in ("_start_wave_backfill", "_start_cover_backfill"):
        monkeypatch.setattr(MusicLibraryPanel, method, lambda self, paths: None)
    paths = [str(tmp_path / name) for name in ("A.mp3", "B.mp3")]
    cfg = {"music_library": paths, "music_meta": {
        paths[0]: {"song_id": 1, "sections": [{"type": "build"}]},
        paths[1]: {"song_id": 2, "build_up": {"start": 2.0}},
    }}
    main = SimpleNamespace(cfg=cfg, import_music_dir=Mock(), import_music_files=Mock(),
                           show_clear_music_analysis=Mock(), import_erlib_package=Mock(),
                           _inject_song_grids=Mock())
    panel = MusicLibraryPanel(main)
    qtbot.addWidget(panel)
    return panel


def titles(panel):
    items = [panel.list.item(i, 0) for i in range(panel.list.rowCount())]
    return {item.data(Qt.UserRole): item for item in items}


def test_marks_refresh_after_detail_without_changing_order_or_checks(library, monkeypatch):
    import music_detail
    a, b = library.main.cfg["music_library"]
    before = titles(library)
    assert before[a].text() == "A.mp3"
    assert before[b].text() == "[Build Up] B.mp3"
    before[b].setCheckState(Qt.Checked)

    def edit(cfg, path, **kwargs):
        def save():
            cfg["music_meta"][path]["build_ups"] = [{"start": 8}, {"start": 32}]
            cfg["music_meta"][b].pop("build_up")
        return SimpleNamespace(exec=save)

    monkeypatch.setattr(music_detail, "MusicDetailDialog", edit)
    library._open_music_detail(a)
    after = titles(library)
    assert list(after) == list(before)
    assert after[a].text() == "[Build Up] A.mp3"
    assert Tf("已标记 Build Up 演出：{} 段", 2) in after[a].toolTip()
    assert after[b].text() == "B.mp3"
    assert after[b].checkState() == Qt.Checked


def test_imported_and_skipped_marks(library, tmp_path):
    a, b = library.main.cfg["music_library"]
    conn = imported_lib.open_meta(str(tmp_path))
    try:
        imported_lib.add_skipped_build_up(conn, "a.mp3", [{"start": 9}])
        imported_lib.add_song(conn, 3, {"file_name": "C.mp3", "title": "C",
                                        "build_up": {"start": 12}})
        imported_lib.add_song(conn, 4, {"file_name": "D.mp3", "title": "D"})
        conn.commit()
    finally:
        conn.close()
    library.refresh()
    items = titles(library)
    assert items[a].text() == "[Build Up] A.mp3"
    assert items["@imported:3"].text().startswith("[Build Up] ")
    assert "[Build Up]" not in items["@imported:4"].text()
    assert "build_ups" not in library.main.cfg["music_meta"][a]
