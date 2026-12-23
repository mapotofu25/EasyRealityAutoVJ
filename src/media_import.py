"""Bounded background media import and parallel companion verification."""
from dataclasses import dataclass, field
import logging
import os
import sqlite3
from queue import Empty, Full, Queue
import threading
import time

from PySide6.QtCore import QThread, Signal

LOG = logging.getLogger(__name__)


@dataclass
class _Job:
    source: str
    item: object
    updates: Queue = field(default_factory=lambda: Queue(maxsize=1))
    percent: int = -1

    def progress(self, done, total):
        try:
            self.updates.get_nowait()
        except Empty:
            pass
        self.updates.put_nowait(min(99, int(done / max(1, total) * 100)))


class ImportWorker(QThread):
    """Scan/copy in order; verify at most two media files concurrently.

    Qt signals originate only from this coordinator. Hash workers publish bounded
    latest progress and results, and never touch widgets or emit image payloads.
    """
    scanned = Signal(int)
    progress = Signal(int, int, str, int)
    batch = Signal(list)
    done = Signal(int, int)
    failed = Signal(str)
    companion_failed = Signal(str)

    BATCH = 200
    VERIFY_WORKERS = 2

    def __init__(self, paths, strategy="link", lib_dir="", existing=None, copy_fn=None):
        super().__init__()
        self.paths = list(paths)
        self.strategy = strategy
        self.lib_dir = lib_dir
        self.existing = set(existing or ())
        self.copy_fn = copy_fn
        self._stop = False
        self._skip_verification = threading.Event()

    @property
    def verification_skipped(self):
        return self._skip_verification.is_set()

    def skip_verification(self):
        """Cancel content hashing, then reuse companions for this import only."""
        self._skip_verification.set()

    def stop(self):
        self._stop = True

    def _discover(self):
        from media_manager import kind_of, _is_proxy_path
        found = []
        for path in self.paths:
            if self._stop:
                break
            if os.path.isdir(path):
                for root, _dirs, files in os.walk(path):
                    if self._stop:
                        break
                    for name in files:
                        candidate = os.path.join(root, name)
                        if kind_of(candidate) and not _is_proxy_path(candidate):
                            found.append(candidate)
                            if len(found) % self.BATCH == 0:
                                self.scanned.emit(len(found))
            elif kind_of(path) and not _is_proxy_path(path):
                found.append(path)
        self.scanned.emit(len(found))
        return found

    def _verify(self, jobs, results, halt):
        from app_paths import runtime_root
        from companion_sync import reuse_video
        while not halt.is_set():
            try:
                job = jobs.get(timeout=.1)
            except Empty:
                continue
            analysis, error = None, None
            try:
                if job.item.kind == "video":
                    verify_source = not self.verification_skipped

                    def reuse(verify):
                        def cancelled():
                            return self._stop or halt.is_set() or (verify and self.verification_skipped)

                        # Parallel imports can contend on first-time SQLite schema creation.
                        # Retry transient lock failures only; never mask bad metadata.
                        for attempt in range(3):
                            if cancelled():
                                raise InterruptedError("Verification cancelled")
                            try:
                                return reuse_video(job.item.path, runtime_root(), companion_from=job.source,
                                                   cancelled=cancelled, progress=job.progress, verify_source=verify)
                            except sqlite3.OperationalError as exc:
                                code = getattr(exc, "sqlite_errorcode", 0) & 0xff
                                if attempt == 2 or code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                                    raise
                                halt.wait(.05 * (attempt + 1))

                    try:
                        analysis = reuse(verify_source)
                    except InterruptedError:
                        if self._stop or halt.is_set() or not self.verification_skipped:
                            raise
                        verify_source = False
                        analysis = reuse(False)
                    job.item._portable_verified = verify_source
                    if not verify_source:
                        # The import already inspected optional pictures. A later
                        # thumbnail worker must not restart a full content hash.
                        job.item._thumbnail_companion_checked = True
            except Exception as exc:
                error = exc
            while not halt.is_set():
                try:
                    results.put((job, analysis, error), timeout=.1)
                    break
                except Full:
                    continue

    def run(self):
        workers, halt = [], threading.Event()
        items = []
        try:
            from media_manager import MediaItem
            if self.strategy in ("copy", "move"):
                if not self.lib_dir:
                    raise ValueError("No media storage directory selected")
                os.makedirs(self.lib_dir, exist_ok=True)
            found = self._discover()
            if self._stop:
                return
            count = max(1, min(4, self.VERIFY_WORKERS))
            jobs, results = Queue(maxsize=count), Queue(maxsize=count)
            for index in range(count):
                thread = threading.Thread(target=self._verify, args=(jobs, results, halt),
                                          name=f"media-verify-{index}", daemon=True)
                thread.start()
                workers.append(thread)
            total = len(found)
            cursor = processed = new_n = skip_n = 0
            seen, pending = set(), {}
            last_batch = None

            def flush(force=False):
                nonlocal items, last_batch
                now = time.monotonic()
                if items and (force or last_batch is None or len(items) >= self.BATCH or now - last_batch >= .1):
                    self.batch.emit(items)
                    items = []
                    last_batch = now

            while (cursor < total or pending) and not self._stop:
                # Copy/move and destination-name allocation remain serial.
                while cursor < total and len(pending) < count and not self._stop:
                    source = found[cursor]
                    cursor += 1
                    if not pending:
                        self.progress.emit(processed, total, source, -1)
                    destination = source
                    try:
                        if self.strategy in ("copy", "move") and self.copy_fn is not None:
                            destination = self.copy_fn(source, self.lib_dir, self.strategy == "move")
                        if not destination or destination in self.existing or destination in seen:
                            skip_n += 1
                            processed += 1
                            self.progress.emit(processed, total, source, -1)
                            continue
                        seen.add(destination)
                        item = MediaItem(destination)
                        if self.strategy == "link":
                            item._reference_only = True
                        if not item.kind:
                            skip_n += 1
                            processed += 1
                            self.progress.emit(processed, total, source, -1)
                            continue
                        job = _Job(source, item)
                        pending[id(job)] = job
                        jobs.put_nowait(job)
                    except Exception as exc:
                        LOG.warning("Cannot import media %s: %s", source, exc)
                        skip_n += 1
                        processed += 1
                        self.progress.emit(processed, total, source, -1)
                if not pending:
                    continue
                # Only the oldest in-flight file owns detailed progress. Another
                # reader cannot reset the bar when its own byte counter starts.
                current = next(iter(pending.values()))
                try:
                    current.percent = current.updates.get_nowait()
                except Empty:
                    pass
                self.progress.emit(processed, total, current.source, current.percent)
                try:
                    job, analysis, error = results.get(timeout=.1)
                except Empty:
                    flush()
                    continue
                if job is current:
                    try:
                        job.percent = job.updates.get_nowait()
                    except Empty:
                        pass
                    self.progress.emit(processed, total, job.source, job.percent)
                pending.pop(id(job))
                if isinstance(error, InterruptedError):
                    self._stop = True
                    break
                if error is not None:
                    self.companion_failed.emit(f"{job.item.path}: {error}")
                elif analysis is not None:
                    job.item._portable_analysis = analysis
                items.append(job.item)
                processed += 1
                new_n += 1
                self.progress.emit(processed, total, job.source, -1)
                flush()
            flush(force=True)
            self.done.emit(new_n, skip_n)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            halt.set()
            deadline = time.monotonic() + 1.5
            for thread in workers:
                thread.join(max(0, deadline - time.monotonic()))
            if any(thread.is_alive() for thread in workers):
                LOG.warning("Media verification cancelled; a device read has not returned within 1.5s")
