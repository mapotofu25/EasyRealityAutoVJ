"""Apply a requested switch after the main window releases audio and database users."""
import logging
import os
from pathlib import Path
import subprocess
import sys

from app_paths import data_root
from data_tasks import run_task
from i18n import T


def recover_active_project(store, state):
    """A missing USB/project is an explicit user choice, never an empty-stage reset."""
    from PySide6.QtWidgets import QMessageBox, QFileDialog
    from project_store import read_project, write_project
    active = state.get("_active_project")
    if not isinstance(active, dict):
        return state
    try:
        doc = read_project(active["path"], allow_legacy=True)
        if active.get("id") and active["id"] != doc["id"]:
            raise ValueError("Project identity changed")
        return state
    except (OSError, ValueError, KeyError):
        pass
    box = QMessageBox()
    box.setWindowTitle(T("工程不可用"))
    box.setText(T("当前工程文件无法读取。请连接原存储设备、定位工程，或明确选择默认工程。"))
    locate = box.addButton(T("定位工程…"), QMessageBox.AcceptRole)
    default = box.addButton(T("打开默认工程"), QMessageBox.ActionRole)
    box.addButton(QMessageBox.Cancel)
    box.exec()
    if box.clickedButton() == locate:
        path, _ = QFileDialog.getOpenFileName(None, T("打开工程…"), "", "Easy Reality AutoVJ (*.eravjproject)")
        if not path:
            raise InterruptedError("Project recovery cancelled")
    elif box.clickedButton() == default:
        path = store.root.parent / "projects/default/show.eravjproject"
        if not path.exists():
            from config import DEFAULTS
            from data_schema import split_state
            write_project(path, split_state(DEFAULTS).project, name="Default")
    else:
        raise InterruptedError("Project recovery cancelled")
    document = read_project(path, allow_legacy=True)
    from data_schema import split_state, join_state
    parts = split_state(state)
    parts.project, parts.devices = document["project"], {}
    parts.settings["_active_project"] = {"path": str(Path(path).resolve()), "id": document["id"]}
    recovered = join_state(parts)
    store.save(recovered)
    return recovered


def finish_request(app, window, request, application_lock, legacy_lock=None):
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QMessageBox
    suite = QLockFile(str(data_root() / "erlib.lock"))
    try:
        if not suite.tryLock(0):
            raise ValueError(T("请先关闭 Easy Reality Library，再管理数据。"))
        if request["kind"] == "open":
            state = window.cfg.projects.activate(window.cfg.data, Path(request["path"]))
            window.cfg._store.save(state)
        elif request["kind"] == "import":
            from data_operations import commit_import
            run_task(None, T("正在提交工程…"), lambda progress, cancelled: commit_import(data_root(),
                request["prepared"], latest_state=window.cfg.data, progress=progress, cancelled=cancelled))
        elif request["kind"] == "restore":
            from data_operations import restore_previous
            restore_previous(data_root())
        else:
            raise ValueError("Unknown data operation")
    except Exception as exc:
        logging.getLogger(__name__).exception("Project switch failed")
        QMessageBox.warning(None, T("数据管理"), str(exc))
    finally:
        suite.unlock()
        application_lock.unlock()
        if legacy_lock is not None:
            legacy_lock.unlock()
    # Diagnostics must never make a freshly imported stage start output automatically.
    environment = os.environ.copy()
    for name in ("AUTOVJ_AUTO_START", "AUTOVJ_APPLY_OUTPUT", "AUTOVJ_OPEN_OUT_WIN"):
        environment.pop(name, None)
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(Path(__file__).with_name("main.py")))
    try:
        subprocess.Popen(args, env=environment, cwd=str(Path(sys.argv[0]).resolve().parent),
                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError as exc:
        QMessageBox.critical(None, T("数据管理"), str(exc))
