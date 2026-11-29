import json
import os
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

from support import scratch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from app_paths import refresh_layout, runtime_root, storage_join
from atomic_io import atomic_write_json
from data_migration import migrate_data
from state_store import StateStore


class MigrationTests(unittest.TestCase):
    def test_insufficient_space_refuses_before_creating_generation(self):
        from collections import namedtuple
        with scratch() as directory:
            root=Path(directory)
            atomic_write_json(root/"config.json",{"future":{"preserve":True}})
            before=(root/"config.json").read_bytes()
            usage=namedtuple("usage","total used free")
            with patch("data_migration.shutil.disk_usage",return_value=usage(100,99,1)):
                with self.assertRaises(OSError):
                    migrate_data(root)
            self.assertEqual((root/"config.json").read_bytes(),before)
            self.assertFalse((root/"layout.json").exists())
            self.assertFalse((root/"data").exists())

    def test_live_wal_snapshot_exact_state_and_failed_switch_recover(self):
        with scratch() as directory:
            root = Path(directory)
            state = {"library": ["F:/clip.mov"], "clip_score": {"F:/clip.mov": .8},
                     "clip_roles": {"F:/clip.mov": {"bg": True}}, "future": {"keep": True},
                     "audio": {"device": "local"}}
            atomic_write_json(root / "config.json", state)
            db = sqlite3.connect(root / "fingerprints.db")
            self.addCleanup(db.close)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE fingerprints(hash TEXT, song_id INTEGER, offset INTEGER)")
            db.execute("INSERT INTO fingerprints VALUES ('local',1,2),('imported',3,4),('cue',5,6)")
            db.commit()
            (root / "unknown.dat").write_bytes(b"do not touch")
            import data_migration
            real_write = data_migration.atomic_write_json
            def fail_switch(path, value):
                if path == root / "layout.json":
                    raise OSError("injected power failure")
                return real_write(path, value)
            with patch("data_migration.atomic_write_json", side_effect=fail_switch):
                with self.assertRaises(OSError):
                    migrate_data(root)
            self.assertFalse((root / "layout.json").exists())
            self.assertEqual(json.loads((root / "config.json").read_text()), state)
            layout = migrate_data(root)
            generation = root / layout["active"]
            self.assertEqual(StateStore(generation).load(), state)
            copied = sqlite3.connect(generation / "library" / "fingerprints.db")
            self.assertEqual(copied.execute("SELECT count(*) FROM fingerprints").fetchone()[0], 3)
            copied.close()
            self.assertEqual((root / "unknown.dat").read_bytes(), b"do not touch")
            self.assertEqual(migrate_data(root), layout)
            with patch.dict(os.environ, {"AUTO_VJ_DATA_DIR": str(root)}):
                refresh_layout()
                self.assertEqual(runtime_root(), generation)
                self.assertEqual(Path(storage_join(root, "fingerprints.db")),
                                 generation / "library" / "fingerprints.db")
                self.assertEqual(Path(storage_join(root / "external", "fingerprints.db")),
                                 root / "external" / "fingerprints.db")
            refresh_layout()
            db.close()
