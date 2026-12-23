"""Local durable results and companion synchronization states; no UI dependencies."""
from __future__ import annotations

from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import zipfile

from asset_metadata import (Metadata, MetadataConflict, THUMBNAIL_MEMBERS,
                            companion_path, read_metadata, write_metadata)
from atomic_io import atomic_write_bytes
from media_identity import IdentityCache


class AnalysisLibrary:
    def __init__(self, root: Path):
        self.root = Path(root) / "library"
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "media.sqlite"
        self.identity_cache = IdentityCache(self.root / "source-identities.sqlite")
        with closing(self.connect()) as db, db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assets'").fetchone():
                db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS assets (asset_id TEXT PRIMARY KEY, kind TEXT, "
                       "metadata BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS locations (path TEXT PRIMARY KEY, asset_id TEXT, "
                       "size INTEGER, mtime_ns INTEGER, revision TEXT, status TEXT, error TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS revisions (asset_id TEXT, revision TEXT, metadata BLOB, "
                       "PRIMARY KEY(asset_id,revision))")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=2000")
        return db

    def status(self) -> list[dict]:
        with closing(self.connect()) as db:
            return [dict(zip(("path", "status", "error"), row)) for row in
                    db.execute("SELECT path,status,error FROM locations ORDER BY path")]

    def _store(self, source: Path, metadata: Metadata, payload: bytes, status: str, error=""):
        location, stat = str(source.resolve()), source.stat()
        with closing(self.connect()) as db, db:
            self._store_row(db, metadata, payload, status, location, stat, error)

    def _store_row(self, db, metadata: Metadata, payload: bytes, status: str, location, stat, error=""):
        identity = metadata.manifest["asset"]
        asset_id = "sha256:" + identity["content_hash"]["value"]
        # Reopening an unchanged asset must not rewrite blobs/history and fsync the DB.
        prior = db.execute("SELECT a.metadata,l.size,l.mtime_ns,l.revision,l.status,l.error "
                           "FROM locations l JOIN assets a ON a.asset_id=l.asset_id WHERE l.path=?",
                           (location,)).fetchone()
        if prior == (payload, stat.st_size, stat.st_mtime_ns, metadata.revision, status, str(error)):
            return
        db.execute("INSERT OR IGNORE INTO revisions SELECT asset_id,?,metadata FROM assets WHERE asset_id=?",
                   ("legacy", asset_id))
        db.execute("INSERT OR IGNORE INTO revisions VALUES (?,?,?)", (asset_id, metadata.revision, payload))
        db.execute("INSERT OR REPLACE INTO assets VALUES (?,?,?)",
                   (asset_id, identity["kind"], payload))
        db.execute("INSERT OR REPLACE INTO locations VALUES (?,?,?,?,?,?,?)",
                   (location, asset_id, stat.st_size, stat.st_mtime_ns,
                    metadata.revision, status, str(error)))

    def publish(self, source: Path, analysis: dict, *, kind: str, algorithm_version: str,
                manual=None, attachments=None, cancelled=None) -> str:
        """Persist locally first. Conflict/read-only failures never discard that result."""
        source = Path(source)
        target = companion_path(source)
        external = None
        error = ""
        try:
            if target.exists():
                external = read_metadata(target, source, cancelled, identity_cache=self.identity_cache)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            error = f"Existing companion could not be verified: {exc}"
        if kind == "video":
            from thumbnail_cache import collect
            preserved = external
            if preserved is None:
                with closing(self.connect()) as db:
                    row = db.execute("SELECT a.metadata FROM assets a JOIN locations l "
                                     "ON l.asset_id=a.asset_id WHERE l.path=? AND l.size=? AND l.mtime_ns=?",
                                     (str(source.resolve()), source.stat().st_size, source.stat().st_mtime_ns)).fetchone()
                if row:
                    from io import BytesIO
                    preserved = read_metadata(BytesIO(row[0]), source, cancelled, identity_cache=self.identity_cache)
            thumbnails = {name: value for name, value in (preserved.components.items() if preserved else ())
                          if name in THUMBNAIL_MEMBERS}
            cached = collect(source, self.root.parent)
            if cached:
                thumbnails = cached
            attachments = {**thumbnails, **(attachments or {})}
        if external and external.json_component("analysis.json") == analysis:
            prior_manual = (external.json_component("manual.json")
                            if "manual.json" in external.components else {})
            prior_attachments = {key: value for key, value in external.components.items()
                                 if key not in ("analysis.json", "manual.json")}
            if prior_manual == (manual or {}) and prior_attachments == (attachments or {}):
                self._store(source, external, external.payload, "synced")
                return "synced"
        if external and "manual.json" in external.components:
            old_manual = external.json_component("manual.json")
            # We may replace only the revision previously observed by this local library.
            with closing(self.connect()) as db:
                row = db.execute("SELECT revision FROM locations WHERE path=?",
                                 (str(source.resolve()),)).fetchone()
            if old_manual != (manual or {}) and (not row or row[0] != external.revision):
                error = "Manual companion revision conflict; external file was preserved"
        if external and external.manifest["components"]["analysis.json"]["algorithm_version"] != algorithm_version:
            error = "Companion uses another analysis algorithm; external file was preserved"
        # A private destination prevents a read-only media directory losing local results.
        staging = self.root / "pending" / (hashlib.sha256(str(source.resolve()).encode()).hexdigest()
                                           + ".eravjmeta")
        staging.parent.mkdir(parents=True, exist_ok=True)
        if external is not None and not error:
            atomic_write_bytes(staging, external.payload)
        previous = read_metadata(staging).revision if staging.exists() else None
        result = write_metadata(source, analysis, kind=kind, algorithm_version=algorithm_version,
                                manual=manual, attachments=attachments, destination=staging,
                                expected_revision=previous, cancelled=cancelled, identity_cache=self.identity_cache)
        payload = result.payload
        self._store(source, result, payload, "conflict" if error else "pending", error)
        if error:
            return "conflict"
        try:
            # Generate one identical revision for local and external copies.
            from atomic_io import exclusive_lock
            with exclusive_lock(Path(str(target) + ".lock")):
                current = read_metadata(target).revision if target.exists() else None
                if current != (external.revision if external else None):
                    raise MetadataConflict(f"Companion changed during write: {target}")
                if cancelled is not None and cancelled():
                    raise InterruptedError("Companion write cancelled")
                atomic_write_bytes(target, payload)
            self._store(source, result, payload, "synced")
            return "synced"
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            status = "conflict" if isinstance(exc, MetadataConflict) else "pending"
            self._store(source, result, payload, status, str(exc))
            if isinstance(exc, InterruptedError):
                raise
            return status

    def load_companion(self, source: Path, cancelled=None, *, accept_manual=False, progress=None,
                       verify_source=True) -> Metadata:
        source = Path(source)
        path = companion_path(source)
        metadata = read_metadata(path, source if verify_source else None, cancelled,
                                 progress=progress, identity_cache=self.identity_cache)
        analysis = metadata.json_component("analysis.json")
        if metadata.manifest["asset"]["kind"] == "video":
            from analysis_records import apply_video
            apply_video({}, str(source), analysis)
        elif metadata.manifest["asset"]["kind"] == "audio":
            from analysis_records import apply_audio
            apply_audio({}, str(source), analysis, metadata.json_component("manual.json")
                        if "manual.json" in metadata.components else {})
        asset_id = "sha256:" + metadata.manifest["asset"]["content_hash"]["value"]
        payload = metadata.payload
        location, stat = str(source.resolve()), source.stat()
        if stat.st_size != metadata.manifest["asset"]["size_bytes"]:
            raise ValueError("Metadata belongs to different source size")
        if cancelled is not None and cancelled():
            raise InterruptedError("Companion load cancelled")
        conflict = None
        # Verification is parallel; the read/check/write of manual revisions is
        # one short transaction so identical media cannot overwrite a sibling.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT metadata FROM assets WHERE asset_id=?", (asset_id,)).fetchone()
            if row:
                from io import BytesIO
                with zipfile.ZipFile(BytesIO(row[0])) as old:
                    import json
                    prior_manifest = json.loads(old.read("manifest.json"))
                    prior_manual = json.loads(old.read("manual.json")) if "manual.json" in old.namelist() else {}
                incoming_manual = metadata.json_component("manual.json") if "manual.json" in metadata.components else {}
                if (not accept_manual and prior_manifest["revision"] != metadata.revision and prior_manual != incoming_manual
                        and metadata.manifest.get("parent_revision") != prior_manifest["revision"]):
                    conflict = "Different manual revisions describe the same media; choose a revision before importing"
                    pending = self.root / "pending" / (hashlib.sha256(location.encode()).hexdigest() + ".eravjmeta")
                    pending.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write_bytes(pending, row[0])
                    db.execute("INSERT OR IGNORE INTO revisions VALUES (?,?,?)",
                               (asset_id, metadata.revision, payload))
                    db.execute("INSERT OR REPLACE INTO locations VALUES (?,?,?,?,?,?,?)",
                               (location, asset_id, stat.st_size, stat.st_mtime_ns,
                                metadata.revision, "conflict", conflict))
            if conflict is None:
                if metadata.verified:
                    self._store_row(db, metadata, payload, "synced", location, stat)
                else:
                    # Keep the opt-out visible without promoting a claimed hash
                    # or unverified analysis to the shared content-addressed cache.
                    db.execute("INSERT OR REPLACE INTO locations VALUES (?,?,?,?,?,?,?)",
                               (location, asset_id, stat.st_size, stat.st_mtime_ns,
                                metadata.revision, "unverified", ""))
        if conflict is not None:
            raise MetadataConflict(conflict)
        if metadata.manifest["asset"]["kind"] == "video":
            from thumbnail_cache import restore
            restore(source, self.root.parent, metadata, allow_unverified=not verify_source)
        return metadata

    def resolve_local(self, source: Path, cancelled=None):
        """An explicit user choice. Both previous revisions remain in the local history."""
        source = Path(source)
        pending = self.root / "pending" / (hashlib.sha256(str(source.resolve()).encode()).hexdigest() + ".eravjmeta")
        local = read_metadata(pending, source, cancelled, identity_cache=self.identity_cache)
        external = read_metadata(companion_path(source), source, cancelled, identity_cache=self.identity_cache)
        self._store(source, external, external.payload, "conflict")
        attachments = {key: value for key, value in local.components.items() if key not in ("analysis.json", "manual.json")}
        selected = write_metadata(source, local.json_component("analysis.json"),
            kind=local.manifest["asset"]["kind"],
            algorithm_version=local.manifest["components"]["analysis.json"]["algorithm_version"],
            manual=local.json_component("manual.json") if "manual.json" in local.components else {},
            attachments=attachments, expected_revision=external.revision, cancelled=cancelled,
            identity_cache=self.identity_cache)
        self._store(source, selected, selected.payload, "synced")
        return selected
