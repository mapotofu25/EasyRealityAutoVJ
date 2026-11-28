"""Independent stage documents; local settings and shared analyses stay in StateStore."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import uuid

from atomic_io import atomic_write_json, exclusive_lock
from data_schema import StateParts, join_state, split_state

FORMAT = "easyreality.stage-project"
VERSION = 1
MAX_DOCUMENT_BYTES = 32 * 1024 * 1024


class ProjectConflict(ValueError):
    pass


def read_project(path: Path) -> dict:
    path = Path(path)
    if path.stat().st_size > MAX_DOCUMENT_BYTES:
        raise ValueError("Project document exceeds size limit")
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(document, dict) or document.get("format") != FORMAT
            or document.get("schema_version") != VERSION
            or not isinstance(document.get("project"), dict)
            or not isinstance(document.get("id"), str)
            or not isinstance(document.get("revision"), str)):
        raise ValueError("Unsupported or invalid stage project")
    # Reserved settings/shared keys in a foreign document cannot become local device settings.
    parts = split_state(document["project"])
    if parts.settings or parts.shared or parts.devices:
        raise ValueError("Stage project contains local settings or shared analysis")
    return document


def write_project(path: Path, project: dict, *, name=None, previous=None, source_id=None) -> dict:
    path = Path(path)
    with exclusive_lock(Path(str(path) + ".lock")):
        current = read_project(path) if path.exists() else None
        if (current and (previous is None or current["revision"] != previous.get("revision"))
                or not current and previous is not None):
            raise ProjectConflict("Project changed in another writer; current file was preserved")
        document = deepcopy(current) if current else {
            "format": FORMAT, "schema_version": VERSION, "id": uuid.uuid4().hex,
            "name": name or path.stem}
        document.update(project=deepcopy(project), revision=uuid.uuid4().hex)
        if name:
            document["name"] = name
        if source_id:
            document["source_id"] = source_id
        # Validate the same contract before replacing a previously usable document.
        parts = split_state(project)
        if parts.settings or parts.shared or parts.devices:
            raise ValueError("Project data must not contain device settings or shared analysis")
        atomic_write_json(path, document)
        return document


class ProjectSession:
    def __init__(self, root: Path, state: dict):
        self.root = Path(root)
        from project_catalog import ProjectCatalog
        self.catalog = ProjectCatalog(root)
        active = state.get("_active_project")
        self.path = Path(active["path"]) if isinstance(active, dict) else self.default_path
        if isinstance(active, dict) and not self.path.is_file():
            raise FileNotFoundError(f"Active project is unavailable; locate or restore it: {self.path}")
        self.document = (read_project(self.path) if self.path.exists() else
                         write_project(self.path, split_state(state).project, name="Default"))
        # A project may have been edited in another process since the last runtime snapshot.
        parts = split_state(state)
        parts.project = deepcopy(self.document["project"])
        restored = join_state(parts)
        state.clear()
        state.update(restored)
        self._mark(state)
        self.catalog.restore(self.document["id"], state)
        self.catalog.remember(self.document["id"], self.path, state)

    @property
    def default_path(self):
        return self.root / "projects" / "default" / "show.eravjproject"

    def _mark(self, state):
        state["_active_project"] = {"path": str(self.path.resolve()), "id": self.document["id"]}

    def save(self, state: dict):
        project = split_state(state).project
        if project != self.document["project"]:
            self.document = write_project(self.path, project, previous=self.document)
        self._mark(state)

        self.catalog.remember(self.document["id"], self.path, state)

    def save_as(self, state: dict, path: Path, name=None):
        # Save As always allocates a new identity, even when the stage settings match.
        document = write_project(path, split_state(state).project, name=name,
                                 source_id=self.document["id"])
        self.path, self.document = Path(path), document
        self._mark(state)
        self.catalog.remember(self.document["id"], self.path, state)
        return document

    def new(self, path: Path, project: dict, name=None):
        return write_project(path, split_state(project).project, name=name)

    def activate(self, state: dict, path: Path) -> dict:
        """Prepare a fresh runtime view; caller commits it only after all show writers stop."""
        document = read_project(path)
        parts = split_state(state)
        local_devices = parts.settings.setdefault("_project_devices", {})
        local_devices[self.document["id"]] = deepcopy(parts.devices)
        parts.devices = deepcopy(local_devices.get(document["id"], {}))
        parts.project = deepcopy(document["project"])
        result = join_state(parts)
        # Keep unbound foreign screens closed. Do not select a monitor by an old index.
        for cfg in result.get("output", {}).get("configs", []):
            for screen in cfg.get("screens", []):
                screen.setdefault("display", -2)
        result["_active_project"] = {"path": str(Path(path).resolve()), "id": document["id"]}
        self.catalog.restore(document["id"], result)
        return result

    def protected_ids(self):
        return self.catalog.protected_song_ids(self.document["id"])
