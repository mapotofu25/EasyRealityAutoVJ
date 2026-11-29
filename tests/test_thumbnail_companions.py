import io
import json
import shutil
import zipfile

import pytest
from PIL import Image

from analysis_library import AnalysisLibrary
from asset_metadata import companion_path, read_metadata, write_metadata
from thumbnail_cache import cache_path, collect, restore


@pytest.fixture
def video(tmp_path):
    source = tmp_path / "素材.mov"
    source.write_bytes(b"unchanged media content")
    root = tmp_path / "machine-a"
    analysis = {"clip_tags": ["high"], "clip_score": .8, "clip_scanned": True, "dyn_tag_ver": 9}
    return source, root, analysis


def picture(source, root, alpha):
    ext = ".png" if alpha else ".jpg"
    target = cache_path(str(source), source.stat().st_mtime, root / "thumbs", ext)
    target.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA" if alpha else "RGB", (160, 90), (10, 80, 150, 90) if alpha else (10, 80, 150)).save(target)
    return target


@pytest.mark.parametrize("alpha", [False, True])
def test_thumbnail_survives_move_and_analysis_updates(video, tmp_path, alpha):
    source, root, analysis = video
    original = picture(source, root, alpha)
    library = AnalysisLibrary(root)
    assert library.publish(source, analysis, kind="video", algorithm_version="dynamic-9") == "synced"
    metadata = read_metadata(companion_path(source), source)
    assert metadata.manifest["min_reader_version"] == 2
    assert metadata.manifest["components"]["thumbnail.json"]["algorithm_version"] == "thumbnail-v1"
    assert metadata.json_component("thumbnail.json")["has_alpha"] is alpha
    original.unlink()
    changed = {**analysis, "clip_score": .3}
    library.publish(source, changed, kind="video", algorithm_version="dynamic-9")
    moved = tmp_path / "another-drive" / "renamed.mov"
    moved.parent.mkdir()
    shutil.copy2(source, moved)
    shutil.copy2(companion_path(source), companion_path(moved))
    destination = tmp_path / "machine-b"
    loaded = AnalysisLibrary(destination).load_companion(moved)
    restored = cache_path(str(moved), moved.stat().st_mtime, destination / "thumbs", original.suffix)
    assert restored.read_bytes() == loaded.components["thumbnail" + original.suffix]
    assert loaded.json_component("analysis.json")["clip_score"] == .3
    with Image.open(restored) as image:
        assert image.size == (160, 90)
        if alpha:
            assert image.getpixel((0, 0))[3] == 90


def test_broken_optional_image_does_not_discard_analysis(video):
    source, root, analysis = video
    picture(source, root, False)
    attachments = collect(source, root)
    write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9", attachments=attachments)
    target = companion_path(source)
    with zipfile.ZipFile(target) as package:
        entries = {name: package.read(name) for name in package.namelist()}
    entries["thumbnail.jpg"] = b"corrupted optional image"
    with zipfile.ZipFile(target, "w") as package:
        for name, value in entries.items():
            package.writestr(name, value)
    metadata = AnalysisLibrary(root / "fresh").load_companion(source)
    assert metadata.json_component("analysis.json") == analysis
    assert "thumbnail.jpg" in metadata.component_errors
    assert restore(source, root / "fresh", metadata) is None


def test_old_format_missing_thumbnail_and_invalid_picture_are_safe(video):
    source, root, analysis = video
    write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9")
    metadata = read_metadata(companion_path(source), source)
    assert metadata.manifest["min_reader_version"] == 1
    assert restore(source, root, metadata) is None

    invalid = cache_path(str(source), source.stat().st_mtime, root / "thumbs")
    invalid.parent.mkdir(parents=True)
    invalid.write_bytes(b"not a JPEG")
    assert collect(source, root) == {}
    # Well-checksummed oversized images still fail image dimension validation.
    memory = io.BytesIO()
    Image.new("RGB", (1025, 1)).save(memory, format="JPEG")
    attachments = {"thumbnail.jpg": memory.getvalue(), "thumbnail.json": json.dumps(
        {"version": 1, "has_alpha": False, "width": 1025, "height": 1}).encode()}
    metadata = write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9",
                              attachments=attachments, expected_revision=metadata.revision)
    assert restore(source, root, metadata) is None


