"""Responsive first-run migration before modules cache configuration/cache paths."""
from __future__ import annotations

import os
from pathlib import Path
from queue import Empty, Full, Queue
import sys
import threading

from app_paths import DATA_ROOT_ENV, data_root
from data_migration import migrate_data


def prepare_data(app, *, legacy_lock_held=False):
    root = data_root()
    if (root / "layout.json").exists():
        return
    if getattr(sys, "frozen", False) and not legacy_lock_held:
        import tempfile
        from PySide6.QtCore import QLockFile
        lock = QLockFile(str(Path(tempfile.gettempdir()) / "EasyRealityAutoVJ.lock"))
        if not lock.tryLock(0):
            raise ValueError("Close the running AutoVJ version before upgrading its data")
    source = root
    if not getattr(sys, "frozen", False) and not os.environ.get(DATA_ROOT_ENV):
        legacy = Path(__file__).resolve().parents[1]
        if (legacy / "config.json").exists():
            if (root / "config.json").exists():
                raise ValueError(f"Two legacy configurations found: {root} and {legacy}; "
                                 "choose a source with tools/migrate_data.py")
            source = legacy
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QProgressDialog
    from i18n import T, Tf
    progress = QProgressDialog(T("正在备份并整理数据…"), T("取消"), 0, 0)
    progress.setWindowTitle(T("数据迁移"))
    progress.setWindowModality(Qt.ApplicationModal)
    progress.setMinimumDuration(0)
    progress.setProperty("_i18nDynamic", True)
    updates = Queue(maxsize=1)
    cancelled = threading.Event()
    errors = []
    def update(done, total, name):
        try:
            updates.get_nowait()
        except Empty:
            pass
        try:
            updates.put_nowait((done, total, name))
        except Full:
            pass
    def run():
        try:
            migrate_data(root, source=source, progress=update, cancelled=cancelled.is_set)
        except Exception as exc:
            errors.append(exc)
    worker = threading.Thread(target=run, name="data-migration", daemon=True)
    worker.start()
    while worker.is_alive():
        app.processEvents()
        if progress.wasCanceled():
            cancelled.set()
        try:
            done, total, name = updates.get(timeout=.02)
        except Empty:
            continue
        progress.setLabelText(Tf("正在备份与校验：{}（{}/{}）", name, done, total))
    progress.close()
    if errors:
        raise errors[0]
