# -*- coding: utf-8 -*-
"""后台扫描与导入工作线程，以及曲库/素材库纯筛选辅助函数。

从 `ui_main.py` 拆出以降低主窗口文件体积；所有对外符号均在 `ui_main.py`
保留重导出，保证既有测试与调用方兼容。
"""
import ctypes
import os
import threading

from PySide6.QtCore import QThread, Signal

from app_paths import data_root, storage_join
from config import app_base_dir
import dups as D            # 曲库查重（纯函数，见 dups.py）
from song_identity import local_song_id
from tags_def import (
    DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER, DYNAMIC_TAGS,
    COVERAGE_FULL, COVERAGE_PART, COVERAGE_TAGS, COVERAGE_FULL_THRESHOLD,
)


MEDIA_FILTER = "媒体素材 (*.mp4 *.mov *.webm *.avi *.mkv *.gif *.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)"
MUSIC_EXTS = {".flac", ".mp3", ".m4a", ".wav", ".aiff", ".aif", ".aac", ".ogg", ".opus", ".wma"}
MUSIC_FILTER = "音频文件 (*.flac *.mp3 *.m4a *.wav *.aiff *.aif *.aac *.ogg *.opus *.wma);;All Files (*)"

# ★ 2026-11-18：关闭窗口时仍在跑的 QThread **不能随窗口销毁**（Qt 会 abort：
#   "QThread: Destroyed while thread is still running"）。停不下来的线程先摘掉
#   parent、放进这个模块级列表，等它自己 finished 再释放引用。
_ORPHAN_THREADS = []


def _orphan_thread(w):
    """把仍在运行的 QThread 从窗口父子树里摘出来并保活到 finished。"""
    try:
        if w is None or not w.isRunning():
            return
        try:
            w.setParent(None)
        except Exception:                                        # noqa: BLE001
            pass
        _ORPHAN_THREADS.append(w)
        try:
            w.finished.connect(lambda: _drop_orphan(w))
        except Exception:                                        # noqa: BLE001
            pass
    except Exception:                                            # noqa: BLE001
        pass


def _drop_orphan(w):
    try:
        if w in _ORPHAN_THREADS:
            _ORPHAN_THREADS.remove(w)
    except Exception:                                            # noqa: BLE001
        pass


def _local_song_id(path, metadata=None):
    return local_song_id(path, metadata)


def scan_music_folder(folder):
    """递归扫描文件夹，返回音频文件路径列表（音乐曲库用）"""
    out = []
    for root, _dirs, files in os.walk(folder):
        for f in files:
            if os.path.splitext(f)[1].lower() in MUSIC_EXTS:
                out.append(os.path.join(root, f))
    return out


def merge_scan_tags(existing_tags, manual_tags, disabled_tags, *,
                    motion, flicker, coverage):
    """**纯函数**：把「快速重扫」检测出的动态/频闪/铺满度结果合并进自动标签。

    从 `DynTagScanThread.run()` 里抽出来，便于单元测试（原实现与 cfg/线程/self 耦合，
    只能靠起整个 GUI 才能验证）。**无任何副作用**：

    - 绝不读取/写入 `cfg`、文件或 `self`；只按入参计算并返回**新的**列表。
    - 绝不返回、绝不修改 `manual_tags` / `disabled_tags`（这两个是"用户意志"，重扫碰不得）。
    - `existing_tags` 不被就地修改（内部先 `list(existing_tags)` 复制）。

    Args:
        existing_tags: 当前自动标签列表（`MediaItem.tags` 的快照）。
        manual_tags:   用户手动标签（仅用于"不复活"语义的说明，本函数**不读也不用**它，
                       保留参数是为了让调用点语义自明、并便于将来断言）。
        disabled_tags: 被用户取消的自动标签 —— 命中者**不复活**。
        motion:        三档动态词之一；`""`（打不开）⇒ **原样返回**，整个列表不动。
        flicker:       是否频闪（True 时补 `DYNAMIC_FLICKER`）。
        coverage:      铺满度 0~1；None ⇒ 保留原铺满度词不动。

    Returns:
        合并后的新标签列表。

    语义（与旧内联实现逐条等价）：
      1. `motion` 为空 → `return list(existing_tags)`（完全不变，含动态/铺满度/亮度词）。
      2. 先剔除旧动态词，按新 `motion`/`flicker` 补词（命中 `disabled_tags` 的跳过）。
      3. `coverage is not None` → 剔除旧铺满度词，`>= COVERAGE_FULL_THRESHOLD` 补「铺满」
         否则补「局部」（命中 `disabled_tags` 的跳过）；`coverage is None` → 原样保留。
      ⚠ 2026-10-30 用户「大砍刀」：亮度分档（暗基调/中亮度/亮基调）整条删除，
         `brightness` 参数与对应分支一并移除。
    """
    # (1) 打不开：motion=""，保持原标签完全不动（含已有的铺满度/亮度词）。
    if not motion:
        return list(existing_tags)

    dis = set(disabled_tags or [])
    tags = [t for t in existing_tags if t not in DYNAMIC_TAGS]

    # (2) 动态三档 + 频闪（被用户取消的不复活）
    if motion not in dis:
        tags.append(motion)
    if flicker and DYNAMIC_FLICKER not in dis:
        tags.append(DYNAMIC_FLICKER)

    # (3) 铺满度：只有真算出 coverage 才动标签；算不出则保留原铺满度词不动。
    if coverage is not None:
        tags = [t for t in tags if t not in COVERAGE_TAGS]
        word = COVERAGE_FULL if coverage >= COVERAGE_FULL_THRESHOLD else COVERAGE_PART
        if word not in dis:
            tags.append(word)

    return tags


def is_scanned(m):
    """该素材是否已完成扫描分析（不是"有没有标签"）。

    ★ 2026-11-25（用户：勾了排除的 logo 也要进代理检测/扫描，但不要打标）：
      excluded 只影响打标/匹配，不再影响"是否扫过"。excluded 视频扫完后
      `scanned=True` 但 `tags` 仍为空，必须靠这个字段区分，否则会被反复补扫。
    老配置没有 `scanned` 字段：有标签或有动态分即视为已扫过。
    """
    try:
        if str(getattr(m, "kind", "")) in ("image", "gif"):
            return True
        if bool(getattr(m, "scanned", False)):
            return True
        if getattr(m, "tags", None):
            return True
        if getattr(m, "score", None) is not None:
            return True
    except Exception:                                          # noqa: BLE001
        return False
    return False


