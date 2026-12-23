"""Legacy startup, unsupported versions and interruption at the pointer switch."""
from contextlib import closing
import json
import sqlite3
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from app_paths import UnsupportedVersion, read_layout
from atomic_io import atomic_write_json
from data_migration import migrate_data
from fp import FingerprintDB, FP_SCHEMA_VERSION
from startup_upgrade import PENDING, finish, inspect_startup
from state_store import StateConflict, StateStore


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _legacy(root):
    state = {"library": ["offline.mov"], "music_library": ["offline.wav"],
             "music_meta": {"offline.wav": {"build_ups": [{"start": 0, "beats": 32}],
                                            "grid": [], "manual": True}},
             "clip_scan_version": {"offline.mov": "1.9"}, "clip_tags_manual": {"offline.mov": []},
             "clip_tags_disabled": {"offline.mov": ["flash"]}, "proxy_paths": {"a": "b"},
             "output": {"configs": [{"screens": [{"screen": 0, "always_top": False}]}]},
             "unknown": {"future": [0, False, []]}}
    atomic_write_json(root / "config.json", state)
    return state


@pytest.mark.parametrize("kind", ["layout", "state"])
def test_future_header_never_recovers_older_backup(tmp_path, kind):
    root = tmp_path
    layout = migrate_data(root)
    store = StateStore(root / layout["active"])
    store.load()
    store.save({"x": 1})
    path = root / "layout.json" if kind == "layout" else store.head_path
    atomic_write_json(path, dict(_read(path), schema_version=1001))
    before = path.read_bytes()
    with pytest.raises(UnsupportedVersion):
        inspect_startup(root)
    with pytest.raises(UnsupportedVersion):
        migrate_data(root, replace_layout=True)
    if kind == "state":
        with pytest.raises(UnsupportedVersion):
            store.save({})
    assert path.read_bytes() == before


def test_resume_after_switch_and_no_extra_backup(tmp_path):
    state = _legacy(tmp_path)
    layout = migrate_data(tmp_path, defer_accept=True)
    assert StateStore(tmp_path / layout["active"]).load() == state
    path = tmp_path / layout["backup"] / "report.json"
    report = _read(path)
    assert report["phase"] == "activated"
    # Simulate loss of power just before activation acknowledgement.
    report["phase"] = "verified"
    del report["phases"]["activated"]
    atomic_write_json(path, report)
    assert inspect_startup(tmp_path)[1]["phase"] == "verified"
    finish(tmp_path)
    assert list(_read(path)["phases"]) == ["prepared", "verified", "activated", "accepted"]
    assert inspect_startup(tmp_path) == (True, None)
    assert migrate_data(tmp_path) == layout
    assert len(list((tmp_path / "backups").iterdir())) == 1
    assert _read(tmp_path / "config.json") == state


def test_first_open_rollback_and_later_edit_protection(tmp_path):
    state = _legacy(tmp_path)
    layout = migrate_data(tmp_path, defer_accept=True)
    finish(tmp_path, rollback=True)
    assert not (tmp_path / "layout.json").exists()
    assert _read(tmp_path / "config.json") == state
    assert _read(tmp_path / layout["backup"] / "report.json")["phase"] == "rolled_back"
    layout = migrate_data(tmp_path, defer_accept=True)
    store = StateStore(tmp_path / layout["active"])
    store.load()
    store.save({"new": True})
    with pytest.raises(StateConflict):
        finish(tmp_path, rollback=True)
    assert read_layout(tmp_path) == layout
    assert store.load() == {"new": True}


def test_restore_reverts_to_prior_generation(tmp_path):
    old = migrate_data(tmp_path)
    _legacy(tmp_path)
    migrate_data(tmp_path, replace_layout=True, defer_accept=True)
    finish(tmp_path, rollback=True)
    assert read_layout(tmp_path) == old


def test_source_changed_during_migration(tmp_path):
    _legacy(tmp_path)
    (tmp_path / "erlib_ui.ini").write_text("initial")
    def change(i, *args):
        if i == 1:
            atomic_write_json(tmp_path / "config.json", {"edited": True})
    with pytest.raises(ValueError, match="changed"):
        migrate_data(tmp_path, progress=change)
    assert not (tmp_path / "layout.json").exists()
    assert _read(tmp_path / "config.json") == {"edited": True}


def test_cancel_after_last_backup_leaves_flat_data(tmp_path):
    state = _legacy(tmp_path)
    cancelled = []
    with pytest.raises(InterruptedError):
        migrate_data(tmp_path, progress=lambda *args: cancelled.append(True),
                     cancelled=lambda: bool(cancelled))
    assert _read(tmp_path / "config.json") == state
    assert not (tmp_path / "layout.json").exists()


def _db(path, version):
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE fingerprints(hash TEXT, song_id INTEGER, offset INTEGER)")
        db.execute("CREATE INDEX idx_hash ON fingerprints(hash)")
        db.execute("INSERT INTO fingerprints VALUES ('old', 4, 2)")
        db.execute(f"PRAGMA user_version={version}")
        db.commit()


