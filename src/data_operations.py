"""Transactions used after show workers stop; GUI and CLI share these operations."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sqlite3
import uuid

from atomic_io import atomic_write_json, exclusive_lock
from app_paths import refresh_layout, read_layout
from data_migration import _database_backup
from data_schema import join_state, split_state
from project_transfer import remap
from state_store import StateStore


def generation_path(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root / "data/v2") or not path.is_dir():
        raise ValueError("Invalid data generation")
    return path


def _copy_generation(source, target, *, cancelled=None, progress=None):
    files = [p for p in source.rglob("*") if p.is_file() and "config" not in p.relative_to(source).parts
             and not p.name.endswith(("-wal", "-shm", ".lock"))]
    for index, path in enumerate(files):
        if cancelled and cancelled():
            raise InterruptedError("Data transaction cancelled")
        if progress:
            progress(index, len(files), path.name)
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with path.open("rb") as stream:
            sqlite = stream.read(16) == b"SQLite format 3\x00"
        if sqlite:
            _database_backup(path, destination, cancelled)
        else:
            shutil.copy2(path, destination)


def commit_import(root, prepared, *, latest_state=None, progress=None, cancelled=None):
    """Switch exactly one pointer; every failure before it retains the complete old generation."""
    root = Path(root).resolve()
    with exclusive_lock(root / "migration.lock"):
        pointer = root / "layout.json"
        layout = read_layout(root)
        old = generation_path(root, layout["active"])
        target = root / "data/v2" / uuid.uuid4().hex
        target.mkdir()
        _copy_generation(old, target, progress=progress, cancelled=cancelled)
        staged = Path(prepared["generation"])
        _copy_generation(staged, target, progress=progress, cancelled=cancelled)
        state = deepcopy(prepared["state"])
        if latest_state is not None:
            parts = split_state(state)
            parts.settings = split_state(latest_state).settings
            parts.settings["_active_project"] = deepcopy(state["_active_project"])
            parts.devices = {}
            state = join_state(parts)
        # Covers in both config and imported metadata must point to the committed generation.
        changes = {}
        for source in (old, staged):
            for path in source.rglob("*"):
                if path.is_file():
                    changes[str(path)] = str(target / path.relative_to(source))
        state = remap(state, changes)
        metadata = target / "library/imported_meta.db"
        if metadata.is_file():
            with closing(sqlite3.connect(metadata, timeout=2)) as db, db:
                for sid, cover in db.execute("SELECT song_id,cover_path FROM songs").fetchall():
                    if cover in changes:
                        db.execute("UPDATE songs SET cover_path=? WHERE song_id=?", (changes[cover], sid))
        store = StateStore(target)
        store.save(state)
        if StateStore(target).load() != state:
            raise ValueError("Imported state verification failed")
        next_layout = dict(layout, active=target.relative_to(root).as_posix(), previous=layout["active"])
        if cancelled and cancelled():
            raise InterruptedError("Data transaction cancelled")
        atomic_write_json(root / "layout.previous.json", layout)
        atomic_write_json(pointer, next_layout)
        refresh_layout()
        # The pointer is already committed; report failure must not imply a rollback.
        try:
            atomic_write_json(Path(prepared["directory"]) / "import-report.json",
                              {"status": "committed", "generation": next_layout["active"],
                               "missing": prepared["missing"], "recognition": prepared["recognition"]})
        except OSError:
            import logging
            logging.getLogger(__name__).exception("Could not update committed import report")
        return next_layout


def restore_previous(root):
    """Restore an intact prior generation; keep the current one available for reversal."""
    root = Path(root).resolve()
    with exclusive_lock(root / "migration.lock"):
        pointer = root / "layout.json"
        layout = read_layout(root)
        previous = layout.get("previous")
        if not previous:
            raise ValueError("No previous data generation is available")
        target = generation_path(root, previous)
        StateStore(target).load()
        restored = dict(layout, active=previous, previous=layout["active"])
        atomic_write_json(root / "layout.previous.json", layout)
        atomic_write_json(pointer, restored)
        refresh_layout()
        return restored
