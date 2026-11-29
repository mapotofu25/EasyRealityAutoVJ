"""Folder/file import through the real worker, companion store and Qt callbacks."""
import io
from pathlib import Path
import shutil
from types import SimpleNamespace
import threading
import time

import pytest
from PIL import Image
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QVBoxLayout, QWidget

from media_workflows import MediaWorkflowController

pytestmark = pytest.mark.gui


def test_reimport_folder_reuses_verified_results_without_reading_video(qtbot, tmp_path, monkeypatch):
    from asset_metadata import write_metadata
    from media_import import ImportWorker
    folder = tmp_path / "clips"
    folder.mkdir()
    source = folder / "clip.mov"
    source.write_bytes(b"previously analyzed media" * 1000)
    analysis = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": ["high"], "clip_score": .8}
    write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9")

    def import_folder():
        worker = ImportWorker([str(folder)])
        items, failures = [], []
        worker.batch.connect(items.extend)
        worker.companion_failed.connect(failures.append)
        with qtbot.waitSignal(worker.done, timeout=5000) as result:
            worker.start()
        assert worker.wait(1000)
        assert result.args == [1, 0] and not failures
        assert items[0]._portable_analysis == analysis

    import_folder()
    original = Path.open
    def guard(path, *args, **kwargs):
        if path.resolve() == source.resolve():
            pytest.fail("Repeated folder import reread a previously verified video")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guard)
    import_folder()


