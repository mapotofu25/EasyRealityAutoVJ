from contextlib import closing
from io import BytesIO
from pathlib import Path
import zipfile

import pytest

from analysis_library import AnalysisLibrary
from asset_metadata import companion_path, read_metadata, write_metadata
from atomic_io import atomic_write_bytes

ANALYSIS = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": [], "clip_score": .4}


def assert_consistent(library, expected):
    with closing(library.connect()) as db:
        payload = db.execute("SELECT metadata FROM assets").fetchone()[0]
        stored = read_metadata(BytesIO(payload))
        assert stored.revision == expected.revision
        assert payload == expected.payload
        assert db.execute("SELECT revision FROM locations").fetchone()[0] == stored.revision
        history = db.execute("SELECT metadata FROM revisions WHERE revision=?", (stored.revision,)).fetchone()[0]
        assert history == payload


@pytest.mark.parametrize("operation", ["load", "unchanged_publish"])
def test_reader_stores_the_verified_snapshot_despite_concurrent_replacement(tmp_path, monkeypatch, operation):
    import analysis_library
    source = tmp_path / "clip.mov"
    source.write_bytes(b"test media")
    first = write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9", manual={"x": 1})
    library = AnalysisLibrary(tmp_path / "local")
    original = analysis_library.read_metadata
    replaced = []
    def read_then_replace(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if path == companion_path(source) and not replaced:
            replaced.append(True)
            write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9",
                           manual={"x": 2}, expected_revision=first.revision)
        return result
    monkeypatch.setattr(analysis_library, "read_metadata", read_then_replace)
    if operation == "load":
        result = library.load_companion(source)
        assert result.revision == first.revision
    else:
        assert library.publish(source, ANALYSIS, kind="video", algorithm_version="dynamic-9",
                               manual={"x": 1}) == "synced"
    assert read_metadata(companion_path(source)).revision != first.revision
    assert_consistent(library, first)


def test_writer_result_remains_consistent_when_staging_file_is_replaced(tmp_path, monkeypatch):
    import analysis_library
    source = tmp_path / "clip.mov"
    source.write_bytes(b"test media")
    library = AnalysisLibrary(tmp_path / "local")
    original = analysis_library.write_metadata
    written = []
    def write_then_replace(*args, **kwargs):
        result = original(*args, **kwargs)
        written.append(result)
        later = dict(kwargs, manual={"x": 2}, expected_revision=result.revision)
        original(*args, **later)
        return result
    monkeypatch.setattr(analysis_library, "write_metadata", write_then_replace)
    assert library.publish(source, ANALYSIS, kind="video", algorithm_version="dynamic-9",
                           manual={"x": 1}) == "synced"
    assert_consistent(library, written[0])
    assert read_metadata(companion_path(source)).revision == written[0].revision


def test_reuse_copies_only_the_verified_bytes(tmp_path, monkeypatch):
    import asset_metadata
    from companion_sync import reuse_video
    origin, source, unrelated = [tmp_path / name for name in ("old.mov", "new.mov", "other.mov")]
    origin.write_bytes(b"same media")
    source.write_bytes(b"same media")
    unrelated.write_bytes(b"different media")
    first = write_metadata(origin, ANALYSIS, kind="video", algorithm_version="dynamic-9")
    other = write_metadata(unrelated, ANALYSIS, kind="video", algorithm_version="dynamic-9")
    original = asset_metadata.read_metadata
    def replace_after_verify(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if path == companion_path(origin):
            atomic_write_bytes(path, other.payload)
        return result
    monkeypatch.setattr(asset_metadata, "read_metadata", replace_after_verify)
    assert reuse_video(str(source), tmp_path / "local", companion_from=str(origin)) == ANALYSIS
    assert companion_path(source).read_bytes() == first.payload


def test_project_export_keeps_the_snapshot_checked_against_media(tmp_path, monkeypatch):
    import project_transfer
    from project_store import ProjectSession
    source = tmp_path / "clip.mov"
    source.write_bytes(b"test media")
    first = write_metadata(source, ANALYSIS, kind="video", algorithm_version="dynamic-9")
    state = {"library": [str(source)]}
    session = ProjectSession(tmp_path / "local", state)
    original = project_transfer.read_metadata
    def replace_after_verify(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        atomic_write_bytes(path, b"invalid concurrent replacement")
        return result
    monkeypatch.setattr(project_transfer, "read_metadata", replace_after_verify)
    output = tmp_path / "show.eravjpack"
    manifest = project_transfer.export_package(state, tmp_path / "local", session.document, output,
                                              mode="collect", scratch=tmp_path / "export")
    member = next(name for name in manifest["members"] if name.endswith(".eravjmeta"))
    with zipfile.ZipFile(output) as package:
        assert package.read(member) == first.payload


def test_container_snapshot_has_a_bounded_size(tmp_path, monkeypatch):
    import asset_metadata
    monkeypatch.setattr(asset_metadata, "MAX_CONTAINER_BYTES", 100)
    oversized = tmp_path / "large.eravjmeta"
    oversized.write_bytes(b"x" * 101)
    with pytest.raises(ValueError, match="container exceeds"):
        read_metadata(oversized)
