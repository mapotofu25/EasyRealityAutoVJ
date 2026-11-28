"""Local project references protect shared facts/fingerprints when another stage removes a song."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from analysis_records import video_record
from song_identity import local_song_id, referenced_song_ids


class ProjectCatalog:
    def __init__(self, root):
        self.path = Path(root) / "library/project-references.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,path TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS assets(project_id TEXT,kind TEXT,path TEXT,metadata TEXT,"
                       "PRIMARY KEY(project_id,kind,path))")

    def connect(self):
        return sqlite3.connect(self.path, timeout=2)

    def remember(self, project_id, project_path, state):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO projects VALUES (?,?)", (project_id, str(project_path)))
            active = set()
            for path in state.get("library", []):
                if state.get("clip_unverified", {}).get(path):
                    continue  # Preserve provenance in shared state, never in this trusted fallback.
                active.add(("video", path))
                value = video_record(state, path)
                if value:
                    db.execute("INSERT OR REPLACE INTO assets VALUES (?,?,?,?)",
                               (project_id, "video", path, json.dumps(value, ensure_ascii=False)))
            for path in state.get("music_library", []):
                active.add(("audio", path))
                value = state.get("music_meta", {}).get(path)
                if value:
                    db.execute("INSERT OR REPLACE INTO assets VALUES (?,?,?,?)",
                               (project_id, "audio", path, json.dumps(value, ensure_ascii=False)))
            # Cue-only recognition has no local audio path but still owns its fingerprint ID.
            for sid in referenced_song_ids(state):
                key = str(sid)
                active.add(("recognition", key))
                db.execute("INSERT OR REPLACE INTO assets VALUES (?,?,?,?)",
                           (project_id, "recognition", key, json.dumps({"song_id": sid})))
            for kind, path in db.execute("SELECT kind,path FROM assets WHERE project_id=?", (project_id,)).fetchall():
                if (kind, path) not in active:
                    db.execute("DELETE FROM assets WHERE project_id=? AND kind=? AND path=?", (project_id,kind,path))

    def restore(self, project_id, state):
        from analysis_records import apply_video
        with closing(self.connect()) as db:
            for kind, path, payload in db.execute("SELECT kind,path,metadata FROM assets WHERE project_id=?", (project_id,)):
                value = json.loads(payload)
                if kind == "audio":
                    state.setdefault("music_meta", {}).setdefault(path, value)
                elif kind == "video" and not state.get("clip_scanned", {}).get(path):
                    if value.get("dyn_tag_ver") == 9:
                        apply_video(state, path, value)

    def protected_song_ids(self, current_id=None):
        result = set()
        with closing(self.connect()) as db:
            query = "SELECT path,metadata FROM assets WHERE kind IN ('audio','recognition')"
            args = ()
            if current_id is not None:
                query += " AND project_id<>?"
                args = (current_id,)
            for path, payload in db.execute(query, args):
                result.add(local_song_id(path, json.loads(payload)))
        result.discard(None)
        return result
