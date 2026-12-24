import sqlite3
from contextlib import closing

import imported_lib as lib
from app_paths import storage_join


def test_cue_backup_only_suppressed_by_playable_exact_match(tmp_path):
    base = str(tmp_path)
    md5 = "ac" * 16
    with closing(lib.open_meta(base)) as meta:
        meta.execute("INSERT INTO songs(song_id, fp_id, file_md5, title) VALUES(1,?,?,?)",
                     ("fp2-original", md5, "Song"))
        meta.commit()
    songs = {"fp2-original": {"song_id": 10},
             "fp2-transcoded": {"song_id": 20, "file_md5": md5.upper()},
             "fp2-remix": {"song_id": 30, "title": "Song"}}
    with closing(sqlite3.connect(storage_join(base, "fingerprints.db"))) as db:
        db.execute("CREATE TABLE fingerprints(song_id INTEGER)")
        assert lib.cue_aliases(base, songs) == {}
        db.execute("INSERT INTO fingerprints VALUES (1)")
        db.commit()
        assert lib.cue_aliases(base, songs) == {10: 1, 20: 1}
        db.execute("DELETE FROM fingerprints")
        db.commit()
        assert lib.cue_aliases(base, songs) == {}

