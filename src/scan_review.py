"""Review video scan issues without interrupting the show or altering good scans."""
import os
from copy import deepcopy

from PySide6.QtCore import QFile, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from auto_pool import request_pool_refresh
from i18n import T, Tf
from media_manager import MediaItem, VIDEO_EXT, kind_of
from media_service import KEY, change_media


def stamp(path):
    try:
        st = os.stat(path)
        return [st.st_size, st.st_mtime_ns, st.st_ino]
    except OSError:
        return None


def records(win):
    data = win.cfg.data
    if not isinstance(data.get(KEY), dict):
        data[KEY] = {}
    return data[KEY]


def remember(win, worker):
    """Only clear records for items actually processed, including on cancellation."""
    issues = getattr(worker, "scan_issues", {}) or {}
    if not issues and not getattr(worker, "scan_completed", None):
        return []
    book = records(win)
    changed = False
    for path in getattr(worker, "scan_completed", ()) or ():
        if path not in issues and book.pop(path, None) is not None:
            changed = True
    notify = []
    for path, issue in issues.items():
        if path not in win.library:
            continue
        row = dict(issue=list(issue), stamp=stamp(path))
        before = book.get(path) if isinstance(book.get(path), dict) else {}
        if before.get("ignored") and all(before.get(k) == v for k, v in row.items()):
            row["ignored"] = True
        else:
            notify.append(path)
        if before != row:
            book[path] = row
            changed = True
    if changed:
        win.cfg.save()
    return notify


def relink(win, old, new):
    """Rebind the existing object so layer indices and per-clip transforms survive."""
    new = os.path.abspath(new)
    if old not in win.library or os.path.exists(old):
        raise ValueError(T("原路径已变化，请重新打开异常素材。"))
    if not os.path.isfile(new) or kind_of(new) != "video":
        raise ValueError(T("请选择可用的视频文件。"))
    real = os.path.normcase(os.path.realpath(new))
    if any(os.path.normcase(os.path.abspath(p)) == real or
           os.path.normcase(os.path.abspath(p)) == os.path.normcase(new)
           for p in win.library if p != old):
        raise ValueError(T("该文件已在素材库中，请选择其他文件。"))
    item = win.library[old]
    change = change_media(win.cfg.data, win.library, win.engine.layers, item,
                          replacement=MediaItem(new))
    win.save_layers()
    for i in change.layer_indices:
        win._layers_call("sync_layer", i)
    request_pool_refresh(win)
    win.refresh_grid()
    win._refresh_favorites_ui()
    win._start_thumb_backfill([item])
    return new


def can_trash(win, path):
    if not os.path.isfile(path) or os.path.islink(path) or kind_of(path) != "video":
        return False
    directory = win.library_dir()
    if not directory or not os.path.isabs(path) or not os.path.isabs(directory):
        return False
    root = os.path.normcase(os.path.realpath(directory))
    real = os.path.normcase(os.path.realpath(path))
    if os.name == "nt":
        from ctypes import windll
        # Remote shares (including mapped drive letters) may bypass the Recycle Bin.
        if windll.kernel32.GetDriveTypeW(os.path.splitdrive(real)[0] + os.sep) != 3:
            return False
    try:
        return (bool(root) and not real.startswith("\\\\") and
                os.path.commonpath([root, real]) == root and QFile.supportsMoveToTrash())
    except (ValueError, OSError):
        return False


def recycle(win, path):
    if not can_trash(win, path):
        return False
    try:
        ok = QFile.moveToTrash(path)
        return bool(ok[0] if isinstance(ok, tuple) else ok) and not os.path.lexists(path)
    except OSError:
        return False


def close_review(win):
    dialog = getattr(win, "_scan_review", None)
    if dialog is not None:
        dialog.close()


def finish_scan_records(win):
    """Drain completed results once, before closing the config writer."""
    for name in ("_tag_scan", "_dyn_scan"):
        worker = getattr(win, name, None)
        if (worker is not None and not getattr(worker, "_issues_saved", False)
                and not worker.isRunning()):
            remember(win, worker)
            worker._issues_saved = True


def open_review(win, paths=None):
    if getattr(win, "_closing", False):
        return None
    old = getattr(win, "_scan_review", None)
    if old is not None:
        old.close()
    dlg = ScanReview(win, paths)
    win._scan_review = dlg
    dlg.finished.connect(lambda _: setattr(win, "_scan_review", None)
                         if getattr(win, "_scan_review", None) is dlg else None)
    dlg.show()
    return dlg


