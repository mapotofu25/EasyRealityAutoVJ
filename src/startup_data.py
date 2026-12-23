"""Responsive first-run migration before modules cache configuration/cache paths."""
from __future__ import annotations

from pathlib import Path
from queue import Empty, Full, Queue
import sys
import threading

from app_paths import data_root
from legacy_source import choose_source
from startup_upgrade import PENDING, finish, inspect_startup
from data_migration import migrate_data


def accept_data():
    finish(data_root())


def rollback_data():
    finish(data_root(), rollback=True)


def _show_report(report):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox
    from i18n import T
    box = QMessageBox()
    box.setWindowTitle(T("数据迁移"))
    box.setText(T("数据已升级，原始文件已保留。"))
    box.addButton(T("进入工程"), QMessageBox.AcceptRole)
    view = box.addButton(T("查看报告"), QMessageBox.ActionRole)
    box.exec()
    if box.clickedButton() == view:
        path = data_root() / "backups" / ("migration-" + report["active"].split("/")[-1])
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path / "report.json")))


def prepare_data(app, *, legacy_lock_held=False):
    from i18n import T
    root = data_root()
    # LIB may share a running AVJ installation only on the ordinary read path.
    locks = []
    if not legacy_lock_held and (not (root / "layout.json").exists() or (root / PENDING).exists()):
        import tempfile
        from PySide6.QtCore import QLockFile
        paths = [root / "application.lock"]
        if getattr(sys, "frozen", False):
            paths.append(Path(tempfile.gettempdir()) / "EasyRealityAutoVJ.lock")
        for path in paths:
            lock = QLockFile(str(path))
            if not lock.tryLock(0):
                raise ValueError(T("关闭正在运行的 AutoVJ 后再试。"))
            locks.append(lock)
    versions = {}
    ready, report = inspect_startup(root, versions=versions)
    if not ready:
        source, use_backup = choose_source(root)
        _run_migration(app, root, source, use_backup)
        ready, report = inspect_startup(root, versions=versions)
        if not ready:
            raise ValueError("Migration did not activate a validated generation")
    if versions.get("rebuild_fingerprints"):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(None, T("数据迁移"),
                            T("旧指纹与当前识别器不兼容。旧记录已保留，请重新扫描曲库以恢复识别。"))
    # UI imports can create the thumbnail cache before first startup.
    # Cache alone carries no user configuration and needs no upgrade prompt.
    if report and set(report["files"]) - {"thumbs"}:
        _show_report(report)
        return True
    return False


def _run_migration(app, root, source, use_backup):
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
            migrate_data(root, source=source, progress=update, cancelled=cancelled.is_set,
                         use_backup=use_backup, defer_accept=True)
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