@pytest.mark.parametrize("version", [0, 1, FP_SCHEMA_VERSION])
def test_fingerprint_archive_preserves_rows(tmp_path, version):
    path = tmp_path / "fingerprints.db"
    _db(path, version)
    for _ in range(2):
        with closing(FingerprintDB(path).conn) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == FP_SCHEMA_VERSION
            table = "fingerprints"
            if version < FP_SCHEMA_VERSION:
                assert db.execute("SELECT * FROM fingerprints").fetchall() == []
                table += f"_legacy_v{version}"
            assert db.execute(f"SELECT * FROM {table}").fetchall() == [("old", 4, 2)]
            assert db.execute("SELECT tbl_name FROM sqlite_master WHERE name='idx_hash'").fetchone()[0] == "fingerprints"


def test_future_fingerprints_not_opened_for_write(tmp_path):
    path = tmp_path / "fingerprints.db"
    _db(path, FP_SCHEMA_VERSION + 1)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        FingerprintDB(path)
    with pytest.raises(UnsupportedVersion):
        migrate_data(tmp_path)
    assert path.read_bytes() == before
    assert not (tmp_path / "layout.json").exists()


@pytest.mark.parametrize("held", [False, True])
def test_shared_avj_lib_startup(tmp_path, qapp, monkeypatch, held):
    import startup_data
    monkeypatch.setenv("AUTO_VJ_DATA_DIR", str(tmp_path))
    reports = []
    monkeypatch.setattr(startup_data, "_show_report", reports.append)
    state = _legacy(tmp_path)
    assert startup_data.prepare_data(qapp, legacy_lock_held=held)
    startup_data.accept_data()
    assert not startup_data.prepare_data(qapp, legacy_lock_held=held)
    assert not startup_data.prepare_data(qapp, legacy_lock_held=held)
    assert not (tmp_path / PENDING).exists()
    assert len(reports) == 1
    assert StateStore(tmp_path / reports[0]["active"]).load() == state


def test_interrupted_activation_with_damaged_copy(tmp_path):
    state = _legacy(tmp_path)
    layout = migrate_data(tmp_path, defer_accept=True)
    store = StateStore(tmp_path / layout["active"])
    revision = store.inspect_head()["current"]["revision"]
    (store.root / "states" / revision / "project.json").write_text("corrupt")
    with pytest.raises(ValueError, match="damaged"):
        inspect_startup(tmp_path)
    assert not (tmp_path / "layout.json").exists()
    assert _read(tmp_path / "config.json") == state


def test_lib_cannot_migrate_while_avj_locked(tmp_path, qapp, monkeypatch):
    import startup_data
    from PySide6.QtCore import QLockFile
    monkeypatch.setenv("AUTO_VJ_DATA_DIR", str(tmp_path))
    lock = QLockFile(str(tmp_path / "application.lock"))
    assert lock.tryLock(0)
    try:
        with pytest.raises(ValueError):
            startup_data.prepare_data(qapp)
        assert not (tmp_path / "layout.json").exists()
    finally:
        lock.unlock()


def test_locked_database_never_switches(tmp_path):
    path = tmp_path / "fingerprints.db"
    _db(path, FP_SCHEMA_VERSION)
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN EXCLUSIVE")
        with pytest.raises((BlockingIOError, sqlite3.OperationalError)):
            migrate_data(tmp_path)
        assert not (tmp_path / "layout.json").exists()


def test_backup_requires_confirmation_and_preserves_broken_source(tmp_path, qapp, monkeypatch):
    from legacy_source import choose_source
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setenv("AUTO_VJ_DATA_DIR", str(tmp_path))
    primary = tmp_path / "config.json"
    primary.write_text("corrupted")
    atomic_write_json(tmp_path / "config.json.bak", {"music_library": []})
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Cancel)
    with pytest.raises(InterruptedError):
        choose_source(tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    source, use_backup = choose_source(tmp_path)
    assert use_backup
    layout = migrate_data(tmp_path, source=source, use_backup=use_backup)
    assert StateStore(tmp_path / layout["active"]).load() == {"music_library": []}
    assert primary.read_text() == "corrupted"


def test_explicit_root_skips_portable_data(tmp_path, monkeypatch):
    import legacy_source
    portable = tmp_path / "portable"
    _legacy(portable)
    isolated = tmp_path / "empty"
    monkeypatch.setenv("AUTO_VJ_DATA_DIR", str(isolated))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(portable / "app.exe"))
    assert legacy_source.candidates(isolated) == []
    monkeypatch.delenv("AUTO_VJ_DATA_DIR")
    assert legacy_source.candidates(isolated) == [portable]
    _legacy(isolated)
    assert legacy_source.candidates(isolated) == [isolated, portable]


def test_conflicting_archive_is_not_overwritten(tmp_path):
    path = tmp_path / "fingerprints.db"
    _db(path, 1)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE fingerprints_legacy_v1 (saved TEXT)")
    with pytest.raises(sqlite3.OperationalError):
        FingerprintDB(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM fingerprints").fetchall() == [("old", 4, 2)]
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1


def test_future_lib_header_stops_migration(tmp_path):
    path = tmp_path / "erlib_scan.eravjlib"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE meta(key TEXT, value TEXT)")
        db.execute("INSERT INTO meta VALUES ('format_version', '999')")
        db.commit()
    with pytest.raises(UnsupportedVersion):
        migrate_data(tmp_path)
    assert not (tmp_path / "layout.json").exists()