def test_bad_png_internal_checksum_is_optional(video):
    source, root, analysis = video
    picture(source, root, True)
    attachments = collect(source, root)
    broken = bytearray(attachments["thumbnail.png"])
    broken[broken.index(b"IDAT") + 5] ^= 1
    attachments["thumbnail.png"] = bytes(broken)
    write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9", attachments=attachments)
    destination = root / "fresh"
    metadata = AnalysisLibrary(destination).load_companion(source)
    assert metadata.json_component("analysis.json") == analysis
    assert not list((destination / "thumbs").glob("*"))


def test_readonly_retry_preserves_thumbnail_without_cache(video, monkeypatch):
    import analysis_library
    source, root, analysis = video
    original = picture(source, root, False)
    library = AnalysisLibrary(root)
    real_write = analysis_library.atomic_write_bytes

    def deny_external(path, payload):
        if path == companion_path(source):
            raise PermissionError("readonly fixture")
        return real_write(path, payload)

    with monkeypatch.context() as patch:
        patch.setattr(analysis_library, "atomic_write_bytes", deny_external)
        assert library.publish(source, analysis, kind="video", algorithm_version="dynamic-9") == "pending"
    original.unlink()
    assert library.publish(source, analysis, kind="video", algorithm_version="dynamic-9") == "synced"
    assert "thumbnail.jpg" in read_metadata(companion_path(source), source).components


def test_late_thumbnail_requests_sync_without_reanalysis(video, monkeypatch):
    import threading
    from companion_sync import CompanionSync
    source, root, analysis = video
    path = str(source)
    state = {"clip_scanned": {path: True}, "clip_tags": {path: analysis["clip_tags"]},
             "clip_score": {path: .8}, "dyn_tag_ver": 9}
    sync = CompanionSync(root, state)
    finished = threading.Event()
    real_publish = AnalysisLibrary.publish

    def publish(*args, **kwargs):
        result = real_publish(*args, **kwargs)
        finished.set()
        return result

    monkeypatch.setattr(AnalysisLibrary, "publish", publish)
    try:
        sync.submit(state)
        assert sync._thread is None
        picture(source, root, False)
        sync.submit(state, force_video=[path])
        assert finished.wait(5), "Thumbnail completion did not trigger companion synchronization"
        assert "thumbnail.jpg" in read_metadata(companion_path(source), source).components
    finally:
        sync.stop()


def test_analysis_only_companion_does_not_hash_media_for_missing_thumbnail(video, monkeypatch):
    import asset_metadata
    from thumbnail_cache import restore_companion
    source, root, analysis = video
    write_metadata(source, analysis, kind='video', algorithm_version='dynamic-9')
    def no_hash(*args, **kwargs):
        pytest.fail('A sidecar without thumbnail must not reread the video')
    monkeypatch.setattr(asset_metadata, 'file_identity', no_hash)
    assert restore_companion(source, root) is None


def test_existing_legacy_thumbnail_is_reused_without_source_decoding(video, tmp_path):
    from thumbnail_cache import restore_legacy_cache
    source, root, _ = video
    old = picture(source, root, True)
    destination = tmp_path/'new-machine'
    restored = restore_legacy_cache(source,source.stat().st_mtime,destination,old.parent)
    assert restored.read_bytes() == old.read_bytes()
    assert restored.parent == destination/'thumbs'
    old.write_bytes(b'broken picture')
    assert restore_legacy_cache(source,source.stat().st_mtime,destination,old.parent) is None
