"""Durable latest task per asset; acknowledgement cannot discard a newer edit."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3


class CompanionQueue:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=2)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError(f"Unsupported companion queue version: {version}")
            # Normal reads must not rewrite the schema header or contend with a writer.
            if version == 0:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, 1):
                    raise ValueError(f"Unsupported companion queue version: {version}")
                db.execute("CREATE TABLE IF NOT EXISTS pending(kind TEXT,path TEXT,payload TEXT,token TEXT,"
                           "PRIMARY KEY(kind,path))")
                db.execute("PRAGMA user_version=1")
            db.commit()
            return db
        except BaseException:
            db.close()
            raise

    def load(self):
        if not self.path.exists():
            return {}
        with closing(self.connect()) as db:
            result = {}
            for kind, path, payload, token in db.execute("SELECT kind,path,payload,token FROM pending"):
                value, local = json.loads(payload)
                if kind == "audio":
                    value = tuple(value)
                result[kind, path] = (value, local, token)
            return result

    def update(self, changes, removed=()):
        if not changes and not removed:
            return
        with closing(self.connect()) as db, db:
            db.executemany("DELETE FROM pending WHERE kind=? AND path=?", list(removed))
            db.executemany("INSERT OR REPLACE INTO pending VALUES (?,?,?,?)", [
                (*key, json.dumps((value, local), ensure_ascii=False, allow_nan=False), token)
                for key, (value, local, token) in changes.items()])

    def acknowledge(self, key, token):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM pending WHERE kind=? AND path=? AND token=?", (*key, token))
