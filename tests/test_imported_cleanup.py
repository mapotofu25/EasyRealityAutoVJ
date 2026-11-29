from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest

import imported_lib
from app_paths import storage_join
from project_catalog import ProjectCatalog


def seed(root, ids):
    with closing(imported_lib.open_meta(str(root))) as db, db:
        for sid in ids:
            imported_lib.add_song(db, sid, {"file_name": f"{sid}.wav"}, "")
    path = storage_join(str(root), "fingerprints.db")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
        db.executemany("INSERT INTO fingerprints VALUES ('hash',?,1)", [(sid,) for sid in ids])
    return path


def test_delete_imported_retains_local_cue_and_other_project_fingerprints(tmp_path):
    path = seed(tmp_path, [1, 2, 3, 4])
    other = {"music_library": ["Z:/song.wav"], "music_meta": {"Z:/song.wav": {"song_id": 3}}}
    ProjectCatalog(tmp_path).remember("other", tmp_path / "other.eravjproject", other)
    state = {"music_library": ["D:/song.wav"], "music_meta": {"D:/song.wav": {"song_id": 1}},
             "cue": {"fp_songs": {"fp-cue": {"song_id": 2}}}}
    assert imported_lib.remove_songs(str(tmp_path), [1, 2, 3, 4], state=state) == 4
    with closing(sqlite3.connect(path)) as db:
        assert {row[0] for row in db.execute("SELECT song_id FROM fingerprints")} == {1, 2, 3}
    with closing(imported_lib.open_meta(str(tmp_path))) as db:
        assert db.execute("SELECT COUNT(*) FROM songs").fetchone()[0] == 0


def test_unreadable_protections_abort_before_deleting(tmp_path):
    path = seed(tmp_path, [1])
    with patch.object(ProjectCatalog, "protected_song_ids", side_effect=sqlite3.OperationalError("locked")):
        with pytest.raises(sqlite3.OperationalError):
            imported_lib.remove_songs(str(tmp_path), [1], state={})
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM fingerprints").fetchone()[0] == 1
    with closing(imported_lib.open_meta(str(tmp_path))) as db:
        assert db.execute("SELECT COUNT(*) FROM songs").fetchone()[0] == 1


def test_duplicate_cleanup_also_protects_cue_only_other_project(tmp_path):
    path = seed(tmp_path, [1, 2])
    ProjectCatalog(tmp_path).remember("cue-only", tmp_path / "cue.eravjproject",
        {"cue": {"fp_songs": {"fp-cue": {"song_id": 1}}}})
    with closing(imported_lib.open_meta(str(tmp_path))) as open_connection:
        result = imported_lib.purge_sids(str(tmp_path), [1, 2], state={})
        assert result["songs"] == 2 and result["fingerprints"] == 1
        assert result["protected"] == [1]
        # Backups must include committed WAL pages even while a connection stays open.
        with closing(sqlite3.connect(result["backup"])) as backup:
            assert backup.execute("SELECT COUNT(*) FROM songs").fetchone()[0] == 2
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT song_id FROM fingerprints").fetchall() == [(1,)]
