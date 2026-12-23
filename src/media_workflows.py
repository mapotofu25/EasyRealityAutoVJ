# -*- coding: utf-8 -*-
"""素材导入、代理转码计划弹窗、后台扫库与网格筛选工作流控制器。

从 `ui_main.MainWindow` 中按职责拆分出的组合控制器：仍将状态和后台
QThread 引用挂在主窗口实例（`self.win`）上，并由 `MainWindow` 保留同名转发方法，
以保证 `data_management.py`、`gpu_toggle_selftest.py` 与 `_smoke_mainwindow.py` 100% 兼容。
"""
import logging
import os
import shutil
import time
from library_grid import connect_thumbnail_updates

from PySide6.QtCore import Qt, QTimer, QThread
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from config import exe_dir
from auto_pool import request_pool_refresh
from media_service import change_media, record_proxy
from proxy_policy import remember_import
from media_scan_service import scan_scope
from i18n import T, Tf, tr
from media_manager import ThumbBackfillWorker, ThumbWorker
from tags_def import COVERAGE_TAGS, DYNAMIC_TAGS
from ui_workers import (
    DynTagScanThread,
    LIB_CAT_ALL,
    LIB_CAT_SCANNED,
    LIB_CAT_EXCLUDED,
    LIB_CAT_MISSING,
    LIB_CAT_UNSCANNED,
    LIB_CATEGORY_COUNT,
    MEDIA_FILTER,
    count_lib_categories,
    passes_lib_category,
    passes_lib_filter,
    pick_unscanned,
)

# 素材格里「文字只显示这几类词」的白名单。★ 2026-12-01：旧实现放在 `_item_text` 里
# 每条目重建一次 `set(DYNAMIC_TAGS) | set(COVERAGE_TAGS)`（全量刷新 600+ 行 × 每次）。
_TEXT_TAGS = frozenset(DYNAMIC_TAGS) | frozenset(COVERAGE_TAGS)


