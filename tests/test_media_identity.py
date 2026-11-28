from io import BytesIO
import os
from pathlib import Path
import sqlite3

import pytest

from analysis_library import AnalysisLibrary
from asset_metadata import companion_path, file_identity, read_metadata, write_metadata, MetadataConflict
from media_identity import IdentityCache, file_stamp

ANALYSIS = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": [], "clip_score": .4}


@pytest.fixture
def verified(tmp_path):
    source = tmp_path / "clip.mov"
    source.write_bytes(b"valid video identity fixture")
    write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9", manual={"x": 1})
    assert file_stamp(source) is not None, "Test volume must provide a reliable local change identity"
    root = tmp_path / "local"
    library = AnalysisLibrary(root)
    library.load_companion(source)
    return source, root


def forbid_media_read(monkeypatch, source):
    original = Path.open
    def guard(path, *args, **kwargs):
        if path.resolve() == source.resolve():
            pytest.fail("An unchanged, previously verified video was opened for content reading")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guard)


def test_repeated_load_survives_library_restart_without_reading_media(verified, monkeypatch):
    source, root = verified
    forbid_media_read(monkeypatch, source)
    progress = []
    result = AnalysisLibrary(root).load_companion(source, progress=lambda *p: progress.append(p))
    assert result.verified and result.json_component("analysis.json") == ANALYSIS
    assert progress == [(source.stat().st_size, source.stat().st_size)]


@pytest.mark.parametrize("change", ["inplace_preserve_mtime", "replace_preserve_mtime", "different_size"])
def test_changed_content_cannot_reuse_the_old_identity(verified, change):
    source, root = verified
    before = source.stat()
    if change == "inplace_preserve_mtime":
        source.write_bytes(b"X" * before.st_size)
    elif change == "replace_preserve_mtime":
        replacement = source.with_suffix(".new")
        replacement.write_bytes(b"Y" * before.st_size)
        os.replace(replacement, source)
    else:
        source.write_bytes(b"different length")
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="different source content"):
        AnalysisLibrary(root).load_companion(source)


def test_cache_hit_still_validates_companion_components_and_manual_forks(verified, monkeypatch):
    source, root = verified
    # A valid unrelated manual branch must still raise the existing conflict.
    other = write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9", manual={"x": 2},
                           destination=source.parent / "fork.eravjmeta")
    companion_path(source).write_bytes(other.payload)
    forbid_media_read(monkeypatch, source)
    library = AnalysisLibrary(root)
    with pytest.raises(MetadataConflict):
        library.load_companion(source)
    # A broken container cannot borrow cached verification either.
    companion_path(source).write_bytes(b"broken ZIP")
    import zipfile
    with pytest.raises(zipfile.BadZipFile):
        library.load_companion(source)


def test_raw_reader_without_cache_remains_full_verification(verified, monkeypatch):
    source, _ = verified
    original = Path.open
    reads = []
    def count(path, *args, **kwargs):
        if path == source:
            reads.append(True)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", count)
    read_metadata(companion_path(source), source)
    assert reads == [True]


@pytest.mark.parametrize("failure", ["missing", "corrupt", "unsupported", "unavailable_stamp"])
def test_unusable_cache_falls_back_to_full_verification(verified, monkeypatch, failure):
    import media_identity
    source, root = verified
    cache = root / "library/source-identities.sqlite"
    if failure == "missing":
        cache.unlink()
    elif failure == "corrupt":
        cache.write_bytes(b"bad database")
    elif failure == "unsupported":
        with sqlite3.connect(cache) as db:
            db.execute("PRAGMA user_version=99")
    else:
        monkeypatch.setattr(media_identity, "file_stamp", lambda path: None)
    original = Path.open
    reads = []
    def count(path, *args, **kwargs):
        if path == source:
            reads.append(True)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", count)
    assert AnalysisLibrary(root).load_companion(source).verified
    assert reads == [True]


def test_cancelled_hit_and_change_during_hash_are_not_cached(verified, monkeypatch):
    source, root = verified
    library = AnalysisLibrary(root)
    with pytest.raises(InterruptedError):
        library.load_companion(source, cancelled=lambda: True)
    cache = IdentityCache(root / "new.sqlite")
    before = file_stamp(source)
    changed = dict(before, changed=before["changed"] + 1)
    stamps = iter((before, changed))
    monkeypatch.setattr("media_identity.file_stamp", lambda path: next(stamps))
    with pytest.raises(ValueError, match="changed during verification"):
        cache.identity(source, lambda: file_identity(source))
    assert not cache.path.exists()


def test_newly_published_analysis_already_populates_fast_identity(tmp_path, monkeypatch):
    source = tmp_path / "new.mov"
    source.write_bytes(b"new analysis source")
    root = tmp_path / "local"
    assert AnalysisLibrary(root).publish(source, ANALYSIS, kind="video", algorithm_version="dynamic-9") == "synced"
    forbid_media_read(monkeypatch, source)
    assert AnalysisLibrary(root).load_companion(source).verified


def test_thumbnail_backfill_uses_verified_identity(verified, monkeypatch):
    from PIL import Image
    from thumbnail_cache import restore_companion
    source, root = verified
    image = BytesIO()
    Image.new("RGB", (32, 20), "red").save(image, "JPEG")
    previous = read_metadata(companion_path(source))
    import json
    write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9", manual={"x": 1},
        expected_revision=previous.revision, attachments={"thumbnail.jpg": image.getvalue(),
        "thumbnail.json": json.dumps({"version": 1, "width": 32, "height": 20, "has_alpha": False}).encode()})
    forbid_media_read(monkeypatch, source)
    assert restore_companion(source, root).is_file()


def test_repeated_load_does_not_rewrite_identical_local_rows(verified):
    source, root = verified
    database = root / "library/media.sqlite"
    before = database.stat().st_mtime_ns
    AnalysisLibrary(root).load_companion(source)
    assert database.stat().st_mtime_ns == before


def test_unchanged_thumbnail_restore_does_not_rewrite_cache(verified, monkeypatch):
    from PIL import Image
    from thumbnail_cache import restore
    import json
    source, root = verified
    picture = BytesIO()
    Image.new("RGB", (32, 20), "red").save(picture, "JPEG")
    previous = read_metadata(companion_path(source))
    metadata = write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9", manual={"x": 1},
        expected_revision=previous.revision, attachments={"thumbnail.jpg": picture.getvalue(),
        "thumbnail.json": json.dumps({"version": 1, "width": 32, "height": 20, "has_alpha": False}).encode()})
    first = restore(source, root, metadata)
    before = first.stat().st_mtime_ns
    def forbid_write(*args, **kwargs):
        pytest.fail("An unchanged thumbnail was rewritten")
    monkeypatch.setattr("thumbnail_cache.atomic_write_bytes", forbid_write)
    assert restore(source, root, metadata) == first
    assert first.stat().st_mtime_ns == before
