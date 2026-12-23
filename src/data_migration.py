"""Copy, validate, then switch a complete data generation. Original data stays intact."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import time
import uuid

from app_paths import STORAGE_NAMES, refresh_layout, UnsupportedVersion
from startup_upgrade import PENDING, checkpoint, inspect_databases, recover_missing_layout
from atomic_io import atomic_write_json, exclusive_lock
from state_store import StateStore

DATABASES = ("fingerprints.db", "imported_meta.db", "bandfeat.db", "erlib_scan.eravjlib")
FILES = ("config.json", "config.json.bak", "erlib_settings.json", "erlib_ui.ini")
DIRECTORIES = ("imported_covers", "cuesheets", "thumbs")


def _inventory(source):
    stamps = {}
    for name in FILES + DATABASES + DIRECTORIES + tuple(n + "-wal" for n in DATABASES):
        path = source / name
        if not path.exists():
            continue
        for item in path.rglob("*") if path.is_dir() else (path,):
            if item.is_file():
                meta = item.stat()
                stamps[item.relative_to(source)] = (meta.st_size, meta.st_mtime_ns)
    return stamps


def _stable_copy(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    before = source.stat()
    shutil.copy2(source, target)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(f"Source changed while backing up: {source.name}")


def _database_backup(source: Path, target: Path, cancelled=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 300
    def progress(status, remaining, total):
        if status in (sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY):
            raise BlockingIOError(f"Database is in use: {source}")
        if (cancelled is not None and cancelled()) or time.monotonic() > deadline:
            raise InterruptedError("Database backup cancelled or timed out")
    # SQLite's snapshot API includes committed WAL pages; never copy a live .db alone.
    src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    dst = sqlite3.connect(target, timeout=2)
    try:
        src.backup(dst, pages=256, progress=progress, sleep=.05)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(f"Invalid SQLite backup: {source.name}")
    finally:
        dst.close()
        src.close()


def _load_legacy(backup, use_backup, report):
    legacy = backup / "config.json"
    if use_backup and not (backup / "config.json.bak").is_file():
        raise FileNotFoundError("Selected configuration backup is missing")
    if use_backup or (not legacy.exists() and (backup / "config.json.bak").exists()):
        legacy = backup / "config.json.bak"
    if legacy.exists():
        try:
            state = json.loads(legacy.read_text(encoding="utf-8-sig"))
        except ValueError:
            alternate = backup / "config.json.bak"
            if not alternate.exists():
                raise
            legacy = alternate
            state = json.loads(alternate.read_text(encoding="utf-8-sig"))
        report["configuration"] = legacy.name
    else:
        state = {}
    if not isinstance(state, dict):
        raise ValueError("Legacy configuration must be an object")
    if "schema_version" in state or str(state.get("format", "")).startswith("easyreality."):
        raise UnsupportedVersion("Unsupported versioned configuration; expected legacy data")
    report["counts"] = {key: len(state[key]) for key in ("library", "music_library",
                        "music_meta", "clip_tags_manual", "clip_scan_version")
                        if isinstance(state.get(key), (dict, list))}
    return state


def _save_split(state, target):
    store = StateStore(target)
    store.save(state)
    if StateStore(target).load() != state:
        raise ValueError("Migrated runtime state differs from legacy data")
    return store


# Only these representations have shipped. Keep storage versions independent
# from release numbers and from the music/video analysis versions.
RUNTIME_STEPS = {
    "legacy-config": ("runtime-1", _save_split),
}


def _upgrade_runtime(backup, target, use_backup, report):
    from state_store import VERSION
    value = _load_legacy(backup, use_backup, report)
    current = "legacy-config"
    steps = report["runtime_steps"] = []
    while current != f"runtime-{VERSION}":
        if current not in RUNTIME_STEPS or current in steps:
            raise UnsupportedVersion(f"No supported upgrade from {current}")
        steps.append(current)
        current, convert = RUNTIME_STEPS[current]
        value = convert(value, target)
    steps.append(current)
    return value


def migrate_data(root: Path, *, source: Path | None = None, progress=None, cancelled=None,
                 replace_layout=False, defer_accept=False, use_backup=False) -> dict:
    root = Path(root).resolve()
    source = Path(source).resolve() if source is not None else root
    root.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(root / "migration.lock"):
        recover_missing_layout(root)
        pointer = root / "layout.json"
        prior = None
        if pointer.exists():
            from app_paths import read_layout
            layout = read_layout(root)
            if layout.get("format") != "easyreality.data-layout" or layout.get("schema_version") != 2:
                raise ValueError("Unknown data layout; migration refused")
            StateStore(root / layout["active"]).inspect_head()
            if not replace_layout:
                return layout
            prior = layout
        token = uuid.uuid4().hex
        names = [name for name in FILES + DATABASES + DIRECTORIES if (source / name).exists()]
        before = _inventory(source)
        required = 0
        for name in names:
            entry = source / name
            required += sum(child.stat().st_size for child in entry.rglob("*") if child.is_file()) if entry.is_dir() else entry.stat().st_size
            if name in DATABASES and Path(str(entry) + "-wal").is_file():
                required += Path(str(entry) + "-wal").stat().st_size
        if required * 3 + 64 * 1024 * 1024 > shutil.disk_usage(root).free:
            raise OSError("Insufficient space for migration backup and new generation")
        backup = root / "backups" / ("migration-" + token)
        target = root / "data" / "v2" / token
        backup.mkdir(parents=True)
        target.mkdir(parents=True)
        report = {"format": "easyreality.migration-report", "schema_version": 1,
                  "status": "preparing", "created_at": datetime.now(timezone.utc).isoformat(),
                  "source": str(source), "backup": str(backup), "files": [], "unknown": []}
        report.update(active=target.relative_to(root).as_posix(), prior=prior,
                      from_format="flat" if names else "empty", to_layout=2, to_state=1)
        checkpoint(backup / "report.json", report, "prepared")
        try:
            for index, name in enumerate(names):
                if cancelled is not None and cancelled():
                    raise InterruptedError("Migration cancelled")
                if progress:
                    progress(index, len(names), name)
                original, saved = source / name, backup / name
                if name in DATABASES:
                    _database_backup(original, saved, cancelled)
                elif original.is_dir():
                    saved.mkdir(parents=True)
                    for child in original.rglob("*"):
                        if cancelled and cancelled():
                            raise InterruptedError("Migration cancelled")
                        if child.is_file():
                            _stable_copy(child, saved / child.relative_to(original))
                else:
                    _stable_copy(original, saved)
                destination = target / STORAGE_NAMES.get(name, name)
                if name not in ("config.json", "config.json.bak"):
                    if saved.is_dir():
                        shutil.copytree(saved, destination)
                    elif saved.exists():
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(saved, destination)
                report["files"].append(name)
            store = _upgrade_runtime(backup, target, use_backup, report)
            for name in ("library", "erlib/work", "cache/thumbs", "cache/previews", "cache/waveforms",
                         "projects/default", "config"):
                (target / name).mkdir(parents=True, exist_ok=True)
            (root / "logs").mkdir(exist_ok=True)
            known = set(FILES + DATABASES + DIRECTORIES) | {"data", "logs", "cache", "backups",
                    "migration.lock", "layout.json"} | {n + suffix for n in DATABASES for suffix in ("-wal", "-shm")}
            report["unknown"] = [p.name for p in source.iterdir() if p.name not in known]
            checksums = {}
            for item in backup.rglob("*"):
                if cancelled and cancelled():
                    raise InterruptedError("Migration cancelled")
                if item.is_file() and item != backup / "report.json":
                    relative = item.relative_to(backup)
                    with item.open("rb") as stream:
                        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
                    checksums[relative.as_posix()] = checksum
                    if relative.parts[0] not in ("config.json", "config.json.bak"):
                        copied = target / STORAGE_NAMES.get(relative.parts[0], relative.parts[0])
                        copied = copied.joinpath(*relative.parts[1:])
                        with copied.open("rb") as stream:
                            if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                                raise ValueError(f"Migration copy checksum mismatch: {relative}")
            report["sha256"] = checksums
            report["database_versions"] = inspect_databases(target, offline=True)
            layout = {"format": "easyreality.data-layout", "schema_version": 2,
                      "active": target.relative_to(root).as_posix(), "backup": backup.relative_to(root).as_posix()}
            if prior:
                layout["previous"] = prior["active"]
            if _inventory(source) != before:
                raise ValueError("Legacy files changed during migration")
            if cancelled and cancelled():
                raise InterruptedError("Migration cancelled")
            report.update(status="verified", layout=layout, revision=store.revision,
                          snapshot=store.inspect_head()["current"])
            checkpoint(backup / "report.json", report, "verified")
            if defer_accept:
                atomic_write_json(root / PENDING, {"format": "easyreality.pending-migration",
                                  "schema_version": 1, "active": layout["active"],
                                  "revision": store.revision})
            if prior:
                atomic_write_json(root / "layout.previous.json", prior)
            else:
                atomic_write_json(root / "layout.previous.json", layout)
            # This single pointer is the commit point. Every failure before it leaves legacy active.
            atomic_write_json(pointer, layout)
            refresh_layout()
            checkpoint(backup / "report.json", report, "activated")
            if not defer_accept:
                checkpoint(backup / "report.json", report, "accepted")
            return layout
        except Exception as exc:
            if report["status"] != "verified":
                report["status"] = "failed"
            report["error"] = f"{type(exc).__name__}: {exc}"
            try:
                atomic_write_json(backup / "report.json", report)
            except OSError:
                import logging
                logging.getLogger(__name__).exception("Could not write failed migration report: %s", backup)
            raise