def pick_unscanned(library):
    """挑出**从未扫描分析过**的视频路径（图片/GIF 永远不扫）。

    ★★ 2026-10-31（用户「素材库怎么不显示图片」「导入图片也没反应」）：
      `_populate_grid` 里 `scanned = bool(it.all_tags())`，未扫描的素材在**任何工作档**
      都不显示（用户 2026-10-30 要求「选择时就排除这些」）。而导入流程过去从不触发
      扫描 ⇒ 新素材永远看不见。这个函数就是"该补扫谁"的唯一判据（纯函数，便于测试）。

    条件（与 `DynTagScanThread.run()` 的增量挑选保持一致）：
      · kind == **video**（图片 / GIF 都不打标 —— 用户 2026-11-12：
        “gif 也是图片，不要打标”）
      · `scanned` 尚未完成（老配置回退看 tags/score）
      · **不再排除 excluded**：勾了排除的视频也要扫描/代理检测，只是不写标签
    """
    out = []
    for m in (library or {}).values():
        try:
            if m.kind != "video":
                continue
            if is_scanned(m):
                continue
            out.append(m.path)
        except Exception:                                          # noqa: BLE001
            continue
    return out


# ★★ 2026-12-01（用户「全量扫描打标，扫到后面越扫越慢，现在我五百九」）：素材扫描
#   的**并发预算**。实测（5800X / 16 逻辑核 / 4K H.264 素材）：
#     · 每路解码限 1 线程：4K 只有 13 fps；放到 **2 线程 21.6 fps（+66%）**，
#       4/8 线程不再变快 ⇒ 生产档位 2。
#     · 旧代码固定 4 路并发（`min(cpu-1, total)`），全程只吃到 4~5 个核
#       （用户截图里 CPU 49%），而后段 64 个素材是 7.7~8.3MP、781~1114 帧的 4K
#       长片 —— 只能一格一格排队，单条从 7 秒涨到 20~27 秒。
#   ⇒ 按「cpu-2（给 GUI/渲染/音频留 2 核）」算预算，拆成
#     `并发条目数 × 每路解码线程数`；演出中并发条目数维持旧档 2 路（现场稳定优先），
#     但每路解码也放到 2 线程：实测尾段 4K 6 条 2 路时 211.7s → 135.2s（**+57%**，
#     1080p +6%，总解码线程 4 个 ≈ 16 逻辑核的 25%，且线程优先级已降到 BELOW_NORMAL，
#     演出/渲染仍有 12 个逻辑核的余量）。旧档（2 路 / 1 线程）正是用户那次全量扫描
#     的真实档位，4K 只能 13 fps。
SCAN_DECODE_THREADS = 2          # 空闲时每路解码线程数（实测最优档）
SCAN_BUSY_WORKERS = 2            # 引擎在跑时的并发条目数（与旧行为一致）
SCAN_BUSY_DECODE_THREADS = 2     # 引擎在跑时每路解码线程（旧为 1；实测 4K +57%）
SCAN_MAX_WORKERS = 8             # 并发上限（再多会抢内存带宽，实测 8 → 12 不再变快）
SCAN_SAVE_BATCH = 20             # 每扫完这么多条落一次盘（不是每条都写）


def scan_save_due(done, batch=None):
    """扫描到批边界时该落一次盘（**纯函数**）：全量 614 项 ⇒ 30 次批保存 + 1 次收尾。"""
    b = max(1, int(SCAN_SAVE_BATCH if batch is None else batch))
    return done > 0 and done % b == 0


