"""Real import, companion reuse, layer-row refresh and decoded playback."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt

from engine import Layer
from media_availability import MediaAvailability
from media_manager import MediaItem
from test_media_import import ImportHost
from test_missing_media import make_host
from test_missing_media_playback import video


pytestmark = pytest.mark.gui


@pytest.mark.parametrize("language, live", [("zh", False), ("en", False), ("zh", True)])
@pytest.mark.parametrize("existing", [False, True])
def test_folder_import_updates_preexisting_auto_rows_and_keeps_real_frames(
        tmp_path, qtbot, config_factory, language, existing, monkeypatch, live):
    from asset_metadata import write_metadata
    from i18n import lang, set_lang
    from panels import LayerStackPanel
    from tags_def import COVERAGE_FULL, COVERAGE_PART, DYNAMIC_LOW
    from ui_main import MainWindow

    # A modal companion error must fail the test with its message, not stall CI.
    warnings = []
    monkeypatch.setattr("media_workflows.QMessageBox.warning",
                        lambda parent, title, message: warnings.append(message))
    previous = lang()
    set_lang(language)
    cfg = config_factory()
    host = ImportHost(cfg, tmp_path / "unused-link-destination")
    qtbot.addWidget(host)
    # Only unrelated user actions are replaced; production rows and Qt callbacks run.
    for name in ("clips_dropped_to_layer", "clips_reordered", "clips_cross_moved", "clip_menu"):
        setattr(host, name, lambda *args: None)
    for role in ("bg", "fg") if existing else ():
        for index in range(6):
            path = tmp_path / f"old-{role}-{index}.avi"
            video(path, (20, 160, 30))
            clip = MediaItem(str(path))
            clip.roles = {"bg": role == "bg", "fg": role == "fg"}
            clip._has_alpha = False
            with ThreadPoolExecutor(max_workers=1) as worker:
                assert worker.submit(clip.ensure_thumbnail).result()
            host.library[clip.path] = clip
    availability = MediaAvailability(host.library.values(), interval=.02)
    engine = make_host(list(host.library.values()), availability)
    engine.library = host.library
    # Use the actual notification implementation, including its bounded Event.
    import threading
    from types import MethodType
    from engine import AutoVJEngine
    engine._auto_pool_refresh = threading.Event()
    engine._auto_pool_revision = 0
    engine.request_auto_pool_refresh = MethodType(AutoVJEngine.request_auto_pool_refresh, engine)
    engine.running = live
    for role in ("bg", "fg"):
        layer = Layer(f"Auto {role}")
        layer.auto_mode, layer.role = True, role
        engine.layers.append(layer)
    host.engine = engine
    panel = LayerStackPanel(host)
    host.layout().insertWidget(0, panel)
    host._layers_call = lambda name, *args: getattr(panel, name)(*args)
    host._flush_auto_layers_sync = MethodType(MainWindow._flush_auto_layers_sync, host)
    engine.auto_layers_changed = SimpleNamespace(
        emit=lambda indices: MainWindow._on_auto_layers_changed(host, indices))
    panel.rebuild()
    host.resize(1100, 570)
    host.show()
    timer = QTimer(host)
    timer.setInterval(40)
    def tick():
        engine._refresh_auto_layers({"energy": .5})
        for layer in engine.layers:
            if layer.player:
                layer.player.set_active(True)
    timer.timeout.connect(tick)
    timer.start()
    players = []
    try:
        if existing:
            qtbot.waitUntil(lambda: all(lay.player is not None for lay in engine.layers))
            players = [lay.player for lay in engine.layers]
            qtbot.waitUntil(lambda: all(p._frames >= 3 for p in players))
        folder = tmp_path / "new-import"
        folder.mkdir()
        sources = [folder / f"new-{role}.avi" for role in ("bg", "fg")]
        for path, coverage in zip(sources, (COVERAGE_FULL, COVERAGE_PART)):
            video(path, (160, 20, 30))
            with ThreadPoolExecutor(max_workers=1) as worker:
                assert worker.submit(MediaItem(str(path)).ensure_thumbnail).result()
            write_metadata(path, {"clip_tags": [DYNAMIC_LOW, coverage],
                "clip_scanned": True, "clip_score": .2, "dyn_tag_ver": 9},
                kind="video", algorithm_version="dynamic-9")
        before = [p._frames for p in players]
        host._media_wf._import_paths([str(folder)])
        qtbot.waitUntil(lambda: not getattr(host, "_import_in_progress", True), timeout=10000)
        assert not warnings, warnings
        qtbot.waitUntil(lambda: all(str(path) in [c.path for c in lay.clips]
            for path, lay in zip(sources, engine.layers)), timeout=5000)
        def rows_synced():
            return all(str(path) in [grid.item(i).data(Qt.UserRole).path
                for i in range(grid.count())] for path, (_, grid) in zip(sources, panel.rows))
        qtbot.waitUntil(rows_synced, timeout=5000)
        assert all(len(layer.clips) == (4 if existing else 1) for layer in engine.layers)
        assert all(grid.count() == len(layer.clips)
                   for layer, (_, grid) in zip(engine.layers, panel.rows))
        qtbot.waitUntil(lambda: all(not grid.item(i).icon().isNull()
                        for _, grid in panel.rows for i in range(grid.count())))
        if live and existing:
            from panels import PLAY_ROLE
            timer.stop()
            # Two rapid changes must resolve to the latest pool, even on cold icons.
            def no_sync_reads(*args):
                raise AssertionError("synchronous thumbnail lookup during show")
            monkeypatch.setattr(MediaItem, "icon_cached", no_sync_reads)
            for lay in engine.layers:
                for clip in lay.clips:
                    clip.drop_icon_cache()
                lay.clips = list(reversed(lay.clips))
            engine.auto_layers_changed.emit([0, 1])
            for lay in engine.layers:
                lay.clips = lay.clips[1:] + lay.clips[:1]
                lay.cur = 2
            engine.auto_layers_changed.emit([0, 1])
            def matches():
                return all(grid.item(i).data(Qt.UserRole) is lay.clips[i]
                           and bool(grid.item(i).data(PLAY_ROLE)) == (i == 2)
                           and not grid.item(i).icon().isNull()
                           for lay, (_, grid) in zip(engine.layers, panel.rows)
                           for i in range(4))
            qtbot.waitUntil(matches, timeout=5000)
            assert engine.running
        for path, layer in zip(sources, engine.layers):
            other = sources[1] if path == sources[0] else sources[0]
            assert str(other) not in [c.path for c in layer.clips]
        if existing:
            assert [lay.player for lay in engine.layers] == players
            qtbot.waitUntil(lambda: all(p._frames >= n + 3 for p, n in zip(players, before)))
        else:
            players = [lay.player for lay in engine.layers]
            qtbot.waitUntil(lambda: all(p._frames >= 3 for p in players))
            assert all(p.current().pixelColor(80, 45).blue() > 140 for p in players)
        for worker in (getattr(host, "thumb_worker", None),):
            if worker:
                qtbot.waitUntil(lambda: not worker.isRunning(), timeout=5000)
        # Capture the actual layer rows after their deferred production GUI update.
        import os
        target = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
        target.mkdir(exist_ok=True)
        assert host.grab().save(str(target / f"auto-import-{language}-{existing}.png"))
    finally:
        timer.stop()
        availability.close()
        for layer in engine.layers:
            layer.close_all()
        for player in players:
            qtbot.waitUntil(lambda: player.cap is None)
        worker = getattr(host, "import_worker", None)
        if worker:
            assert worker.wait(3000)
        worker = getattr(host, "thumb_worker", None)
        if worker:
            assert worker.wait(3000)
        host.close()
        set_lang(previous)


def test_live_rows_ignore_late_results_and_show_missing_name(tmp_path, qtbot):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QListWidget, QListWidgetItem
    from live_row_icons import LiveRowIcons

    grid = QListWidget()
    qtbot.addWidget(grid)
    grid.main = SimpleNamespace(engine=SimpleNamespace(running=True))
    icons = LiveRowIcons(grid)
    jobs = []
    icons.pool = SimpleNamespace(start=lambda fn, priority: jobs.append(fn))

    def bind(name, color):
        path = tmp_path / name
        path.touch()
        clip = MediaItem(str(path))
        clip.thumb = str(path) + ".png"
        if color:
            image = QImage(20, 20, QImage.Format_RGB32)
            image.fill(color)
            assert image.save(clip.thumb)
        item = QListWidgetItem(grid)
        item.setData(Qt.UserRole, clip)
        icons.bind(grid, item, clip, 20, 20)
        return item

    bind("a.mov", 0xffff0000)
    grid.clear()
    current = bind("b.mov", 0xff0000ff)
    missing = bind("c.mov", None)
    for job in reversed(jobs):
        job()
    qtbot.waitUntil(lambda: not icons.pending)
    assert current.icon().pixmap(20, 20).toImage().pixelColor(0, 0).blue() == 255
    assert missing.text() == "c.mov" and grid.main._live_missing_thumbs
