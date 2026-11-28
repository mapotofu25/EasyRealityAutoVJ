from pathlib import Path
from contextlib import closing
import shutil
import sqlite3
import sys
import unittest

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analysis_library import AnalysisLibrary
from audio_companions import import_audio, publish_audio
from cue_fp_pack import pack_hashes, unpack_hashes
from song_identity import local_song_id


class AudioCompanionTests(unittest.TestCase):
    def test_existing_cue_codec_and_moved_song_keep_id_and_unrelated_sources(self):
        hashes = [("0123456789abcdef0123", 12), ("1123456789abcdef0123", -1)]
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "EasyRealityCue/src"))
        from ercue.model import fp_pack as cue
        self.assertEqual(cue.unpack_hashes(pack_hashes(hashes)), hashes)
        self.assertEqual(unpack_hashes(cue.pack_hashes(hashes)), hashes)
        with scratch() as directory:
            root = Path(directory)
            source = root / "old.flac"
            source.write_bytes(b"synthetic file bytes; no decoder")
            state = {"music_meta": {str(source): {"song_id": 123, "title": "song", "fp_id": "fp2-x",
                      "grid": {"beat_len": .5, "grid_ver": 8}, "grid_manual": {"bpm": 121},
                      "build_ups": [{"start": 12, "beats": 8}]}}}
            db_a = root / "a.db"
            with closing(sqlite3.connect(db_a)) as db, db:
                db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
                db.executemany("INSERT INTO fingerprints VALUES (?,123,?)", hashes)
                db.execute("PRAGMA user_version=2")
            self.assertEqual(publish_audio(state, str(source), AnalysisLibrary(root / "a"), db_a), "synced")
            moved = root / "new.flac"
            shutil.copy2(source, moved)
            shutil.copy2(str(source) + ".eravjmeta", str(moved) + ".eravjmeta")
            db_b = root / "b.db"
            with closing(sqlite3.connect(db_b)) as db, db:
                db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
                db.execute("INSERT INTO fingerprints VALUES ('external',999,1)")
                db.execute("PRAGMA user_version=2")
            target = {}
            result = import_audio(target, str(moved), AnalysisLibrary(root / "b"), db_b)
            self.assertEqual(result["song_id"], 123)
            self.assertEqual(local_song_id(str(moved), target["music_meta"][str(moved)]), 123)
            self.assertEqual(target["music_meta"][str(moved)]["grid_manual"], {"bpm": 121})
            with closing(sqlite3.connect(db_b)) as db, db:
                self.assertEqual(db.execute("SELECT count(*) FROM fingerprints").fetchone()[0], 3)
                db.execute("UPDATE fingerprints SET hash='collision' WHERE song_id=123")
            with self.assertRaisesRegex(ValueError, "collision"):
                import_audio({}, str(moved), AnalysisLibrary(root / "b"), db_b)