class MediaWorkflowController:
    """封装素材库导入、扫描打标、代理转码与筛选网格同步流程。"""

    def __init__(self, win):
        self.win = win
        self._backfill_owns_bar = False

    def import_folder(self):
        win = self.win
        d = QFileDialog.getExistingDirectory(win, tr("import_folder"))
        if not d:
            return
        # 只把目录交给后台导入线程去扫描（以前在 GUI 线程 os.walk 整个目录，大目录会卡死）
        win._import_paths([d])

    def import_files(self):
        win = self.win
        files, _ = QFileDialog.getOpenFileNames(win, tr("import_files"), "", MEDIA_FILTER)
        win._import_paths(files)

    def _migrate_library_paths(self):
        """便携式路径迁移：软件换了目录/盘符后，config 里的旧素材绝对路径会失效
        （表现为素材库清空、必须重新导入）。按「素材库」目录锚点把旧路径重映射到
        当前素材库目录，素材/标签/角色/摆位/排除等全部跟着迁移。"""
        win = self.win
        lib_root = os.path.abspath(win.library_dir())
        anchor = os.path.basename(lib_root)          # 默认「素材库」

        def resolve(p):
            if not p or (os.path.isabs(p) and os.path.exists(p)):
                return p
            norm = p.replace("/", "\\")
            if not os.path.isabs(p):                 # 相对路径 → 相对 exe 目录
                cand = os.path.join(exe_dir(), norm)
                if os.path.exists(cand):
                    return os.path.normpath(cand)
            parts = norm.split("\\")
            for i, seg in enumerate(parts):          # 旧「素材库」之后的子路径 → 新库根
                if seg == anchor and i + 1 < len(parts):
                    cand = os.path.join(lib_root, *parts[i + 1:])
                    if os.path.exists(cand):
                        return os.path.normpath(cand)
            return p

        mapping = {}

        def mp(p):
            q = resolve(p)
            if q != p:
                mapping[p] = q
            return q

        win.cfg["library"] = [mp(p) for p in (win.cfg["library"] or [])]
        for ld in (win.cfg["layers"] or []):
            for k in ("clips", "auto_clips"):
                if ld.get(k):
                    ld[k] = [mp(x) for x in ld[k]]
        for key in ("clip_adj", "clip_tags", "clip_tags_manual", "clip_tags_disabled",
                    "clip_roles", "clip_excluded", "clip_scan_version", "music_meta"):
            d = win.cfg[key]
            if d:
                win.cfg[key] = {mp(p): v for p, v in d.items()}
        if win.cfg["music_library"]:
            win.cfg["music_library"] = [mp(p) for p in win.cfg["music_library"]]
        if mapping:
            from proxy_policy import remap_imports
            remap_imports(win.cfg.data, mapping)
            win.cfg.save()

    def library_dir(self):
        """本机选择的素材目录；临时掉线不会改变保存的位置。"""
        from media_storage import library_directory
        return library_directory(self.win.cfg.data, exe_dir())

    def set_library_dir(self):
        win = self.win
        from media_storage_ui import ensure_window_library
        if ensure_window_library(win, force=True):
            QMessageBox.information(win, T("素材库目录"),
                Tf("素材存储目录已设置：\n{}\n\n后续复制、移动导入和代理文件将保存到这里，已有素材仍使用原路径。", win.library_dir()))

    def _get_import_strategy(self):
        win = self.win
        remembered = win.cfg["output"].get("import_strategy") or ""
        if remembered in ("copy", "move", "link"):
            return remembered
        return win._ask_import_strategy()

    def _ask_import_strategy(self):
        win = self.win
        dlg = QDialog(win)
        dlg.setWindowTitle( T("导入素材"))
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("如何导入这些素材？"))
        rb_copy = QRadioButton("复制到素材库（原文件保留）")
        rb_move = QRadioButton("移动到素材库（复制后删除原文件）")
        rb_link = QRadioButton("仅引用（不复制，保留原路径）")
        rb_copy.setChecked(True)
        for rb in (rb_copy, rb_move, rb_link):
            lay.addWidget(rb)
        chk_remember = QCheckBox("记住我的选择（以后不再询问）")
        lay.addWidget(chk_remember)
        btns = QHBoxLayout()
        ok = QPushButton("确定")
        cancel = QPushButton("取消")
        ok.clicked.connect(dlg.accept)
        cancel.clicked.connect(dlg.reject)
        btns.addStretch(1)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)
        if dlg.exec() != QDialog.Accepted:
            return None
        strat = "copy" if rb_copy.isChecked() else ("move" if rb_move.isChecked() else "link")
        if chk_remember.isChecked():
            win.cfg["output"]["import_strategy"] = strat
            win.cfg.save()
        return strat

    def _ask_duplicate_import(self, dupes):
        """导入时发现素材库已有同名/同路径素材 → 询问处理方式。
        返回 "replace" / "skip" / "add"；关掉对话框视同"不添加"。"""
        win = self.win
        dlg = QDialog(win)
        dlg.setWindowTitle( T("发现重复素材"))
        lay = QVBoxLayout(dlg)
        names = "\n".join("· " + os.path.basename(p) for p in dupes[:8])
        if len(dupes) > 8:
            names += f"\n· …等共 {len(dupes)} 个"
        lay.addWidget(QLabel(f"以下 {len(dupes)} 个素材已在素材库中：\n\n{names}"))
        rb_replace = QRadioButton("替换旧素材（保留原标签/角色，用新文件替换）")
        rb_skip = QRadioButton("不添加（保持素材库不变）")
        rb_add = QRadioButton("仍然加入（复制模式下会生成 \"名字 (1)\" 的独立新条目）")
        # ★★ P0 审计修复：默认必须是「不添加」——原来默认「替换」，而 Esc/X 关闭
        #   既没接返回值、又落到最后一行 `return "replace"`，会去删素材库里的源文件。
        rb_skip.setChecked(True)
        for rb in (rb_replace, rb_skip, rb_add):
            lay.addWidget(rb)
        btns = QHBoxLayout()
        cancel = QPushButton("取消")
        cancel.clicked.connect(dlg.reject)
        ok = QPushButton("确定")
        ok.clicked.connect(dlg.accept)
        ok.setDefault(True)
        btns.addStretch(1)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)
        if dlg.exec() != QDialog.Accepted:      # Esc / X / 取消 ⇒ 不添加
            return "skip"
        if rb_add.isChecked():
            return "add"
        if rb_replace.isChecked():
            return "replace"
        return "skip"

    def _purge_for_replace(self, old_path, delete_file=False):
        """替换素材：移除旧条目（图层引用一并清理）。

        ⚠ 2026-10-18 审计修复：**默认不删文件**。旧实现在这里 `os.remove`，
          而调用方紧接着让 ImportWorker 去 copy 同一个路径 —— 源文件已被删，
          ⇒ 条目消失 + 文件丢失 + 导入失败（数据丢失级 P0）。
          真要删文件必须显式传 `delete_file=True`，目前没有任何调用方这么做。"""
        win = self.win
        it = win.library.get(old_path)
        if it is not None:
            self._remove_entry(it, reimport=True)
        if not delete_file:                     # ★ 默认不删（见 docstring 说明）
            return
        lib = os.path.abspath(win.library_dir())
        ap = os.path.abspath(old_path)
        if ap.startswith(lib + os.sep) and os.path.exists(ap):
            try:
                os.remove(ap)
            except OSError:
                pass

    def _copy_into_lib(self, src, lib, delete_after=False):
        win = self.win
        name = os.path.basename(src)
        dst = os.path.join(lib, name)
        base, ext = os.path.splitext(name)
        i = 1
        while os.path.exists(dst):
            dst = os.path.join(lib, f"{base} ({i}){ext}")
            i += 1
        try:
            shutil.copy2(src, dst)
            if delete_after:
                os.remove(src)
            return dst
        except Exception as e:
            QMessageBox.warning(win, T("导入失败"), f"无法复制 {name}：{e}")
            return None

    def _import_paths(self, paths):
        """导入入口（按钮 / 拖入 / 右键菜单都走这里）。

        **全程后台**：扫描文件夹、复制/移动落盘、建 MediaItem 都在 ImportWorker 里做，
        界面只按批插入图标（缩略图仍交给 ThumbWorker）。
        修复：导入上百 GB / 上千素材时界面卡死（旧实现三件事都在 GUI 线程里干）。
        """
        win = self.win
        if not paths:
            return
        w0 = getattr(win, "_import_worker", None)
        if w0 is not None and w0.isRunning():
            QMessageBox.information(win, tr("import_files"),
                                    T("正在导入中，请稍候…"))
            return
        strat = win._get_import_strategy()
        if strat is None:
            return
        if strat in ("copy", "move"):
            from media_storage_ui import ensure_window_library
            if not ensure_window_library(win):
                return
        # 重复检测：只针对「直接选中的文件」；文件夹展开后的重复在批处理里静默跳过
        dupes = [p for p in paths if os.path.isfile(p) and p in win.library]
        if dupes:
            act = win._ask_duplicate_import(dupes)
            if act == "skip":
                paths = [p for p in paths if p not in win.library]
                if not paths:
                    return
            elif act == "replace":
                # ★ P0 修复：dupes 都是"路径已在库里"的文件 ⇒ 它自己就是库里的那份，
                #   "替换"在这里没有意义（不可能用一个文件替换它自己）。正确做法是：
                #   保留原条目、把它从本次导入里剔除，绝不删文件、也绝不重拷。
                _lib = os.path.abspath(win.library_dir())
                _keep = []
                for p in paths:
                    if p in win.library and os.path.abspath(p).startswith(_lib + os.sep):
                        continue                     # 库内的同一个文件 ⇒ 跳过（原样保留）
                    _keep.append(p)
                paths = _keep
                if not paths:
                    return

        from media_manager import ImportWorker
        win._import_new = []
        win._import_skip = 0
        win._import_companion_errors = []
        win._import_in_progress = True
        win._import_verification_skipped = False
        win.btn_skip_verification.setText(T("跳过校验"))
        win.btn_skip_verification.setEnabled(True)
        win.btn_skip_verification.show()
        win.thumb_bar.show()
        win.thumb_bar.setRange(0, 0)          # 扫描阶段：不确定进度
        win.lbl_status.setText(T("正在扫描素材…"))
        w = ImportWorker(paths, strat, win.library_dir() if strat in ("copy", "move") else "",
                         set(win.library.keys()), win._copy_into_lib_silent)
        w.scanned.connect(win._on_import_scanned)
        w.progress.connect(win._on_import_progress)
        w.batch.connect(win._on_import_batch)
        w.done.connect(win._on_import_done)
        w.failed.connect(win._on_import_failed)
        w.companion_failed.connect(win._import_companion_errors.append)
        win._import_worker = w
        w.start()

    def _skip_import_verification(self):
        win = self.win
        worker = getattr(win, "_import_worker", None)
        if (getattr(win, "_closing", False) or not getattr(win, "_import_in_progress", False)
                or worker is None or not worker.isRunning()):
            return
        worker.skip_verification()
        win._import_verification_skipped = True
        win.btn_skip_verification.setText(T("已跳过校验"))
        win.btn_skip_verification.setEnabled(False)
        win.lbl_status.setProperty("_i18nDynamic", True)
        win.lbl_status.setText(T("已跳过内容校验，正在读取已有伴随分析…"))

    def _copy_into_lib_silent(self, src, lib, delete_after=False):
        """复制/移动落盘（后台线程用）：失败只返回 None，不弹窗（弹窗必须在 GUI 线程）"""
        win = self.win
        name = os.path.basename(src)
        dst = os.path.join(lib, name)
        base, ext = os.path.splitext(name)
        i = 1
        while os.path.exists(dst):
            dst = os.path.join(lib, f"{base} ({i}){ext}")
            i += 1
            if i > 9999:
                return None
        try:
            shutil.copy2(src, dst)
            if delete_after:
                os.remove(src)
            return dst
        except Exception:
            return None

    def _on_import_scanned(self, n):
        win = self.win
        if getattr(win, "_closing", False):
            return
        win.thumb_bar.setRange(0, 0)
        win.lbl_status.setText(Tf("已发现 {} 个素材，正在导入…", n))

    def _on_import_progress(self, processed, total, path, verification):
        win = self.win
        if getattr(win, "_closing", False):
            return
        win.thumb_bar.setRange(0, max(1, total) * 100)
        win.thumb_bar.setValue(processed * 100 + max(0, verification))
        win.thumb_bar.setProperty("_i18nDynamic", True)
        win.thumb_bar.setFormat(Tf("导入 {}/{}（%p%）", processed, total))
        win.lbl_status.setProperty("_i18nDynamic", True)
        name = os.path.basename(path)
        if getattr(win, "_import_verification_skipped", False):
            win.lbl_status.setText(Tf("已跳过内容校验，正在导入 {}/{}：{}", processed, total, name))
        elif verification >= 0:
            win.lbl_status.setText(Tf("正在校验伴随文件 {}/{}：{}（{}%）",
                                      processed + 1, total, name, verification))
        else:
            win.lbl_status.setText(Tf("正在导入 {}/{}：{}", processed, total, name))

    def _on_import_batch(self, items):
        """一批素材到手：入素材库 + 增量插入列表（用缓存图标，不解码）"""
        win = self.win
        if getattr(win, "_closing", False):
            return
        if not items:
            return
        fresh = []
        for it in items:
            if it.path in win.library:
                continue
            analysis = getattr(it, "_portable_analysis", None)
            if analysis is not None:
                from companion_sync import apply_to_item
                apply_to_item(win.cfg.data, it, analysis,
                              verified=getattr(it, "_portable_verified", True))
            remember_import(win.cfg.data, it)
            win.library[it.path] = it
            fresh.append(it)
        win._import_new.extend(fresh)
        if fresh:
            request_pool_refresh(win)
            win._append_grid_items(fresh)

    def _append_grid_items(self, items):
        """导入批次复用同一套行索引，只更新本批图标，保留当前筛选。"""
        win = self.win
        win._populate_grid(win.grid, win.lbl_lib_count,
                            updated_paths={item.path for item in items})
        win._lib_full_dirty = True
        try:
            self.refresh_lib_category_counts()
        except Exception:                                          # noqa: BLE001
            pass

    def _on_import_done(self, new_n, skip_n):
        win = self.win
        # A queued completion can arrive while closeEvent is stopping workers.
        if getattr(win, "_closing", False):
            return
        win._import_in_progress = False
        win.btn_skip_verification.hide()
        new_items = list(getattr(win, "_import_new", []) or [])
        win.cfg["library"] = list(win.library.keys())
        win.cfg.save()
        win.refresh_grid()            # 统一重建（顺带应用筛选/排序、修正计数）
        win._fill_tag_combo()
        if new_items:
            win.thumb_bar.show()
            old_tw = getattr(win, "thumb_worker", None)
            if old_tw is not None and old_tw.isRunning():
                # ★ 2026-11-21：上一批缩略图还在生成时**不能重建** ThumbWorker ——
                #   覆盖引用会析构仍在运行的 QThread ⇒ Qt qFatal/abort。
                #   直接把新素材追加到它的队列，线程顺着处理完。
                try:
                    old_tw.items.extend(new_items)
                except Exception:                              # noqa: BLE001
                    pass
                win.thumb_bar.setRange(0, max(1, len(getattr(old_tw, "items", new_items))))
                win.thumb_bar.setFormat(T("缩略图 %p%"))
            else:
                self._on_thumb_progress(0, len(new_items))
                win.thumb_worker = ThumbWorker(new_items)
                connect_thumbnail_updates(win.thumb_worker, win)
                win.thumb_worker.progress.connect(
                    win._on_thumb_progress)
                win.thumb_worker.done.connect(win._thumbs_done)
                win.thumb_worker.start()
        else:
            win.thumb_bar.hide()
        win.lbl_status.setText(
            Tf("导入完成：新增 {} 个，跳过 {} 个（重复或无法识别）", new_n, skip_n))
        # ★★ 2026-10-31（用户：「素材库怎么不显示图片」「导入图片也没反应」）：
        #   根因不是导入失败 —— `_populate_grid` 的「全部」档会**跳过未扫描素材**
        #   （用户 2026-10-30 明确要求「选择时就排除这些」），而新导入的素材
        #   从来没有任何地方触发扫描 ⇒ 它们在默认视图里**根本看不见**，
        #   用户只能得出"导入没反应"的结论（实测库里 10 张图 + 6 个 LOGO 视频
        #   全卡在这个状态，而 368 个视频有标签所以照常显示 ⇒ "只有图片不显示"）。
        #   ⇒ 导入完成后**立刻自动扫这批新素材**，几秒内它们带上标签就出现在「全部」。
        # ★ 2026-11-12（用户：导入和打标分开）：导入完成**不再自动打标**。
        #   新素材先以“未打标”状态进库；素材库「扫描素材」按钮会绿色呼吸，
        #   由用户自己点扫描（检测代理 → 可选转码 → 打标）。
        try:
            _pending = len(pick_unscanned(win.library))
        except Exception:                                      # noqa: BLE001
            _pending = 0
        if _pending:
            win.lbl_status.setText(
                Tf("导入完成：新增 {} 个，跳过 {} 个；还有 {} 个视频未打标，点「扫描素材」处理",
                   new_n, skip_n, _pending))
        else:
            win.lbl_status.setText(
                Tf("导入完成：新增 {} 个，跳过 {} 个（全部已打标）", new_n, skip_n))
        unchecked = sum(bool(win.cfg.data.get("clip_unverified", {}).get(item.path)) for item in new_items)
        if unchecked:
            win.lbl_status.setProperty("_i18nDynamic", True)
            win.lbl_status.setText(win.lbl_status.text() + Tf("；{} 个素材未校验，可在数据管理中重新校验", unchecked))
        errors = getattr(win, "_import_companion_errors", [])
        if errors:
            QMessageBox.warning(win, T("伴随分析文件"),
                Tf("{} 个伴随文件未能复用，素材已保留，可在数据管理中重试。\n{}",
                   len(errors), "\n".join(errors[:10])))

    def _on_import_failed(self, msg):
        win = self.win
        if getattr(win, "_closing", False):
            return
        win._import_in_progress = False
        win.btn_skip_verification.hide()
        win.thumb_bar.hide()
        win.lbl_status.setText(Tf("导入出错：{}", msg))
        QMessageBox.warning(win, tr("import_files"), Tf("导入出错：{}", msg))

    def refresh_scan_pause(self):
        # Paused workers stop emitting progress. Reuse the GUI status timer.
        win = self.win
        if getattr(win, "_closing", False):
            return
        codec = getattr(win, "codec_bar", None)
        if codec is not None and not codec.isHidden():
            self._format_scan_bar(codec)
        if (self._backfill_owns_bar and not win.thumb_bar.isHidden()
                and not self._foreground_media_work()):
            self._format_scan_bar(win.thumb_bar, thumbnail=True)

    def _format_scan_bar(self, bar, *, thumbnail=False):
        running = getattr(getattr(self.win, "engine", None), "running", False)
        paused = running and bar.value() < bar.maximum()
        if thumbnail:
            if paused and self._backfill_owns_bar:
                text = Tf("缩略图 {}/{}（演出中，扫描暂停）", bar.value(), bar.maximum())
            else:
                text = Tf("缩略图 {}/{}（%p%）", bar.value(), bar.maximum())
        else:
            text = T("编码扫描 %v/%m（演出中，扫描暂停）") if paused else T("编码扫描 %v/%m")
        if bar.format() != text:
            bar.setFormat(text)

    def _on_thumb_progress(self, done, total, *, backfill=False):
        if getattr(self.win, "_closing", False) or getattr(self.win, "_import_in_progress", False):
            return
        self.win.thumb_bar.setRange(0, max(1, total))
        self.win.thumb_bar.setValue(done)
        self._backfill_owns_bar = backfill
        self._format_scan_bar(self.win.thumb_bar, thumbnail=True)

    def _thumbs_done(self):
        win = self.win
        if getattr(win, "_closing", False):
            return
        if not getattr(win, "_import_in_progress", False):
            win.thumb_bar.hide()
        # 后台缩略图生成后丢弃图标缓存，避免初次同步生成失败导致的空图标被缓存住
        tw = getattr(win, "thumb_worker", None)
        if tw is not None:
            for m in getattr(tw, "items", []) or []:
                try:
                    m.drop_icon_cache()
                except Exception:
                    pass
        if tw is not None:
            win.cfg.companions.submit(win.cfg.data,
                force_video=[m.path for m in tw.items if m.kind == "video"])
        win.refresh_grid(icons_only=True)

    def _foreground_media_work(self):
        worker = getattr(self.win, "thumb_worker", None)
        return bool(getattr(self.win, "_import_in_progress", False)
                    or (worker is not None and worker.isRunning()))

    def _start_thumb_backfill(self, items=None):
        """后台补齐缺失的缩略图。items 为 None 时扫整个素材库。

        缩略图现在是「后台预生成 + GUI 只读现成图标」，所以缺图的素材必须靠这条
        后台链路补回来，否则它们的格子永远只有文字、没有图。
        """
        win = self.win
        if getattr(win, "_closing", False):
            return
        if self._foreground_media_work():
            if not getattr(win, "_backfill_deferred", False):
                win._backfill_deferred = True
                def retry():
                    win._backfill_deferred = False
                    win._start_thumb_backfill()
                QTimer.singleShot(500, retry)
            return
        w = getattr(win, "thumb_backfill", None)
        if w is not None and w.isRunning():
            return                      # 已有补扫在跑，别叠加
        pool = list(items) if items is not None else list(win.library.values())
        if not pool:
            return
        win.thumb_backfill = ThumbBackfillWorker(
            pool, should_pause=lambda: bool(getattr(win.engine, "running", False))
                or self._foreground_media_work())
        connect_thumbnail_updates(win.thumb_backfill, win)
        win.thumb_backfill.progress.connect(win._on_backfill_progress)
        win.thumb_backfill.done.connect(win._on_backfill_done)
        win.thumb_backfill.start(QThread.LowPriority)

    def _start_codec_probe(self):
        """后台把整个素材库的编码名普查一遍，填进 MediaItem（`_codec` / `_is_dxv`）。

        GPU 解码只接管 DXV，而「是不是 DXV」必须先 `av.open`（几十毫秒）——
        这个判断绝不能落在渲染线程（切素材那一下）。普查一次之后，每次切素材都是零成本。
        """
        win = self.win
        import media_manager as mm
        if not mm.gpu_decode_enabled():
            return
        w = getattr(win, "codec_probe", None)
        if w is not None and w.isRunning():
            return
        pool = [it for it in win.library.values()
                if getattr(it, "_codec", None) is None]
        if not pool:
            return
        bar = getattr(win, "codec_bar", None)
        if bar is not None:
            bar.setRange(0, max(1, len(pool)))
            bar.setValue(0)
            self._format_scan_bar(bar)
            bar.show()
        worker = mm.CodecProbeWorker(
            pool, should_pause=lambda: bool(getattr(win.engine, "running", False)))
        win.codec_probe = worker
        worker.progress.connect(win._on_codec_probe_progress)
        worker.done.connect(win._on_codec_probe_done)
        worker.finished.connect(win._on_codec_probe_finished)
        worker.start()

    def _hide_codec_bar(self):
        bar = getattr(self.win, "codec_bar", None)
        if bar is not None:
            try:
                bar.hide()
            except Exception:                                  # noqa: BLE001
                pass

    def _on_codec_probe_progress(self, done, total):
        win = self.win
        if getattr(win, "_closing", False):
            return
        bar = getattr(win, "codec_bar", None)
        if bar is None:
            return
        total = max(1, int(total or 0))
        done = max(0, min(int(done or 0), total))
        if bar.maximum() != total:
            bar.setRange(0, total)
        bar.setValue(done)
        self._format_scan_bar(bar)

    def _on_codec_probe_done(self, n):
        win = self.win
        self._hide_codec_bar()
        try:
            import media_manager as mm
            mm.save_codec_cache(win.library)
        except Exception:                                      # noqa: BLE001
            pass
        if getattr(win, "_closing", False):
            return
        if int(n or 0) > 0:
            try:
                win.statusBar().showMessage("编码扫描完成（新增 %d 个素材）" % int(n), 4000)
            except Exception:                                  # noqa: BLE001
                pass

    def _on_codec_probe_finished(self):
        self._hide_codec_bar()

    def _start_alpha_migration(self, tries=0):
        """全库重判一次「素材到底用没用到 alpha」，并把缩略图扩展名改成与结论一致。

        为什么需要：以前 `av.open` 没带 `metadata_errors`，105/164 个 .mov 的探测直接
        抛异常 → 真带 alpha 的素材被判成「无 alpha」，**透明通道一直是丢的**；同时旧判定
        只看 pix_fmt（DXV 一律 rgba），又有 25 个整段不透明的素材被误判成「有 alpha」，
        白白走更贵的 PyAV 路径。探测修好后，磁盘上的旧缩略图还带着旧结论，所以要重判。
        跑一次即可（配置里留标记），之后仍是零成本判定。
        """
        win = self.win
        if getattr(win, "_closing", False):
            return
        if self._foreground_media_work():
            QTimer.singleShot(3000, lambda: win._start_alpha_migration(tries))
            return
        import media_manager as mm
        try:
            if win.cfg.data.get("_alpha_probe2_migrated"):
                return
        except Exception:
            return
        w = getattr(win, "thumb_backfill", None)
        if w is not None and w.isRunning() and tries < 30:
            QTimer.singleShot(3000, lambda: win._start_alpha_migration(tries + 1))
            return
        # **正在演出就先别动**：重判要连续解码一百多个素材（约 34 秒、吃一个核），
        # 绝不能跟现场抢 CPU。每 10 秒看一次，等停下来再做；配置标记只在真正跑完后才写，
        # 所以一直没跑成也没关系 —— 下次启动会继续尝试。
        if getattr(win.engine, "running", False) and tries < 60:
            QTimer.singleShot(10000, lambda: win._start_alpha_migration(tries + 1))
            return
        pool = [it for it in win.library.values() if it.kind == "video"]
        if not pool:
            win._finish_alpha_migration(0, 0)
            return
        win.alpha_mig = mm.AlphaMigrationWorker(pool)
        win.alpha_mig.progress.connect(win._on_backfill_progress)   # 复用同一条进度条
        win.alpha_mig.done.connect(win._finish_alpha_migration)
        win.alpha_mig.start()

    def _finish_alpha_migration(self, n_alpha=0, n_plain=0):
        win = self.win
        if getattr(win, "_closing", False):
            return
        try:
            win.cfg.data["_alpha_probe2_migrated"] = True
            win.cfg.save()
        except Exception:
            pass
        try:
            if not self._foreground_media_work():
                win.thumb_bar.hide()
        except Exception:
            pass
        if n_alpha or n_plain:
            print("alpha 校正完成：%d 个改为带 alpha，%d 个改为不带 alpha" % (n_alpha, n_plain))
        try:
            for it in getattr(getattr(win, "alpha_mig", None), "items", []) or []:
                try:
                    it.drop_icon_cache()
                except Exception:                              # noqa: BLE001
                    pass
        except Exception:                                      # noqa: BLE001
            pass
        win.refresh_grid(icons_only=True)

    def _on_backfill_progress(self, done, total):
        win = self.win
        if (total <= 0 or getattr(win, "_closing", False)
                or self._foreground_media_work()):
            return
        win.thumb_bar.show()
        # Alpha migration shares this slot but has no pause gate.
        alpha = getattr(win, "alpha_mig", None)
        self._on_thumb_progress(done, total, backfill=alpha is None or win.sender() is not alpha)

    def _on_backfill_done(self, n):
        self._backfill_owns_bar = False
        win = self.win
        if getattr(win, "_closing", False):
            return
        if not self._foreground_media_work():
            win.thumb_bar.hide()
        w = getattr(win, "thumb_backfill", None)
        if w is not None:
            for m in getattr(w, "items", []) or []:
                try:
                    m.drop_icon_cache()
                except Exception:
                    pass
        if w is not None and w.completed_paths:
            win.cfg.companions.submit(win.cfg.data, force_video=w.completed_paths)
        # A worker may have found an existing image behind a stale negative lookup.
        win.refresh_grid(icons_only=True)
        if n:
            win.statusBar().showMessage(Tf("已补齐 {} 个素材的缩略图", n), 6000)

    def _fill_tag_combo(self):
        """标签集合变化后刷新筛选按钮文案（**两页都要**，兼容旧调用点）"""
        win = self.win
        win._sync_lib_controls()

    def refresh_lib_category_counts(self):
        """刷新「分类」五类的计数（两页下拉共用文案和数量）。

        只在网格刷新/导入完成/扫描完成等路径调用；文件存在性走
        `_exists_cached` 的 30 秒缓存，避免每次下拉展开或每帧都做磁盘扫描。
        """
        win = self.win
        exists_fn = getattr(win, "_exists_cached", None)
        try:
            counts = count_lib_categories(getattr(win, "library", {}) or {}, exists_fn)
        except Exception:                                          # noqa: BLE001
            counts = (0,) * LIB_CATEGORY_COUNT
        try:
            win._lib_cat_counts = counts
        except Exception:                                          # noqa: BLE001
            pass
        apply = getattr(win, "_apply_lib_category_counts", None)
        if callable(apply):
            try:
                apply(counts)
            except Exception:                                      # noqa: BLE001
                pass
        return counts

    def refresh_grid(self, icons_only=False, *, updated_paths=None):
        """刷新素材库网格（**两页共用**：演出台那份 + 全屏素材库那份）。"""
        win = self.win
        # 旧脚本/旧工具可能直接写 dyn_filter=5/6（旧动态下拉的 已排除/未扫描）：
        # 迁移到新的分类状态，保持旧调用语义。
        try:
            _df = int(getattr(win, "dyn_filter", 0) or 0)
        except Exception:                                          # noqa: BLE001
            _df = 0
        if _df in (5, 6):
            win.cat_filter = LIB_CAT_EXCLUDED if _df == 5 else LIB_CAT_UNSCANNED
            win.dyn_filter = 0
        elif _df < 0 or _df > 4:
            win.dyn_filter = 0
        try:
            self.refresh_lib_category_counts()
        except Exception:                                          # noqa: BLE001
            pass
        pages = getattr(win, "pages", None)
        if pages is None or pages.currentIndex() == 0:
            win._populate_grid(win.grid, win.lbl_lib_count, icons_only, updated_paths=updated_paths)
            win._lib_main_dirty = False
        else:
            win._lib_main_dirty = True
        g2 = getattr(win, "grid_full", None)
        if g2 is None:
            return
        # ⚠ 全屏那份**只在可见时填充**（库大时填充很贵，每次搜索都填两遍会明显变卡）：
        #   不可见就先标脏，切到那一页时再补（见 switch_page）。
        if pages is not None and pages.currentIndex() == 1:
            win._populate_grid(g2, getattr(win, "lbl_lib_count2", None), icons_only,
                               updated_paths=updated_paths)
            win._lib_full_dirty = False
        else:
            win._lib_full_dirty = True
        win._sync_lib_controls()

    def _populate_grid(self, grid, count_lbl, icons_only=False, *, updated_paths=None):
        """两页共用稳定的素材条目；筛选只隐藏行，不清空 Qt 模型。"""
        win = self.win
        from shiboken6 import isValid
        from library_grid import synchronize
        if grid is None or not isValid(grid):
            return
        if not icons_only and updated_paths is None:
            win._hide_preview()
        # A press begun on a row that is filtered/reassigned must not start a stale drag.
        if not icons_only:
            grid._press_item = None
        kw = (getattr(win, "lib_kw", "") or "").strip().lower()
        dynamic = int(getattr(win, "dyn_filter", 0) or 0)
        category = int(getattr(win, "cat_filter", 0) or 0)
        if dynamic in (5, 6):
            # 直接调用 _populate_grid 的旧脚本/冒烟脚本兼容
            category = LIB_CAT_EXCLUDED if dynamic == 5 else LIB_CAT_UNSCANNED
            dynamic = 0
        role = int(win.role_filter or 0)
        favorite = getattr(win, "lib_favorite_paths", None)
        size = grid.iconSize()

        def visible(item):
            exists = True
            if category != LIB_CAT_ALL:
                exists = bool(win._exists_cached(item.path))
            if not passes_lib_category(item, category, exists=exists):
                return False
            if not passes_lib_filter(item, dynamic):
                return False
            has_roles = any(item.roles.values())
            if role == 1 and has_roles and not item.roles.get("fg"):
                return False
            if role == 2 and has_roles and not item.roles.get("bg"):
                return False
            if win.kind_filter == 1 and item.kind not in ("image", "gif"):
                return False
            if win.kind_filter == 2 and item.kind != "video":
                return False
            if kw and kw not in item.name.lower() and not any(kw in tag.lower() for tag in item.all_tags()):
                return False
            return favorite is None or item.path in favorite

        def update(row, item):
            icon = item.icon_cached(size.width(), size.height())
            row.setIcon(icon)
            row.setText(win._item_text(item))
            row.setToolTip("")
            win._tint_role(row, item)

        enabled = grid.updatesEnabled()
        grid.setUpdatesEnabled(False)
        try:
            count = synchronize(grid, win.library.values(), visible, update,
                                updated_paths=updated_paths)
            if count_lbl is not None and isValid(count_lbl):
                count_lbl.setText(f"{count}/{len(win.library)}")
        finally:
            grid.setUpdatesEnabled(enabled)

    def _schedule_library_refresh(self):
        """Coalesce combo changes until their popup event finishes."""
        win = self.win
        win._hide_preview()
        timer = getattr(win, "_library_refresh_timer", None)
        if timer is None:
            timer = QTimer(win)
            timer.setSingleShot(True)
            timer.timeout.connect(win.refresh_grid)
            win._library_refresh_timer = timer
        timer.start(0)

    def _exists_cached(self, path):
        """文件是否存在（带 30 秒缓存）：素材上万时每次刷新都 stat 一遍会拖慢界面"""
        win = self.win
        try:
            c = win._exists_cache.get(path)
        except AttributeError:
            win._exists_cache = {}
            c = None
        now = time.perf_counter()
        if c is not None and now - c[0] < 30.0:
            return c[1]
        ok = os.path.exists(path)
        win._exists_cache[path] = (now, ok)
        if len(win._exists_cache) > 200000:
            win._exists_cache.clear()
        return ok

    def _item_text(self, it):
        win = self.win
        if not win._exists_cached(it.path):
            return "文件丢失"
        if getattr(it, "excluded", False):
            return "⊘ " + it.name[:16]
        tags = [t for t in it.all_tags() if t in _TEXT_TAGS]
        if tags:
            return "·".join(tags[:3])
        return it.name[:18]

    def _item_tooltip(self, it):
        win = self.win
        roles = []
        if it.roles.get("fg"): roles.append("前景")
        if it.roles.get("bg"): roles.append("背景")
        r = "/".join(roles) or "未设置"
        excl = "\n已排除自动匹配（logo 等固定素材）" if getattr(it, "excluded", False) else ""
        miss = "\n⚠ 素材文件已丢失（磁盘上找不到）" if not win._exists_cached(it.path) else ""
        _sc = getattr(it, "score", None)
        if isinstance(_sc, (int, float)):
            _sct = "动态分：%.2f（%s）" % (_sc, "越高越炸" if _sc >= 0.667
                                           else ("中间" if _sc >= 0.333 else "越静"))
        else:
            # 老素材还没打过分 ⇒ 按三档给代理值（换池就用这个值排序），并说明来源
            try:
                from match_engine import score_of
                _sct = "动态分：%.2f（按档位估算；跑一次「扫描素材」可得精确值）" \
                    % score_of(it)
            except Exception:                                  # noqa: BLE001
                _sct = "动态分：未扫描"
        return (f"{it.name}\n标签：{'、'.join(it.all_tags()) or '未扫描（点扫描素材）'}"
                f"\n{_sct}\n角色：{r}{excl}{miss}")

    def _tint_role(self, li, it):
        win = self.win
        from PySide6.QtGui import QColor
        # ★ 2026-12-01：走 30 秒缓存（`_item_text` 早就这么做了）。全量刷新时每行一次
        #   `os.path.exists` 会变成对 Y: 盘 600+ 次 stat，扫描期间每 8 项一次。
        import theme
        if not win._exists_cached(it.path):
            # 素材文件丢失：暗色主题红底白字，亮色主题浅红底深红字
            if theme.current() == "light":
                li.setBackground(QColor(242, 214, 214))
                li.setForeground(QColor(120, 32, 40))
            else:
                li.setBackground(QColor(125, 52, 61, 220))
                li.setForeground(QColor(255, 255, 255))
            return
        if getattr(it, "excluded", False):
            # 排除素材：整体变暗一眼区分。不设前景色（一旦设置，选中浅底上灰字会看不清）
            li.setBackground(QColor(40, 40, 40, 160))
            return
        li.setForeground(QColor(theme.V("text")))   # 跟随主题，避免亮色主题下白字不可见
        c = None
        if it.roles.get("fg"): c = QColor(30, 80, 120, 90)
        elif it.roles.get("bg"): c = QColor(120, 90, 30, 90)
        li.setBackground(c if c else QColor(0, 0, 0, 0))

    def set_kind_filter(self, i):
        win = self.win
        win.kind_filter = i
        win._sync_lib_controls()
        win._schedule_library_refresh()

    def set_dyn_filter(self, i):
        """按动态档筛素材（0 全部 / 1 低 / 2 中 / 3 高 / 4 频闪）。

        ⚠ 选了某一档就**只显示这一档**（未扫描的素材不属于任何一档，会被排除）——
          这与旧的「标签筛选对未打标素材放行」不同：筛动态的目的就是找能用的，
          把未扫描的混进来会让"筛完还有一堆不认识的东西"。
        兼容旧调用：5=已排除 / 6=未扫描映射到新的分类筛选（并清零动态档）。
        """
        win = self.win
        try:
            idx = int(i or 0)
        except Exception:                                          # noqa: BLE001
            idx = 0
        if idx == 5:
            win.cat_filter = LIB_CAT_EXCLUDED
            win.dyn_filter = 0
        elif idx == 6:
            win.cat_filter = LIB_CAT_UNSCANNED
            win.dyn_filter = 0
        else:
            win.dyn_filter = max(0, min(4, idx))
        win._sync_lib_controls()
        win._schedule_library_refresh()

    def set_cat_filter(self, i):
        """按分类筛素材（0 全部 / 1 已扫描 / 2 排除扫描 / 3 未扫描 / 4 文件丢失）。"""
        win = self.win
        try:
            idx = int(i or 0)
        except Exception:                                          # noqa: BLE001
            idx = 0
        win.cat_filter = max(0, min(LIB_CATEGORY_COUNT - 1, idx))
        win._sync_lib_controls()
        win._schedule_library_refresh()

    def set_role_filter(self, i):
        win = self.win
        win.role_filter = i
        win._sync_lib_controls()
        win._schedule_library_refresh()

    def toggle_role(self, key, items):
        win = self.win
        for m in items:
            # 角色单选：前景就是前景、背景就是背景，二选一（不再同时勾选两个角色）
            m.roles = {"fg": (key == "fg"), "bg": (key == "bg")}
            win.cfg["clip_roles"][m.path] = dict(m.roles)
        win.cfg.save()
        request_pool_refresh(win)
        win.refresh_grid()

    def toggle_exclude(self, items):
        """排除/恢复素材：排除后不参与自动打标与匹配（logo 等固定素材用），并清空自动标签与角色"""
        win = self.win
        exclude = not all(bool(getattr(m, "excluded", False)) for m in items)
        for m in items:
            m.excluded = exclude
            # 排除/恢复都重新走一次扫描：排除时只分析不打标，恢复时才重新打标。
            m.scanned = False
            win.cfg["clip_scanned"].pop(m.path, None)
            win.cfg.data.get("clip_scan_version", {}).pop(m.path, None)
            if exclude:
                m.tags = []
                m.roles = {"fg": False, "bg": False}
                win.cfg["clip_tags"].pop(m.path, None)
                win.cfg["clip_roles"].pop(m.path, None)
                win.cfg["clip_excluded"][m.path] = True
            else:
                win.cfg["clip_excluded"].pop(m.path, None)
        win.cfg.save()
        request_pool_refresh(win)
        win.refresh_grid()

    def reveal_in_explorer(self, path):
        """在资源管理器里**打开并选中**该素材文件（素材右键「打开文件所在位置」）。

        ★ 2026-10-30 用户要求加这个入口。用 `explorer /select,<路径>` 而不是只开目录：
          素材库动辄几百个文件，只开目录还要自己翻。
        ⚠ 2026-11-20.25：**不能套 `_no_window_kwargs()`**。它带
          `STARTF_USESHOWWINDOW=SW_HIDE`，`explorer.exe` 是 GUI 程序，会把资源管理器
          窗口一起藏起来 ⇒ 用户点“打开文件所在位置”感觉完全没反应（实测窗口确实开了，
          只是隐藏）。这里只加 `CREATE_NO_WINDOW` 防控制台，不会藏 GUI 窗口。
        ⚠ 参数必须写成 `["explorer", "/select,", path]` 三个独立参数。把开关和路径
          粘成一个参数（`"/select," + path`）时 explorer 会忽略它并打开“文档”。
        """
        win = self.win
        try:
            # ★ 2026-11-20.24：右键菜单原来把 MediaItem 对象直接传进来，
            #   `os.path.isfile(obj)` 永远 False ⇒ 每个素材都提示“文件不存在”。
            #   这里兼容对象/字符串两种入参。
            p = str(getattr(path, "path", None) or path or "")
            if not p or not os.path.isfile(p):
                QMessageBox.information(win, T("打开文件所在位置"),
                                        T("文件不存在（可能已被移动或删除）。"))
                return
            import subprocess
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)],
                                 creationflags=0x08000000)      # CREATE_NO_WINDOW
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(p)])
        except Exception as e:                                     # noqa: BLE001
            QMessageBox.warning(win, T("打开文件所在位置"), str(e)[:200])

    def _scan_scope_items(self, paths=None, force=False):
        return scan_scope(self.win.library, paths, force)

    def _ask_proxy_plan(self, plan):
        win = self.win
        from proxy_plan import fmt_secs
        dlg = QDialog(win)
        dlg.setWindowTitle("扫描前检测")
        dlg.resize(780, 680)
        lay = QVBoxLayout(dlg)
        head = QLabel(
            "本次范围：%s，共 <b>%d</b> 个视频<br>"
            "建议转码 <b>%d</b> 个（默认全选，可单独取消）；"
            "预计转码 <b>%s</b>；预计打标 <b>%s</b>"
            % (plan.get("scope", ""), plan.get("items", 0),
               len(plan.get("jobs") or []), fmt_secs(plan.get("trans_secs", 0)),
               fmt_secs(plan.get("tag_secs", 0))))
        head.setWordWrap(True)
        try:
            head.setTextFormat(Qt.RichText)
        except Exception:                                      # noqa: BLE001
            pass
        lay.addWidget(head)

        if any(j.get("uhd") for j in plan.get("jobs", ())):
            info = QLabel("4K 转 1080p 后，复制或移动入库的文件会被覆盖，仅引用或正在使用的文件会另存代理。转码后文件可能更大，可分批选择或仅打标。")
            info.setWordWrap(True)
            lay.addWidget(info)

        def _locate_source(p):
            try:
                import subprocess
                if os.name == "nt":
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
                else:
                    subprocess.Popen(["xdg-open", os.path.dirname(p)])
            except Exception as e:                              # noqa: BLE001
                QMessageBox.warning(dlg, "定位文件", str(e)[:200])

        ultra_items = list(plan.get("ultrawide_items") or [])
        note_n = int(plan.get("ultrawide") or len(ultra_items))
        if note_n:
            note = QLabel(
                "提醒：%d 个超宽素材不转码，保持原分辨率；"
                "宽高不是 4 的倍数时 GPU 可能退回 CPU。" % note_n)
            note.setWordWrap(True)
            note.setStyleSheet("color:#ffb74d;")
            lay.addWidget(note)
            if ultra_items:
                tbl = QTableWidget(len(ultra_items), 3, dlg)
                tbl.setHorizontalHeaderLabels(["素材", "分辨率", "源文件"])
                tbl.verticalHeader().setVisible(False)
                tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
                tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
                tbl.setAlternatingRowColors(True)
                tbl.setColumnWidth(0, 420)
                tbl.setColumnWidth(1, 90)
                tbl.setColumnWidth(2, 70)
                hh = tbl.horizontalHeader()
                hh.setSectionResizeMode(0, QHeaderView.Stretch)
                hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
                hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
                tbl.setMaximumHeight(300)
                for row, item in enumerate(ultra_items):
                    p = str(item.get("path") or "")
                    name = str(item.get("name") or os.path.basename(p))
                    it0 = QTableWidgetItem(name)
                    it0.setToolTip(p)
                    it0.setData(Qt.UserRole, p)
                    tbl.setItem(row, 0, it0)
                    res = QTableWidgetItem("%d×%d" % (
                        int(item.get("w") or 0), int(item.get("h") or 0)))
                    res.setToolTip(str(item.get("reason") or ""))
                    tbl.setItem(row, 1, res)
                    btn = QPushButton("定位", tbl)
                    btn.setFixedHeight(22)
                    btn.clicked.connect(
                        lambda _=False, _p=p: _locate_source(_p))
                    tbl.setCellWidget(row, 2, btn)
                tbl.doubleClicked.connect(
                    lambda idx: _locate_source(
                        str(tbl.item(idx.row(), 0).data(Qt.UserRole) or "")))
                lay.addWidget(tbl)
        # ---------------- 待转码清单：按原因分类 + 勾选（默认全选） ----------------
        cmap = {str(j.get("path") or ""): j for j in (plan.get("jobs") or [])}
        tree = QTreeWidget(dlg)
        tree.setColumnCount(3)
        tree.setHeaderLabels(["类别 / 素材", "分辨率", "时长"])
        tree.setAlternatingRowColors(True)
        tree.setUniformRowHeights(True)
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)

        _guard = {"on": False}
        tops = []
        total_jobs = 0
        for g in plan.get("groups") or []:
            fmt_t = "DXV DXT1" if g["target"] == "dxv" else "ProRes 4444"
            top = QTreeWidgetItem(tree)
            top.setText(0, "【%s】共 %d 个 · 预计 %s · 输出 %.1f MB · 转成 %s"
                        % (g.get("category") or fmt_t, g["n"], fmt_secs(g["eta"]),
                           g["out_mb"], fmt_t))
            top.setToolTip(0, str(g.get("reason") or ""))
            top.setFlags(top.flags() | Qt.ItemIsUserCheckable)
            top.setCheckState(0, Qt.Checked)
            for it in g.get("items") or []:
                p = str(it.get("path") or "")
                ch = QTreeWidgetItem(top)
                ch.setText(0, it["name"])
                ch.setText(1, "%d×%d → %d×%d" % (it["w"], it["h"], it["tw"], it["th"]))
                ch.setText(2, fmt_secs(it["dur"]))
                ch.setToolTip(0, p)
                ch.setData(0, Qt.UserRole, p)
                ch.setFlags(ch.flags() | Qt.ItemIsUserCheckable)
                ch.setCheckState(0, Qt.Checked)
                total_jobs += 1
            top.setExpanded(True)
            tops.append(top)
        lay.addWidget(tree, 1)

        b_tag = QPushButton("仅打标（不转码）")
        b_conv = QPushButton("转码并打标（推荐）")
        b_cancel = QPushButton("取消")
        lbl_sel = QLabel("")
        lbl_sel.setStyleSheet("color:#888;")
        lay.addWidget(lbl_sel)

        def _selected():
            out = []
            for top in tops:
                for i in range(top.childCount()):
                    ch = top.child(i)
                    if ch.checkState(0) == Qt.Checked:
                        out.append(ch.data(0, Qt.UserRole) or "")
            return out

        def _update_summary(*_a):
            sel = _selected()
            n = len(sel)
            lbl_sel.setText("已选 %d / %d 个素材" % (n, total_jobs))
            if n:
                b_conv.setText("转码选中的 %d 个并打标（推荐）" % n)
                b_conv.setEnabled(True)
            else:
                b_conv.setText("转码并打标（未选素材）")
                b_conv.setEnabled(False)
            win._proxy_selected = sel

        def _on_item_changed(item, col):
            if _guard["on"] or col != 0:
                return
            _guard["on"] = True
            try:
                if item.parent() is None:
                    st = item.checkState(0)
                    for i in range(item.childCount()):
                        item.child(i).setCheckState(0, st)
                else:
                    par = item.parent()
                    states = [par.child(i).checkState(0) for i in range(par.childCount())]
                    if all(s == Qt.Checked for s in states):
                        par.setCheckState(0, Qt.Checked)
                    elif all(s == Qt.Unchecked for s in states):
                        par.setCheckState(0, Qt.Unchecked)
                    else:
                        par.setCheckState(0, Qt.PartiallyChecked)
            finally:
                _guard["on"] = False
            _update_summary()

        tree.itemChanged.connect(_on_item_changed)

        def _on_double(item, _col):
            if item.parent() is None:
                return
            _locate_source(str(item.data(0, Qt.UserRole) or ""))

        tree.itemDoubleClicked.connect(_on_double)

        # 已跳过 + 策略（小字，放树下面）
        body = []
        skip = plan.get("skipped") or {}
        if skip:
            body.append("已跳过：")
            for why, n in sorted(skip.items(), key=lambda kv: -kv[1]):
                body.append("  · %s：%d 个" % (why, n))
        body.append("策略：入库文件转码成功后覆盖，引用或占用中的文件另存代理到 `素材库\\已转码`；"
                    "最多 6 个文件并行；演出中自动暂停。")
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setMaximumHeight(96)
        txt.setPlainText("\n".join(body))
        lay.addWidget(txt)

        row = QHBoxLayout()
        row.addStretch(1)
        b_tag.clicked.connect(lambda: (setattr(dlg, "choice", "tag"), dlg.accept()))
        b_conv.clicked.connect(lambda: (setattr(dlg, "choice", "convert"), dlg.accept()))
        b_cancel.clicked.connect(lambda: (setattr(dlg, "choice", "cancel"), dlg.reject()))
        row.addWidget(b_tag)
        row.addWidget(b_conv)
        row.addWidget(b_cancel)
        lay.addLayout(row)
        dlg.choice = "tag"
        _update_summary()
        if not (plan.get("jobs") or []):
            b_conv.setEnabled(False)
            b_tag.setDefault(True)
        if dlg.exec() != QDialog.Accepted:
            return "cancel" if getattr(dlg, "choice", "") == "cancel" else "tag"
        return getattr(dlg, "choice", "tag")

    def _on_proxy_plan(self, plan):
        if getattr(self.win, "_closing", False):
            return
        # ★ 2026-11-21：**绝不能在这里 `self._proxy_scan = None`**。
        #   `done` 是 ProxyScanWorker.run() 里 emit 的，此时 QThread 还在运行；
        #   Python 丢掉最后一个引用 ⇒ PySide 立刻析构 QThread ⇒ Qt
        #   qFatal("QThread: Destroyed while thread is still running") ⇒ abort
        #   （0xc0000409 / Qt6Core.dll，用户实测导入后点扫描就闪退）。
        #   引用保持到下一次扫描；`scan_tags()` 已有 isRunning() 互斥，不会叠加。
        win = self.win
        req = getattr(win, "_scan_request", None)
        if not req:
            win.scan_bar.hide()
            return
        paths, force, quiet, items = req
        jobs = plan.get("jobs") or []
        note = int(plan.get("ultrawide") or 0)
        if not jobs and not note:
            win.statusBar().showMessage("未发现需要转码的素材，直接打标", 5000)
            win._start_tag_scan(paths, force, quiet, items)
            return
        choice = win._ask_proxy_plan(plan)
        if choice == "cancel":
            win.scan_bar.hide()
            win.proxy_bar.hide()
            return
        if choice == "convert" and jobs:
            chosen = set(getattr(win, "_proxy_selected", []) or [])
            sel = [j for j in jobs if str(j.get("path") or "") in chosen]
            if not sel:
                win.scan_bar.hide()
                win.proxy_bar.hide()
                return
            plan["jobs"] = sel
            win._start_proxy(plan, req)
        else:
            win._start_tag_scan(paths, force, quiet, items)

    def _on_proxy_scan_failed(self, msg):
        if getattr(self.win, "_closing", False):
            return
        # 同上：不能清引用（QThread 仍在 run() 里）。
        win = self.win
        win.scan_bar.hide()
        win.statusBar().showMessage("代理检测失败：%s" % msg, 8000)
        req = getattr(win, "_scan_request", None)
        if req:
            win._start_tag_scan(req[0], req[1], req[2], req[3])

    def _start_proxy(self, plan, req):
        win = self.win
        from proxy_convert import ProxyConvertWorker
        from media_storage_ui import ensure_window_library
        if not ensure_window_library(win):
            win.scan_bar.hide()
            win.proxy_bar.hide()
            return
        paths, force, quiet, items = req
        win.proxy_bar.setRange(0, max(1, len(plan.get("jobs") or [])))
        win.proxy_bar.setValue(0)
        win.proxy_bar.setFormat("转码 %v/%m")
        win.proxy_bar.show()
        win.scan_bar.setRange(0, max(1, len(items)))
        win.scan_bar.setValue(0)
        win.scan_bar.setFormat("打标 0/%d（等待转码）" % len(items))
        win.scan_bar.show()
        w = ProxyConvertWorker(plan.get("jobs") or [], win, win.library_dir())
        w.progress.connect(win._on_proxy_progress)
        w.file_done.connect(win._on_proxy_file_done)
        w.paused.connect(win._on_proxy_paused)
        w.finished.connect(lambda ok, fail, last: win._on_proxy_finished(ok, fail, last, req))
        win._proxy_worker = w
        w.start()

    def _on_proxy_progress(self, done, total, name, eta):
        win = self.win
        try:
            win.proxy_bar.setRange(0, max(1, total))
            win.proxy_bar.setValue(max(0, int(done)))
            win.proxy_bar.setFormat("转码 %v/%m")
            win.statusBar().showMessage("转码：%s  剩余约 %d 秒" % (name, int(eta)), 3000)
        except Exception:                                      # noqa: BLE001
            pass

    def _on_proxy_file_done(self, src, dst, ok, meta):
        win = self.win
        if not ok:
            win.statusBar().showMessage("转码失败：%s" % (meta or {}).get("error", ""), 6000)
            return
        try:
            record_proxy(win.cfg.data, win.library, src, dst, meta or {})
            m = win.library.get(src)
            if m is not None and (meta or {}).get("overwrite"):
                try:
                    win._start_thumb_backfill([m])
                except Exception:                              # noqa: BLE001
                    pass
        except Exception:                                      # noqa: BLE001
            pass

    def _on_proxy_paused(self, paused):
        win = self.win
        if paused:
            win.statusBar().showMessage("转码已暂停（演出中），结束后自动继续", 5000)
        else:
            win.statusBar().showMessage("转码继续", 3000)

    def _on_proxy_finished(self, ok, fail, last, req):
        if getattr(self.win, "_closing", False):
            return
        # ★ 2026-11-21：ProxyConvertWorker.finished 是自定义信号（run() 末尾 emit），
        #   此时线程仍在运行；在这里清空引用会析构 QThread ⇒ Qt abort。保持引用。
        win = self.win
        win.proxy_bar.hide()
        try:
            win.cfg.save()
        except Exception:                                      # noqa: BLE001
            pass
        win.refresh_grid(icons_only=True)
        msg = "转码完成：成功 %d，失败 %d" % (ok, fail)
        if fail and last:
            msg += "（最后失败：%s）" % last
        win.statusBar().showMessage(msg, 8000)
        paths, force, quiet, items = req
        win._start_tag_scan(paths, force, quiet, items)

    def _start_tag_scan(self, paths, force, quiet, items):
        if getattr(self.win, "_closing", False):
            return
        win = self.win
        win._tag_scan = DynTagScanThread(win, paths, force=force)
        win._tag_scan.progress.connect(win._on_scan_progress)
        win._tag_scan.finished.connect(win._on_scan_done)
        win._scan_quiet = bool(quiet)
        win._scan_last_refresh = 0
        if not quiet:
            win.scan_bar.setRange(0, max(1, len(items or [])))
            win.scan_bar.setValue(0)
            win.scan_bar.setFormat("打标 0/%d" % len(items or []))
            win.scan_bar.show()
        win._tag_scan.start()

    def scan_tags(self, paths=None, force=False, quiet=False):
        """手动扫描/打标：先检测代理，再可选转码，最后打标。

        范围严格跟原逻辑：
          · paths 给定 → 只这些；
          · force=True → 全库（含已打标）；
          · 否则 → 全库未扫描视频。
        静态图片 / GIF 不参与；**excluded 视频参与代理检测/转码/扫描，但不打标**。
        """
        win = self.win
        if getattr(win, "_tag_scan", None) is not None and win._tag_scan.isRunning():
            QMessageBox.information(win, T("扫描素材"), "已有扫描在进行中，请稍候。")
            return
        if getattr(win, "_proxy_scan", None) is not None and win._proxy_scan.isRunning():
            QMessageBox.information(win, T("扫描素材"), "正在检测素材，请稍候。")
            return
        if getattr(win, "_proxy_worker", None) is not None and win._proxy_worker.isRunning():
            QMessageBox.information(win, T("扫描素材"), "正在转码，请稍候。")
            return
        items = win._scan_scope_items(paths, force)
        if not items:
            win.statusBar().showMessage("没有需要扫描的视频（图片/GIF 不参与）", 6000)
            return
        if paths:
            scope = "选中素材 %d 个" % len(items)
        elif force:
            scope = "全量扫描（含已打标）%d 个" % len(items)
        else:
            scope = "扫描素材（仅未打标）%d 个" % len(items)
        if quiet or bool(getattr(win.engine, "running", False)):
            win._start_tag_scan(paths, force, quiet, items)
            return
        win._scan_request = (paths, force, quiet, items)
        win.scan_bar.setRange(0, 1)
        win.scan_bar.setValue(0)
        win.scan_bar.setFormat("检测代理…")
        win.scan_bar.show()
        from proxy_plan import ProxyScanWorker
        win._proxy_scan = ProxyScanWorker(items, scope)
        win._proxy_scan.done.connect(win._on_proxy_plan)
        win._proxy_scan.failed.connect(win._on_proxy_scan_failed)
        win._proxy_scan.start()

    def _on_scan_progress(self, done, total):
        if getattr(self.win, "_closing", False):
            return
        win = self.win
        if getattr(win, "_scan_quiet", False):
            return
        win.scan_bar.setRange(0, max(1, total))
        win.scan_bar.setValue(done)
        win.scan_bar.setFormat("打标 %v/%m")
        # 扫描过程中每 8 个刷新一次网格，标签/动态分/角色边扫边变
        if done - int(getattr(win, "_scan_last_refresh", 0) or 0) >= 8:
            win._scan_last_refresh = int(done)
            request_pool_refresh(win)
            # ★ 2026-12-01：只重画**这 8 个刚扫完的行**（旧实现每次整表 600+ 行重画：
            #   setIcon + setText + `os.path.exists` 逐行 stat，全量库扫描时累计上万次）。
            #   `synchronize()` 仍会按筛选决定行显隐，「未扫描→已扫描」的可见性照旧。
            paths = None
            w = getattr(win, "_tag_scan", None)
            take = getattr(w, "take_recent_paths", None)
            if take is not None:
                try:
                    paths = take()
                except Exception:                              # noqa: BLE001
                    paths = None
            try:
                win.refresh_grid(icons_only=True, updated_paths=paths or None)
            except Exception:                                  # noqa: BLE001
                pass

    def _show_scan_issues(self, worker, quiet=False):
        if getattr(self.win, "_closing", False):
            return
        from scan_review import open_review, remember
        win = self.win
        paths = remember(win, worker)
        if worker is not None:
            worker._issues_saved = True
        if not paths:
            return
        if quiet or getattr(win.engine, "running", False):
            win.statusBar().showMessage(Tf("发现 {} 个异常素材，可到素材库查看。", len(paths)), 12000)
            return
        open_review(win, paths)

    def _on_scan_done(self):
        if getattr(self.win, "_closing", False):
            return
        win = self.win
        quiet = getattr(win, "_scan_quiet", False)
        if not getattr(win, "_scan_quiet", False):
            win.scan_bar.hide()
        win._scan_quiet = False
        request_pool_refresh(win)
        win.refresh_grid()
        # 扫描期间大量解码/打标可能把悬停预览的解码线程挤到卡死（原生 FFmpeg 调用
        # 无法从 Python 侧中止）；扫描一结束就自检，坏了立即换新线程，否则要重启
        # 软件悬停预览才恢复（2026-12-01 用户反馈）。
        card = getattr(win, "_preview_card", None)
        if card is not None:
            try:
                card.recover()
            except Exception:                                  # noqa: BLE001
                logging.getLogger(__name__).debug(
                    "Hover preview recovery after scan failed", exc_info=True)

        self._show_scan_issues(getattr(win, "_tag_scan", None), quiet)

    def _auto_scan_unscanned(self):
        """启动后**增量补扫**"未扫描"素材（只扫没标签的）。

        ★★ 2026-10-31（用户「素材库怎么不显示图片」）：`_populate_grid` 的「全部」档
          会跳过未扫描素材（用户要求「选择时就排除这些」）⇒ 没扫过 = 永远看不见。
          库里有 10 张图 + 6 个 LOGO 视频一直卡在这个状态（从来没人触发扫描）。
          ⇒ 启动 2.5 秒后补一次，扫完它们自动出现在「全部」。

        ⚠ 演出中不扫：会抢 CPU 影响画面（`ui_stall.log` 里已有停帧记录）。
        """
        win = self.win
        try:
            if bool(getattr(getattr(win, "engine", None), "running", False)):
                return
            if getattr(win, "_tag_scan", None) is not None and win._tag_scan.isRunning():
                return
            todo = pick_unscanned(win.library)
            if not todo:
                return
            print("[素材] 补扫未扫描素材 %d 个（它们此前在「全部」里看不见）" % len(todo))
            win.scan_tags(todo, quiet=True)
        except Exception:                                          # noqa: BLE001
            pass

    def _on_dyn_scan_done(self):
        if getattr(self.win, "_closing", False):
            return
        win = self.win
        request_pool_refresh(win)
        win.refresh_grid()
        self._show_scan_issues(getattr(win, "_dyn_scan", None), quiet=True)

    def show_cache_info(self):
        win = self.win
        from media_manager import thumb_cache_size, THUMB_DIR
        QMessageBox.information(
            win, T("缩略图缓存"),
            f"缓存目录：\n{THUMB_DIR}\n\n占用：{thumb_cache_size():.2f} MB\n素材数：{len(win.library)}\n\n"
            "缩略图首次生成后写入磁盘，之后启动/重建都直接读缓存。")

    def clear_thumb_cache(self):
        win = self.win
        from media_manager import clear_thumb_cache as _clear
        n = _clear(win.library)
        win.refresh_grid(icons_only=True)
        # 清完立刻后台重生成，否则整个库都会变成「只有文字没有图」
        win._start_thumb_backfill()
        QMessageBox.information(win, T("缩略图缓存"),
                                Tf("已清理 {} 个缓存文件，正在后台重新生成缩略图。", n))

    def _remove_entry(self, item, *, reimport=False):
        win = self.win
        if win.library.get(item.path) is not item:
            return
        change = change_media(win.cfg.data, win.library, win.engine.layers, item,
                              reimport=reimport)
        win.save_layers()
        for i in change.layer_indices:
            win._layers_call("sync_layer", i)
        if change.favorites_changed:
            win._refresh_favorites_ui()
        request_pool_refresh(win)

    def remove_media(self, item):
        """从素材库移除（同时从所有图层移除）"""
        win = self.win
        self._remove_entry(item)
        win.refresh_grid()
        win._fill_tag_combo()

    def confirm_remove_media(self, items):
        """从素材库移除（二次确认；可选同时删除本地文件，仅限「素材库」文件夹内）"""
        win = self.win
        if not items:
            return
        box = QMessageBox(win)
        box.setWindowTitle( T("从素材库移除"))
        if len(items) == 1:
            box.setText(f"确定从素材库移除「{items[0].name[:40]}」吗？\n（图层中的该素材会一并移除，标签与摆位也会清除）")
        else:
            box.setText(f"确定从素材库移除 {len(items)} 个素材吗？\n（图层中的这些素材会一并移除，标签与摆位也会清除）")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText( T("移除"))
        cb = QCheckBox("同时删除本地文件（仅限「素材库」文件夹内的文件）")
        box.setCheckBox(cb)
        if box.exec() != QMessageBox.Yes:
            return
        lib_root = os.path.abspath(win.library_dir())
        for m in items:
            p = m.path
            win.remove_media(m)
            if cb.isChecked():
                ap = os.path.abspath(p)
                if ap.startswith(lib_root + os.sep) and os.path.exists(ap):
                    try:
                        os.remove(ap)
                    except OSError as e:
                        QMessageBox.warning(win, T("删除失败"), f"无法删除文件：\n{ap}\n{e}")

    def open_import_settings(self):
        """打开导入方式设置（即使勾选了「记住我的选择」也可随时修改）"""
        win = self.win
        strat = win._ask_import_strategy()
        if strat is None:
            return
        win.cfg["output"]["import_strategy"] = strat
        win.cfg.save()
        QMessageBox.information(
            win, T("导入素材设置"),
            {"copy": "已设置为：复制到素材库（原文件保留）",
             "move": "已设置为：移动到素材库（复制后删除原文件）",
             "link": "已设置为：仅引用（不复制，保留原路径）"}.get(strat, strat))