class ImportHost(QWidget):
    def __init__(self, cfg, directory):
        super().__init__()
        self.cfg, self.directory = cfg, directory
        self.library, self._import_new = {}, []
        self.engine = SimpleNamespace(running=False)
        self.thumb_bar, self.lbl_status = QProgressBar(), QLabel()
        self.btn_skip_verification = QPushButton()
        self.btn_skip_verification.setObjectName("skipImportVerification")
        self.btn_skip_verification.hide()
        self.lbl_lib_count, self.grid = QLabel(), QListWidget()
        layout = QVBoxLayout(self)
        for widget in (self.lbl_status, self.btn_skip_verification, self.thumb_bar, self.grid, self.lbl_lib_count):
            layout.addWidget(widget)
        self._media_wf = MediaWorkflowController(self)
        self.btn_skip_verification.clicked.connect(self._media_wf._skip_import_verification)

    def library_dir(self):
        return str(self.directory)

    def _get_import_strategy(self):
        return "link"

    def _copy_into_lib_silent(self, *args):
        return self._media_wf._copy_into_lib_silent(*args)

    def _on_import_scanned(self, n):
        self._media_wf._on_import_scanned(n)

    def _on_import_progress(self, *args):
        self._media_wf._on_import_progress(*args)

    def _on_import_batch(self, items):
        self._media_wf._on_import_batch(items)

    def _on_import_done(self, *args):
        self._media_wf._on_import_done(*args)

    def _on_import_failed(self, message):
        raise AssertionError(message)

    def _append_grid_items(self, items):
        for item in items:
            self.grid.addItem(QListWidgetItem(item.icon_cached(120, 68), item.name))

    def refresh_grid(self, **kwargs):
        self.lbl_lib_count.setText(str(len(self.library)))

    def _fill_tag_combo(self):
        pass

    def _thumbs_done(self):
        self._media_wf._thumbs_done()

    def _on_thumb_progress(self, done, total):
        self._media_wf._on_thumb_progress(done, total)


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("folder", [True, False])
def test_import_reuses_companion_and_reports_before_next_file(qtbot, tmp_path, monkeypatch,
                                                            config_factory, language, folder):
    import companion_sync
    import media_manager as mm
    from app_paths import runtime_root, storage_join
    from asset_metadata import write_metadata
    from i18n import lang, set_lang
    from thumbnail_cache import collect

    cfg = config_factory()
    cache = Path(storage_join(str(runtime_root()), "thumbs"))
    cache.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    previous = lang()
    set_lang(language)
    source_dir = tmp_path / "素材"
    source_dir.mkdir()
    sources = [source_dir / name for name in ("a.mov", "b.mov")]
    analysis = {"clip_tags": ["high"], "clip_score": .8, "clip_scanned": True, "dyn_tag_ver": 9}
    image = io.BytesIO()
    Image.new("RGBA", (160, 90), (30, 80, 150, 180)).save(image, "PNG")
    for source in sources:
        source.write_bytes(b"video identity fixture" * 100000)
        item = mm.MediaItem(str(source))
        Path(item._thumb_path(".png")).write_bytes(image.getvalue())
        write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9",
                       attachments=collect(source, runtime_root()))
        Path(item._thumb_path(".png")).unlink()

    unexpected_decodes = []

    def no_decode(*args, **kwargs):
        unexpected_decodes.append(True)
        raise AssertionError("Importing verified analysis and images must not decode media")

    monkeypatch.setattr("av.open", no_decode)
    monkeypatch.setattr(mm.cv2, "VideoCapture", no_decode)
    release_second = threading.Event()
    reuse = companion_sync.reuse_video

    def controlled_reuse(path, *args, **kwargs):
        if Path(path) == sources[1]:
            kwargs["progress"](50, 100)
            if not release_second.wait(5):
                raise TimeoutError("Test did not release second import")
        return reuse(path, *args, **kwargs)

    monkeypatch.setattr(companion_sync, "reuse_video", controlled_reuse)
    host = ImportHost(cfg, tmp_path / "linked-library")
    qtbot.addWidget(host)
    host.show()
    try:
        paths = [str(source_dir)] if folder else [str(source) for source in sources]
        host._media_wf._import_paths(paths)
        qtbot.waitUntil(lambda: len(host.library) == 1 and host.thumb_bar.value() == 150, timeout=5000)
        assert host.grid.count() == 1
        assert not host.grid.item(0).icon().isNull()
        assert host.thumb_bar.maximum() == 200
        assert "1/2" in host.thumb_bar.text() and "75%" in host.thumb_bar.text()
        assert "b.mov" in host.lbl_status.text() and "50%" in host.lbl_status.text()
        assert ("Verifying" in host.lbl_status.text()) is (language == "en")
        assert host.lbl_status.property("_i18nDynamic")
        assert host._import_worker.isRunning()
        assert all(item.scanned and item.score == .8 for item in host.library.values())
        release_second.set()
        qtbot.waitUntil(lambda: not host._import_worker.isRunning() and len(host.library) == 2, timeout=5000)
        qtbot.waitUntil(lambda: hasattr(host, "thumb_worker") and not host.thumb_worker.isRunning(), timeout=5000)
        assert all(item.scanned and item.tags == ["high"] for item in host.library.values())
        assert not unexpected_decodes
        assert all(cfg.data["clip_scanned"][str(source)] for source in sources)
    finally:
        release_second.set()
        if getattr(host, "_import_worker", None):
            host._import_worker.stop()
            assert host._import_worker.wait(5000)
        if getattr(host, "thumb_worker", None):
            assert host.thumb_worker.wait(5000)
        set_lang(previous)


def test_progress_includes_skipped_files_and_thumbnail_range(qtbot, tmp_path):
    import media_manager as mm

    source = tmp_path / "existing.mov"
    source.write_bytes(b"duplicate")
    worker = mm.ImportWorker([str(source)], existing={str(source)})
    progress = []
    worker.progress.connect(lambda *args: progress.append(args))
    with qtbot.waitSignal(worker.done, timeout=5000) as result:
        worker.start()
    assert worker.wait(1000)
    assert result.args == [0, 1]
    assert progress[-1] == (1, 1, str(source), -1)
    host = SimpleNamespace(thumb_bar=QProgressBar())
    MediaWorkflowController(host)._on_thumb_progress(150, 279)
    assert host.thumb_bar.maximum() == 279 and host.thumb_bar.value() == 150
    assert "150/279" in host.thumb_bar.text()


