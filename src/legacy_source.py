"""Choose a known historical AVJ / LIB directory without searching user's drives."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import sys

from app_paths import DATA_ROOT_ENV
from data_migration import DATABASES, FILES


def _config(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def recognized(path):
    if (path / "layout.json").exists():
        return False  # Never import stale flat files from a versioned installation.
    for name in ("config.json", "config.json.bak"):
        data = _config(path / name)
        if data and ({"music_library", "clip_tags", "music_meta", "dj_input", "clip_score",
                      "clip_roles", "clip_tags_manual"} & data.keys()
                     or {"output", "library"} <= data.keys()):
            return True
    return (path / "erlib_scan.eravjlib").is_file()


def candidates(root):
    paths = [root] if any((root / name).is_file() for name in FILES + DATABASES) else []
    if not os.environ.get(DATA_ROOT_ENV):
        legacy = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                  else Path(__file__).resolve().parents[1])
        if legacy != root.resolve() and recognized(legacy):
            paths.append(legacy)
    return paths


def _describe(path):
    from i18n import Tf
    data = _config(path / "config.json") or _config(path / "config.json.bak") or {}
    date = max((path / n).stat().st_mtime for n in FILES + DATABASES if (path / n).is_file())
    def count(name):
        return len(data[name]) if isinstance(data.get(name), (list, dict)) else "?"
    project = data.get("_active_project")
    name = project.get("name", "") if isinstance(project, dict) else ""
    return Tf("{} · {} · 曲目 {} · 素材 {}", f"{path} {name}".strip(),
              datetime.fromtimestamp(date).strftime("%Y-%m-%d %H:%M"),
              count("music_library"), count("library"))


def choose_source(root):
    from PySide6.QtWidgets import QInputDialog, QFileDialog, QMessageBox
    from i18n import T, Tf
    paths = candidates(root)
    source = paths[0] if paths else root
    if len(paths) > 1:
        choices = [_describe(p) for p in paths]
        chosen, ok = QInputDialog.getItem(None, T("选择要升级的数据"),
                                          T("检测到多个来源，请选择一个。其他数据会原样保留。"),
                                          choices, 0, False)
        if not ok:
            raise InterruptedError(T("取消"))
        source = paths[choices.index(chosen)]
    elif not paths and getattr(sys, "frozen", False) and not os.environ.get(DATA_ROOT_ENV):
        while True:
            box = QMessageBox()
            box.setWindowTitle(T("首次启动"))
            box.setText(T("选择旧数据目录"))
            empty = box.addButton(T("创建空白数据"), QMessageBox.AcceptRole)
            browse = box.addButton(T("选择旧数据目录"), QMessageBox.ActionRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() == empty:
                break
            if box.clickedButton() != browse:
                raise InterruptedError(T("取消"))
            folder = QFileDialog.getExistingDirectory(None, T("选择旧数据目录"))
            if not folder:
                continue
            if recognized(Path(folder)):
                source = Path(folder)
                break
            QMessageBox.warning(None, T("数据迁移"), T("未检测到可识别的旧数据。请选择其他目录。"))
    backup = source / "config.json.bak"
    use_backup = backup.exists() and _config(source / "config.json") is None
    if use_backup and QMessageBox.question(None, T("数据迁移"),
            Tf("主配置无法读取，是否使用备份？\n{}", str(backup)),
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
        raise InterruptedError(T("取消"))
    return source, use_backup
