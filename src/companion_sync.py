"""Coalesce committed analysis changes on one worker, outside GUI/render threads."""
from __future__ import annotations

from copy import deepcopy
import logging
from pathlib import Path
import threading
import uuid

from analysis_library import AnalysisLibrary
from analysis_records import audio_record, video_record
from app_paths import storage_join
from companion_queue import CompanionQueue


def records(state):
    result = {}
    for path in state.get("clip_scanned", {}):
        if state.get("clip_unverified", {}).get(path):
            continue
        record = video_record(state, path)
        if record:
            result[("video", path)] = record
    for path in state.get("music_meta", {}):
        record = audio_record(state, path)
        if record and record[0]:
            result[("audio", path)] = record
    return result


class CompanionSync:
    def __init__(self, root: Path, initial: dict):
        self.root = Path(root)
        self._observed = records(initial)
        self._journal = CompanionQueue(self.root / "library" / "companion-sync.sqlite")
        self._pending = self._journal.load()
        blocked = {("video", path) for path, value in initial.get("clip_unverified", {}).items() if value}
        self._blocked = blocked
        self._journal.update({}, self._pending.keys() & blocked)
        for key in blocked:
            self._pending.pop(key, None)
        self._condition = threading.Condition()
        self._stop = threading.Event()
        self._thread = None
        # Resume recorded work only. Existing analyses are not a startup rescan.
        if self._pending:
            changes = {}
            for key, (value, local, token) in self._pending.items():
                current = self._observed.get(key)
                if current is not None and current != value:
                    changes[key] = (deepcopy(current),
                        deepcopy((initial.get("music_meta") or {}).get(key[1], {})), uuid.uuid4().hex)
            self._journal.update(changes)
            self._pending.update(changes)
            self._thread = threading.Thread(target=self._run, name="companion-sync", daemon=True)
            self._thread.start()

    def submit(self, state: dict, *, force_audio=(), force_video=()):
        current = records(state)
        force_audio = set(force_audio)
        force_video = set(force_video)
        with self._condition:
            if self._stop.is_set():
                return
            self._blocked = {("video", path) for path, value in state.get("clip_unverified", {}).items() if value}
            changes = {}
            for key, value in current.items():
                if (value != self._observed.get(key) or (key[0] == "audio" and key[1] in force_audio)
                        or (key[0] == "video" and key[1] in force_video)):
                    # One latest record per asset; repeated slider edits cannot grow a queue.
                    changes[key] = (*deepcopy((value, (state.get("music_meta") or {}).get(key[1], {}))),
                                    uuid.uuid4().hex)
            removed = (self._observed.keys() - current.keys()) | (self._pending.keys() & self._blocked)
            self._journal.update(changes, removed)
            self._pending.update(changes)
            for key in removed:
                self._pending.pop(key, None)
            self._observed = current
            if self._pending and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._run, name="companion-sync", daemon=True)
                self._thread.start()
            self._condition.notify()

    def _run(self):
        library = None
        attempted = {}
        while not self._stop.is_set():
            with self._condition:
                attempted = {key: token for key, token in attempted.items() if key in self._pending}
                eligible = [key for key, task in self._pending.items() if task[2] != attempted.get(key)]
                if not eligible:
                    self._condition.wait(timeout=.5)
                    continue
                # Wait briefly so a scan's fingerprint batch can commit before its companion.
                self._condition.wait(timeout=.5)
                if self._stop.is_set():
                    return
                # The debounce releases this lock; submit may remove/change a task.
                key = next((key for key in eligible if key in self._pending), None)
                if key is None:
                    continue
                value, local, token = self._pending[key]
            kind, path = key
            try:
                if library is None:
                    library = AnalysisLibrary(self.root)
                if kind == "video":
                    status = library.publish(Path(path), value, kind=kind,
                        algorithm_version=f"dynamic-{value['dyn_tag_ver']}",
                        cancelled=lambda: self._stop.is_set() or key in self._blocked)
                else:
                    from audio_companions import publish_audio
                    status = publish_audio({"music_meta": {path: local}}, path, library,
                        Path(storage_join(str(self.root), "fingerprints.db")), self._stop.is_set)
                if status != "synced":
                    logging.getLogger(__name__).warning("Companion %s: %s", status, path)
                else:
                    with self._condition:
                        self._journal.acknowledge(key, token)
                        if self._pending.get(key, (None, None, None))[2] == token:
                            self._pending.pop(key)
            except InterruptedError:
                if self._stop.is_set():
                    return
            except Exception:
                logging.getLogger(__name__).exception("Companion synchronization failed: %s", path)
            finally:
                # Failed/read-only/conflicting tasks survive restart, without a retry loop.
                attempted[key] = token

    def stop(self, timeout=1):
        self._stop.set()
        with self._condition:
            self._condition.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=timeout)


def reuse_video(path: str, root: Path, *, companion_from=None, cancelled=None, progress=None,
                verify_source=True):
    """Reuse a validated container; emergency imports may explicitly skip source hashing."""
    from asset_metadata import companion_path, read_metadata
    from atomic_io import atomic_write_bytes
    source = Path(path)
    target = companion_path(source)
    origin = companion_path(Path(companion_from)) if companion_from else target
    if not origin.is_file():
        return None
    library = AnalysisLibrary(root)
    if origin != target and not target.exists():
        verified = read_metadata(origin, source if verify_source else None, cancelled,
                      progress=(lambda done, total: progress(done, total * 2)) if progress else None,
                      identity_cache=library.identity_cache)
        if source.stat().st_size != verified.manifest["asset"]["size_bytes"]:
            raise ValueError("Metadata belongs to different source size")
        atomic_write_bytes(target, verified.payload)
        if progress is not None:
            original_progress = progress
            progress = lambda done, total: original_progress(total + done, total * 2)
    metadata = library.load_companion(source, cancelled, progress=progress, verify_source=verify_source)
    if metadata.manifest["asset"]["kind"] != "video":
        raise ValueError("Expected video companion")
    record = metadata.json_component("analysis.json")
    from analysis_records import apply_video
    apply_video({}, path, record)
    return record


def apply_to_item(state: dict, item, analysis: dict, *, verified=None):
    """Apply shared facts, retaining every project-specific user decision."""
    from analysis_records import apply_video
    from tags_def import COVERAGE_FULL
    if verified is None:
        verified = not state.get("clip_unverified", {}).get(item.path, False)
    apply_video(state, item.path, analysis, verified=verified)
    item._thumbnail_companion_checked = not verified
    item.tags = list((state.get("clip_tags") or {}).get(item.path, []))
    item.score = (state.get("clip_score") or {}).get(item.path)
    item.scanned = bool((state.get("clip_scanned") or {}).get(item.path))
    existing = (state.get("clip_roles") or {}).get(item.path)
    if existing is not None:
        item.roles = dict(existing)
    else:
        # A suggestion for a new project; it is deliberately absent from the shared companion.
        item.roles = {"fg": COVERAGE_FULL not in item.tags, "bg": COVERAGE_FULL in item.tags}
        state.setdefault("clip_roles", {})[item.path] = dict(item.roles)