def test_import_cancel_during_identity_keeps_completed_batch(qtbot, tmp_path, monkeypatch):
    import companion_sync
    import media_manager as mm

    sources = [tmp_path / name for name in ("first.mov", "second.mov")]
    for source in sources:
        source.write_bytes(b"fixture")
    worker = mm.ImportWorker([str(source) for source in sources])
    batches, progress = [], []
    first_delivered = threading.Event()
    def delivered(batch):
        batches.extend(batch)
        first_delivered.set()
    worker.batch.connect(delivered)
    worker.progress.connect(lambda *args: progress.append(args))

    def reuse(path, *args, **kwargs):
        if Path(path) == sources[1]:
            assert first_delivered.wait(3)
            worker.stop()
            raise InterruptedError("Cancelled verification")
        return None

    monkeypatch.setattr(companion_sync, "reuse_video", reuse)
    with qtbot.waitSignal(worker.done, timeout=5000) as result:
        worker.start()
    assert worker.wait(1000)
    assert result.args == [1, 0]
    assert [item.path for item in batches] == [str(sources[0])]
    assert not any(done == 2 for done, total, path, fraction in progress)


@pytest.mark.parametrize("strategy", ["copy", "move"])
def test_relocated_import_preserves_verified_analysis_and_progress(qtbot, tmp_path, strategy):
    import media_manager as mm
    from asset_metadata import companion_path, read_metadata, write_metadata

    source = tmp_path / "source.mov"
    source.write_bytes(b"video identity" * 100000)
    analysis = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": [], "clip_score": .4}
    write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9")
    destination = tmp_path / "library"

    def copy(src, directory, move):
        target = Path(directory) / Path(src).name
        shutil.copy2(src, target)
        if move:
            Path(src).unlink()
        return str(target)

    worker = mm.ImportWorker([str(source)], strategy, str(destination), copy_fn=copy)
    items, progress, failures = [], [], []
    worker.batch.connect(items.extend)
    worker.progress.connect(lambda done, total, path, percent: progress.append(percent))
    worker.companion_failed.connect(failures.append)
    with qtbot.waitSignal(worker.done, timeout=5000) as result:
        worker.start()
    assert worker.wait(1000)
    assert result.args == [1, 0] and not failures
    assert items[0]._portable_analysis == analysis
    target = destination / source.name
    assert read_metadata(companion_path(target), target).verified
    assert source.exists() is (strategy == "copy")
    percentages = [value for value in progress if value >= 0]
    assert percentages == sorted(percentages) and percentages[-1] == 99


def test_bad_companion_keeps_media_and_reports_reason(qtbot, tmp_path):
    import media_manager as mm
    from asset_metadata import write_metadata

    source = tmp_path / "changed.mov"
    source.write_bytes(b"original")
    write_metadata(source, {"clip_scanned": True, "dyn_tag_ver": 9},
                   kind="video", algorithm_version="dynamic-9")
    source.write_bytes(b"different content")
    worker = mm.ImportWorker([str(source)])
    items, failures = [], []
    worker.batch.connect(items.extend)
    worker.companion_failed.connect(failures.append)
    with qtbot.waitSignal(worker.done, timeout=5000) as result:
        worker.start()
    assert worker.wait(1000)
    assert result.args == [1, 0] and len(items) == 1
    assert not items[0].scanned and not getattr(items[0], "_portable_analysis", None)
    assert failures and "different source content" in failures[0]


