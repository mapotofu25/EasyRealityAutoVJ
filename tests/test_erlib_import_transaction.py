from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest

from app_paths import storage_join
from erlib.format import LibWriter
from erlib.transfer import import_into
import imported_lib as IL


def fixture(tmp_path):
    root = tmp_path / "target"
    root.mkdir()
    with closing(IL.open_meta(str(root))) as db, db:
        IL.add_song(db, 1, {"file_name": "song.wav", "title": "OLD", "manual": {"bpm_manual": 120}}, "")
    cover = Path(IL.cover_dir(str(root))) / "1.jpg"
    cover.parent.mkdir(exist_ok=True)
    cover.write_bytes(b"OLD-COVER")
    fp = Path(storage_join(str(root), "fingerprints.db"))
    with closing(sqlite3.connect(fp)) as db, db:
        db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
        db.execute("INSERT INTO fingerprints VALUES ('old',1,10)")
        db.execute("PRAGMA user_version=2")
    package = tmp_path / "new.eravjlib"
    with LibWriter(str(package)) as writer:
        writer.add_song(1, {"file_name": "song.wav", "title": "NEW", "manual": {"bpm_manual": 150}}, [("new", 20)], b"NEW-COVER")
    return root, package, fp, cover


def verify_old(root, fp, cover):
    with closing(IL.open_meta(str(root))) as db:
        title, manual = db.execute("SELECT title,manual FROM songs WHERE song_id=1").fetchone()
        assert title == "OLD" and "120" in manual
    with closing(sqlite3.connect(fp)) as db:
        assert db.execute("SELECT hash,offset FROM fingerprints").fetchall() == [("old", 10)]
    assert cover.read_bytes() == b"OLD-COVER"


def test_corrupt_fingerprints_never_touch_existing_metadata(tmp_path):
    root, package, fp, cover = fixture(tmp_path)
    with closing(sqlite3.connect(package)) as db, db:
        db.execute("ALTER TABLE fingerprints RENAME COLUMN offset TO broken_offset")
    with pytest.raises(sqlite3.OperationalError):
        import_into(str(package), str(root), clear_first=True)
    verify_old(root, fp, cover)


def test_cover_install_failure_rolls_back_both_databases(tmp_path):
    root, package, fp, cover = fixture(tmp_path)
    import os
    replace = os.replace
    def fail_install(source, target):
        if Path(target) == cover:
            raise OSError("injected destination full")
        return replace(source, target)
    with patch("erlib.import_transaction.os.replace", side_effect=fail_install):
        with pytest.raises(OSError):
            import_into(str(package), str(root))
    verify_old(root, fp, cover)


def test_success_replaces_matching_song_and_is_idempotent(tmp_path):
    root, package, fp, cover = fixture(tmp_path)
    for _ in range(2):
        result = import_into(str(package), str(root))
        assert result["songs"] == 1 and result["fingerprints"] == 1
        with closing(IL.open_meta(str(root))) as db:
            title, stored_cover = db.execute("SELECT title,cover_path FROM songs WHERE song_id=1").fetchone()
            assert title == "NEW" and Path(stored_cover) == cover
        with closing(sqlite3.connect(fp)) as db:
            assert db.execute("SELECT hash,offset FROM fingerprints").fetchall() == [("new", 20)]
        assert cover.read_bytes() == b"NEW-COVER"


def test_later_cover_failure_restores_already_replaced_cover(tmp_path):
    root, package, fp, cover = fixture(tmp_path)
    with LibWriter(str(package)) as writer:
        writer.add_song(2, {"file_name": "second.wav"}, [("second", 30)], b"SECOND-COVER")
    import os
    replace = os.replace
    def fail_second(source, target):
        if Path(target) == cover.parent / "2.jpg":
            assert cover.read_bytes() == b"NEW-COVER"
            raise OSError("injected second cover failure")
        return replace(source, target)
    with patch("erlib.import_transaction.os.replace", side_effect=fail_second):
        with pytest.raises(OSError):
            import_into(str(package), str(root), clear_first=True)
    verify_old(root, fp, cover)
    assert not (cover.parent / "2.jpg").exists()


def test_fingerprint_sql_failure_rolls_back_prior_metadata_updates(tmp_path):
    root, package, fp, cover = fixture(tmp_path)
    with closing(sqlite3.connect(fp)) as db, db:
        db.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON fingerprints "
                   "BEGIN SELECT RAISE(ABORT,'injected fingerprint failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="injected fingerprint failure"):
        import_into(str(package), str(root))
    verify_old(root, fp, cover)


def test_clear_first_success_preserves_unrelated_local_fingerprints(tmp_path):
    root, package, fp, cover = fixture(tmp_path)
    with closing(IL.open_meta(str(root))) as db, db:
        IL.add_song(db, 2, {"file_name": "old.wav"}, "")
    with closing(sqlite3.connect(fp)) as db, db:
        db.execute("INSERT INTO fingerprints VALUES ('local',3,99)")
    import_into(str(package), str(root), clear_first=True)
    with closing(IL.open_meta(str(root))) as db:
        assert db.execute("SELECT song_id FROM songs").fetchall() == [(1,)]
    with closing(sqlite3.connect(fp)) as db:
        assert set(db.execute("SELECT hash,song_id FROM fingerprints")) == {("new", 1), ("local", 3)}


@pytest.mark.parametrize(("source", "clear_first", "expected"), [
    ("missing", False, '{"start":5,"beats":32}'),
    ("missing", True, '{"start":5,"beats":32}'),
    ("", False, ""),
    (None, False, ""),
    ('{"start":22,"beats":32}', False, '{"start":22,"beats":32}'),
])
def test_manual_build_up_only_survives_legacy_package_without_column(
        tmp_path, source, clear_first, expected):
    root, package, fp, cover = fixture(tmp_path)
    with closing(IL.open_meta(str(root))) as db, db:
        db.execute("UPDATE songs SET build_up=?,scan_version='1.6' WHERE song_id=1",
                   ('{"start":5,"beats":32}',))
    with LibWriter(str(package)) as writer:
        writer.add_song(2, {"file_name": "song.wav", "title": "OTHER"}, [("other", 30)], b"")
    with closing(sqlite3.connect(package)) as db, db:
        db.execute("ALTER TABLE songs DROP COLUMN scan_version")
        if source == "missing":
            db.execute("ALTER TABLE songs DROP COLUMN build_up")
        else:
            db.execute("UPDATE songs SET build_up=? WHERE song_id=1", (source,))
    before = package.read_bytes()
    stats = import_into(str(package), str(root), clear_first=clear_first)
    assert stats["songs"] == 2 and "_legacy_no_build_up" not in stats
    assert package.read_bytes() == before
    with closing(IL.open_meta(str(root))) as db:
        assert db.execute("SELECT title,build_up,scan_version FROM songs ORDER BY song_id").fetchall() == [
            ("NEW", expected, ""), ("OTHER", "", "")]
