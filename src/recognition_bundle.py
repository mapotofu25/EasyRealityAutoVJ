"""Stage recognition exchange using the existing eravjlib format and stable ID remapping."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3

from app_paths import storage_join
from erlib.format import LibReader, LibWriter
from song_identity import local_song_id


def db_path(root, name):
    root = Path(root)
    # A generation has library/; old external fixture roots may still be flat.
    nested = root / "library" / name
    legacy = root / name
    if nested.exists():
        return nested
    if legacy.exists():
        return legacy
    return nested if (root / "library").is_dir() else Path(storage_join(root, name))


def _readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)


def export_recognition(root, state, destination, *, cancelled=None):
    records = {}
    provenance = {"format": "easyreality.recognition-sources", "schema_version": 1,
                  "music_meta": {}, "cue": {key: deepcopy(value) for key, value in state.get("cue", {}).items()
                                             if key in ("fp_songs", "fp_same")}, "imported": {},
                  "missing_fingerprints": []}
    for path in state.get("music_library", []):
        meta = (state.get("music_meta") or {}).get(path)
        if not meta:
            continue
        sid = local_song_id(path, meta)
        item = deepcopy(meta)
        item.update(song_id=sid, file_name=Path(path).name)
        item.pop("cover", None)
        item.pop("src_path", None)
        records[sid] = item
        provenance["music_meta"][path] = item
    imp = db_path(root, "imported_meta.db")
    if imp.exists():
        with closing(_readonly(imp)) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute("SELECT * FROM songs"):
                item = dict(row)
                sid = item["song_id"]
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='project_import_extras'").fetchone():
                    extra = db.execute("SELECT metadata FROM project_import_extras WHERE song_id=?", (sid,)).fetchone()
                    if extra:
                        original = json.loads(extra[0])
                        original.update(item)
                        item = original
                for key in ("grid", "manual", "sections", "sections_raw", "build_up", "genres", "styles", "ai_zh"):
                    if isinstance(item.get(key), str) and item[key]:
                        item[key] = json.loads(item[key])
                provenance["imported"][str(sid)] = deepcopy(item)
                records.setdefault(sid, item)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='skipped_build_ups'").fetchone():
                provenance["skipped_build_ups"] = [list(row) for row in db.execute("SELECT * FROM skipped_build_ups")]
    for fp_id, value in (state.get("cue", {}).get("fp_songs") or {}).items():
        sid = value.get("song_id")
        if type(sid) is int:
            records.setdefault(sid, dict(value, file_name=value.get("title", ""), fp_id=fp_id))
    fp = db_path(root, "fingerprints.db")
    source = _readonly(fp) if fp.exists() else None
    try:
        if source and source.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise ValueError("Unsupported source fingerprint version")
        with LibWriter(str(destination), root="", app_ver="stage-project-v1") as writer:
            for sid, record in records.items():
                if cancelled and cancelled():
                    raise InterruptedError("Recognition export cancelled")
                hashes = source.execute("SELECT hash,offset FROM fingerprints WHERE song_id=?", (sid,)).fetchall() if source else []
                if not hashes:
                    provenance["missing_fingerprints"].append(sid)
                cover = None
                if str(sid) in provenance["imported"]:
                    cp = provenance["imported"][str(sid)].get("cover_path")
                else:
                    cp = next((m.get("cover") for p, m in state.get("music_meta", {}).items()
                               if local_song_id(p, m) == sid), None)
                if cp and Path(cp).is_file():
                    cover = Path(cp).read_bytes()
                manual = record.get("grid_manual", record.get("manual"))
                waveform = None
                path = next((p for p, m in provenance["music_meta"].items() if m["song_id"] == sid), None)
                if path:
                    from waveform import waveform_load
                    waveform = waveform_load(path, cache_dir=Path(root) / "cache/waveforms")
                writer.add_song(sid, record, hashes, cover, manual=manual, waveform=waveform)
        # Imported waveform blobs are already encoded with the eravjlib codec.
        if imp.exists():
            with closing(_readonly(imp)) as old, closing(sqlite3.connect(destination)) as new, new:
                if old.execute("SELECT 1 FROM sqlite_master WHERE name='waveforms'").fetchone():
                    for sid, blob in old.execute("SELECT song_id,data FROM waveforms"):
                        if sid in records:
                            new.execute("INSERT OR REPLACE INTO waveforms VALUES (?,?)", (sid, blob))
    finally:
        if source:
            source.close()
    return provenance


def import_recognition(package, root, state, provenance, *, scratch: Path, cancelled=None):
    """Only call against an uncommitted generation. Never delete another source's IDs."""
    from erlib.transfer import import_into
    target_fp = db_path(root, "fingerprints.db")
    target_fp.parent.mkdir(parents=True, exist_ok=True)
    mapping, reserved, skip = {}, set(), set()
    identities = {}
    for path, meta in state.get("music_meta", {}).items():
        reserved.add(local_song_id(path, meta))
        if meta.get("fp_id"):
            identities[meta["fp_id"]] = local_song_id(path, meta)
    for fp_id, record in state.get("cue", {}).get("fp_songs", {}).items():
        identities[fp_id] = record.get("song_id")
        if type(record.get("song_id")) is int:
            reserved.add(record["song_id"])
    imp = db_path(root, "imported_meta.db")
    if imp.is_file():
        with closing(_readonly(imp)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(songs)")}
            for row in db.execute("SELECT song_id" + (",fp_id" if "fp_id" in columns else "") + " FROM songs"):
                reserved.add(row[0])
                if len(row) > 1 and row[1]:
                    identities[row[1]] = row[0]
    target = sqlite3.connect(target_fp, timeout=2)
    try:
        target.execute("CREATE TABLE IF NOT EXISTS fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
        reserved.update(row[0] for row in target.execute("SELECT DISTINCT song_id FROM fingerprints"))
        target.commit()
        rewritten = scratch / "remapped.eravjlib"
        with LibReader(str(package)) as reader, LibWriter(str(rewritten), app_ver="stage-import-v1") as writer:
            ok, message = reader.check_versions()
            if not ok:
                raise ValueError(message)
            for song in reader.songs():
                if cancelled and cancelled():
                    raise InterruptedError("Recognition import cancelled")
                sid = song["song_id"]
                hashes = list(reader.fingerprints_of(sid))
                existing = target.execute("SELECT hash,offset FROM fingerprints WHERE song_id=?", (sid,)).fetchall()
                candidate = identities.get(song.get("fp_id"), sid)
                if candidate != sid:
                    existing = target.execute("SELECT hash,offset FROM fingerprints WHERE song_id=?", (candidate,)).fetchall()
                    if not hashes or sorted(existing) != sorted(hashes):
                        raise ValueError("Fingerprint identity collision; existing source was preserved")
                # Even metadata-only IDs are reserved; a 32-bit ID is not a content identity.
                if candidate in reserved and not (hashes and sorted(existing) == sorted(hashes)):
                    digest = hashlib.sha256(json.dumps(sorted(hashes)).encode()).hexdigest()
                    attempt = 0
                    while True:
                        token = f"stage:{sid}:{digest}:{attempt}"
                        candidate = int(hashlib.sha256(token.encode()).hexdigest()[:8], 16)
                        other = target.execute("SELECT hash,offset FROM fingerprints WHERE song_id=?", (candidate,)).fetchall()
                        if candidate not in reserved or (other and sorted(other) == sorted(hashes)):
                            break
                        attempt += 1
                mapping[sid] = candidate
                if candidate in reserved:
                    skip.add(candidate)
                reserved.add(candidate)
                writer.add_song(candidate, song, hashes, reader.cover(sid), waveform=reader.waveform(sid))
    finally:
        target.close()
    if cancelled and cancelled():
        raise InterruptedError("Recognition import cancelled")
    result = import_into(str(rewritten), str(target_fp.parent), skip_sids=skip)
    for path, record in provenance.get("music_meta", {}).items():
        record = deepcopy(record)
        record["song_id"] = mapping.get(record["song_id"], record["song_id"])
        from analysis_records import apply_audio, audio_record
        automatic, manual = audio_record({"music_meta": {path: record}}, path)
        apply_audio(state, path, automatic, manual)
    cue = provenance.get("cue", {})
    for fingerprint, record in cue.get("fp_songs", {}).items():
        value = deepcopy(record)
        value["song_id"] = mapping.get(value["song_id"], value["song_id"])
        existing = state.setdefault("cue", {}).setdefault("fp_songs", {}).get(fingerprint)
        if not existing:
            state["cue"]["fp_songs"][fingerprint] = value
    import imported_lib
    with closing(imported_lib.open_meta(str(target_fp.parent))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS project_import_extras(song_id INTEGER PRIMARY KEY,metadata TEXT NOT NULL)")
        columns = {row[1] for row in db.execute("PRAGMA table_info(songs)")}
        for old_id, record in provenance.get("imported", {}).items():
            sid = mapping.get(int(old_id), int(old_id))
            previous = db.execute("SELECT manual,build_up,sections,sections_auto FROM songs WHERE song_id=?", (sid,)).fetchone()
            for key, prior in zip(("manual", "build_up", "sections"), previous or ()):
                incoming = record.get(key)
                try:
                    prior = json.loads(prior) if prior else None
                except (TypeError, ValueError):
                    pass
                manual_field = key != "sections" or record.get("sections_auto") in (False, 0)
                if sid in skip and manual_field and incoming and prior and incoming != prior:
                    raise ValueError(f"Imported manual analysis conflict: {sid}: {key}")
            # ERLIB's older format omits recognition identities and the manual-sections flag.
            # Restore them from the versioned provenance component after ID resolution.
            updates = {key: value for key, value in record.items()
                       if key in columns and key not in ("song_id", "cover_path", "imported_at")}
            if sid in skip:
                updates = {key: value for key, value in updates.items()
                           if key in ("manual", "build_up") and value}
            if updates:
                assignments = ",".join(f'"{key}"=?' for key in updates)
                values = [json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
                          for value in updates.values()]
                db.execute(f"UPDATE songs SET {assignments} WHERE song_id=?", values + [sid])
            db.execute("INSERT OR REPLACE INTO project_import_extras VALUES (?,?)",
                       (sid, json.dumps(record, ensure_ascii=False)))
        source_imported = {int(sid) for sid in provenance.get("imported", {})}
        for record in provenance.get("music_meta", {}).values():
            old_id = record["song_id"]
            sid = mapping[old_id]
            if old_id not in source_imported and sid not in skip:
                db.execute("DELETE FROM songs WHERE song_id=?", (sid,))
                db.execute("DELETE FROM waveforms WHERE song_id=?", (sid,))
        for row in provenance.get("skipped_build_ups", []):
            if len(row) == 2:
                existing = db.execute("SELECT build_up FROM skipped_build_ups WHERE file_name=?", (row[0],)).fetchone()
                if existing and existing[0] != row[1]:
                    raise ValueError(f"Imported Build Up conflict: {row[0]}")
                db.execute("INSERT OR IGNORE INTO skipped_build_ups VALUES (?,?)", row)
    return dict(result, id_map={str(k): v for k, v in mapping.items()})
