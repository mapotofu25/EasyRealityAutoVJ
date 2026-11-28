"""An explicit emergency opt-out must never become a trusted content identity."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import shutil
import threading
import zipfile

import pytest
from PIL import Image

from analysis_library import AnalysisLibrary
from analysis_records import apply_video
from analysis_transfer import export_video_companions, import_video_companions
from asset_metadata import MetadataConflict, companion_path, read_metadata, write_metadata
from companion_queue import CompanionQueue
from companion_sync import CompanionSync, records, reuse_video
from data_schema import join_state, split_state
from project_catalog import ProjectCatalog
from thumbnail_cache import cache_path


ANALYSIS = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": ["high"], "clip_score": .8}


def source_with_companion(tmp_path, *, pictures=False):
    source = tmp_path / "clip.mov"
    source.write_bytes(b"old video contents")
    attachments = None
    if pictures:
        import json
        picture = BytesIO()
        Image.new("RGB", (160, 90), "green").save(picture, "JPEG")
        attachments = {"thumbnail.jpg": picture.getvalue(), "thumbnail.json": json.dumps(
            {"version": 1, "width": 160, "height": 90, "has_alpha": False}).encode()}
    write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9", attachments=attachments)
    return source


def state_for(source):
    state = {"library": [str(source)]}
    apply_video(state, str(source), ANALYSIS, verified=False)
    return state


def test_emergency_load_reads_no_source_content_and_restores_valid_picture(tmp_path, monkeypatch):
    source = source_with_companion(tmp_path, pictures=True)
    root = tmp_path / "local"
    original = Path.open
    def guard(path, *args, **kwargs):
        if path == source:
            pytest.fail("Emergency import read source content")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guard)
    library = AnalysisLibrary(root)
    metadata = library.load_companion(source, verify_source=False)
    assert not metadata.verified
    assert metadata.json_component("analysis.json") == ANALYSIS
    assert not library.identity_cache.path.exists()
    with closing(library.connect()) as db:
        assert db.execute("SELECT count(*) FROM assets").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 0
    assert library.status()[0]["status"] == "unverified"
    target = cache_path(str(source), source.stat().st_mtime, root / "thumbs")
    assert target.read_bytes() == metadata.components["thumbnail.jpg"]


@pytest.mark.parametrize("operation", ["reuse", "sync"])
def test_later_strict_action_rejects_same_size_wrong_video_without_promoting_it(tmp_path, operation):
    source = source_with_companion(tmp_path)
    source.write_bytes(b"new video contents")
    root = tmp_path / "local"
    assert reuse_video(str(source), root, verify_source=False) == ANALYSIS
    state = state_for(source)
    operation = import_video_companions if operation == "reuse" else export_video_companions
    result = operation(state, [source], AnalysisLibrary(root))
    assert result["counts"]["failed"] == 1
    assert "different source content" in result["failures"][0]["error"]
    assert state["clip_unverified"][str(source)]
    assert AnalysisLibrary(root).status()[0]["status"] == "unverified"
    with closing(AnalysisLibrary(root).connect()) as db:
        assert db.execute("SELECT count(*) FROM assets").fetchone()[0] == 0


@pytest.mark.parametrize("operation", ["reuse", "sync"])
def test_successful_explicit_verification_clears_marker(tmp_path, operation):
    source = source_with_companion(tmp_path)
    library = AnalysisLibrary(tmp_path / "local")
    library.load_companion(source, verify_source=False)
    state = state_for(source)
    state["clip_roles"] = {str(source): {"fg": False, "bg": True}}
    operation = import_video_companions if operation == "reuse" else export_video_companions
    result = operation(state, [source], library)
    assert not result["failures"]
    assert not state["clip_unverified"]
    assert state["clip_roles"][str(source)] == {"fg": False, "bg": True}
    assert library.load_companion(source).verified
    assert library.status()[0]["status"] == "synced"
    assert ("video", str(source)) in records(state)


@pytest.mark.parametrize("failure", ["size", "container"])
def test_skip_still_rejects_wrong_size_and_corrupt_container(tmp_path, failure):
    source = source_with_companion(tmp_path)
    if failure == "size":
        source.write_bytes(b"shorter")
    else:
        companion_path(source).write_bytes(b"not a metadata ZIP")
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        reuse_video(str(source), tmp_path / "local", verify_source=False)


def test_skip_preserves_manual_conflict_and_trusted_revision(tmp_path):
    source = source_with_companion(tmp_path)
    first = write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9",
                           manual={"choice": 1}, expected_revision=read_metadata(companion_path(source)).revision)
    library = AnalysisLibrary(tmp_path / "local")
    library.load_companion(source)
    other = tmp_path / "sibling.mov"
    other.write_bytes(source.read_bytes())
    write_metadata(other, ANALYSIS, kind="video", algorithm_version="dynamic-9", manual={"choice": 2})
    with pytest.raises(MetadataConflict):
        library.load_companion(other, verify_source=False)
    with closing(library.connect()) as db:
        assert db.execute("SELECT metadata FROM assets").fetchone()[0] == first.payload


def test_unverified_analysis_survives_partition_and_never_resumes_or_force_publishes(tmp_path, monkeypatch):
    source = source_with_companion(tmp_path)
    state = state_for(source)
    parts = split_state(state)
    assert parts.shared["clip_unverified"] == {str(source): True}
    assert join_state(parts) == state
    journal = CompanionQueue(tmp_path / "library/companion-sync.sqlite")
    journal.update({("video", str(source)): (ANALYSIS, {}, "old-task")})
    monkeypatch.setattr(AnalysisLibrary, "publish", lambda *a, **kw: pytest.fail("Published unverified analysis"))
    sync = CompanionSync(tmp_path, state)
    try:
        assert sync._thread is None
        assert not journal.load()
        sync.submit(state, force_video=[str(source)])
        assert not sync._pending and not journal.load()
        assert sync._thread is None
    finally:
        sync.stop()


def test_project_fallback_does_not_lose_unverified_provenance(tmp_path):
    source = source_with_companion(tmp_path)
    catalog = ProjectCatalog(tmp_path / "local")
    trusted = state_for(source)
    trusted.pop("clip_unverified")
    catalog.remember("project", tmp_path / "show.eravjproject", trusted)
    catalog.remember("project", tmp_path / "show.eravjproject", state_for(source))
    restored = {}
    catalog.restore("project", restored)
    assert not restored


def test_project_package_filters_and_relocates_unverified_marker(tmp_path):
    from project_store import ProjectSession
    from project_transfer import export_package, prepare_import
    source = source_with_companion(tmp_path)
    state = state_for(source)
    state["clip_unverified"][str(tmp_path / "unrelated-private-path.mov")] = True
    local = tmp_path / "local"
    local.mkdir()
    session = ProjectSession(local, state)
    package = tmp_path / "show.eravjpack"
    export_package(state, local, session.document, package, mode="collect", scratch=tmp_path / "export")
    result = prepare_import(package, tmp_path / "receiver", {}, tmp_path / "imported",
                            scratch=tmp_path / "staged")
    imported = result["state"]
    relocated = imported["library"][0]
    assert relocated != str(source)
    assert imported["clip_unverified"] == {relocated: True}
    assert imported["clip_scanned"][relocated]
    assert not records(imported)


@pytest.mark.parametrize("move", [False, True])
def test_copy_and_move_skip_source_hashing_but_keep_the_companion(tmp_path, monkeypatch, move):
    source = source_with_companion(tmp_path)
    destination = tmp_path / "imported" / "renamed.mov"
    destination.parent.mkdir()
    shutil.copy2(source, destination)
    if move:
        source.unlink()
    original = Path.open
    def guard(path, *args, **kwargs):
        if path in (source, destination):
            pytest.fail("Emergency copy/move reread video content")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guard)
    root = tmp_path / "local"
    result = reuse_video(str(destination), root, companion_from=str(source), verify_source=False)
    assert result == ANALYSIS
    assert companion_path(destination).read_bytes() == companion_path(source).read_bytes()
    assert AnalysisLibrary(root).status()[0]["status"] == "unverified"
    assert not (root / "library/source-identities.sqlite").exists()


def test_skip_cancels_old_auto_sync_for_this_video_and_allows_other_tasks(tmp_path, monkeypatch):
    source = tmp_path / "old.mov"
    other = tmp_path / "other.mov"
    state = {"library": [str(source)]}
    apply_video(state, str(source), ANALYSIS)
    entered, cancelled, other_done = threading.Event(), threading.Event(), threading.Event()
    def publish(self, path, analysis, **kwargs):
        if path == source:
            entered.set()
            import time
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if kwargs["cancelled"]():
                    cancelled.set()
                    raise InterruptedError("Emergency import superseded background synchronization")
                threading.Event().wait(.01)
            raise TimeoutError("Old automatic synchronization was not cancelled")
        assert path == other
        other_done.set()
        return "synced"
    monkeypatch.setattr(AnalysisLibrary, "publish", publish)
    sync = CompanionSync(tmp_path, {})
    try:
        sync.submit(state)
        assert entered.wait(3)
        apply_video(state, str(source), ANALYSIS, verified=False)
        apply_video(state, str(other), ANALYSIS)
        sync.submit(state, force_video=[str(source), str(other)])
        assert cancelled.wait(3) and other_done.wait(3)
        sync.stop()
        assert not sync._journal.load() and not sync._pending
    finally:
        sync.stop()
