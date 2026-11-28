from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

import media_manager as mm

pytestmark = pytest.mark.gui


@pytest.fixture
def source(tmp_path, monkeypatch, qtbot):
    cache = tmp_path / "thumbs"
    cache.mkdir()
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    # Keep the negative lookup alive throughout each test without sleeping.
    monkeypatch.setattr(mm.MediaItem, "_THUMB_TTL", 600)
    path = tmp_path / "素材.png"
    image = QImage(160, 90, QImage.Format_ARGB32)
    image.fill(QColor(20, 130, 80, 100))
    assert image.save(str(path), "PNG")
    return path


def run_worker(worker, qtbot):
    with qtbot.waitSignal(worker.done, timeout=5000) as signal:
        worker.start()
    assert worker.wait(1000)
    return signal.args


def test_backfill_waits_for_show_stop_and_remains_cancellable(source, qtbot, monkeypatch):
    item = mm.MediaItem(str(source))
    busy = [True]
    calls = []
    original = item.ensure_thumbnail
    def generate():
        calls.append(True)
        return original()
    monkeypatch.setattr(item,'ensure_thumbnail',generate)
    worker = mm.ThumbBackfillWorker([item],should_pause=lambda: busy[0])
    worker.start()
    qtbot.wait(150)
    assert not calls
    with qtbot.waitSignal(worker.done,timeout=5000):
        busy[0] = False
    assert worker.wait(1000)
    assert calls and item.resolve_thumb()
    item2 = mm.MediaItem(str(source)+'missing')
    worker2 = mm.ThumbBackfillWorker([item2],should_pause=lambda: True)
    worker2.start()
    qtbot.wait(150)
    worker2.requestInterruption()
    assert worker2.wait(1000)


@pytest.mark.parametrize("accessor", ["icon_cached", "icon", "pixmap"])
def test_fast_backfill_invalidates_missing_path_and_empty_image(source, qtbot, accessor):
    item = mm.MediaItem(str(source))
    read = getattr(item, accessor)
    assert read(120, 68).isNull()
    assert not item._icons and not item._pix
    worker = mm.ThumbBackfillWorker([item])
    assert run_worker(worker, qtbot) == [1]
    assert worker.completed_paths == [str(source)]
    assert not QImage(item.thumb).isNull()
    item.drop_icon_cache()  # The GUI completion callbacks use this method.
    assert not read(120, 68).isNull()


@pytest.mark.parametrize("worker_type", [mm.ThumbWorker, mm.ThumbBackfillWorker])
def test_corrupt_cache_is_regenerated_from_source(source, qtbot, worker_type):
    original = source.read_bytes()
    item = mm.MediaItem(str(source))
    Path(item.thumb).write_bytes(b"incomplete PNG")
    assert item.icon_cached(120, 68).isNull()
    worker = worker_type([item])
    run_worker(worker, qtbot)
    item.drop_icon_cache()
    assert not QImage(item.thumb).isNull()
    assert not item.icon_cached(120, 68).isNull()
    assert source.read_bytes() == original


def test_backfill_skips_readable_cache_and_reports_only_success(source, qtbot, monkeypatch):
    good = mm.MediaItem(str(source))
    assert QImage(str(source)).save(good.thumb, "PNG")
    monkeypatch.setattr(good, "ensure_thumbnail", lambda: pytest.fail("Readable cache must be reused"))
    missing = mm.MediaItem(str(source.parent / "missing.png"))
    worker = mm.ThumbBackfillWorker([good, missing])
    assert run_worker(worker, qtbot) == [0]
    assert worker.completed_paths == []


def test_validation_checks_both_extensions_and_gui_never_decodes_source(source, qtbot, monkeypatch):
    item = mm.MediaItem(str(source.with_suffix(".mov")))
    jpg, png = item._thumb_path(".jpg"), item._thumb_path(".png")
    assert QImage(str(source)).convertToFormat(QImage.Format_RGB32).save(jpg, "JPG")
    Path(png).write_bytes(b"corrupt PNG with a valid JPEG beside it")
    item._av_no_alpha = True
    worker = mm.ThumbWorker([item])
    run_worker(worker, qtbot)
    assert not Path(png).exists()
    assert item.thumb == jpg

    def reject_decode(*args, **kwargs):
        pytest.fail("GUI must not decode source media or validate cached pixels")

    monkeypatch.setattr(mm, "_av_probe_alpha", reject_decode)
    monkeypatch.setattr(mm, "QImage", reject_decode)
    item.drop_icon_cache()
    assert item.ensure_thumbnail() == jpg
    assert not item.icon_cached(120, 68).isNull()
