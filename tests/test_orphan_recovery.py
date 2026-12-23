"""Orphan recovery and publication failure tests for the active AVJ project."""
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from app_paths import read_layout
from atomic_io import atomic_write_json
from data_migration import migrate_data
from project_store import read_project
from startup_upgrade import finish, inspect_startup
from state_store import StateConflict, StateStore


def _lose_pointers(root):
    for name in ("layout.json", "layout.previous.json"):
        (root / name).unlink()


@pytest.mark.parametrize("entry", ["startup", "migrate"])
def test_lost_both_pointers_recovers_confirmed_generation_not_stale_flat_state(tmp_path, entry):
    atomic_write_json(tmp_path / "config.json", {"library": ["old.mov"]})
    layout = migrate_data(tmp_path)
    store = StateStore(tmp_path / layout["active"])
    store.load()
    store.save({"library": ["current.mov"]})
    _lose_pointers(tmp_path)
    if entry == "startup":
        assert inspect_startup(tmp_path) == (True, None)
    else:
        assert migrate_data(tmp_path) == layout
    assert read_layout(tmp_path) == layout
    assert StateStore(tmp_path / layout["active"]).load() == {"library": ["current.mov"]}
    assert len(list((tmp_path / "backups").iterdir())) == 1
    assert (tmp_path / "layout.json").read_bytes() == (tmp_path / "layout.previous.json").read_bytes()


@pytest.mark.parametrize("case", ["multiple", "missing_report", "uncommitted_edit"])
def test_no_guess_when_generation_identity_is_uncertain(tmp_path, case):
    layout = migrate_data(tmp_path)
    if case == "multiple":
        migrate_data(tmp_path, replace_layout=True)
    else:
        report_path = tmp_path / layout["backup"] / "report.json"
        if case == "missing_report":
            report_path.unlink()
        else:
            import json
            report = json.loads(report_path.read_text(encoding="utf-8"))
            atomic_write_json(report_path, dict(report, phase="verified"))
            store = StateStore(tmp_path / layout["active"])
            store.load()
            store.save({"library": ["new.mov"]})
    _lose_pointers(tmp_path)
    for action in (inspect_startup, migrate_data):
        with pytest.raises(StateConflict):
            action(tmp_path)
    assert not list(tmp_path.glob("layout*.json"))
    assert StateStore(tmp_path / layout["active"]).exists


def test_interrupted_first_migration_retry_without_pointers(tmp_path):
    with patch("data_migration._upgrade_runtime", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            migrate_data(tmp_path)
    assert inspect_startup(tmp_path) == (False, None)
    first = migrate_data(tmp_path, defer_accept=True)
    finish(tmp_path, rollback=True)
    assert inspect_startup(tmp_path) == (False, None)
    atomic_write_json(tmp_path / "config.json", {"library": ["retained"]})
    second = migrate_data(tmp_path)
    assert first != second
    assert StateStore(tmp_path / second["active"]).load() == {"library": ["retained"]}


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    import config
    StateStore(tmp_path).save({})
    monkeypatch.setattr(config, "app_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config.Config, "_migrate", lambda self: None)
    current = config.Config()
    current.save(force=True)
    try:
        yield current
    finally:
        current.companions.stop()


@pytest.mark.parametrize("fault", ["snapshot", "catalog"])
def test_failed_save_as_does_not_change_subsequent_save_target(tmp_path, cfg, fault):
    session = cfg.projects
    old = dict(cfg.data["_active_project"])
    path = tmp_path / "new.eravjproject"
    cfg.data["layers"] = [{"name": "new"}]
    fail = patch.object(cfg._store, "save") if fault == "snapshot" else patch.object(session.catalog, "remember")
    with fail as operation:
        operation.side_effect = OSError("disk full")
        with pytest.raises(OSError, match="disk full"):
            cfg.save_project_as(path)
    assert cfg.projects is session and session.document["id"] == old["id"]
    assert cfg.data["_active_project"] == old == StateStore(tmp_path).load()["_active_project"]
    cfg.data["layers"][0]["name"] = "continued"
    cfg.save(force=True)
    assert read_project(path)["project"]["layers"][0]["name"] == "new"
    assert read_project(session.path)["project"]["layers"][0]["name"] == "continued"
    assert StateStore(tmp_path).load()["_active_project"] == old


def test_post_commit_companion_error_keeps_new_session_active(tmp_path, cfg):
    path = tmp_path / "new.eravjproject"
    with patch.object(cfg.companions, "submit", side_effect=OSError("companion unavailable")):
        cfg.save_project_as(path)
    assert cfg.projects.path == path
    assert StateStore(tmp_path).load()["_active_project"] == cfg.data["_active_project"]
    assert cfg._dirty
    cfg.save(force=True)
    assert not cfg._dirty


def test_post_commit_cleanup_error_keeps_new_session_active(tmp_path, cfg, monkeypatch):
    path = tmp_path / "new.eravjproject"
    normal = Path.iterdir

    def refuse_cleanup(folder):
        if folder == (tmp_path / "config/states").resolve():
            raise PermissionError("directory enumeration unavailable")
        return normal(folder)

    monkeypatch.setattr(Path, "iterdir", refuse_cleanup)
    cfg.save_project_as(path)
    assert cfg.projects.path == path
    assert StateStore(tmp_path).load()["_active_project"] == cfg.data["_active_project"]
