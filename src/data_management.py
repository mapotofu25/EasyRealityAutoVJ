"""Data-management UI. Formats, copies and commits live in separate storage modules."""
from copy import deepcopy
import os
from pathlib import Path
import uuid

from PySide6.QtCore import QLockFile, QTimer, Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTabWidget, QWidget, QTableWidget, QTableWidgetItem, QFileDialog, QMessageBox)

from app_paths import data_root, runtime_root
from data_tasks import run_task
from i18n import T, Tf


def ensure_idle(window):
    if bool(getattr(window.engine, "running", False)):
        raise ValueError(T("请先停止演出，再管理工程和分析数据。"))
    for name in ("_dyn_scan", "_tag_scan", "_music_scan", "_erlib_imp", "_import_worker",
                 "_proxy_scan", "_proxy_worker"):
        worker = getattr(window, name, None)
        if worker is not None and worker.isRunning():
            raise ValueError(T("后台任务尚未结束，请等待导入和扫描完成。"))
    if getattr(window, "_scan_pending", False):
        raise ValueError(T("后台任务尚未结束，请等待导入和扫描完成。"))


class DataManagementDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.cfg = window.cfg
        self.setWindowTitle(T("数据管理"))
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.summary)
        tabs = QTabWidget(self)
        tabs.setObjectName("data_tabs")
        layout.addWidget(tabs)
        project, analysis, local = QWidget(), QWidget(), QWidget()
        tabs.addTab(project, T("工程")); tabs.addTab(analysis, T("分析伴随文件")); tabs.addTab(local, T("本机数据"))
        p = QVBoxLayout(project)
        for actions in ((("new_project", '新建工程…', self.new_project), ("open_project", '打开工程…', self.open_project),
                         ("save_project", '保存工程', self.save_project), ("save_as", '另存为工程…', self.save_as),
                         ("open_default", '打开默认工程', self.open_default)),
                        (("import_package", '导入工程包…', self.import_package),
                         ("export_reference", '导出引用包…', lambda: self.export_package("reference")),
                         ("export_collect", '收集素材并导出…', lambda: self.export_package("collect")))):
            row = QHBoxLayout()
            for name, label, callback in actions:
                self.button(row, label, callback, name=name)
            p.addLayout(row)
        hint = QLabel(T("切换或导入工程后将重启应用；首次载入的显示器保持未绑定，请检查输出设置。"))
        hint.setWordWrap(True); p.addWidget(hint); p.addStretch()
        a = QVBoxLayout(analysis)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([T("素材"), T("状态"), T("原因")])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        a.addWidget(self.table)
        row = QHBoxLayout()
        self.button(row, "写入或重试当前工程伴随文件", self.sync)
        self.button(row, "载入当前工程伴随分析", self.reuse, name="reuse_analysis")
        self.button(row, "刷新状态", self.refresh)
        self.button(row, "解决所选修订冲突…", self.resolve_conflict)
        a.addLayout(row)
        l = QVBoxLayout(local)
        for label, path in (("打开数据文件夹", data_root()), ("打开日志文件夹", data_root()/"logs"),
                            ("打开迁移备份文件夹", data_root()/"backups")):
            self.button(l, label, lambda checked=False, path=path: os.startfile(str(path)))
        self.button(l, "恢复上一次数据切换…", self.restore)
        l.addStretch()
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.result)
        self.button(layout, "关闭", self.reject)
        self.refresh()

    def button(self, layout, label, callback, *, name=None):
        button = QPushButton(T(label), self)
        if name:
            button.setObjectName(name)
        button.clicked.connect(lambda checked=False: self.perform(callback))
        layout.addWidget(button)
        return button

    def perform(self, callback):
        try:
            return callback()
        except InterruptedError:
            self.result.setText(T("操作已取消，当前工程保持可用。"))
        except Exception as exc:
            QMessageBox.warning(self, T("数据管理"), str(exc))

    def scratch(self):
        path = data_root() / "work" / uuid.uuid4().hex
        path.mkdir(parents=True)
        return path

    def task(self, operation):
        return run_task(self, T("数据管理"), operation)

    def refresh(self):
        from analysis_library import AnalysisLibrary
        session = self.cfg.projects
        self.summary.setText(Tf("当前工程：{}\n位置：{}", session.document["name"], session.path))
        rows = AnalysisLibrary(runtime_root()).status()
        self.table.setRowCount(len(rows))
        labels = {"synced": T("已同步"), "pending": T("本机已保存，等待写入"), "conflict": T("修订冲突"),
                  "unverified": T("未校验（应急导入）")}
        for index, record in enumerate(rows):
            for column, value in enumerate((record["path"], labels.get(record["status"], record["status"]), record["error"])):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.setColumnWidth(0, 450)

    def save_project(self):
        self.cfg.save(force=True)
        self.refresh()
        self.result.setText(T("工程已保存。"))

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, T("另存为工程…"), "", "Easy Reality AutoVJ (*.eravjproject)")
        if not path:
            return
        self.cfg.save_project_as(Path(path))
        self.refresh()

    def confirm_switch(self):
        return QMessageBox.question(self, T("数据管理"), T("保存当前工程并重启以载入所选工程？"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def request(self, request):
        self.cfg.save(force=True)
        self.window._data_request = request
        self.accept()
        QTimer.singleShot(0, self.window.close)

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, T("打开工程…"), "", "Easy Reality AutoVJ (*.eravjproject)")
        if path:
            from project_store import read_project
            read_project(path, allow_legacy=True)
            if self.confirm_switch():
                self.request({"kind": "open", "path": path})

    def open_default(self):
        if self.confirm_switch():
            self.request({"kind": "open", "path": str(self.cfg.projects.default_path)})

    def new_project(self):
        path, _ = QFileDialog.getSaveFileName(self, T("新建工程…"), "", "Easy Reality AutoVJ (*.eravjproject)")
        if path and self.confirm_switch():
            from config import DEFAULTS
            from data_schema import split_state
            self.cfg.projects.new(Path(path), split_state(DEFAULTS).project)
            self.request({"kind": "open", "path": path})

    def allow_missing(self, missing):
        text = Tf("以下 {} 项依赖缺失，继续将保留缺失标记：\n{}", len(missing),
                  "\n".join(str(item.get("path", item)) for item in missing[:30]))
        return QMessageBox.warning(self, T("缺失依赖"), text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def export_package(self, mode):
        from project_transfer import dependencies, export_package
        output, _ = QFileDialog.getSaveFileName(self, T("导出工程包…"), "", "Easy Reality AutoVJ (*.eravjpack)")
        if not output:
            return
        self.cfg.save(force=True)
        state, document = deepcopy(self.cfg.data), deepcopy(self.cfg.projects.document)
        plan = self.task(lambda progress, cancelled: dependencies(state))
        if plan["missing"] and not self.allow_missing(plan["missing"]):
            return
        scratch = self.scratch()
        def export(allow):
            return self.task(lambda progress, cancelled: export_package(state, runtime_root(), document, output,
                mode=mode, scratch=scratch, allow_incomplete=allow, progress=progress, cancelled=cancelled))
        from project_transfer import MissingDependencies
        try:
            result = export(bool(plan["missing"]))
        except MissingDependencies as exc:
            if not self.allow_missing(exc.missing):
                return
            result = export(True)
        self.result.setText(Tf("已导出：{}\n素材：{}，缺失依赖：{}，缺少指纹的曲目：{}", output,
                              len(result["resources"]), len(result["missing"]), len(result["recognition_missing"])))

    def import_package(self):
        from project_transfer import inspect_package, prepare_import
        package, _ = QFileDialog.getOpenFileName(self, T("导入工程包…"), "", "Easy Reality AutoVJ (*.eravjpack)")
        if not package:
            return
        manifest = inspect_package(package)
        parent = QFileDialog.getExistingDirectory(self, T("选择工程收集目录"))
        if not parent:
            return
        mappings = {}
        if manifest["mode"] == "reference":
            for root in manifest["roots"]:
                path = QFileDialog.getExistingDirectory(self, Tf("重定位素材根目录：{}（取消则尝试原路径）", root["label"]))
                if path:
                    mappings[root["id"]] = path
        self.cfg.save(force=True)
        scratch = self.scratch()
        destination = Path(parent) / (Path(package).stem + "-" + uuid.uuid4().hex[:8])
        result = self.task(lambda progress, cancelled: prepare_import(package, runtime_root(), deepcopy(self.cfg.data),
            destination, scratch=scratch, root_mappings=mappings, allow_incomplete=True, progress=progress, cancelled=cancelled))
        if result["missing"] and not self.allow_missing(result["missing"]):
            self.result.setText(Tf("导入未激活，暂存目录：{}", destination))
            return
        if self.confirm_switch():
            self.request({"kind": "import", "prepared": result})

    def restore(self):
        if self.confirm_switch():
            self.request({"kind": "restore"})

    def sync(self):
        from companion_operations import synchronize
        self.cfg.save(force=True)
        state = deepcopy(self.cfg.data)
        result = self.task(lambda progress, cancelled: synchronize(state, runtime_root(), progress=progress, cancelled=cancelled))
        self.show_report(result)
        self.refresh()

    def reuse(self):
        from companion_operations import reuse
        self.cfg.save(force=True)
        state = deepcopy(self.cfg.data)
        result = self.task(lambda progress, cancelled: reuse(state, runtime_root(), progress=progress, cancelled=cancelled))
        self.cfg.data = state
        self.apply_reused_video()
        self.cfg.save(force=True)
        self.show_report(result)
        self.refresh()

    def show_report(self, report):
        counts = report["counts"]
        text = Tf("处理 {} 项：已同步 {}，已复用 {}，待写入 {}，冲突 {}，失败 {}，已取消 {}，未分析 {}，无伴随 {}。",
                  report["total"], *(counts.get(key, 0) for key in
                  ("synced", "reused", "pending", "conflict", "failed", "cancelled", "unanalysed", "missing")))
        failures = report.get("failures", [])
        if failures:
            text += "\n" + Tf("错误详情（前 {} 项）：\n{}", min(len(failures), 8),
                "\n".join(f"{item['path']}: {item['error']}" for item in failures[:8]))
        self.result.setText(text)

    def apply_reused_video(self):
        from analysis_records import video_record
        from auto_pool import request_pool_refresh
        from companion_sync import apply_to_item
        for path, item in self.window.library.items():
            if item.kind == "video" and self.cfg.data.get("clip_scanned", {}).get(path):
                apply_to_item(self.cfg.data, item, video_record(self.cfg.data, path))
        request_pool_refresh(self.window)
        self.window.refresh_grid()
        self.window._fill_tag_combo()

    def resolve_conflict(self):
        row = self.table.currentRow()
        if row < 0:
            return
        path = Path(self.table.item(row, 0).text())
        box = QMessageBox(self)
        box.setWindowTitle(T("修订冲突"))
        box.setText(Tf("请选择要采用的修订，原修订保留在本机历史中：\n{}", path))
        local = box.addButton(T("采用本机修订"), QMessageBox.AcceptRole)
        external = box.addButton(T("采用伴随修订"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() not in (local, external):
            return
        from analysis_library import AnalysisLibrary
        library = AnalysisLibrary(runtime_root())
        prefer_local = box.clickedButton() == local
        state = deepcopy(self.cfg.data)
        def choose(progress, cancelled):
            metadata = (library.resolve_local(path, cancelled) if prefer_local else
                        library.load_companion(path, cancelled, accept_manual=True))
            if metadata.manifest["asset"]["kind"] == "audio":
                from audio_companions import import_audio
                from recognition_bundle import db_path
                import_audio(state, str(path), library, db_path(runtime_root(), "fingerprints.db"),
                             cancelled, accept_manual=True)
            else:
                from analysis_records import apply_video
                apply_video(state, str(path), metadata.json_component("analysis.json"))
        self.task(choose)
        self.cfg.data = state
        self.apply_reused_video()
        self.cfg.save(force=True)
        self.refresh()


def open_data_management(window):
    try:
        ensure_idle(window)
        lock = QLockFile(str(data_root() / "erlib.lock"))
        if not lock.tryLock(0):
            raise ValueError(T("请先关闭 Easy Reality Library，再管理数据。"))
        try:
            DataManagementDialog(window).exec()
        finally:
            lock.unlock()
    except Exception as exc:
        QMessageBox.warning(window, T("数据管理"), str(exc))
