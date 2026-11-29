"""Maintenance tools use the same data generation and refuse concurrent app writers."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from app_paths import data_root, runtime_root, storage_join
from atomic_io import atomic_write_json
from state_store import StateStore

_stores, _locks = {}, []


def path(name):
    return storage_join(str(runtime_root()), name)


def load_state():
    store = StateStore(runtime_root())
    if store.exists:
        state = store.load()
        _stores[str(runtime_root())] = store
        return state
    import json
    return json.loads(Path(path("config.json")).read_text(encoding="utf-8-sig"))


def save_state(state):
    store = _stores.get(str(runtime_root()))
    if store is not None:
        store.save(state)
    else:
        atomic_write_json(Path(path("config.json")), state)


def require_offline():
    from PySide6.QtCore import QLockFile
    data_root().mkdir(parents=True, exist_ok=True)
    for name in ("application.lock", "erlib.lock"):
        lock = QLockFile(str(data_root() / name))
        if not lock.tryLock(0):
            raise RuntimeError("Close AutoVJ and ERLIB before running a maintenance write")
        _locks.append(lock)
