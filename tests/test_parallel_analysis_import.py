from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import threading

from analysis_library import AnalysisLibrary
from asset_metadata import MetadataConflict, write_metadata


def test_parallel_identical_media_preserves_conflicting_manual_revisions(tmp_path, monkeypatch):
    import analysis_library

    sources = [tmp_path / name for name in ("one.mov", "two.mov")]
    analysis = {"clip_scanned": True, "dyn_tag_ver": 9, "clip_tags": [], "clip_score": .4}
    for index, source in enumerate(sources):
        source.write_bytes(b"identical source media")
        write_metadata(source, analysis, kind="video", algorithm_version="dynamic-9",
                       manual={"note": str(index)})
    library = AnalysisLibrary(tmp_path / "library")
    ready = threading.Barrier(2)
    original = analysis_library.read_metadata

    def verify(*args, **kwargs):
        result = original(*args, **kwargs)
        ready.wait(timeout=3)
        return result

    monkeypatch.setattr(analysis_library, "read_metadata", verify)

    def load(source):
        try:
            library.load_companion(source)
            return "synced"
        except MetadataConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(load, sources))
    assert sorted(statuses) == ["conflict", "synced"]
    assert sorted(row["status"] for row in library.status()) == ["conflict", "synced"]
    with closing(library.connect()) as database:
        assert database.execute("SELECT COUNT(DISTINCT revision) FROM revisions WHERE revision != 'legacy'").fetchone()[0] == 2