def test_queued_import_completion_cannot_restart_workers_during_close():
    # No other host fields are available: late callbacks must return before
    # touching widgets, saving state, showing a dialog or creating a worker.
    workflow = MediaWorkflowController(SimpleNamespace(_closing=True))
    workflow._on_import_scanned(279)
    workflow._on_import_progress(47, 279, "clip.mov", 50)
    workflow._on_import_batch([object()])
    workflow._on_import_done(47, 0)
    workflow._on_import_failed("cancelled")
    workflow._on_thumb_progress(1, 47)
    workflow._thumbs_done()
    workflow._on_backfill_progress(1, 47)
    workflow._on_backfill_done(1)
    workflow._finish_alpha_migration(1, 0)
    workflow._start_thumb_backfill()
    workflow._start_alpha_migration()
    workflow._skip_import_verification()


@pytest.mark.parametrize("language", ["zh", "en"])
def test_skip_button_interrupts_inflight_hashes_and_does_not_publish_or_repeat_next_import(
        qtbot, tmp_path, monkeypatch, config_factory, language):
    import asset_metadata
    import companion_sync
    import media_manager as mm
    from app_paths import runtime_root, storage_join
    from i18n import lang, set_lang
    from thumbnail_cache import collect

    cfg = config_factory()
    cache = Path(storage_join(str(runtime_root()), "thumbs"))
    cache.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mm, "THUMB_DIR", str(cache))
    folder = tmp_path / "clips"
    folder.mkdir()
    sources = [folder / f"clip{index}.mov" for index in range(4)]
    analysis = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": ["high"], "clip_score": .8}
    for source in sources:
        source.write_bytes(b"previously analyzed video" * 1000)
        item = mm.MediaItem(str(source))
        Image.new("RGBA", (160, 90), (30, 80, 150, 180)).save(item._thumb_path(".png"))
        asset_metadata.write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9",
                                      attachments=collect(source, runtime_root()))
        Path(item._thumb_path(".png")).unlink()

    entered, lock = set(), threading.Lock()
    identity = asset_metadata.file_identity
    def slow_hash(source, cancelled=None, *, progress=None, identity_cache=None):
        if identity_cache is not None:
            return identity(source, cancelled, progress=progress, identity_cache=identity_cache)
        with lock:
            entered.add(str(source))
        if progress:
            progress(50, 100)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancelled and cancelled():
                raise InterruptedError("User skipped content verification")
            threading.Event().wait(.01)
        raise TimeoutError("Skip did not interrupt the in-flight hash")

    monkeypatch.setattr(asset_metadata, "file_identity", slow_hash)
    previous = lang()
    set_lang(language)
    host = ImportHost(cfg, tmp_path / "linked-library")
    qtbot.addWidget(host)
    host.show()
    try:
        assert host.btn_skip_verification.isHidden()
        host._media_wf._import_paths([str(source) for source in sources[:3]])
        qtbot.waitUntil(lambda: len(entered) == 2, timeout=3000)
        assert host.btn_skip_verification.isVisible() and host.btn_skip_verification.isEnabled()
        assert host.btn_skip_verification.text() == ("跳过校验" if language == "zh" else "Skip verification")
        host.btn_skip_verification.click()
        assert host._import_worker.verification_skipped
        assert not host.btn_skip_verification.isEnabled()
        qtbot.waitUntil(lambda: not host._import_in_progress, timeout=5000)
        assert host._import_worker.wait(1000)
        qtbot.waitUntil(lambda: hasattr(host, "thumb_worker") and not host.thumb_worker.isRunning(), timeout=5000)
        assert len(host.library) == 3 and len(entered) == 2
        assert not host._import_companion_errors
        assert host.btn_skip_verification.isHidden()
        assert all(item.scanned and item.score == .8 for item in host.library.values())
        assert all(not item._portable_verified for item in host.library.values())
        assert set(cfg.data["clip_unverified"]) == {str(source) for source in sources[:3]}
        assert ("3 个素材未校验" if language == "zh" else "3 media files unverified") in host.lbl_status.text()
        assert not cfg.companions._pending
        assert not cfg.companions._journal.load()
        assert not (runtime_root() / "library/source-identities.sqlite").exists()
        assert all(not host.grid.item(index).icon().isNull() for index in range(3))

        # Another import starts in the normal mode, with the same control enabled.
        monkeypatch.setattr(asset_metadata, "file_identity", identity)
        release = threading.Event()
        reuse = companion_sync.reuse_video
        def wait_then_reuse(*args, **kwargs):
            assert release.wait(5)
            assert kwargs["verify_source"] is True
            return reuse(*args, **kwargs)
        monkeypatch.setattr(companion_sync, "reuse_video", wait_then_reuse)
        try:
            host._media_wf._import_paths([str(sources[3])])
            assert not host._import_worker.verification_skipped
            assert host.btn_skip_verification.isVisible() and host.btn_skip_verification.isEnabled()
            assert host.btn_skip_verification.text() == ("跳过校验" if language == "zh" else "Skip verification")
            release.set()
            qtbot.waitUntil(lambda: not host._import_in_progress, timeout=5000)
            assert host._import_worker.wait(1000)
            assert str(sources[3]) not in cfg.data["clip_unverified"]
            assert host.library[str(sources[3])]._portable_verified
        finally:
            release.set()
    finally:
        host._import_worker.stop()
        assert host._import_worker.wait(5000)
        if getattr(host, "thumb_worker", None):
            assert host.thumb_worker.wait(5000)
        set_lang(previous)