class ScanReview(QDialog):
    def __init__(self, win, paths=None):
        super().__init__(win)
        self.win = win
        self.book = records(win)
        self.paths = list(self.book if paths is None else paths)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(T("异常素材管理"))
        self.resize(920, 424)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        self.summary = QLabel()
        self.summary.setStyleSheet("font-size:16px;font-weight:bold")
        header = QHBoxLayout()
        header.addWidget(self.summary, 1)
        self.failed = QPushButton(T("重试失败项"))
        self.failed.setObjectName("retryFailedVideos")
        self.failed.setAutoDefault(False)
        self.failed.clicked.connect(self.retry_failed)
        header.addWidget(self.failed)
        layout.addLayout(header)
        layout.addWidget(QLabel(T("扫描失败会保留原标签，少量缺帧使用可读部分。按 Ctrl 或 Shift 可多选。")))
        self.table = table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels([T("文件名"), T("异常原因"), T("读取帧数"), T("操作")])
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(48)
        table.setShowGrid(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.setColumnWidth(1, 205)
        table.setColumnWidth(2, 140)
        table.setColumnWidth(3, 190)
        layout.addWidget(table)
        self.path_label = QLabel()
        self.path_label.setTextFormat(Qt.PlainText)
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path_label.setWordWrap(True)
        layout.addWidget(self.path_label)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.buttons = {}
        for key, label, fn in (
            ("all", T("全选"), table.selectAll), ("retry", T("重新扫描"), self.retry),
            ("keep", T("保留"), self.keep), ("ignore", T("忽略提醒"), self.ignore),
            ("remove", T("从素材库移除"), lambda: self.remove(False)),
            ("trash", T("移入回收站"), lambda: self.remove(True)),
            ("close", T("关闭"), self.close),
        ):
            if key in ("remove", "close"):
                actions.addStretch()
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(fn)
            actions.addWidget(button)
            self.buttons[key] = button
        self.buttons["keep"].setToolTip(T("本次不处理，保留文件和现有标签。"))
        self.buttons["ignore"].setToolTip(T("同一文件的相同异常不再弹窗，可在异常素材中恢复。"))
        self.buttons["remove"].setToolTip(T("仅移除库和图层中的引用，原文件不变。"))
        self.buttons["trash"].setToolTip(T("仅限素材库目录内的本地视频。无法回收时保留文件。"))
        self.buttons["trash"].setStyleSheet("color:#ed776d")
        table.itemSelectionChanged.connect(self.changed)
        self.refresh()

    def selected(self):
        return [self.table.item(i.row(), 0).data(Qt.UserRole)
                for i in self.table.selectionModel().selectedRows()]

    def refresh(self):
        self.paths = [p for p in self.paths if p in self.win.library and
                      isinstance(self.book.get(p), dict) and
                      isinstance(self.book[p].get("issue"), (tuple, list)) and
                      len(self.book[p]["issue"]) == 3]
        table = self.table
        table.setRowCount(0)
        self.snap = {}
        table.setRowCount(len(self.paths))
        for i, p in enumerate(self.paths):
            rec = self.book[p]
            code, read, total = rec["issue"]
            exists = os.path.isfile(p)
            self.snap[p] = (self.win.library[p], stamp(p), deepcopy(rec))
            if not exists:
                reason = T("文件缺失")
            elif code == "partial":
                reason = T("少量缺帧，已更新")
            elif code == "truncated":
                reason = T("缺帧过多，未更新")
            else:
                reason = T("无法解码或有效帧不足")
            name = os.path.basename(p)
            if rec.get("ignored"):
                name = T("已忽略") + " · " + name
            for col, text in enumerate((name, reason, f"{read} / {total}" if total else "—")):
                cell = QTableWidgetItem(text)
                cell.setData(Qt.UserRole, p)
                cell.setToolTip(p)
                if col == 1:
                    cell.setForeground(QColor("#e4af48" if code == "partial" else "#ec746d"))
                table.setItem(i, col, cell)
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(4, 4, 4, 4)
            if exists:
                play = QPushButton(T("播放"))
                play.clicked.connect(lambda _, path=p: self.play(path))
                play.setAutoDefault(False)
                row.addWidget(play)
                action = QPushButton(T("定位"))
                action.clicked.connect(lambda _, path=p: self.win.reveal_in_explorer(path))
            else:
                action = QPushButton(T("重新关联"))
                action.clicked.connect(lambda _, path=p: self.link(path))
            action.setAutoDefault(False)
            row.addWidget(action)
            table.setCellWidget(i, 3, box)
        self.failed.setVisible(any(self.book[p]["issue"][0] != "partial" for p in self.paths))
        if self.paths:
            table.selectRow(0)
        self.changed()

    def changed(self):
        sel = self.selected()
        count = len(self.paths)
        self.summary.setText(Tf("异常素材 {} 个 · 已选 {} 个", count, len(sel)) if count else T("暂无异常素材"))
        self.path_label.setText(sel[0] if len(sel) == 1 else "")
        for key in ("keep", "ignore", "retry", "remove", "trash"):
            self.buttons[key].setEnabled(bool(sel))
        self.buttons["trash"].setEnabled(bool(sel) and all(can_trash(self.win, p) for p in sel))
        self.buttons["ignore"].setText(T("恢复提醒") if sel and all(
            self.book.get(p, {}).get("ignored") for p in sel) else T("忽略提醒"))

    def ready(self, paths):
        win = self.win
        if not paths:
            return False
        if win.engine.running or getattr(win, "_import_in_progress", False) or any(w is not None and w.isRunning() for w in
                (getattr(win, k, None) for k in ("_tag_scan", "_dyn_scan", "_proxy_worker", "_proxy_scan"))):
            QMessageBox.information(self, self.windowTitle(), T("请在演出、扫描和转码结束后再处理。"))
            return False
        if self.book is not records(win) or any(
                self.snap.get(p) != (win.library.get(p), stamp(p), self.book.get(p)) for p in paths):
            QMessageBox.warning(self, self.windowTitle(), T("原路径已变化，请重新打开异常素材。"))
            self.close()
            return False
        return True

    def play(self, path):
        if not (os.path.isfile(path) and kind_of(path) == "video"
                and QDesktopServices.openUrl(QUrl.fromLocalFile(path))):
            QMessageBox.warning(self, self.windowTitle(), T("无法播放，请检查文件和默认播放器。"))

    def dismiss(self, paths):
        self.paths = [p for p in self.paths if p not in paths]
        if self.paths:
            self.refresh()
        else:
            self.close()

    def keep(self):
        self.dismiss(self.selected())

    def ignore(self):
        paths = self.selected()
        if not self.ready(paths):
            return
        value = not all(self.book[p].get("ignored") for p in paths)
        for p in paths:
            self.book[p]["ignored"] = value
        self.win.cfg.save()
        self.dismiss(paths)

    def retry_failed(self):
        paths = [p for p in self.paths if self.book.get(p, {}).get("issue", ["partial"])[0] != "partial"]
        if self.ready(paths):
            self.close()
            self.win.scan_tags(paths=paths)

    def retry(self):
        paths = self.selected()
        if self.ready(paths):
            self.dismiss(paths)
            self.win.scan_tags(paths=paths)

    def link(self, path):
        if not self.ready([path]):
            return
        new, _ = QFileDialog.getOpenFileName(
            self, T("重新关联"), os.path.dirname(path),
            T("视频文件") + " (" + " ".join("*"+ext for ext in VIDEO_EXT) + ")")
        if not new or not self.ready([path]):
            return
        try:
            new = relink(self.win, path, new)
        except ValueError as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
            return
        self.dismiss([path])
        self.win.scan_tags(paths=[new])

    def confirm(self, paths, trash):
        box = QMessageBox(self)
        box.setWindowTitle(T("移入回收站") if trash else T("从素材库移除"))
        box.setTextFormat(Qt.PlainText)
        box.setIcon(QMessageBox.Warning)
        box.setText(Tf("将 {} 个原视频移入回收站，并从素材库、收藏夹和图层移除？", len(paths))
                    if trash else Tf("从素材库、收藏夹和图层移除 {} 个素材？原文件不会删除。", len(paths)))
        box.setInformativeText("\n".join(paths[:4]) + (Tf("\n另有 {} 个文件", len(paths)-4) if len(paths)>4 else ""))
        if len(paths) > 4:
            box.setDetailedText("\n".join(paths))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText(box.windowTitle())
        box.button(QMessageBox.Cancel).setText(T("取消"))
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Yes

    def remove(self, trash):
        paths = self.selected()
        if not self.ready(paths) or not self.confirm(paths, trash) or not self.ready(paths):
            return
        done, errors = [], []
        for p in paths:
            item, fingerprint, _ = self.snap[p]
            if (self.win.library.get(p) is not item or stamp(p) != fingerprint
                    or (trash and (not fingerprint or not recycle(self.win, p)))):
                errors.append(p)
                continue
            self.win.remove_media(item)
            done.append(p)
        if errors:
            QMessageBox.warning(self, self.windowTitle(), T("以下文件未处理，已保留原记录。")+"\n"+"\n".join(errors))
        self.dismiss(done)
