"""Portable music analysis with existing ERFP fingerprint data; no audio decoding."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import json
import base64

from analysis_library import AnalysisLibrary
from analysis_records import apply_audio, audio_record
from cue_fp_pack import pack_hashes, unpack_hashes
from song_identity import local_song_id


def publish_result(path, library, automatic, *, manual=None, fingerprints=(), cover=None,
                   waveform=None, attachments=None, cancelled=None):
    automatic = dict(automatic)
    automatic["song_id"] = local_song_id(path, automatic)
    components = dict(attachments or {})
    if fingerprints:
        components["fingerprints.bin"] = pack_hashes(fingerprints)
        automatic.update(fingerprint_schema_version=2, fingerprint_codec="erfp-zlib-v1")
    if cover:
        components["cover.jpg"] = cover
    if waveform:
        components["waveform.json"] = json.dumps(waveform, allow_nan=False).encode("utf-8")
    return library.publish(Path(path), automatic, manual=manual, attachments=components,
                           kind="audio", algorithm_version="music-components-v1", cancelled=cancelled)


def read_result(path, library, cancelled=None, *, accept_manual=False):
    metadata = library.load_companion(Path(path), cancelled, accept_manual=accept_manual)
    if metadata.manifest["asset"]["kind"] != "audio":
        raise ValueError("Expected audio companion")
    automatic = metadata.json_component("analysis.json")
    manual = metadata.json_component("manual.json") if "manual.json" in metadata.components else {}
    sid = local_song_id(path, automatic)
    if type(automatic.get("song_id")) is not int or sid != automatic["song_id"]:
        raise ValueError("Invalid persisted music recognition ID")
    hashes = []
    if "fingerprints.bin" in metadata.components:
        if automatic.get("fingerprint_schema_version") != 2 or automatic.get("fingerprint_codec") != "erfp-zlib-v1":
            raise ValueError("Unsupported music fingerprint version")
        hashes = unpack_hashes(metadata.components["fingerprints.bin"])
        if not hashes:
            raise ValueError("Invalid or empty fingerprint component")
    apply_audio({}, path, automatic, manual)
    return metadata, automatic, manual, hashes


def _band_payload(path, sid):
    if not path.exists():
        return None
    tables = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        for name in ("bandfeat", "chromafeat"):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
                cursor = db.execute(f"SELECT * FROM {name} WHERE song_id=?", (sid,))
                row = cursor.fetchone()
                if row:
                    values = dict(zip((column[0] for column in cursor.description), row))
                    values.pop("song_id")
                    values["data"] = base64.b64encode(values["data"]).decode("ascii")
                    tables[name] = values
    return json.dumps({"format": "easyreality.band-features", "schema_version": 1,
                       "tables": tables}, allow_nan=False).encode() if tables else None


def publish_audio(state: dict, path: str, library: AnalysisLibrary, fingerprint_db: Path,
                  cancelled=None) -> str:
    record = audio_record(state, path)
    if record is None:
        raise ValueError("No existing music analysis")
    automatic, manual = record
    sid = local_song_id(path, automatic)
    attachments = {}
    if fingerprint_db.exists():
        with closing(sqlite3.connect(fingerprint_db.resolve().as_uri() + "?mode=ro", uri=True,
                                     timeout=2)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            rows = db.execute("SELECT hash,offset FROM fingerprints WHERE song_id=? ORDER BY rowid",
                              (sid,)).fetchall()
        if rows:
            attachments["fingerprints.bin"] = pack_hashes(rows)
            automatic["fingerprint_schema_version"] = version
            automatic["fingerprint_codec"] = "erfp-zlib-v1"
    automatic["song_id"] = sid
    cover = (state.get("music_meta", {}).get(path) or {}).get("cover")
    if cover and Path(cover).is_file():
        attachments["cover.jpg"] = Path(cover).read_bytes()
    band = _band_payload(library.root / "bandfeat.db", sid)
    if band:
        attachments["bandfeat.bin"] = band
    from waveform import waveform_load
    return publish_result(path, library, automatic, manual=manual, attachments=attachments,
                          waveform=waveform_load(path, cache_dir=library.root.parent / "cache/waveforms"),
                          cancelled=cancelled)


def import_audio(state: dict, path: str, library: AnalysisLibrary, fingerprint_db: Path,
                 cancelled=None, *, accept_manual=False) -> dict:
    metadata, automatic, manual, hashes = read_result(path, library, cancelled, accept_manual=accept_manual)
    sid = local_song_id(path, automatic)
    # Validate manual conflicts before any persistent fingerprint writes.
    trial = {"music_meta": {path: dict((state.get("music_meta") or {}).get(path) or {})}}
    if accept_manual:
        from analysis_records import MUSIC_MANUAL
        for key in MUSIC_MANUAL | {"sections", "sections_raw"}:
            trial["music_meta"][path].pop(key, None)
    apply_audio(trial, path, automatic, manual)
    if hashes:
        fingerprint_db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(fingerprint_db, timeout=2)) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 2):
                raise ValueError("Incompatible local fingerprint database; existing data preserved")
            db.execute("CREATE TABLE IF NOT EXISTS fingerprints (hash TEXT NOT NULL, "
                       "song_id INTEGER NOT NULL, offset INTEGER NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_hash ON fingerprints(hash)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_song ON fingerprints(song_id)")
            existing = db.execute("SELECT hash,offset FROM fingerprints WHERE song_id=?", (sid,)).fetchall()
            if existing and sorted(existing) != sorted(hashes):
                raise ValueError(f"Recognition ID collision: {sid}; existing fingerprint rows preserved")
            if not existing:
                db.executemany("INSERT INTO fingerprints VALUES (?,?,?)",
                               [(value, sid, offset) for value, offset in hashes])
            db.execute("PRAGMA user_version=2")
    if "cover.jpg" in metadata.components:
        from atomic_io import atomic_write_bytes
        cover = library.root / "covers" / (metadata.manifest["asset"]["content_hash"]["value"] + ".jpg")
        atomic_write_bytes(cover, metadata.components["cover.jpg"])
        trial["music_meta"][path]["cover"] = str(cover)
    if "waveform.json" in metadata.components:
        from waveform import waveform_save
        if not waveform_save(path, metadata.json_component("waveform.json"),
                             cache_dir=library.root.parent / "cache/waveforms"):
            raise ValueError("Could not restore music waveform cache")
    if "bandfeat.bin" in metadata.components:
        restore_band(metadata.components["bandfeat.bin"], library.root / "bandfeat.db", sid)
    state.setdefault("music_meta", {})[path] = trial["music_meta"][path]
    return {"song_id": sid, "fingerprints": len(hashes or []), "manual": bool(manual)}


def restore_band(payload, target, sid):
    value = json.loads(payload)
    if value.get("format") != "easyreality.band-features" or value.get("schema_version") != 1:
        raise ValueError("Unsupported band feature component")
    schemas = {
        "bandfeat": "sr INTEGER,hop INTEGER,frames INTEGER,vmin REAL,vmax REAL,dur REAL,data BLOB",
        "chromafeat": "frames INTEGER,dur REAL,data BLOB"}
    validated = []
    for table, record in value["tables"].items():
        if table not in schemas or not isinstance(record, dict):
            raise ValueError("Invalid band feature table")
        columns = [field.split()[0] for field in schemas[table].split(",")]
        if set(record) != set(columns):
            raise ValueError("Invalid band feature fields")
        record["data"] = base64.b64decode(record["data"], validate=True)
        width = 16 if table == "bandfeat" else 12
        if type(record["frames"]) is not int or record["frames"] < 0 or len(record["data"]) != record["frames"] * width:
            raise ValueError("Invalid band feature dimensions")
        validated.append((table, columns, tuple(record[c] for c in columns)))
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target, timeout=2)) as db, db:
        for table, columns, values in validated:
            db.execute(f"CREATE TABLE IF NOT EXISTS {table} (song_id INTEGER PRIMARY KEY,{schemas[table]})")
            prior = db.execute(f"SELECT {','.join(columns)} FROM {table} WHERE song_id=?", (sid,)).fetchone()
            if prior and prior != values:
                raise ValueError(f"Band feature ID collision: {sid}")
            if not prior:
                db.execute(f"INSERT INTO {table}(song_id,{','.join(columns)}) VALUES ({','.join('?' for _ in range(len(columns)+1))})",
                           (sid,) + values)
