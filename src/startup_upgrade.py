"""Qt-free checks for shared AVJ / LIB startup, including crash recovery."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing

from app_paths import STORAGE_NAMES, UnsupportedVersion, read_layout, refresh_layout, require_version
from atomic_io import atomic_write_json, exclusive_lock
from state_store import FORMAT, VERSION, StateConflict, StateStore

PENDING = "migration.pending.json"


def checkpoint(report_path, report, phase):
    # status=verified is the historical restore tool's backup integrity indicator.
    report["phase"] = phase
    report.setdefault("phases", {})[phase] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(report_path, report)


def _report_path(root, active):
    if not re.fullmatch(r"data/v2/[a-f0-9]{32}", active):
        raise ValueError("Unexpected pending migration path")
    path = root / "backups" / ("migration-" + active.split("/")[-1]) / "report.json"
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Invalid backup location")
    return path


def _pending(root):
    marker = root / PENDING
    if not marker.exists():
        return None
    task = json.loads(marker.read_text(encoding="utf-8"))
    require_version(task, "easyreality.pending-migration", 1)
    active = task["active"]
    path = _report_path(root, active)
    report = json.loads(path.read_text(encoding="utf-8"))
    require_version(report, "easyreality.migration-report", 1)
    if report.get("active") != active or report.get("revision") != task["revision"]:
        raise StateConflict(f"Migration record changed: {path}")
    if not (root / "layout.json").exists() or read_layout(root)["active"] != active:
        # The switch never committed, or the user restored another generation.
        return None
    if report["phase"] == "accepted":
        return None
    return path, report


def finish(root, *, rollback=False):
    """Never let an interrupted activation overwrite edits in a newer revision."""
    root = Path(root)
    if not (root / PENDING).exists():
        return
    with exclusive_lock(root / "migration.lock"):
        pending = _pending(root)
        if pending:
            path, report = pending
            if rollback:
                target = root / report["active"]
                store = StateStore(target)
                with exclusive_lock(store.root / "write.lock"):
                    # A backup may predate user edits. Only the primary head
                    # can prove the exact revision we are about to deactivate.
                    try:
                        head = json.loads(store.head_path.read_text(encoding="utf-8"))
                        require_version(head, FORMAT, VERSION)
                        current = head.get("current")
                    except UnsupportedVersion:
                        raise
                    except (OSError, ValueError) as exc:
                        raise StateConflict(f"Cannot verify current revision: {target}") from exc
                    if current != report["snapshot"]:
                        raise StateConflict(f"New edits preserved at {target}. Backup: {path}")
                    pointer = root / "layout.json"
                    if json.loads(pointer.read_text(encoding="utf-8")) != report["layout"]:
                        raise StateConflict(f"Layout changed; preserved {target}")
                    if report.get("prior"):
                        prior = report["prior"]
                        require_version(prior, "easyreality.data-layout", 2)
                        validate_generation(generation_path(root, prior["active"]))
                        atomic_write_json(pointer, prior)
                    else:
                        # Legacy files were never touched. A duplicate pointer to
                        # the NEW generation is not a legacy backup.
                        (root / "layout.previous.json").unlink(missing_ok=True)
                        pointer.unlink()
                    refresh_layout()
                checkpoint(path, report, "rolled_back")
            else:
                if "activated" not in report["phases"]:
                    checkpoint(path, report, "activated")
                checkpoint(path, report, "accepted")
        (root / PENDING).unlink(missing_ok=True)


def inspect_databases(target, *, offline=False):
    """Read SQLite header/table metadata only. Never start a writer to check a version."""
    versions = {}
    for name, table in (("fingerprints.db", "fingerprints"), ("erlib_scan.eravjlib", "meta"),
                        ("imported_meta.db", "songs"), ("bandfeat.db", "bandfeat")):
        path = target / STORAGE_NAMES[name]
        if not path.exists() or not path.stat().st_size:
            continue
        url = path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if offline else "")
        with closing(sqlite3.connect(url, uri=True, timeout=1)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                              (table,)).fetchone():
                raise ValueError(f"Missing {table} in {path}")
            if name == "fingerprints.db":
                from fp import FP_SCHEMA_VERSION
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if not 0 <= version <= FP_SCHEMA_VERSION:
                    raise UnsupportedVersion(f"Unsupported fingerprint version {version}: {path}")
                versions[name] = version
                if version < FP_SCHEMA_VERSION and db.execute("SELECT 1 FROM fingerprints LIMIT 1").fetchone():
                    versions["rebuild_fingerprints"] = True
            elif name == "erlib_scan.eravjlib":
                from erlib.format import FORMAT_VERSION
                row = db.execute("SELECT value FROM meta WHERE key='format_version'").fetchone()
                if row and int(row[0]) != FORMAT_VERSION:
                    raise UnsupportedVersion(f"Unsupported LIB version {row[0]}: {path}")
                versions[name] = int(row[0]) if row else None
    return versions


def generation_path(root, relative):
    """A restored layout must pass the same direct-child check as read_layout."""
    root = Path(root).resolve()
    target = (root / relative).resolve()
    generations = (root / "data/v2").resolve()
    if (target.parent != generations or not generations.is_relative_to(root)
            or not target.is_dir()):
        raise ValueError("Invalid data generation")
    return target


def validate_generation(target):
    """Check the same runtime/database contract before restoring a pointer."""
    state = StateStore(target).load()
    inspect_databases(target)
    return state


def _migration_report(root, active):
    if not re.fullmatch(r"data/v2/[a-f0-9]{32}", active):
        return {}
    path = _report_path(root, active)
    if not path.exists():
        return {}
    report = json.loads(path.read_text(encoding="utf-8"))
    require_version(report, "easyreality.migration-report", 1)
    if report.get("active", active) != active:
        raise StateConflict(f"Migration backup identity changed: {path}")
    if report.get("phase") not in (None, "prepared", "verified", "rolled_back",
                                    "activated", "accepted"):
        raise UnsupportedVersion(f"Unknown migration phase: {path}")
    return report


def _uncommitted(report):
    return (report.get("phase") in {"prepared", "verified", "rolled_back"}
            or ("phase" not in report and report.get("status") in {"preparing", "failed"}))


def _find_orphan_layout(root):
    """Only inspect generation headers when both pointers are unavailable."""
    generations = root / "data/v2"
    if not generations.exists():
        return None
    candidate = None
    for folder in generations.iterdir():
        if not folder.is_dir():
            continue
        active = folder.relative_to(root).as_posix()
        target = generation_path(root, active)
        if not any(target.iterdir()):
            continue  # Interrupted directory creation before a backup began.
        report = _migration_report(root, active)
        if _uncommitted(report):
            # An interrupted conversion has no edits of its own. Never hide
            # a later writer behind an out-of-date initial migration report.
            snapshot = report.get("snapshot")
            store = StateStore(target)
            if store.exists and (store.head_path.with_suffix(".json.bak").exists()
                                 or snapshot and store.inspect_head()["current"] != snapshot):
                raise StateConflict(f"Unconfirmed generation has later edits: {target}")
            continue
        layout = report.get("layout")
        if (candidate is not None or report.get("phase") not in {"activated", "accepted"}
                or not isinstance(layout, dict) or layout.get("active") != active):
            raise StateConflict(f"Cannot identify the active generation. Data preserved: {generations}")
        require_version(layout, "easyreality.data-layout", 2)
        candidate = layout
    return candidate


def recover_missing_layout(root):
    """Called under migration.lock. Never overwrite a recoverable generation."""
    pointer = root / "layout.json"
    if pointer.exists():
        return
    previous = root / "layout.previous.json"
    layout = read_layout(root) if previous.exists() else None
    if layout is None or _uncommitted(_migration_report(root, layout["active"])):
        layout = _find_orphan_layout(root)
        if layout is None:
            return
    validate_generation(root / layout["active"])
    if not previous.exists():
        atomic_write_json(previous, layout)
    atomic_write_json(pointer, layout)
    refresh_layout()


def inspect_startup(root, *, versions=None):
    """Return (has_current_layout, pending_report). No decoding or media walks."""
    root = Path(root)
    refresh_layout()
    if not (root / "layout.json").exists():
        if (root / "layout.previous.json").exists() or (root / "data/v2").exists():
            with exclusive_lock(root / "migration.lock"):
                recover_missing_layout(root)
        if not (root / "layout.json").exists():
            return False, None
    layout = read_layout(root)
    store = StateStore(root / layout["active"])
    store.inspect_head()
    detected = inspect_databases(root / layout["active"])
    if versions is not None:
        versions.update(detected)
    pending = _pending(root)
    if pending:
        # Resume after process termination between the atomic switch and open.
        # Damaged snapshot data may be rolled back only at its original revision.
        try:
            store.load()
        except (OSError, ValueError):
            finish(root, rollback=True)
            raise
        return True, pending[1]
    return True, None
