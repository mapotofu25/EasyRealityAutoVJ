"""A late timer save must not change the identity of a Save As document."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def test_save_as_serializes_with_inflight_autosave(tmp_path, monkeypatch):
    import config
    import project_store
    from state_store import StateStore

    StateStore(tmp_path).save({})
    monkeypatch.setattr(config, "app_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config.Config, "_migrate", lambda self: None)
    cfg = config.Config()
    original = cfg.projects.path
    original_id = cfg.projects.document["id"]
    target = tmp_path / "copy.eravjproject"
    writing, release, requested, switched = (Event() for _ in range(4))
    writer = project_store.write_project

    def pause_after_old_write(path, *args, **kwargs):
        document = writer(path, *args, **kwargs)
        if path == original:
            # The previous project's save has not returned to ProjectSession yet.
            writing.set()
            assert release.wait(15)
        elif path == target:
            switched.set()
        return document

    def save_copy():
        requested.set()
        cfg.save_project_as(target)

    monkeypatch.setattr(project_store, "write_project", pause_after_old_write)
    cfg.data["layers"] = [{"name": "before"}]
    try:
        with ThreadPoolExecutor(2) as pool:
            background = pool.submit(cfg.save, force=True)
            try:
                assert writing.wait(15)
                cfg.data["layers"][0]["name"] = "after"
                copy = pool.submit(save_copy)
                assert requested.wait(15)
                assert not switched.wait(.2)
            finally:
                release.set()
            background.result(timeout=15)
            copy.result(timeout=15)
        assert switched.is_set()
        saved = project_store.read_project(target)
        assert saved["source_id"] == original_id != saved["id"]
        assert project_store.read_project(original)["project"]["layers"][0]["name"] == "before"
        assert saved["project"]["layers"][0]["name"] == "after"
        assert cfg.projects.document == saved
        state = StateStore(tmp_path).load()
        assert state["_active_project"] == {"path": str(target.resolve()), "id": saved["id"]}
        assert state["layers"] == saved["project"]["layers"]
    finally:
        cfg.companions.stop()