def scan_worker_plan(busy, cpu_count=None, total=None):
    """算素材扫描的 `(并发条目数, 每路解码线程数)`（**纯函数**，便于单测）。

    预算 = cpu - 2：本机 16 逻辑核 ⇒ 14 个核 / 2 线程 = 7 路（旧代码只有 4 路）。
    小机器（2~3 核）退化成 1 路 1 线程，不会比旧行为更激进。
    """
    cpu = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 4)))
    if busy:
        # 小机器（≤3 核）不要加到 4 个解码线程：退化成旧档 1 路 1 线程。
        if cpu >= 4:
            workers, threads = SCAN_BUSY_WORKERS, SCAN_BUSY_DECODE_THREADS
        else:
            workers, threads = 1, 1
    else:
        budget = max(1, cpu - 2)
        threads = SCAN_DECODE_THREADS if budget >= 4 else 1
        workers = max(1, min(SCAN_MAX_WORKERS, budget // threads))
    if total is not None:
        workers = max(1, min(workers, max(1, int(total))))
    return workers, int(threads)


def passes_lib_filter(it, dyn_idx):
    """素材库「动态」下拉的筛选判据（**纯函数**，便于测试）。

    `dyn_idx`：0 全部 / 1 低 / 2 中 / 3 高 / 4 频闪 / 5 已排除 / 6 未扫描

    语义（三次用户反馈后定稿）：
      · 0「全部」 = **库里所有素材**（含已排除、含未扫描）—— 用户 2026-10-31 连续问
        「其他图片去哪了」「我那些 dj 的 logo 去哪了」，查下来这 24 项（6 个 LOGO 循环
        视频 + 8 张图）是他自己标过「已排除」的，但平时找不回来。
        ⇒ 素材库是**管理界面**，必须能看到全部；「已排除」的会被 `_tint_role`
          整体变暗 + tooltip 注明"已排除自动匹配"，一眼能分辨。
        ⚠ 换池（`match_engine`）仍然排除它们 —— "选择时排除"落在那里，不是这里。
      · 1~4      = 只显示匹配该动态档的（没扫过的没有标签，自然不会出现在这里）
      · 5「已排除」/ 6「未扫描」= 专门用来批量处理的两类
      · **图片（image）永远算"已就绪"**：静态图不打标（用户 2026-10-31「图片不要打标」），
        若仍按标签判，它会被当成"未扫描"。
    """
    excluded = bool(getattr(it, "excluded", False))
    scanned = is_scanned(it)
    if dyn_idx == 5:
        return excluded
    if dyn_idx == 6:
        return not scanned
    if dyn_idx == 0:
        return True
    if excluded or not scanned:
        return False
    want = {1: DYNAMIC_LOW, 2: DYNAMIC_MID,
            3: DYNAMIC_HIGH, 4: DYNAMIC_FLICKER}.get(int(dyn_idx))
    return (want in it.all_tags()) if want else True


class DynTagScanThread(QThread):
    """素材**动态/铺满度**扫描（唯一的重扫线程）。

    ★★ 2026-10-30 用户「大砍刀」：CLIP 视觉打标（`TagScanThread`）、亮度分档、
      曲风识别全部删除，这个线程从"补动态标签的辅助线程"升级成**唯一的扫描入口**：
        · 动态三档 + 频闪  —— `tagger.analyze_dynamic`（顺序读全片帧差）
        · 铺满 / 局部      —— `tagger.coverage_score`（取一帧算边缘+分块）
        · 角色（前景/背景）—— `tagger.auto_roles`（alpha / 铺满度 / 高动态）
      绝不碰 `manual_tags` / `disabled_tags`（那是用户意志）。

    参数：
      paths: 只扫这些路径（右键"重扫这个素材"）；None = 全库**视频**
             （图片/GIF 一律不扫）
      force: True = 连已有标签/角色一起重算（全量重扫）；False = 增量（没标签的才扫）
    """
    progress = Signal(int, int)

    def __init__(self, main, paths=None, force=False):
        super().__init__(main)
        self.main = main
        self.paths = paths
        self.force = force
        # 每路解码线程数：run() 里按并发预算算好再提交任务（_scan_one 只读它）。
        self._decode_threads = 1
        # 上一轮进度刷新之后写完的素材路径（GUI 只刷这些行，别整表 600+ 行重画）。
        self._recent_paths = []
        self._recent_lock = threading.Lock()

    def take_recent_paths(self):
        """取走「上次进度刷新之后写完的素材路径」（GUI 线程调用；O(1)）。"""
        with self._recent_lock:
            paths = self._recent_paths
            self._recent_paths = []
        return paths

    def _scan_one(self, m):
        """单个视频的纯计算（工作线程执行，不碰 cfg/UI）。"""
        import cv2
        from tagger import Tagger
        from media_manager import _ascii_safe_path

        # 线程池工作线程也要各自降优先级（Windows 优先级是**按线程**的，只降扫描线程不够）：
        # 演出/渲染/音频保持正常优先级，扫描只吃剩下的空闲。
        try:
            MusicScanThread._lower_this_thread()
        except Exception:                                      # noqa: BLE001
            pass

        kind = "image" if m.kind in ("image", "gif") else "video"
        motion, flicker, _sc, cov = "", False, None, None
        metrics = {}
        has_alpha = bool(getattr(m, "_has_alpha", False))
        if not has_alpha and m.kind == "video":
            try:
                has_alpha = os.path.exists(m._thumb_path(".png"))
            except Exception:                                  # noqa: BLE001
                pass
        try:
            _play = m.playback_path() if hasattr(m, "playback_path") else m.path
            if kind == "video":
                # 动态和铺满度在同一次顺序解码里算，避免 70% 单帧刚好黑屏
                _motion, flicker, _diff, cov, metrics = Tagger.analyze_dynamic(
                    _play, kind, with_coverage=True, with_metrics=True,
                    decode_threads=self._decode_threads)
            else:
                motion, flicker, _diff = Tagger.analyze_dynamic(_play, kind)
                _sc = Tagger.dynamic_score(_diff, flicker)
                img = cv2.imread(_ascii_safe_path(_play), cv2.IMREAD_UNCHANGED)
                if img is not None:
                    if img.ndim == 3 and img.shape[2] == 4:
                        has_alpha = True
                        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
                    cov = Tagger.coverage_score(img)
        except Exception:                                      # noqa: BLE001
            pass
        return (kind, metrics, cov, has_alpha)

    def _apply_scan(self, m, res):
        """把工作线程的结果写回素材/配置；只在扫描线程调用。"""
        from tagger import auto_roles, Tagger
        try:
            kind, metrics, cov, has_alpha = res
        except Exception:                                      # noqa: BLE001
            kind, metrics, cov, has_alpha = ("video", {}, None, False)
        metrics = metrics or {}
        # ★ 2026-11-25（用户：勾了排除的 logo 也要扫描/转码，但不要打标）：
        #   excluded 只影响匹配/打标，不影响扫描完成状态。
        #   这里只记录 scanned + alpha，绝不写 tags/score/roles。
        if bool(getattr(m, "excluded", False)):
            try:
                m.scanned = True
                m._has_alpha = bool(has_alpha)
                m.tags = []
                m.score = None
                m.roles = {"fg": False, "bg": False}
                for _k in ("clip_tags", "clip_score", "clip_roles"):
                    try:
                        self.main.cfg[_k].pop(m.path, None)
                    except Exception:                      # noqa: BLE001
                        pass
                self.main.cfg["clip_scanned"][m.path] = True
                self.main.cfg.data.get("clip_unverified", {}).pop(m.path, None)
            except Exception:                              # noqa: BLE001
                pass
            return
        # 先定角色，再按角色选动态算法（前景 p95 / 背景整帧）
        role = auto_roles(kind, has_alpha, coverage=cov)
        _rk = "fg" if role.get("fg") else "bg"
        _diff = metrics.get("diff", -1.0)
        _flick = bool(metrics.get("flicker", False))
        motion = Tagger.motion_from_metrics(metrics, _rk)
        _sc = Tagger.score_for_role(_diff, _flick, _rk)
        # 档位与动态分保持一致：黑底闪光/光束素材的整帧帧差低，但档位已按局部指标升高
        try:
            if motion == DYNAMIC_HIGH:
                _sc = max(float(_sc or 0.0), 0.72)
            elif motion == DYNAMIC_MID:
                _sc = max(float(_sc or 0.0), 0.40)
        except Exception:                                      # noqa: BLE001
            pass
        # 全量替换：先清掉旧标签/旧分/旧角色，不做 merge
        m.tags = []
        m.manual_tags = []
        m.disabled_tags = []
        m.score = None
        for _k in ("clip_tags", "clip_score", "clip_tags_disabled"):
            try:
                self.main.cfg[_k].pop(m.path, None)
            except Exception:                                  # noqa: BLE001
                pass
        try:
            self.main.cfg.data.get("clip_tags_manual", {}).pop(m.path, None)
        except Exception:                                      # noqa: BLE001
            pass
        tags = []
        if kind == "video":
            if motion:
                tags.append(motion)
            if _flick:
                tags.append(DYNAMIC_FLICKER)
            if cov is not None and not has_alpha:
                tags.append(COVERAGE_FULL if cov >= COVERAGE_FULL_THRESHOLD
                            else COVERAGE_PART)
        m.tags = tags
        if tags:
            self.main.cfg["clip_tags"][m.path] = tags
        if _sc is not None:
            m.score = float(_sc)
            self.main.cfg["clip_score"][m.path] = float(_sc)
        m.roles = role
        self.main.cfg["clip_roles"][m.path] = dict(m.roles)
        # ★ 2026-11-25：扫描完成状态独立于标签（excluded 走上面的早返回分支）
        m.scanned = True
        self.main.cfg["clip_scanned"][m.path] = True
        self.main.cfg.data.get("clip_unverified", {}).pop(m.path, None)

    def run(self):
        """扫描线程：按 `scan_worker_plan()` 算出的并发跑检测（演出中限 2 路），结果统一回写。"""
        from concurrent.futures import ThreadPoolExecutor, as_completed

        # ★ 2026-11-25：excluded 视频也参与扫描（但不打标）；图片/GIF 仍然不扫。
        all_items = [m for m in self.main.library.values() if m.kind == "video"]
        if self.paths:
            want = set(self.paths)
            items = [m for m in all_items if m.path in want]
        elif self.force:
            # 全量扫描：所有视频（含已排除，但不打标）
            items = list(all_items)
        else:
            # 扫描打标：补未扫描的视频；excluded 扫描但不打标
            items = [m for m in all_items if not is_scanned(m)]
        total = len(items)
        try:
            _cpu = max(1, int(os.cpu_count() or 4))
        except Exception:                                      # noqa: BLE001
            _cpu = 4
        _busy = bool(getattr(getattr(self.main, "engine", None), "running", False))
        # ★ 2026-12-01：并发与每路解码线程数按核数算（旧实现固定 4 路 / 每路 1 线程，
        #   16 核机器全程只吃 4~5 个核，后段 4K 长片排队 ⇒ 用户看到"越扫越慢"）。
        workers, self._decode_threads = scan_worker_plan(_busy, _cpu, total)
        # 扫描线程（及其 ThreadPoolExecutor 创建的工作线程）降到「低于正常」优先级：
        # 演出/渲染是正常优先级，扫描只吃剩下的空闲（与曲库扫描同一套保护）。
        try:
            MusicScanThread._lower_this_thread()
        except Exception:                                      # noqa: BLE001
            pass
        ex = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tagscan")
        futs = {ex.submit(self._scan_one, m): m for m in items}
        done = 0
        try:
            for fut in as_completed(futs):
                if self.isInterruptionRequested():
                    for f in futs:
                        f.cancel()
                    break
                m = futs.get(fut)
                try:
                    res = fut.result()
                except Exception:                              # noqa: BLE001
                    res = ("video", "", False, None, None, False)
                if m is not None:
                    self._apply_scan(m, res)
                    with self._recent_lock:
                        self._recent_paths.append(m.path)
                done += 1
                self.progress.emit(done, total)
                if scan_save_due(done):
                    # ★ 2026-12-01：改 `request_save()` —— 每次真写 ~460KB×4 文件
                    #   （StateStore 回读校验 + 删旧世代），旧实现是在扫描线程里同步等，
                    #   而且会和 GUI 线程的保存抢 `_save_lock`（历史上造成主线程停顿）。
                    #   它只标脏 + 0.45s 后由定时线程落盘：本批 20 项照样存，扫描不等 I/O。
                    try:
                        self.main.cfg.request_save()
                    except Exception:                          # noqa: BLE001
                        pass
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        self.main.cfg["dyn_tag_ver"] = 9
        try:
            self.main.cfg.save()
        except Exception:                                      # noqa: BLE001
            pass


class ErlibImportThread(QThread):
    """导入 erlib 分析包（`.eravjlib`）—— **后台跑**，大包几万条指纹别卡界面。

    ⚠ 导入是"并进本机"（幂等：同一首重导会覆盖），不碰本机自己扫的曲库。
    ⚠ 指纹直接写进主库 `fingerprints.db` ⇒ **识别链路一行都不用改**；
      但必须由 `erlib.transfer._import_fingerprints` 负责对齐 `user_version`，
      否则主程序下次打开会把整张表当成"旧版本"清空（已加测试守这一条）。
    """
    progress = Signal(int, int, str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, pkg, parent=None, skip_sids=None):
        super().__init__(parent)
        self.pkg = pkg
        # ★★ 2026-10-31（用户「导入重复的歌也没提醒」）：本机已有的那些 song_id。
        #   由 `erlib.dupdetect` 在**界面线程**判出来（判据要读 cfg，且要弹窗问用户），
        #   这里只负责"照着跳过"，不重复做判定（判据写两遍必然漂移）。
        self.skip_sids = set(int(x) for x in (skip_sids or ()))

    def run(self):
        try:
            from config import app_base_dir
            from erlib.transfer import import_into

            def _p(a, b, s):
                self.progress.emit(a, b, s)
            st = import_into(self.pkg, app_base_dir(), on_progress=_p,
                             skip_sids=self.skip_sids)
            self.finished_ok.emit(st)
        except Exception as e:                                   # noqa: BLE001
            self.failed.emit("%s: %s" % (type(e).__name__, e))


class MusicScanThread(QThread):
    """后台音乐分析：逐首建指纹 + 算节拍网格 + 能量段落，progress 增量更新"""

    progress = Signal(int, int, str)   # done, total, path

    def __init__(self, main, paths, force=False):
        super().__init__(main)
        self.main = main
        self.paths = paths
        self.force = force

    @staticmethod
    # ---------------------------------------------------------------- 并行扫描
    @staticmethod
    def _lower_this_thread():
        """把**当前线程**的优先级降到「低于正常」（Windows）。

        这是「扫描改成并行、但不影响演出」的关键：演出/渲染线程是**正常**优先级，
        Windows 调度器会优先满足它们 —— 扫描即使满负荷，也只是"吃剩下的空闲"。
        非 Windows 或调用失败都不影响功能（只是少了这层保护）。
        """
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.GetCurrentThread.restype = ctypes.c_void_p   # 伪句柄 -1，必须包成 c_void_p
            k32.SetThreadPriority(ctypes.c_void_p(k32.GetCurrentThread()), -1)  # BELOW_NORMAL
        except Exception:
            pass

    def _worker_count(self):
        """扫描并发数：**演出中 2**、**空闲 min(8, max(3, 核数//2))**（16 逻辑核 → 8）。

        可用 `AUTO_VJ_SCAN_THREADS` 环境变量覆盖（实测/调试用）。

        ★★ 2026-10-30（用户「扫描没有曲风为什么还是这么慢」）：原来 `min(6, 核数//3)`
          （16 核 → 5）。实测同一批 10 首（`tools/_bench_scan.py`）：
            5 线程 3.48 秒/首 → 8 线程 **2.97 秒/首**（-15%）→ 12 线程 3.06（回退）。
          为什么不是越多越好：每首要解码 300 秒音频、算两次 STFT、跑一次 ONNX，
          全是**内存带宽**密集型，线程超过物理核（这台 8 物理 / 16 逻辑）后互相抢带宽
          反而变慢。`核数//2` 正好落在物理核数上。
        ⚠ 演出中仍然是 2（现场稳定性优先，绝不能因为扫描抢 CPU 让画面/音频抖）。
        """
        env = os.environ.get("AUTO_VJ_SCAN_THREADS")
        if env:
            try:
                return max(1, min(16, int(env)))
            except Exception:
                pass
        try:
            n = os.cpu_count() or 4
        except Exception:
            n = 4
        try:
            busy = bool(self.main.engine.running)
        except Exception:
            busy = False
        return 2 if busy else max(3, min(8, n // 2))

    def run(self):
        import hashlib
        import os as _os
        import threading as _th
        import time as _tm
        from concurrent.futures import ThreadPoolExecutor
        import numpy as np
        import soundfile as sf
        from fp import FingerprintDB
        import fp as fpvj          # 指纹算法本体（签名/文件 md5 也在里面）
        from config import app_base_dir

        db = FingerprintDB(storage_join(app_base_dir(), "fingerprints.db"))
        try:
            db.begin_scan()       # 批量写入模式（synchronous=OFF + 攒批 commit，收尾 end_scan 恢复）
        except Exception:
            pass
        meta = self.main.cfg["music_meta"]
        items = list(self.paths) if self.paths else list(self.main.cfg["music_library"])

        n_workers = self._worker_count()
        db_lock = _th.Lock()          # SQLite 同一连接不能多线程并发写，保护写库即可
        self._lower_this_thread()

        def _log(msg):
            try:
                lp = storage_join(str(data_root()), "scan_time.log")
                _os.makedirs(_os.path.dirname(lp), exist_ok=True)
                with open(lp, "a", encoding="utf-8") as fh:
                    fh.write("[%s] %s\n" % (_tm.strftime("%Y-%m-%d %H:%M:%S"), msg))
            except Exception:
                pass

        # ★ 节拍网格：**建库时离线算一次**（BPM / 锚点 / 八拍乐句相位），演出中只查表。
        #   数据源优先 VirtualDJ 库（用户装过就白捡 BPM+锚点，且能省掉单首最贵的 BPM 扫描）。
        try:
            import beatgrid as _bg
            vdj_idx = _bg.load_vdj()
            _log("节拍网格：VDJ 库 %d 首（已分析 %d 首）"
                 % (len(vdj_idx), getattr(vdj_idx, "analyzed", 0)))
        except Exception as _e:                                         # noqa: BLE001
            _bg, vdj_idx = None, None
            _log("节拍网格：VDJ 库不可用（%s），将全部自算" % _e)

        # ★ 增量扫描也要能补网格（阻塞项 F-a，旧实现 `todo=[p for p in items if force or
        #   p not in meta]` 让**存量歌永远不重算** ⇒ 老曲库永远拿不到网格）。现在把待办拆成两类：
        #     · todo（= todo_full）：需要**完整分析**（解码 + 指纹 + 曲风）
        #     · todo_grid：已有元数据、只缺网格 / grid_ver 过期 ⇒ **只算网格**，
        #       跳过指纹 / 联网 / 本地 AI（用户点一次「扫描分析」即可把全库缺失网格补齐，
        #       ~0.5s/首量级，不重跑指纹/联网）。
        _GRID_VER = getattr(_bg, "GRID_VER", 1) if _bg is not None else 1

        def _need_grid(p):
            m = meta.get(p)
            if not isinstance(m, dict):
                return False
            g = m.get("grid")
            return not (isinstance(g, dict) and g.get("beat_len")
                        and g.get("grid_ver") == _GRID_VER)

        todo = [p for p in items if self.force or p not in meta]
        todo_grid = [p for p in items
                     if not (self.force or p not in meta) and _need_grid(p)]
        # ★ 第三类待办：**已有元数据、但缺认歌字段**（存量曲库）。
        #   为什么必须有：引擎侧拼"认歌查询参数"的那一步（`engine._cue_track_query`）里
        #   ① 级（指纹认歌）读 `meta["fp_id"]`、⓪ 级（同一文件确定判据）读 `meta["file_md5"]`，
        #   而本轮之前扫过的歌**一个都没有**这两个字段 ⇒ 码表认歌的 ⓪/① 两级**永不命中**，
        #   只剩最容易误判的"标题+艺人 / 文件名"在撑。用户不重扫就永远拿不到。
        #   这类只做「解码 → 指纹 → 签名 → 写 fp_id」与「读文件字节算 md5 → 写 file_md5」，
        #   **不重跑**联网曲风 / 本地 AI / 封面 / 节拍网格（已有就保留）。
        #   ⚠ 判据在 `fp.meta_needs_fp()`（零 Qt，可无头单测）：缺任一个都算待办。
        #   ⚠⚠ **不要改成"启动即自动补"**：这个补算是几十分钟级别的 CPU/磁盘活
        #      （65 首 ≈ 30s，上千首 ≈ 十几分钟），必须由用户在「扫描分析」里**显式触发**。
        #      启动时抢 CPU/IO 会直接影响演出渲染与音频回调（本项目铁律：现场稳定性优先）。
        def _need_fp(p):
            return fpvj.meta_needs_fp(meta.get(p))

        todo_fp = [p for p in items
                   if not (self.force or p not in meta) and _need_fp(p)]
        total = len(todo) + len(todo_grid) + len(todo_fp)
        if todo_grid:
            _log("网格增量补算：%d 首缺网格（已有元数据）只补网格，不重跑指纹/联网" % len(todo_grid))
        if todo_fp:
            _log("认歌字段增量补算：%d 首缺 fp_id / file_md5（已有元数据）只补这两项，"
                 "不重跑曲风/封面/网格" % len(todo_fp))

        # 老曲库已算好的 `fp_id` / `file_md5` 快照（**主线程先取好**，worker 里不再并发读
        # `cfg["music_meta"]`）。⚠ `force`（全量重扫）时**一律不信旧值**：用户重扫常常
        # 正是因为文件被重新编码/替换过，沿用旧 md5/签名会让 ⓪/① 级拿旧判据去认新文件。
        old_fp, old_md5 = {}, {}
        if not self.force:
            for _p in items:
                try:
                    _fp_v, _md5_v = fpvj.meta_fp_fields(meta.get(_p))
                except Exception:                                    # noqa: BLE001
                    _fp_v, _md5_v = "", ""
                if _fp_v:
                    old_fp[_p] = _fp_v
                if _md5_v:
                    old_md5[_p] = _md5_v
        # ★ 手工标注（grid_manual）、八拍相位翻转（grid_flip）**和手动保存的段落**
        #   都是用户产物：重扫只重建网格/自动分段，绝不能丢。force 重扫也保留。
        #   ⚠ 手动段落（`sections_auto is False`）**不一定伴随 grid_manual**
        #     （用户可能只改了段落、没碰 BPM）⇒ 判定必须单独包含它。
        old_user = {}
        for _p in items:
            _m = meta.get(_p)
            if not isinstance(_m, dict):
                continue
            if (_m.get("grid_manual") or _m.get("grid_flip") or _m.get("build_up") or _m.get("build_ups")
                    or _m.get("sections_auto") is False):
                old_user[_p] = {
                    "grid_manual": _m.get("grid_manual"),
                    "grid_flip": _m.get("grid_flip"),
                    "build_up": _m.get("build_up"),
                    "build_ups": _m.get("build_ups"),
                    "sections_auto": _m.get("sections_auto"),
                    "sections": _m.get("sections"),
                    "sections_raw": _m.get("sections_raw"),
                }

        def _grid_one(p):
            """只算网格（已有元数据、缺网格）：解码一次 → 网格（含相位反推）。

            ★ 2026-11-18：与 ERLIB 扫描统一走 `scan_core`（`use_vdj=False` +
              八拍相位反推），不再读 200s 截断信号 —— 截断会让长曲 anchor 与
              ERLIB 不一致。"""
            try:
                import scan_core as _scan
                sig, sr, dur = _scan.decode_audio(p)
                if _bg is None:
                    return p, None
                _oldm = meta.get(p) or {}
                return p, _scan.analyze_signal(
                    sig, sr, dur, path=p,
                    grid_manual=(_oldm.get("grid_manual")
                                 if isinstance(_oldm.get("grid_manual"), dict)
                                 else None))
            except Exception:
                return p, None

        def _one(p):
            """单首：解码 → 指纹入库（+ 指纹签名） → 曲风（本地）。返回 (path, r, 三段耗时)。

            本函数在 worker 线程里跑，**任何异常都自己吞掉**（返回 r=None），
            免得一个坏文件把整轮扫描打断。
            """
            try:
                t0 = _tm.perf_counter()
                data, sr = sf.read(p, dtype="float32", always_2d=True)
                # ★ 2026-11-06：与 ERLIB 扫描统一 —— 网格算法必须拿到**真实时长**
                # ⚠ 与 `erlib.scanner.decode()` 逐字一致：dur 取自 sf.info().duration，
                #   不用 len(data)/sr（mp3 的编码器延迟会让两者差几毫秒 → anchor 偏移）
                dur_full = float(sf.info(p).duration)
                sig = np.mean(data, axis=1).astype(np.float32, copy=False)
                t1 = _tm.perf_counter()
                song_id = local_song_id(p, meta.get(p))
                # ★ 指纹签名 `fp2-<16hex>`（= 码表 `identity.fp_id`，认歌 **① 级**用它）。
                #   ⚠ 全曲 STFT 是纯 CPU 活，**必须放在 db_lock 外面**：放里面会让 6 个
                #     worker 全部串行等锁，扫描退化成单线程（65 首要等几分钟）。
                #   ⚠ 签名算不出来**不能丢整首**：指纹入库是主功能、签名是附加 ⇒
                #     失败就 `fp_sig=""`，元数据照写（下次扫描会再补，见阶段 1d）。
                #   ⚠ 已有 `fp_id` 的老歌（force 重扫）直接复用，不重算 sha1。
                hashes = None
                try:
                    hashes = fpvj.fingerprint_audio(sig, sr)
                except Exception:                                    # noqa: BLE001
                    hashes = None          # add_song 会自己算一次；仍失败则整首丢（同改动前）
                fp_sig = str(old_fp.get(p) or "")
                if hashes is not None and not fp_sig:
                    try:
                        fp_sig = fpvj.signature_from_hashes(hashes)
                    except Exception:                                # noqa: BLE001
                        fp_sig = ""
                with db_lock:
                    # ★ 批量写入：攒 6 首落一次盘 —— INSERT 本身躲不掉，但能省掉"每首一次 fsync"
                    #   （HDD 上单次 fsync 要等盘片 10~50ms，这钱白花）。
                    # ★ 传 `hashes=` 复用刚算好的指纹，避免第二次全曲 STFT。
                    db.add_song(song_id, sig, sr, commit=False, hashes=hashes)
                    if db.pending() >= 6:
                        db.commit_batch()
                t2 = _tm.perf_counter()
                # ★ 2026-10-30 用户「大砍刀」：曲风识别（本地 AI + discogs 在线查询）整块删除。
                #   扫描现在只做：指纹入库 / 文件 md5 / 节拍网格 / 能量分段。
                _old = meta.get(p) or {}
                # ★ 2026-11-18：以旧记录为底再覆盖本轮算出的字段 —— 重扫失败
                #   （解码/段落/封面任一步异常）时不会把旧 grid/sections/cover
                #   整条抹掉；成功时 `r.update(...)` 会逐键覆盖。
                r = dict(_old) if isinstance(_old, dict) else {}
                r["song_id"] = song_id
                # ★ 指纹签名（码表认歌 ① 级）。空串 = 这次没算出来（下次扫描会重试），
                #   **绝不**退化成写 `song_id`（那是「路径」哈希，与文件内容无关 ⇒ 静默永不命中）。
                r["fp_id"] = fp_sig
                # ★ 文件字节 md5（码表认歌 ⓪ 级）：「同一个文件是确定判据」，与 ① 级**互补**
                #   —— ① 抗改名/换容器（同一段音频重编码仍命中），⓪ 抗"指纹算不出来 /
                #   指纹算法版本变了"。成本实测 0.079s/首（534 MB/s，38~51MB 的 flac）。
                #   ⚠ 老歌已有就直接搬（`old_md5` 快照），重复扫描不重复读盘。
                fmd5 = str(old_md5.get(p) or "")
                if not fmd5:
                    try:
                        fmd5 = fpvj.file_md5(p)
                    except Exception:                                # noqa: BLE001
                        fmd5 = ""
                r["file_md5"] = fmd5
                # ★ 节拍网格 + 段落：**统一走 `scan_core`**（与 ERLIB 曲库分析逐字同口径）。
                #   2026-11-18（用户「两个软件的段落和能量必须完全一致」）：
                #   网格（use_vdj=False + 八拍相位反推）、三种分段模式
                #   （structure / timbre / energy）、折锚点 phrase −4、raw 复用规则，
                #   全部收敛到 `scan_core.analyze_signal()` —— 这里不再复制算法。
                if _bg is not None:
                    try:
                        import scan_core as _scan
                        _oldm = meta.get(p) or {}
                        _an = _scan.analyze_signal(
                            sig, sr, dur_full, path=p,
                            grid_manual=(_oldm.get("grid_manual")
                                         if isinstance(_oldm.get("grid_manual"), dict)
                                         else None))
                        if _an:
                            r.update(_an)
                    except Exception:
                        pass
                # ★ 2026-10-30（用户「时长后面再加个波形图」）：扫描时顺手把**波形包络**
                #   写进 `.wj` 缓存 —— 这时 `sig` 已经在内存里，只多花 ~30ms/首；
                #   不然曲库一打开要 90 首挨个解码（~45 秒）才画得出波形。
                try:
                    import waveform as _wfm
                    if not _wfm.waveform_load(p):
                        _wf1 = _wfm.waveform_from_signal(sig, sr)
                        if _wf1:
                            _wfm.waveform_save(p, _wf1)
                except Exception:
                    pass
                # ★ 歌曲封面（列表左侧那张图）：**在建库时离线取一次**入库。
                #   演出中列表只读缓存路径，绝不为了封面去开容器/解码（实测 12~18ms/首）。
                #   ⚠ 单独 try：取不到封面（无内嵌也无同目录图）不能影响曲风/网格入库。
                try:
                    import music_cover as _mcover
                    _cv = _mcover.extract(p)
                    if _cv:
                        r["cover"] = _cv
                except Exception:
                    pass
                # ★ 保留用户手工产物（重扫只重建 grid，不动 grid_manual / grid_flip）。
                _ou = old_user.get(p)
                if _ou:
                    if _ou.get("grid_manual"):
                        r["grid_manual"] = _ou["grid_manual"]
                    if _ou.get("grid_flip"):
                        r["grid_flip"] = _ou["grid_flip"]
                    for field in ("build_up", "build_ups"):
                        if _ou.get(field) is not None:
                            r[field] = _ou[field]
                    # ★ 手改过的段落一律保留（`sections_auto is False` 就是手动保存过的）
                    if _ou.get("sections_auto") is False and _ou.get("sections"):
                        r["sections"] = _ou["sections"]
                        r["sections_raw"] = _ou.get("sections_raw")
                        r["sections_auto"] = False
                # ★ 2026-10-30：t3（曲风解析）删除后，第三段改成「元数据（md5/网格/分段）」
                return p, r, (t1 - t0), (t2 - t1), (_tm.perf_counter() - t2)
            except Exception:
                return p, None, 0.0, 0.0, 0.0

        # ---- 阶段 1：**并行**做本地部分（解码 + 指纹 + 节拍网格 + 能量段落）----
        # ★ 2026-10-30 用户「大砍刀」：曲风查询（本地 AI + discogs）整条删除，扫描不再联网。
        _log("开始扫描：%d 首，%d 线程并行（本地阶段）%s"
             % (total, n_workers, "；演出中→限 2 线程" if n_workers <= 2 else ""))
        done, ok_n = 0, 0
        acc = [0.0, 0.0, 0.0]
        t_all = _tm.perf_counter()
        try:
            with ThreadPoolExecutor(max_workers=n_workers) as ex:
                for p, r, dt_dec, dt_fp, dt_meta in ex.map(_one, todo):
                    if r is not None:
                        ok_n += 1
                        try:
                            self.main.cfg["music_meta"][p] = r
                        except Exception:
                            pass
                    done += 1
                    self.progress.emit(done, total, p)
                    acc[0] += dt_dec; acc[1] += dt_fp; acc[2] += dt_meta
                    if done % 10 == 0:
                        try:
                            self.main.cfg.save()
                        except Exception:
                            pass
                        tot10 = sum(acc)
                        _log("阶段1 %d/%d：平均 解码 %.2fs + 指纹 %.2fs + 元数据 %.2fs "
                             "= %.2fs/首（%.1f 首/秒，%d 线程）"
                             % (done, total, acc[0] / 10.0, acc[1] / 10.0, acc[2] / 10.0,
                                tot10 / 10.0, 10.0 / max(1e-6, tot10), n_workers))
                        acc[0] = acc[1] = acc[2] = 0.0
        except Exception as e:                                          # noqa: BLE001
            _log("阶段1 异常终止：%s" % e)
        try:
            self.main.cfg.save()
        except Exception:
            pass
        try:
            db.commit_batch()     # 落盘最后一批挂起的写入
        except Exception:
            pass
        el = _tm.perf_counter() - t_all
        _log("阶段1（并行本地）完成：成功 %d/%d 首，用时 %.1f 秒（%.2f 秒/首）"
             % (ok_n, done, el, el / max(1, done)))

        # ---- 阶段 1b：**只补网格**（存量歌缺网格 / grid_ver 过期）----
        # 已有元数据的歌：跳过指纹 / 联网 / 本地 AI，只解码一次算网格并入原记录（保留其它字段）。
        if todo_grid:
            tg0 = _tm.perf_counter()
            okg = 0
            try:
                with ThreadPoolExecutor(max_workers=n_workers) as ex:
                    for p, g in ex.map(_grid_one, todo_grid):
                        if g:
                            rec = dict(meta.get(p) or {})
                            rec.update(g)
                            # 手动段落优先：只补网格/自动段落时不覆盖用户表
                            _ou = old_user.get(p) or {}
                            if (_ou.get("sections_auto") is False
                                    and _ou.get("sections")):
                                rec["sections"] = _ou["sections"]
                                rec["sections_raw"] = _ou.get("sections_raw")
                                rec["sections_auto"] = False
                            meta[p] = rec
                            okg += 1
                        done += 1
                        self.progress.emit(done, total, p)
                        if done % 20 == 0:
                            try:
                                self.main.cfg.save()
                            except Exception:
                                pass
            except Exception as e:                                       # noqa: BLE001
                _log("阶段1b（补网格）异常终止：%s" % e)
            try:
                self.main.cfg.save()
            except Exception:
                pass
            _log("阶段1b（补网格）完成：%d 首只补网格，成功 %d 首，用时 %.1f 秒"
                 % (len(todo_grid), okg, _tm.perf_counter() - tg0))

        # ---- 阶段 1c：**补封面**（存量歌还没有封面路径的）----
        # 为什么要单独一遍：本轮之前扫过的歌，meta 里没有 "cover" 键；
        # 用户点一次「扫描分析」就能把全库封面补齐（~15ms/首，几百首也就几秒）。
        try:
            import music_cover as _mcover
            todo_cover = [p for p in items
                          if isinstance(meta.get(p), dict) and not meta[p].get("cover")]
        except Exception:                                            # noqa: BLE001
            _mcover, todo_cover = None, []
        if todo_cover and _mcover is not None:
            tc0 = _tm.perf_counter()
            okc = 0

            def _cover_one(p):
                try:
                    if not _os.path.isfile(p):
                        return p, None
                    return p, _mcover.extract(p)
                except Exception:                                    # noqa: BLE001
                    return p, None

            try:
                with ThreadPoolExecutor(max_workers=n_workers) as ex:
                    for p, cv in ex.map(_cover_one, todo_cover):
                        if cv:
                            rec = dict(meta.get(p) or {})
                            rec["cover"] = cv
                            meta[p] = rec
                            okc += 1
            except Exception as e:                                   # noqa: BLE001
                _log("阶段1c（补封面）异常终止：%s" % e)
            try:
                self.main.cfg.save()
            except Exception:
                pass
            _log("阶段1c（补封面）完成：%d 首待补，成功 %d 首，用时 %.1f 秒"
                 % (len(todo_cover), okc, _tm.perf_counter() - tc0))

        # ---- 阶段 1d：**补认歌字段** `fp_id` / `file_md5`（存量曲库）----
        # 只做「解码 → 指纹 → 签名 → 写 `fp_id`」与「读文件字节算 md5 → 写 `file_md5`」
        # （顺带把缺的指纹行补进库），**不重跑**联网曲风 / 本地 AI / 封面 / 节拍网格。
        # ⚠ 缺哪个补哪个：有 fp_id 只缺 file_md5 时**不重跑 STFT**（省 1.35s/首）。
        if todo_fp:
            tf0 = _tm.perf_counter()
            okf = 0

            def _fp_one(p):
                """补齐一首歌的认歌字段；返回 `(path, fp_id, file_md5)`。

                只算**缺的那个**（老快照里有的直接搬）：
                  · 缺 `file_md5` ⇒ `fpvj.file_md5(p)`（只读字节，不解码，~0.08s/首）；
                  · 缺 `fp_id`   ⇒ 解码 → 指纹 → 签名（~1.6s/首）并确保指纹行在库里。
                ⚠ 解码/声道混合必须与本文件 `_one()` **逐字一致**（整曲读、`np.mean(axis=1)`）：
                  签名是「指纹哈希序列」的 sha1，而哈希来自 PCM ⇒ 截断/重采样/单声道取法
                  只要差一点，算出来就是**另一串**，跨端比对会**静默永不命中**。
                ⚠ 任何异常自己吞掉，**已成功的那个字段照常返回**（坏文件不能打断整轮扫描，
                  也不能因为 md5 成功而把已算出的签名丢掉）。
                """
                fp_sig = str(old_fp.get(p) or "")
                fmd5 = str(old_md5.get(p) or "")
                try:
                    if not _os.path.isfile(p):
                        return p, fp_sig, fmd5
                    if not fmd5:
                        fmd5 = fpvj.file_md5(p)
                    if not fp_sig:
                        data, sr = sf.read(p, dtype="float32", always_2d=True)
                        sig = np.mean(data, axis=1)
                        hs = fpvj.fingerprint_audio(sig, sr)
                        fp_sig = fpvj.signature_from_hashes(hs)
                        if fp_sig:
                            song_id = local_song_id(p, meta.get(p))
                            with db_lock:
                                # 老曲库几乎**都已有指纹行**（本阶段多数只缺签名）⇒ 先查一次，
                                # 有就跳过写库（`idx_song` 索引让这条 SELECT 是常数级），
                                # 免得几千首全量重写几千万行。
                                has_rows = False
                                try:
                                    has_rows = db.conn.execute(
                                        "SELECT 1 FROM fingerprints WHERE song_id=? LIMIT 1",
                                        (song_id,)).fetchone() is not None
                                except Exception:                # noqa: BLE001
                                    has_rows = False
                                if not has_rows:
                                    db.add_song(song_id, sig, sr, commit=False, hashes=hs)
                                    if db.pending() >= 6:
                                        db.commit_batch()
                    return p, fp_sig, fmd5
                except Exception:                                    # noqa: BLE001
                    return p, fp_sig, fmd5

            try:
                with ThreadPoolExecutor(max_workers=n_workers) as ex:
                    for p, fs, md5v in ex.map(_fp_one, todo_fp):
                        got = False
                        if fs or md5v:
                            rec = dict(meta.get(p) or {})
                            if fs and not str(rec.get("fp_id") or ""):
                                rec["fp_id"] = fs
                                got = True
                            if md5v and not str(rec.get("file_md5") or ""):
                                rec["file_md5"] = md5v
                                got = True
                            if got:
                                meta[p] = rec
                                okf += 1
                        done += 1
                        self.progress.emit(done, total, p)
                        if done % 20 == 0:
                            try:
                                self.main.cfg.save()
                            except Exception:                        # noqa: BLE001
                                pass
            except Exception as e:                                   # noqa: BLE001
                _log("阶段1d（补认歌字段）异常终止：%s" % e)
            try:
                db.commit_batch()
            except Exception:                                        # noqa: BLE001
                pass
            try:
                self.main.cfg.save()
            except Exception:                                        # noqa: BLE001
                pass
            _log("阶段1d（补认歌字段）完成：%d 首待补，成功 %d 首，用时 %.1f 秒"
                 % (len(todo_fp), okf, _tm.perf_counter() - tf0))

        # ★ 2026-10-30 用户「大砍刀」：阶段 2「串行补在线曲风」整块删除
        #   （discogs / iTunes 联网查询 + 限流逻辑）。扫描不再联网。
        try:
            db.end_scan()         # 落盘 + 把 synchronous 恢复回原值
        except Exception:
            pass
        if hasattr(self.main.cfg, "companions"):
            self.main.cfg.companions.submit(self.main.cfg.data, force_audio=items)
        # ★ 曲库扫描结束 ⇒ **对账一次**：把"码表包里灌进来的合成指纹"里、本机曲库
        #   **现在也有了**的那几首清掉（`cfg["cue"]["fp_songs"]` ↔ `music_meta` 的 fp_id 撞车）。
        #   为什么必须在这里做：用户的真实顺序常常是「先导码表包，后来才把歌加进曲库」，
        #   那时同一段音频在指纹库里会有两份指纹（合成 id + 本机路径 id）⇒ 投票被拆成一半
        #   ⇒ 症状是**"有时候认得出、有时候认不出"**，现场最难查的一类故障。
        #   ⚠ 零重活：只比两个 dict（fp_songs 的键 / music_meta 的 fp_id 集合），
        #     不解包、不解码；没有撞车时它 0 删除、0 写盘。
        try:
            import cue_fp_pack as _cfp
            _rec = _cfp.reconcile_dupes(self.main.cfg, db)
            if _rec.get("dropped"):
                _log("码表指纹对账：清掉 %d 首与本机曲库撞车的合成指纹（%d 行）"
                     % (len(_rec.get("dropped") or []), int(_rec.get("rows", 0) or 0)))
        except Exception as _e:                                     # noqa: BLE001
            _log("码表指纹对账失败（不影响扫描结果）：%s" % _e)
        db.close()


class DupCheckThread(QThread):
    """后台跑曲库查重（铁律：主线程不做耗时活）。

    实测库里 98 首时：只读 meta 比对是瞬时的；只有「时长几乎一样」的少数几对
    才会去查指纹库（`mode=ro`，不占写锁），整轮通常 < 100ms。
    """

    found = Signal(list)

    def __init__(self, main):
        super().__init__(main)
        self.main = main

    def run(self):
        pairs = []
        try:
            cfg = self.main.cfg
            meta = cfg["music_meta"] or {}
            lib = [p for p in (cfg["music_library"] or []) if p]
            items = [(p, meta.get(p) or {}) for p in lib
                     if isinstance(meta.get(p), dict)]
            db = None
            try:
                import cue_fp_pack as _cfp
                db = _cfp.default_db_path()
            except Exception:                                      # noqa: BLE001
                db = None
            pairs = D.scan_pairs(items, db_path=db)
        except Exception:                                          # noqa: BLE001
            pairs = []
        try:
            self.found.emit(pairs)
        except Exception:                                          # noqa: BLE001
            pass
