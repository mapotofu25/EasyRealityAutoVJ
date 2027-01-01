# -*- coding: utf-8 -*-
"""音乐曲库、指纹识别包与分析数据管理工作流控制器。

从 `ui_main.MainWindow` 中按职责拆分出的组合控制器：仍将状态和后台
QThread 引用挂在主窗口实例（`self.win`）上，并由 `MainWindow` 保留同名转发方法，
以保证 `data_management.py` 与既有测试/脚本 100% 兼容。
"""
import os
import queue
import threading
import time
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from app_paths import storage_join
from config import app_base_dir
from dup_ui import DuplicateDialog
from i18n import T, Tf
from ui_widgets import CLEAR_ANALYSIS_TIP
from ui_workers import (
    DupCheckThread,
    ErlibImportThread,
    MUSIC_FILTER,
    MusicScanThread,
    _local_song_id,
    scan_music_folder,
)


class MusicWorkflowController:
    """封装曲库导入、扫描、查重、清除分析与指纹移除流程。"""

    def __init__(self, win):
        self.win = win
        self._fp_drop_q = None
        self._fp_drop_thr = None

    def _schedule_drop_fingerprints(self, sids):
        """后台单守护线程异步执行指纹删除，避免 SQLite DELETE/commit 阻塞 GUI 主线程。"""
        win = self.win
        ids = [int(x) for x in (sids or ()) if x]
        if not ids:
            return
        # 先在主线程 O(1) 收紧内存白名单，被删曲目立刻不再命中识别。
        try:
            db = getattr(win, "_fp_db", None)
            _prov = getattr(win, "_allowed_song_ids", None)
            if db is not None and callable(_prov):
                db.set_allowed(_prov())
        except Exception:                                        # noqa: BLE001
            pass
        try:
            q = self._fp_drop_q
            thr = self._fp_drop_thr
            if q is None or thr is None or not thr.is_alive():
                q = queue.Queue()

                def _worker(_qref=q):
                    while True:
                        try:
                            batch = _qref.get()
                        except Exception:                        # noqa: BLE001
                            return
                        if batch is None:
                            return
                        try:
                            _drop = getattr(win, "_drop_fingerprints", None)
                            if callable(_drop):
                                _ns, _nr = _drop(batch)
                                if _ns or _nr:
                                    print("[曲库] 从曲库移除：后台删除失效指纹 %d 首 / %d 行"
                                          % (_ns, _nr))
                        except Exception as _e:                  # noqa: BLE001
                            print("[曲库] 从曲库移除：后台删除指纹失败（不影响列表）：%s" % _e)

                thr = threading.Thread(
                    target=_worker, daemon=True, name="autovj-fp-drop")
                self._fp_drop_q = q
                self._fp_drop_thr = thr
                thr.start()
            q.put_nowait(ids)
        except Exception as _e:                                  # noqa: BLE001
            print("[曲库] 从曲库移除：投递后台指纹删除失败（不影响列表）：%s" % _e)

    def open_music_library(self):
        """打开音乐曲库 —— 它现在是**第 3 页**（曲库·曲风）里的整页面板，不再是弹窗。"""
        win = self.win
        try:
            win.switch_page(2)
            if getattr(win, "music_panel", None) is not None:
                win.music_panel.refresh()
        except Exception:                                          # noqa: BLE001
            pass

    def import_erlib_package(self):
        """导入 Easy Reality Library 导出的曲库分析包（`.eravjlib`）——
        别的机器（DJ 机）扫好的**曲风 / 封面 / 指纹 / 离线节拍网格**。

        ⚠ 包**不含音频**：演出机不需要有这些歌的文件 —— 靠**指纹**认出来即可。
        ⚠ 导入是"并进本机"（幂等覆盖），**不碰**本机自己扫的曲库。

        ★★ 2026-10-31（用户原话：「导入了怎么 识别不到 …… 而且 导入重复的歌也没提醒」）：
          **导入前**先与本机曲库比对，命中就弹窗让用户选 —— 这是本次修复的核心。
          为什么必须在"开始导入"**之前**问：一旦写进 `imported_meta.db` / `fingerprints.db`
          再回滚，就得删用户数据（本次明确不删既有数据），所以只能提前拦。
        """
        win = self.win
        p, _ = QFileDialog.getOpenFileName(
            win, "选择曲库分析包（.eravjlib）", "",
            "Easy Reality Library 分析包 (*.eravjlib);;所有文件 (*)")
        if not p:
            return
        th = getattr(win, "_erlib_imp", None)
        if th is not None and th.isRunning():
            return
        # ★ 2026-10-31：导入前检测重复（只读包 + 只读 cfg，几毫秒）。
        skip_sids = win._ask_import_duplicates(p)
        if skip_sids is None:
            print("[曲库] 导入已取消（用户在重复提示里点了取消）")
            return
        try:
            from config import app_base_dir
            import imported_lib as _IL
            n_old = _IL.count(app_base_dir())
        except Exception:                                        # noqa: BLE001
            n_old = 0
        print("[曲库] 开始导入曲库分析包：%s（本机原有导入 %d 首，跳过重复 %d 首）"
              % (p, n_old, len(skip_sids)))
        win._erlib_imp = ErlibImportThread(p, win, skip_sids=skip_sids)
        win._erlib_imp.progress.connect(win._on_erlib_progress)
        win._erlib_imp.finished_ok.connect(
            lambda st: win._on_erlib_imported(st, n_old))
        win._erlib_imp.failed.connect(win._on_erlib_failed)
        try:
            win.erlib_bar.setRange(0, 0)
            win.erlib_bar.setFormat(T("导入中…"))
            win.erlib_bar.show()
        except Exception:                                        # noqa: BLE001
            pass
        win._erlib_imp.start()

    def _on_erlib_progress(self, a, b, s):
        """导入曲库分析包进度 → 右下角状态栏进度条。"""
        win = self.win
        try:
            _a, _b = int(a or 0), int(b or 0)
        except (TypeError, ValueError):
            _a, _b = 0, 0
        print("[曲库] 导入中：%s %d/%d" % (s, _a, _b))
        try:
            if _b > 0:
                win.erlib_bar.setRange(0, _b)
                win.erlib_bar.setValue(max(0, min(_a, _b)))
                win.erlib_bar.setFormat(T("导入 %v/%m"))
            else:
                win.erlib_bar.setRange(0, 0)
                win.erlib_bar.setFormat(T("导入中…"))
            win.erlib_bar.show()
        except Exception:                                        # noqa: BLE001
            pass

    def _ask_import_duplicates(self, pkg_path):
        """导入前弹窗：「跳过这些（推荐）/ 仍然全部导入 / 取消」。

        返回**要跳过的 song_id 集合**（`set()` = 全部导入）；
        用户点「取消」⇒ 返回 `None`（调用方据此中止导入）。

        ⚠ 检测本身失败（包损坏/读不了）时**不挡死**，但**必须让用户看见**：
          ★★★ 2026-11-01 18:15（用户「怎么还是正常导入了呢」）：这里原来只是
          `print(); return set()` —— GUI 打包版**没有控制台**，print 等于扔进黑洞，
          于是「判重因为 `Config` 没有 `.get()` 抛异常」整整一天无人知晓（见
          `erlib.dupdetect.cfg_get` 的注释）。现在改成弹框问一句，
          用户至少知道"这次没去重"，而不是以为程序判断过"没有重复"。
        """
        win = self.win
        try:
            from erlib.dupdetect import scan_package, dup_prompt_text
            # ★★ 2026-11-01（QA P1/P2/P3）：把**已导入**的曲目也当"本机已有"——
            #   反复重导入同一个包时，对照那一份只在 `imported_meta.db` 里，
            #   不并进来的话判据③的时长护栏会瞎（剪辑版误判），同 sid 也命不中。
            #   拿不到基准目录就传 None（scan_package 会退回指纹库所在目录）。
            _base = ""
            try:
                from config import app_base_dir
                _base = app_base_dir()
            except Exception:                                    # noqa: BLE001
                _base = ""
            res = scan_package(pkg_path, win.cfg, base_dir=(_base or None))
        except Exception as e:                                   # noqa: BLE001
            print("[曲库] 导入前重复检测失败（不影响导入）：%s" % e)
            _b = QMessageBox(win)
            _b.setIcon(QMessageBox.Icon.Warning)
            _b.setWindowTitle(T("导入曲库分析包"))
            _b.setText(Tf("导入前的重复检测没跑起来：{}", e))
            _b.setInformativeText(T(
                "继续导入将跳过重复检测，本机已有的同名或相同曲目不会被自动过滤。\n"
                "若需要排查重复检测异常，可在「⋯ 更多 → 导出全部日志…」中查看详细错误。"))
            _b_go = _b.addButton("继续导入（不去重）", QMessageBox.ButtonRole.AcceptRole)
            _b.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            _b.setDefaultButton(_b_go)
            _b.exec()
            return set() if _b.clickedButton() is _b_go else None
            return set()
        dups = list(res.get("dups") or ())
        if not dups:
            return set()
        print("[曲库] 导入前发现重复 %d 首：%s"
              % (len(dups),
                 ", ".join("%s(%s%s)" % (
                     d.get("file_name"), d.get("how"),
                     # ★ 2026-11-01（用户「没做指纹对比吗」）：判据③要把重合率打出来 ——
                     #   用户反馈"判重到底凭啥"时，日志是唯一能自证的地方。
                     (" %.0f%%" % (float(d.get("overlap") or 0.0) * 100.0))
                     if d.get("how") == "fingerprint" else "")
                     for d in dups[:8])))
        # 弹窗：三个按钮，默认「跳过这些（推荐）」。
        # ⚠ 用自定义按钮而不是 question()：三个选项里"跳过"必须**显式**是 AcceptRole，
        #   否则回车会落到「全部导入」上（现场一按回车就把重复塞进库）。
        box = QMessageBox(win)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(T("导入曲库分析包"))
        box.setText(T(dup_prompt_text(dups, res.get("total") or 0)))
        btn_skip = box.addButton("跳过这些（推荐）", QMessageBox.ButtonRole.AcceptRole)
        btn_all = box.addButton("仍然全部导入", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_skip)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_skip:
            return set(res.get("dup_sids") or ())
        if clicked is btn_all:
            print("[曲库] 用户选择「仍然全部导入」（明知重复，按原样导入）")
            return set()
        return None

    def _on_erlib_imported(self, st, n_old):
        """导入完成：**立刻刷新查表 + 曲库列表**（否则要重启才生效）+ 给用户结果。"""
        win = self.win
        try:
            win.erlib_bar.hide()
        except Exception:                                        # noqa: BLE001
            pass
        try:
            win._inject_song_grids()      # 离线网格（内部会合并导入的）
            win._init_recognizer()        # song_id → 曲风映射（同上）
        except Exception as e:                                   # noqa: BLE001
            print("[曲库] 导入后刷新查表失败：%s" % e)
        try:
            # 曲库列表立刻显示导入的歌（它们以 "@imported:<sid>" 伪路径列出，
            # 带 📦 前缀、蓝色显示；见 panels.MusicLibraryPanel.refresh）。
            if getattr(win, "music_panel", None) is not None:
                win.music_panel.refresh()
        except Exception:                                        # noqa: BLE001
            pass
        try:
            from config import app_base_dir
            import imported_lib as _IL
            n_now = _IL.count(app_base_dir())
        except Exception:                                        # noqa: BLE001
            n_now = 0
        # ★ 2026-10-31（用户「导入重复的歌也没提醒」）：跳过数必须**写在结果里**，
        #   否则用户只会看到"导入完成 19 首"却不知道为什么少了 2 首（以为丢了数据）。
        # ⚠ 逐行拼再 join：直接把 `%` 接在"多行字符串 + 变量"后面时，
        #   `%` 的优先级比 `+` 高，只会格式化最后一段（踩过）。
        n_skip = int(st.get("skipped") or 0)
        _lines = ["导入完成：",
                  "· 本包：%d 首 / 指纹 %d 条 / 封面 %d 张"
                  % (st.get("songs", 0), st.get("fingerprints", 0),
                     st.get("covers", 0))]
        if n_skip:
            _lines.append("· 跳过重复：%d 首（本机已有，未写入 / 未写指纹）" % n_skip)
        # ★★ 2026-11-01（用户 17:20「节拍网格（包 6 / 本机 7）导入失败」）：
        #   网格版本不一致**不再拦死导入**，但必须让用户知道这批歌的 BPM 可能偏，
        #   否则他会以为"导入成功 = 分析数据都对"（200BPM 扫成 132.7 就是这么发现的）。
        #   ⚠ 只提示、不阻塞：歌能放能认，重导或手改 BPM 都能救。
        #   ⚠⚠ 2026-11-01 QA：**绝不能把版本号写死**在文案里 —— 第一版写的是"（v6）"，
        #     等 GRID_VER 升到 8，导 v7 的包照样提示"（v6）"，反而骗人。
        #     版本从 `stats["grid_versions"]`（= `LibReader.grid_stale` 的 (包版本, 本机版本)）
        #     取；取不到就退化成「来自旧算法」，**绝不出现 "vNone"**。
        n_grid_stale = int(st.get("grid_stale") or 0)
        if n_grid_stale:
            _gv = st.get("grid_versions")
            if (isinstance(_gv, (tuple, list)) and len(_gv) == 2
                    and _gv[0] is not None and _gv[1] is not None):
                _ver_txt = "（包 v%s / 本机 v%s）" % (_gv[0], _gv[1])
            else:
                _ver_txt = ""
            _lines.append(
                "· 节拍网格：%d 首来自旧算法%s，BPM 可能偏差 → "
                "建议用新版 Easy Reality Library 重新导出，或在详情页手改 BPM"
                % (n_grid_stale, _ver_txt))
        _lines.append("· 本机累计导入：%d 首" % n_now)
        _lines.append("")
        _lines.append("之后 DJ 放这些歌时，本机会自动认出并套用曲风、封面与离线八拍网格。")
        QMessageBox.information(win, T("导入曲库分析包"), "\n".join(_lines))

    def _on_erlib_failed(self, msg):
        win = self.win
        try:
            win.erlib_bar.hide()
        except Exception:                                        # noqa: BLE001
            pass
        print("[曲库] 导入失败：%s" % msg)
        # ★ 2026-11-01：文案跟着行为改 —— 网格版本（grid_ver）不一致**已不再拦导入**
        #   （只警告，见 `erlib.format.LibReader.check_versions` / `transfer.import_into`），
        #   所以这里再写"指纹/网格"会误导用户去纠结网格。能走到这个提示的只剩
        #   格式版本 / 指纹版本不一致（以及包损坏等），正文只提指纹。
        QMessageBox.warning(win, T("导入曲库分析包"),
                            "导入失败：\n%s\n\n"
                            "常见原因：包的指纹算法版本与本机不一致"
                            "（用新版 Easy Reality Library 重新导出即可）。" % msg)

    def import_music_dir(self):
        win = self.win
        d = QFileDialog.getExistingDirectory(win, "导入音乐文件夹")
        if not d:
            return
        win._add_music(scan_music_folder(d))

    def import_music_files(self):
        win = self.win
        files, _ = QFileDialog.getOpenFileNames(win, "导入音乐文件", "", MUSIC_FILTER)
        win._add_music(files)

    def _add_music(self, paths):
        win = self.win
        lib = win.cfg["music_library"]
        added = [p for p in paths if p not in lib]
        if not added:
            return
        lib.extend(added)
        win.cfg["music_library"] = lib
        win.cfg.save()
        from asset_metadata import companion_path
        portable = [path for path in added if companion_path(Path(path)).is_file()]
        if portable:
            from companion_operations import reuse
            from data_tasks import run_task
            from copy import deepcopy
            # 仅深拷贝本次伴随载入涉及的曲目子集，避免主线程整库 deepcopy 上千首 music_meta。
            _all_meta = win.cfg.data.get("music_meta", {}) or {}
            _sub_meta = {
                p: deepcopy(_all_meta[p])
                for p in portable
                if p in _all_meta
            }
            trial = {"music_library": portable, "music_meta": _sub_meta}
            try:
                report = run_task(win, T("正在载入音乐伴随分析…"),
                    lambda progress, cancelled: reuse(trial, Path(app_base_dir()), progress=progress, cancelled=cancelled))
                win.cfg.data.setdefault("music_meta", {}).update(trial["music_meta"])
                win.cfg.save()
                if report["failures"]:
                    QMessageBox.warning(win, T("伴随分析文件"), "\n".join(
                        f"{item['path']}: {item['error']}" for item in report["failures"][:20]))
            except Exception as exc:
                QMessageBox.warning(win, T("伴随分析文件"), str(exc))
        dlg = getattr(win, "music_dialog", None)
        if dlg:
            dlg.refresh()

    def _scan_busy(self):
        """是否已有扫描在进行中 —— **含"正在弹确认框"的窗口期**。

        ⚠⚠ 2026-10-29 现场 bug（用户报"重扫非常慢"、CPU 60%）：**两个扫描同时在跑**。
          `scan_time.log` 铁证 —— 两组进度交错独立递增：

              23:19:08  40/98（2 线程）      23:19:22  10/98（5 线程）
              23:19:37  50/98（2 线程）      23:19:47  20/98（5 线程）
              23:20:11  60/98（2 线程）      23:20:18  30/98（5 线程）

          而且指纹从 5.7s/首 恶化到 **40.67s/首**（两批 worker 抢 16 核）。
          根因正是铁律 11「重入守卫必须在动 UI 之前置位」：旧代码先
          `QMessageBox.question(...)`（**模态，但期间照常派发事件**）再赋值
          `self._music_scan`，于是第二次点击进来时检查看到的是"还没有扫描"，
          两道检查一起放行 ⇒ 两个 `MusicScanThread` 各自起一个线程池。

        现在的判据：`_scan_pending`（点击→确认框→启动 这一整段都算忙）+ 线程在跑。
        """
        win = self.win
        if getattr(win, "_scan_pending", False):
            return True
        sc = getattr(win, "_music_scan", None)
        return bool(sc is not None and sc.isRunning())

    def _on_music_progress(self, done, total, path=""):
        win = self.win
        try:
            win.music_bar.setRange(0, max(1, int(total)))
            win.music_bar.setValue(int(done))
            win.music_bar.setFormat("曲库 %v/%m")
            win.music_bar.show()
            dlg = getattr(win, "music_dialog", None)
            if dlg is not None:
                dlg.progress.setRange(0, max(1, int(total)))
                dlg.progress.setValue(int(done))
        except Exception:                                      # noqa: BLE001
            pass

    def _on_music_scan_done(self, *_a):
        """扫描线程结束（正常或异常）⇒ 放开重入守卫并丢弃旧波形缓存。"""
        win = self.win
        win._scan_pending = False
        if getattr(win, "_closing", False):
            return
        try:
            win.music_bar.hide()
        except Exception:                                      # noqa: BLE001
            pass
        # The scan writes `.wj` files after a previous refresh may already have
        # cached False for these paths.  Clear it *before* the finished-refresh
        # callback rebuilds the table, otherwise waveforms stay blank until a
        # full restart (reported when scanning while the show is running).
        try:
            panel = getattr(win, "music_panel", None)
            if panel is not None:
                panel.invalidate_wave_cache()
        except Exception:                                      # noqa: BLE001
            pass

        dlg = getattr(win, "music_dialog", None)
        if dlg is not None:
            dlg.progress.hide()
            dlg.refresh()
            win._init_recognizer()
        summary = getattr(getattr(win, "_music_scan", None), "scan_summary", None)
        if summary is not None:
            QMessageBox.information(
                win, T("曲库扫描完成"),
                Tf("本次成功扫描 {} 首，其中 {} 首带有 Build Up 演出标记。", *summary))

    def scan_music(self, force=False):
        win = self.win
        if win._scan_busy():
            QMessageBox.information(win, T("扫描分析"), "已有扫描在进行中，请稍候。")
            return
        # ★ 守卫**必须在弹窗之前**置位（见 `_scan_busy` 的现场复盘）
        win._scan_pending = True
        try:
            if force:
                ret = QMessageBox.question(
                    win, T("全量重扫"),
                    "全量重扫将忽略已有结果，重新分析曲库里的全部歌曲（含指纹、节拍网格与段落）。\n"
                    "可能耗时较长，确定继续吗？",
                    QMessageBox.Yes | QMessageBox.Cancel)
                if ret != QMessageBox.Yes:
                    win._scan_pending = False
                    return
        except Exception:                                          # noqa: BLE001
            win._scan_pending = False
            raise
        win._music_scan = MusicScanThread(win, None, force)
        win.music_bar.setRange(0, 1)
        win.music_bar.setValue(0)
        win.music_bar.setFormat("曲库扫描…")
        win.music_bar.show()
        win._music_scan.progress.connect(win._on_music_progress)
        # Invalidate stale waveform negatives *before* the finished refresh
        # below; this handler was previously connected after it.
        win._music_scan.finished.connect(win._on_music_scan_done)
        dlg = getattr(win, "music_dialog", None)
        if dlg:
            dlg.progress.show()
            dlg.progress.setRange(0, 1)
            dlg.progress.setValue(0)
        # ★ 2026-10-29 用户要求：「扫到相同音乐（名字或指纹相似）时给个弹窗，
        #   对比选择是留着还是删掉一个」。
        #   放在扫描**结束之后**统一查一遍，而不是扫到哪首就弹哪首 ——
        #   扫描是并行的，逐首弹会连着炸出好几个窗口，而且那时别的歌还没入库、
        #   时长/指纹都还取不到。扫完再查一次既完整又不打扰。
        win._music_scan.finished.connect(
            lambda: not getattr(win, '_closing', False) and win.find_duplicate_music(auto=True))
        try:
            win._music_scan.start()
        except Exception:                                          # noqa: BLE001
            win._scan_pending = False
            raise

    def find_duplicate_music(self, auto=False):
        """查重：找出曲库里指向同一段音频的多份，弹窗让用户选留哪一份。

        :param auto: True = 扫描结束后自动跑（没找到就不打扰用户）

        ⚠ 「移除」只删曲库条目（见 `remove_music_many` 的说明），
          **不动磁盘文件** —— 误删音频不可逆，不该藏在一次点击里。
        """
        win = self.win
        t = getattr(win, "_dup_check", None)
        if t is not None and t.isRunning():
            return
        win._dup_auto = bool(auto)
        win._dup_check = DupCheckThread(win)
        win._dup_check.found.connect(win._show_duplicate_dialogs)
        win._dup_check.start()

    def _show_duplicate_dialogs(self, pairs):
        """把查重结果逐对弹出来让用户选（已移除的跳过）。"""
        win = self.win
        auto = bool(getattr(win, "_dup_auto", False))
        pairs = list(pairs or [])
        if not pairs:
            if not auto:
                QMessageBox.information(win, T("查重"), T("没有发现重复曲目。"))
            return
        meta = win.cfg["music_meta"] or {}
        lib = win.cfg["music_library"] or []
        removed = 0
        for pr in pairs:
            a, b = pr.get("a"), pr.get("b")
            # 前一对可能已经把其中一份移除了 ⇒ 后面的对失效，跳过
            if a not in lib or b not in lib:
                continue
            dlg = DuplicateDialog(win, pr, meta.get(a) or {}, meta.get(b) or {})
            dlg.exec()
            c = dlg.choice()
            if c == "a":
                win.remove_music(b)
                removed += 1
            elif c == "b":
                win.remove_music(a)
                removed += 1
        if removed:
            QMessageBox.information(
                win, T("查重"),
                T("已从曲库移除 {} 份重复条目（磁盘上的音频文件没有动）。").format(removed))

    def rescan_music(self, path):
        """重新分析扫描单首曲目（重建指纹 + 重算节拍网格 + 能量段落）。

        段落分析已移除（见 `_music_scan` 的说明），别再写「重算段落」。"""
        win = self.win
        if win._scan_busy():
            QMessageBox.information(win, T("重新分析"), "已有扫描在进行中，请稍候。")
            return
        win._scan_pending = True      # 同 `scan_music`：守卫先置位，再动任何东西
        try:
            win._music_scan = MusicScanThread(win, [path], True)
        except Exception:                                          # noqa: BLE001
            win._scan_pending = False
            raise
        dlg = getattr(win, "music_dialog", None)
        win.music_bar.setRange(0, 1)
        win.music_bar.setValue(0)
        win.music_bar.setFormat("曲库扫描…")
        win.music_bar.show()
        win._music_scan.progress.connect(win._on_music_progress)
        # Same ordering requirement as scan_music(): clear old waveform
        # negatives before the finished refresh rebuilds the table.
        win._music_scan.finished.connect(win._on_music_scan_done)
        if dlg:
            dlg.progress.show()
            dlg.progress.setRange(0, 1)
        try:
            win._music_scan.start()
        except Exception:                                          # noqa: BLE001
            win._scan_pending = False
            raise

    def show_music_info(self, path):
        """曲目信息（码表行 / 导入行仍走这个轻量弹窗）。

        ★ 2026-10-28：**本机曲目**改走「曲目信息与详情」合并页（见 panels 曲库右键），
          这里保留给"本机没有文件、打不开详情页"的行（码表派生行 / 导入包里的歌）。
          文本统一取 `music_detail.info_text()`，不再各写一份。
        """
        win = self.win
        try:
            from music_detail import info_text
            text = info_text(win.cfg, path)
        except Exception:                                        # noqa: BLE001
            text = path
        QMessageBox.information(win, T("曲目信息"), text)

    def show_clear_music_analysis(self):
        """清除全部已分析结果（指纹 / 节拍网格 / 自动段落），保留用户产物。"""
        win = self.win
        if getattr(win, "_music_scan", None) is not None and win._music_scan.isRunning():
            QMessageBox.information(win, T("清除分析数据"), "扫描正在进行中，请稍后再清除。")
            return
        box = QMessageBox(win)
        box.setWindowTitle( T("清除分析数据"))
        box.setText( T(CLEAR_ANALYSIS_TIP))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText( T("清除"))
        # ★ 2026-10-30 用户「大砍刀」：曲风没了 ⇒「保留手动设置过的曲风」复选框删除。
        if box.exec() != QMessageBox.Yes:
            return
        win.clear_music_analysis()
        dlg = getattr(win, "music_dialog", None)
        if dlg:
            dlg.refresh()

    def _analysis_keep_paths(self):
        """清除分析数据时必须**整条保留** `music_meta` 的本机路径（码表 / 导入包覆盖的曲目）。

        ★★★ 2026-10-30 04:42 第四次报障（「怎么码表还是被清了」）—— 上一次只修了一半：
          上一版保住了**指纹**（`_analysis_keep_fp_ids`），却照旧把 `music_meta` 精简成
          "只留 grid_manual / grid_flip"。而码表曲目的 **BPM / 节拍网格 / 自动段落**
          就存在 `music_meta[path]` 里 ⇒ 清完这 3 首在曲库里变"无网格、未分析"、
          码表对齐拿不到 BPM、分段表消失 ⇒ 用户看到的就是"码表又被清了"。
          实测（清除后）：`music_meta` 91 → 3 条，3 首码表曲目**全都没有记录**，
          而指纹其实一行没少（主库 4 首 = 码表 3 首 + 包内合成指纹 1 个）。

        来源与 `_analysis_keep_fp_ids` **同一份判据**，只是返回路径而不是 song_id：
          a) `cfg["cue"]["fp_same"]` 的**值**（`fp_id → 本机路径`，导入码表时用指纹
             内容重合率算好并落盘，不依赖 `music_meta` 现状 —— 最可靠）；
          b) `cue_index.covered_paths(require_file=False)` 的 key（四级判据实时反查；
             关掉"包文件必须存在"是因为外接盘没插不等于码表被删）。

        ⚠ 必须在动 `music_meta` **之前**调用：b 要用里面的 fp_id / file_md5 / 名 / 时长。
        """
        win = self.win
        out = set()
        try:
            _cue = win.cfg["cue"] or {}
        except Exception:                                        # noqa: BLE001
            _cue = {}
        try:
            _same = _cue.get("fp_same") or {}
            for _p in (_same.values() if isinstance(_same, dict) else []):
                if isinstance(_p, str) and _p:
                    out.add(_p)
        except Exception:                                        # noqa: BLE001
            pass
        try:
            import cue_index as _ci
            _cov = _ci.covered_paths(win.cfg, _ci.CueIndex().load_cfg(win.cfg),
                                     require_file=False) or {}
            for _p in _cov:
                if isinstance(_p, str) and _p:
                    out.add(_p)
        except Exception:                                        # noqa: BLE001
            pass
        return out

    def _analysis_keep_fp_ids(self, keep_paths=None):
        """清除分析数据时**必须保留**的指纹 `song_id`：码表内嵌曲 + 导入的曲库分析包。

        这两类都**不是**本机算法扫描的产物，而是用户导入的作品
        （用户 2026-10-30 两次强调「清除分析数据 不要清码表和曲库分析包的东西」）：
          · 码表：`cfg["cue"]["fp_songs"][fp_id]["song_id"]`（合成 id，`fp_song_id()`）
          · 导入包：`imported_meta.db` 里 `songs.song_id`
        本机曲库（`song_id = int(md5(路径)[:8], 16)`）**故意不在这里** ⇒ 会被清掉
        —— 那正是"清掉重新分析一遍"的本意。

        ⚠ 都是只读操作，异常只可能让"保护名单变小"（多清一点）；所以每一段都单独
          兜底，绝不因为读不到导入包就连码表也不保护。
        """
        win = self.win
        keep = set()
        if hasattr(win.cfg, "projects"):
            keep.update(win.cfg.projects.protected_ids())
        try:
            _fs = (win.cfg["cue"] or {}).get("fp_songs") or {}
        except Exception:                                        # noqa: BLE001
            _fs = {}
        for _rec in (_fs.values() if isinstance(_fs, dict) else []):
            try:
                keep.add(int(_rec.get("song_id")))
            except (AttributeError, TypeError, ValueError):
                continue
        # ③ 码表 / 导入包覆盖的**本机曲目**：它们的指纹是以本机 song_id 存的
        #   （不是 `fp_songs` 那个合成 id）⇒ 路径换算成 id 后并入白名单。
        #   判据只有一份，见 `_analysis_keep_paths()`。
        for _p in (keep_paths if keep_paths is not None
                   else win._analysis_keep_paths()):
            _sid = _local_song_id(_p, win.cfg["music_meta"].get(_p))
            if _sid is not None:
                keep.add(_sid)
        try:
            import imported_lib as _il
            from config import app_base_dir as _abd
            _p = _il.meta_db_path(_abd())
            if os.path.exists(_p):
                import sqlite3 as _sq
                _conn = _sq.connect("file:%s?mode=ro" % _p, uri=True)
                try:
                    for _r in _conn.execute("SELECT song_id FROM songs"):
                        try:
                            keep.add(int(_r[0]))
                        except (TypeError, ValueError):
                            continue
                finally:
                    _conn.close()
        except Exception:                                        # noqa: BLE001
            pass
        return keep

    def clear_music_analysis(self):
        """清除**算法分析结果**（指纹 / 节拍网格 / 自动段落），**保留用户产物**。

        ⚠⚠ 2026-10-30 现场事故（用户：「清除分析数据 怎么把码表也清了」）：
          旧实现直接 `self.cfg["music_meta"] = {}` —— 把 `music_meta[path]` 里的
          **用户手工标注也一起清空了**（实测 91 条全没，其中 1 条是手改的 BPM/锚点/段落）。
          这个字典混着两类东西：
            · 算法产物：`grid`（BPM/网格）、自动生成的 `sections`/`sections_raw`、
              `cover`、`fp_id`、`file_md5`、`duration` …
            · **用户产物**：`grid_manual`（手改 BPM / 拍锚点 / 段落）、
              `grid_flip`（八拍相位翻转）、`sections_auto is False`（手存过的段落）
          用户点"清除分析数据"只是想清掉算法算的，手工作品必须留着 ——
          与扫描时的口径一致（`MusicScanThread` 的 `old_user` 快照同样是"force 重扫也保留"）。
        """
        win = self.win
        # 计时：现场「点清除后卡死」（2026-10-30 02:06）就是这段慢到 3 分钟。
        # 现在 `purge_except` 改成重建表（实测 0.16 秒 / 146 万行），但**留着这行日志**：
        # 库规模是用户环境变量，下次变慢要能一眼看到是哪一步。
        _t_all = time.perf_counter()
        # ★★★ 白名单必须在**动 `music_meta` 之前**算：四级反查要用里面的
        #   `fp_id` / `file_md5` / 名 / 时长，先精简就一条都查不到 ——
        #   2026-10-30 04:27 第三次报障「还是把码表的清掉了」就是这个顺序错。
        keep_paths = win._analysis_keep_paths()
        keep = win._analysis_keep_fp_ids(keep_paths)
        meta = win.cfg["music_meta"] or {}
        new_meta = {}
        for p, m in meta.items():
            if not isinstance(m, dict):
                continue
            # ★★★ 2026-10-30 04:42 第四次报障的修法：码表 / 导入包**覆盖的曲目**，
            #   `music_meta` 整条保留 —— 它们的 BPM / 网格 / 段落是码表对齐要用的，
            #   只保指纹不保 meta，用户看到的就是"码表又被清了"（详见 `_analysis_keep_paths`）。
            if p in keep_paths:
                new_meta[p] = dict(m)
                continue
            k = {}
            for kk in ("grid_manual", "grid_flip", "build_up", "build_ups"):
                if kk in m:
                    k[kk] = m[kk]
            if m.get("sections_auto") is False and m.get("sections"):
                k["sections"] = m["sections"]
                k["sections_raw"] = m.get("sections_raw")
                k["sections_auto"] = False
            if k:
                new_meta[p] = k
        win.cfg["music_meta"] = new_meta
        win.cfg.save()

        # ★★ 2026-10-30 修（用户两次强调：「清除分析数据 不要清码表和曲库分析包的东西」）：
        #   旧实现 `os.remove(fingerprints.db)` 把这个库里**另外两家**的指纹一起删了：
        #     · 码表 `.ercue` 的内嵌曲（合成 song_id，`cue_fp_pack` 灌进来的）
        #     · 导入的曲库分析包 `.eravjlib`（id 记在 `imported_meta.db`）
        #   实测代价：导入包 50 首**本机没有音频文件、只能靠指纹识别** ⇒ 全部失联；
        #   而且 `_init_recognizer()` 在库文件不存在时直接 return ⇒ 连识别器都不建。
        #   现在保留库文件，只删本机曲库那些行（白名单已在函数开头算好，见 `keep`）。
        n_songs = n_rows = 0
        if win._fp_db is not None:
            try:
                import fp as _fpmod
                n_songs, n_rows = _fpmod.purge_except(win._fp_db.conn, keep)
            except Exception as _e:                              # noqa: BLE001
                print("[曲库] 清除本机指纹失败：%s: %s" % (type(_e).__name__, _e))
            try:
                win._fp_db.close()
            except Exception:                                    # noqa: BLE001
                pass
        win._song_meta_by_id = {}
        win._fp_db = None
        try:
            win.audio.set_recognizer(None)
        except Exception:                                        # noqa: BLE001
            pass
        print("[曲库] 清除分析数据：删本机指纹 %d 首 / %d 行；保留码表+导入包 %d 首"
              % (n_songs, n_rows, len(keep)))
        # 立刻重建识别器：保留的码表 / 导入包指纹要**当场还能用**，不必等重启。
        # （库文件还在 ⇒ `_init_recognizer` 会正常建库并接上白名单；它只在文件不存在时才 return。）
        try:
            win._init_recognizer()
        except Exception as _e:                                  # noqa: BLE001
            print("[曲库] 清除后重建识别器失败：%s: %s" % (type(_e).__name__, _e))
        _dt = time.perf_counter() - _t_all
        # 阈值 5 秒：重建表要"搬保留的行 + 重建两个索引"，259 万行的真实库实测 3.98 秒
        # （146 万行时 1.9 秒）⇒ 按库规模正常增长，不该报"偏慢"。超过 5 秒才值得看。
        print("[曲库] 清除分析数据完成：%.2f 秒%s"
              % (_dt, "  ⚠ 偏慢，检查库规模/磁盘" if _dt > 5.0 else ""))

    def remove_music(self, path):
        """从曲库移除单首（曲库面板的右键走批量版 `remove_music_many`）。"""
        win = self.win
        return win.remove_music_many([path])

    def remove_music_many(self, paths):
        """批量从曲库移除：**一次 save + 一次 refresh**（N 首别刷 N 次界面）。

        ★ 2026-11-16（用户「我已经全部删了怎么还有」）：
          原来只删 `music_library` / `music_meta`，**指纹故意留着**。结果：
            · 删掉 90 多首后，指纹库里还有 90 套；
            · 再导入同一个分析包时，判重把它们当「本机已有」⇒ 用户看到
              「我已经全部删了，怎么还有 20 首」；
            · 底部「已导入 N 首」也停在删除前的旧数字。
          现在移除曲目时**同步删掉这些 song_id 的指纹**（音频文件仍不动）：
            · 小批量逐 id 删，走 `idx_song` 索引，几十毫秒；
            · 一次删很多（>12 首）用 `purge_except` 按白名单重建，
              顺带清掉以前删歌留下的所有失效指纹（比逐首 DELETE 快一个量级）。
          识别器的 `allowed` 也当场重算，删掉的歌不会再被认出来。
        """
        win = self.win
        paths = [p for p in (paths or []) if p]
        if not paths:
            return 0
        lib = win.cfg["music_library"]
        sids = []
        n = 0
        for p in paths:
            rec = win.cfg["music_meta"].get(p)
            sid = 0
            if isinstance(rec, dict):
                try:
                    sid = int(rec.get("song_id") or 0)
                except (TypeError, ValueError):
                    sid = 0
            if not sid:
                sid = _local_song_id(p) or 0
            if sid:
                sids.append(int(sid))
            try:
                if p in lib:
                    lib.remove(p)
                    n += 1
            except Exception:                                    # noqa: BLE001
                pass
            win.cfg["music_meta"].pop(p, None)
        try:
            win.cfg.save()
        except Exception:                                        # noqa: BLE001
            pass
        if sids:
            self._schedule_drop_fingerprints(sids)
        dlg = getattr(win, "music_dialog", None)
        if dlg:
            dlg.refresh()
        return n

    def _drop_fingerprints(self, sids):
        """删除指定 `song_id` 的指纹；批量大时按当前白名单重建（顺带清历史残留）。

        返回 `(删除的歌曲数, 删除的指纹行数)`。绝不抛 —— 删歌不能因为指纹库
        被占用/损坏就失败（列表已经落盘，指纹下次还能清）。
        """
        win = self.win
        sids = sorted({int(x) for x in (sids or ()) if x})
        protected = set()
        if hasattr(win.cfg, "projects"):
            try:
                protected = win.cfg.projects.protected_ids()
            except Exception as exc:
                print("[projects] Shared fingerprint cleanup deferred:", exc)
                return (0, 0)
            sids = [sid for sid in sids if sid not in protected]
        if not sids:
            return (0, 0)
        try:
            from config import app_base_dir
            db_path = storage_join(app_base_dir(), "fingerprints.db")
            if not os.path.isfile(db_path):
                return (0, 0)
            db = getattr(win, "_fp_db", None)
            own = db is None
            if own:
                from fp import FingerprintDB
                db = FingerprintDB(db_path)
            try:
                # 大批量：重建表一次，顺手清掉以前删歌留下的所有失效指纹。
                # 小批量：逐 id 删，避免为了 1 首歌重写整个库。
                # ⚠ 没有 `_allowed_song_ids`（测试夹具 / 半初始化）时**绝不**按
                #   空白名单重建 —— 那会把整个指纹库清空。退回逐 id 删。
                _prov = getattr(win, "_allowed_song_ids", None)
                keep = None
                if len(sids) > 12 and callable(_prov):
                    keep = set(_prov()) | protected
                    if hasattr(db, "purge_except"):
                        ns, nr = db.purge_except(keep)
                    else:
                        import fp as _fpmod
                        ns, nr = _fpmod.purge_except(db.conn, keep)
                else:
                    if hasattr(db, "delete_songs"):
                        ns, nr = db.delete_songs(sids)
                    else:
                        ns = nr = 0
                        for sid in sids:
                            try:
                                cur = db.conn.execute(
                                    "DELETE FROM fingerprints WHERE song_id=?",
                                    (int(sid),))
                                rc = int(cur.rowcount or 0)
                            except Exception:                    # noqa: BLE001
                                continue
                            if rc:
                                ns += 1
                                nr += rc
                        db.conn.commit()
                    if callable(_prov):
                        keep = _prov()
                if keep is not None:
                    try:
                        db.set_allowed(keep)
                    except Exception:                            # noqa: BLE001
                        pass
                return (int(ns), int(nr))
            finally:
                if own:
                    try:
                        db.close()
                    except Exception:                            # noqa: BLE001
                        pass
        except Exception as e:                                   # noqa: BLE001
            print("[曲库] 删除指纹失败：%s" % e)
            return (0, 0)
