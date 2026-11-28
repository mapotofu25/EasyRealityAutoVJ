"""First-run media location selection shared with the library settings action."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout)

from config import exe_dir
from data_tasks import run_task
from i18n import T, Tf
from media_storage import (default_library_dir, needs_library_setup,
                           prepare_library_directory)


class MediaStorageDialog(QDialog):
    def __init__(self, state, commit, parent=None):
        super().__init__(parent)
        self.state, self.commit = state, commit
        self.program_dir = exe_dir()
        self.setObjectName("mediaStorageSetup")
        self.setWindowTitle(T("选择素材存储目录"))
        self.resize(650, 240)
        layout = QVBoxLayout(self)
        hint = QLabel(T("复制或移动导入的素材及代理文件将存放在这里。请选择程序目录之外的位置，升级软件时保留该目录。"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        old = (state.get("output") or {}).get("library_dir") or ""
        self.path = QLineEdit(old if not needs_library_setup(state, self.program_dir)
                              else default_library_dir())
        self.path.setObjectName("mediaStoragePath")
        row = QHBoxLayout()
        row.addWidget(self.path)
        browse = QPushButton(T("浏览…"))
        browse.setObjectName("browseMediaStorage")
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        layout.addLayout(row)
        references = set(state.get("library") or ())
        references.update((state.get("proxy_paths") or {}).values())
        if references:
            warning = QLabel(Tf("已有 {} 个素材或代理文件引用。修改存储目录不会搬动这些文件；若它们位于旧程序目录，删除旧版本前请在数据管理中收集素材并导出完整工程包，再导入到独立目录并确认可用。", len(references)))
            warning.setObjectName("legacyMediaStorageWarning")
            warning.setProperty("_i18nDynamic", True)
            warning.setWordWrap(True)
            layout.addWidget(warning)
        self.error = QLabel()
        self.error.setObjectName("mediaStorageError")
        self.error.setTextFormat(Qt.PlainText)
        self.error.setWordWrap(True)
        self.error.setProperty("_i18nDynamic", True)
        layout.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch()
        save = QPushButton(T("保存并继续"))
        save.setObjectName("saveMediaStorage")
        save.clicked.connect(self.save)
        cancel = QPushButton(T("取消"))
        cancel.setObjectName("cancelMediaStorage")
        cancel.clicked.connect(self.reject)
        row.addWidget(save)
        row.addWidget(cancel)
        layout.addLayout(row)

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, T("选择素材存储目录"), self.path.text())
        if path:
            self.path.setText(path)

    def save(self):
        path = self.path.text().strip()
        try:
            def prepare_and_commit(progress, cancelled):
                selected = prepare_library_directory(path, self.program_dir)
                if cancelled():
                    raise InterruptedError("Media directory setup cancelled")
                self.commit(selected)
            run_task(self, T("正在检查并保存素材存储目录…"), prepare_and_commit)
        except InterruptedError:
            self.error.setText(T("操作已取消，素材存储设置保持不变。"))
            return
        except ValueError as exc:
            if str(exc) == "directory_inside_program":
                self.error.setText(T("请选择程序目录之外的素材目录，避免删除旧版本时误删素材。"))
            elif str(exc) == "absolute_directory_required":
                self.error.setText(T("请输入素材目录的绝对路径，或点击浏览选择目录。"))
            else:
                self.error.setText(Tf("无法使用素材目录：{}\n原因：{}", path, exc))
            return
        except Exception as exc:
            self.error.setText(Tf("无法使用素材目录：{}\n原因：{}", path, exc))
            return
        self.accept()


def ensure_library_location(state, commit, *, parent=None, force=False):
    if not force and not needs_library_setup(state, exe_dir()):
        return True
    return MediaStorageDialog(state, commit, parent).exec() == QDialog.Accepted


def prepare_startup_library(store, state):
    """Persist only the selected local setting, retaining all project references."""
    def commit(path):
        candidate = deepcopy(state)
        candidate.setdefault("output", {})["library_dir"] = path
        store.save(candidate)
        state.setdefault("output", {})["library_dir"] = path
    return ensure_library_location(state, commit)


def ensure_window_library(window, *, force=False):
    def commit(path):
        output = window.cfg["output"]
        old = output.get("library_dir", "")
        output["library_dir"] = path
        try:
            window.cfg.save(force=True)
        except Exception:
            output["library_dir"] = old
            raise
    return ensure_library_location(window.cfg.data, commit, parent=window, force=force)