def test_import_failure_hides_emergency_button(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    button, bar, status = QPushButton(), QProgressBar(), QLabel()
    host = SimpleNamespace(btn_skip_verification=button, thumb_bar=bar, lbl_status=status,
                           _import_in_progress=True)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    button.show()
    MediaWorkflowController(host)._on_import_failed("fixture failure")
    assert button.isHidden() and not host._import_in_progress


@pytest.mark.parametrize("foreground", ["import", "thumbnails"])
def test_background_progress_cannot_overwrite_active_import(qtbot, foreground):
    bar = QProgressBar()
    bar.setRange(0, 27900)
    bar.setValue(1150)
    bar.setFormat("import 11/279")
    host = SimpleNamespace(thumb_bar=bar, _import_in_progress=foreground == "import",
                           thumb_worker=SimpleNamespace(isRunning=lambda: foreground == "thumbnails"))
    workflow = MediaWorkflowController(host)
    workflow._on_backfill_progress(4, 7)
    assert (bar.maximum(), bar.value(), bar.format()) == (27900, 1150, "import 11/279")
    if foreground == "import":
        workflow._on_thumb_progress(4, 7)
        assert (bar.maximum(), bar.value()) == (27900, 1150)


def test_verification_runs_two_at_a_time_with_monotonic_progress(qtbot, tmp_path, monkeypatch):
    import companion_sync
    import media_manager as mm

    sources = [tmp_path / f"{index}.mov" for index in range(6)]
    for source in sources:
        source.write_bytes(b"fixture")
    lock, release = threading.Lock(), threading.Event()
    active = peak = entered = 0

    def verify(path, *args, **kwargs):
        nonlocal active, peak, entered
        with lock:
            active += 1
            peak = max(peak, active)
            entered += 1
        try:
            kwargs["progress"](50, 100)
            assert release.wait(5)
            kwargs["progress"](100, 100)
        finally:
            with lock:
                active -= 1
        return None

    monkeypatch.setattr(companion_sync, "reuse_video", verify)
    worker = mm.ImportWorker([str(source) for source in sources])
    values = []
    worker.progress.connect(lambda done, total, path, part: values.append(done * 100 + max(0, part)))
    worker.start()
    try:
        qtbot.waitUntil(lambda: entered == 2, timeout=3000)
        assert peak == 2 and entered == 2
        with qtbot.waitSignal(worker.done, timeout=5000) as result:
            release.set()
        assert worker.wait(1000)
        assert result.args == [6, 0]
        assert entered == 6 and peak == 2 and active == 0
        assert values == sorted(values) and values[-1] == 600
    finally:
        release.set()
        worker.stop()
        assert worker.wait(5000)
