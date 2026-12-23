"""Transactional split settings/shared analysis/project snapshots, independent of Qt."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import uuid

from app_paths import UnsupportedVersion, require_version
from atomic_io import atomic_write_json, exclusive_lock
from data_schema import StateParts, join_state, split_state

FORMAT = "easyreality.runtime-state"
VERSION = 1
FILES = ("settings", "shared", "project", "devices")


class StateConflict(ValueError):
    pass


class StateStore:
    def __init__(self, root: Path):
        self.root = Path(root) / "config"
        self.head_path = self.root / "state.json"
        self.revision = None
        self._loaded_snapshot = None

    @property
    def exists(self):
        return self.head_path.exists() or self.head_path.with_suffix(".json.bak").exists()

    def inspect_head(self):
        def read(path):
            head = json.loads(path.read_text(encoding="utf-8"))
            require_version(head, FORMAT, VERSION)
            snapshot = head.get("current")
            if (not isinstance(snapshot, dict)
                    or not re.fullmatch(r"[0-9a-f]{32}", str(snapshot.get("revision")))
                    or not isinstance(snapshot.get("sha256"), dict)):
                raise ValueError("Damaged runtime state header")
            return head
        try:
            return read(self.head_path)
        except UnsupportedVersion:
            raise
        except (FileNotFoundError, ValueError):
            backup = self.head_path.with_suffix(".json.bak")
            if not backup.exists():
                raise
            head = read(backup)
            logging.getLogger(__name__).warning("Recovered backup state pointer: %s", self.head_path)
            return head

    _read_head = inspect_head

    def _read_snapshot(self, snapshot):
        revision = snapshot["revision"]
        if not re.fullmatch(r"[0-9a-f]{32}", str(revision)):
            raise ValueError("Invalid runtime state revision")
        directory = self.root / "states" / revision
        values = {}
        for name in FILES:
            payload = (directory / (name + ".json")).read_bytes()
            if hashlib.sha256(payload).hexdigest() != snapshot["sha256"][name]:
                raise ValueError(f"Runtime state checksum mismatch: {name}")
            value = json.loads(payload)
            if not isinstance(value, dict):
                raise ValueError(f"Invalid runtime state section: {name}")
            values[name] = value
        return join_state(StateParts(**values))

    def load(self):
        head = self._read_head()
        # Failing both copies is an explicit error, never a silent reset to defaults.
        try:
            state = self._read_snapshot(head["current"])
            self._loaded_snapshot = head["current"]
        except (OSError, ValueError, KeyError) as exc:
            if not head.get("previous"):
                raise ValueError("Current runtime state is damaged; restore its backup") from exc
            state = self._read_snapshot(head["previous"])
            self._loaded_snapshot = head["previous"]
            logging.getLogger(__name__).warning("Recovered previous runtime state: %s", self.head_path)
        self.revision = head["current"]["revision"]
        return state

    def save(self, state: dict):
        # Freeze the JSON view before I/O: GUI/scanner mutations may continue during fsync.
        state = json.loads(json.dumps(state, ensure_ascii=False, allow_nan=False))
        parts = split_state(state)
        with exclusive_lock(self.root / "write.lock"):
            head = self._read_head() if self.exists else None
            observed = head["current"]["revision"] if head else None
            if observed != self.revision:
                raise StateConflict("Runtime state changed in another writer; reload before saving")
            revision = uuid.uuid4().hex
            directory = self.root / "states" / revision
            checksums = {}
            for name in FILES:
                path = directory / (name + ".json")
                atomic_write_json(path, getattr(parts, name))
                checksums[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            snapshot = {"revision": revision, "sha256": checksums}
            if self._read_snapshot(snapshot) != state:
                raise ValueError("Split state did not round-trip exactly")
            if head:
                atomic_write_json(self.head_path.with_suffix(".json.bak"), head)
            atomic_write_json(self.head_path, {"format": FORMAT, "schema_version": VERSION,
                                             "current": snapshot,
                                             "previous": self._loaded_snapshot if head else None})
            self.revision = revision
            previous = self._loaded_snapshot
            self._loaded_snapshot = snapshot
            # The pointer is committed. A cleanup failure must not cause the
            # caller to retain a different session than the one now on disk.
            try:
                self._prune_states(revision, previous, head)
            except OSError as exc:
                logging.getLogger(__name__).warning("Old state cleanup deferred: %s", exc)

    def _prune_states(self, revision, previous, head):
        keep = {revision, previous["revision"] if previous else None}
        if head:
            keep.update(s["revision"] for s in (head.get("current"), head.get("previous"))
                        if isinstance(s, dict) and isinstance(s.get("revision"), str))
        states_root = (self.root / "states").resolve()
        for candidate in states_root.iterdir():
            if (candidate.name not in keep and re.fullmatch(r"[0-9a-f]{32}", candidate.name)
                    and candidate.is_dir() and not candidate.is_symlink()
                    and candidate.resolve().parent == states_root):
                try:
                    shutil.rmtree(candidate)
                except OSError as exc:
                    logging.getLogger(__name__).warning("Old state retained at %s: %s", candidate, exc)
