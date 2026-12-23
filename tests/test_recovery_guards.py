"""Invariants shared by startup, explicit restore and portable document writes."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from app_paths import UnsupportedVersion, read_layout
from atomic_io import atomic_write_json
from data_migration import migrate_data
from data_operations import commit_import, restore_previous
import project_store
from project_store import ProjectConflict, open_compatible, read_project, write_project
from startup_upgrade import PENDING, finish, inspect_startup
from state_store import StateConflict, StateStore


@pytest.mark.parametrize("entry", ["startup", "migrate"])
def test_missing_pointer_keeps_recoverable_edits(tmp_path, entry):
    atomic_write_json(tmp_path / "config.json", {"library": ["obsolete"]})
    layout = migrate_data(tmp_path)
    store = StateStore(tmp_path / layout["active"])
    store.load()
    store.save({"library": ["recent"]})
    (tmp_path / "layout.json").unlink()
    if entry == "startup":
        assert inspect_startup(tmp_path) == (True, None)
    else:
        assert migrate_data(tmp_path) == layout
    assert (tmp_path / "layout.json").is_file()
    assert read_layout(tmp_path) == layout
    assert StateStore(tmp_path / layout["active"]).load() == {"library": ["recent"]}
    assert len(list((tmp_path / "backups").iterdir())) == 1


def test_interrupted_first_switch_does_not_promote_staged_generation(tmp_path, monkeypatch):
    import data_migration
    def stop_at_switch(path, value):
        if path == tmp_path / "layout.json":
            raise OSError("interrupted")
        atomic_write_json(path, value)
    with monkeypatch.context() as patch:
        patch.setattr(data_migration, "atomic_write_json", stop_at_switch)
        with pytest.raises(OSError, match="interrupted"):
            migrate_data(tmp_path, defer_accept=True)
    assert inspect_startup(tmp_path) == (False, None)
    assert not (tmp_path / "layout.json").exists()
    atomic_write_json(tmp_path / "config.json", {"library": ["edited after crash"]})
    layout = migrate_data(tmp_path, defer_accept=True)
    assert StateStore(tmp_path / layout["active"]).load()["library"] == ["edited after crash"]
    finish(tmp_path, rollback=True)
    assert inspect_startup(tmp_path) == (False, None)


@pytest.mark.parametrize("damage", ["missing", "invalid"])
def test_rollback_never_uses_older_head_for_revision_proof(tmp_path, damage):
    layout = migrate_data(tmp_path, defer_accept=True)
    store = StateStore(tmp_path / layout["active"])
    store.load()
    store.save({"library": ["new"]})
    current = store.head_path.read_bytes()
    if damage == "missing":
        store.head_path.unlink()
    else:
        store.head_path.write_text("{")
    with pytest.raises(StateConflict):
        finish(tmp_path, rollback=True)
    assert (tmp_path / "layout.json").exists()
    assert (tmp_path / PENDING).exists()
    assert read_layout(tmp_path) == layout
    store.head_path.write_bytes(current)
    assert store.load()["library"] == ["new"]


@pytest.mark.parametrize("operation", ["restore", "recover", "rollback", "import"])
def test_future_database_refused_before_switch(tmp_path, operation):
    first = migrate_data(tmp_path)
    source = tmp_path / first["active"]
    if operation in ("restore", "rollback"):
        migrate_data(tmp_path, replace_layout=True, defer_accept=(operation == "rollback"))
    elif operation == "import":
        source = tmp_path / "staged"
        (source / "library").mkdir(parents=True)
    else:
        (tmp_path / "layout.json").unlink()
    with closing(sqlite3.connect(source / "library/fingerprints.db")) as db:
        db.execute("CREATE TABLE fingerprints(hash TEXT, song_id INTEGER, offset INTEGER)")
        db.execute("PRAGMA user_version=999")
        db.commit()
    before = {p.name: p.read_bytes() for p in tmp_path.glob("layout*.json")}
    with pytest.raises(UnsupportedVersion):
        if operation == "rollback":
            finish(tmp_path, rollback=True)
        elif operation == "import":
            commit_import(tmp_path, {"generation": source, "state": {"library": []}})
        elif operation == "restore":
            restore_previous(tmp_path)
        else:
            inspect_startup(tmp_path)
    assert before == {p.name: p.read_bytes() for p in tmp_path.glob("layout*.json")}


def test_write_checks_identity_even_when_revision_matches(tmp_path):
    path = tmp_path / "active.eravjproject"
    old = write_project(path, {"library": ["first"]})
    swap = dict(old, id="replacement", project={"library": ["second"]})
    atomic_write_json(path, swap)
    with pytest.raises(ProjectConflict):
        write_project(path, {"library": ["third"]}, previous=old)
    assert read_project(path) == swap


def test_document_limits_apply_before_replacing_readable_file(tmp_path, monkeypatch):
    path = tmp_path / "active.eravjproject"
    old = write_project(path, {"library": []})
    before = path.read_bytes()
    monkeypatch.setattr(project_store, "MAX_DOCUMENT_BYTES", len(before) + 100)
    # More than 100 bytes as UTF-8, fewer than 100 code points including whitespace.
    with pytest.raises(ValueError, match="size limit"):
        write_project(path, {"library": ["歌" * 40]}, previous=old)
    assert path.read_bytes() == before
    assert read_project(path) == old


def test_upgrade_rejects_oversized_copy_without_publishing_it(tmp_path, monkeypatch):
    path = tmp_path / "old.eravjproject"
    document = write_project(path, {"library": []})
    del document["schema_version"]
    atomic_write_json(path, document)
    before = path.read_bytes()
    monkeypatch.setattr(project_store, "MAX_DOCUMENT_BYTES", len(before))
    with pytest.raises(ValueError, match="size limit"):
        open_compatible(tmp_path, path)
    assert path.read_bytes() == before
    assert not list((tmp_path / "projects").rglob("*.eravjproject"))


def test_nested_directory_cannot_be_activated_as_a_generation(tmp_path):
    layout = migrate_data(tmp_path)
    nested = tmp_path / layout["active"] / "nested"
    StateStore(nested).save({})
    pointer = tmp_path / "layout.json"
    atomic_write_json(pointer, dict(layout, previous=nested.relative_to(tmp_path).as_posix()))
    before = pointer.read_bytes()
    with pytest.raises(ValueError, match="Invalid data generation"):
        restore_previous(tmp_path)
    assert pointer.read_bytes() == before
