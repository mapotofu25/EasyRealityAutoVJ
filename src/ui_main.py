# -*- coding: utf-8 -*-
from diagnostic_privacy import open_log
from pathlib import Path
"""主窗口 UI（Arena 风格布局）

★ 2026-09-28 起主区拆成**两界面**（`QStackedWidget`，共用同一个引擎）：
  ① 演出台     —— 图层 + 预览 + 设置 + 输出（现场用）
  ② 素材·音乐曲库 —— 素材库独占整幅宽 + 音乐曲库入口（演出前准备）

布局：
  顶部工具条：返回/开始/黑场/冻结/暂停自动/下一素材/音源(含迷你电平)/语言/快捷键
  ┌──────────────┬──────────────────────────────┬──────────────┐
  │ 图层头(左列)   │ 素材格(一行一个图层)            │ 设置面板       │
  ├──────────────┴────────┬─────────────────────┤ (折叠分区)     │
  │ 输出预览+HUD+下一素材预看 │ 素材库(网格+右键+拖拽)  │              │
  └───────────────────────┴─────────────────────┴──────────────┘
  首页：三步（选音源→导素材→开始）
"""
from app_paths import data_root
from app_paths import storage_join
from song_identity import local_song_id
import hashlib
import os
import shutil
import tempfile
import time
import math
import ctypes

from PySide6.QtCore import (Qt, QTimer, QSize, QThread, Signal, QPoint, QObject,
                            QEvent, QAbstractNativeEventFilter)
from PySide6.QtGui import (QImage, QPixmap, QAction, QKeySequence, QIcon,
                          QGuiApplication, QCursor)
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout,
    QComboBox, QPushButton, QSlider, QCheckBox, QSpinBox, QListWidget,
    QListWidgetItem, QFileDialog, QMessageBox, QSplitter, QStackedWidget,
    QAbstractButton,
    QGroupBox, QStatusBar, QDialog, QDialogButtonBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QApplication, QProgressBar, QAbstractItemView, QInputDialog,
    QToolBox, QScrollArea, QMenu, QFrame, QSizePolicy, QLineEdit, QButtonGroup,
    QRadioButton, QTabWidget, QAbstractSpinBox, QToolButton, QDoubleSpinBox,
    QTextEdit, QTreeWidget, QTreeWidgetItem,
)

import i18n
from i18n import tr, set_lang, T, Tf
import theme
from live_section_status import LiveSectionLabel
from config import (Config, CONFIG_FILE, exe_dir, app_base_dir,
                    DEFAULT_SPOUT_NAME, DEFAULT_NDI_NAME)
import dups as D            # 曲库查重（纯函数，见 dups.py）
from dup_ui import DuplicateDialog
from tags_def import (DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER,
                      DYNAMIC_TAGS, COVERAGE_FULL, COVERAGE_PART, COVERAGE_TAGS,
                      COVERAGE_FULL_THRESHOLD)
from audio_engine import AudioEngine
from media_manager import (MediaItem, ThumbWorker, ThumbBackfillWorker, scan_folder,
                            load_codec_cache)
from preview_hover import PreviewHoverCard, clear_previews
import proxy_plan
import proxy_convert
from engine import (AutoVJEngine, Layer, MODE_LABELS, BLEND_MODES, BLEND_LABELS,
                    SWITCH_MANUAL, SWITCH_MODES)
from output_window import OutputWindow
from hotkeys import HotkeyManager
from arrow_combo import ArrowComboBox
from panels import (LayerStackPanel, PreviewPanel, AudioSourceDialog, MiniLevel,
                    LibraryGrid, CollapsibleSection, CLIP_MIME, LIB_THUMB_SIZES,
                    NewLayerDialog, I18nDialog, MusicLibraryPanel)

from ui_workers import (
    MEDIA_FILTER, MUSIC_EXTS, MUSIC_FILTER,
    _ORPHAN_THREADS, _orphan_thread, _drop_orphan,
    _local_song_id, scan_music_folder,
    merge_scan_tags, is_scanned, pick_unscanned, passes_lib_filter,
    LIB_CAT_ALL, LIB_CAT_EXCLUDED, LIB_CAT_SCANNED, LIB_CAT_UNSCANNED,
    LIB_CAT_MISSING, LIB_CATEGORY_COUNT, LIB_CATEGORY_LABELS,
    passes_lib_category, count_lib_categories,
    lib_status_bucket,
    DynTagScanThread, ErlibImportThread, MusicScanThread, DupCheckThread,
)
from ui_widgets import (
    _FILTER_TIP, _LIB_CATEGORY_TIP, CLEAR_ANALYSIS_TIP, PP_GEAR_STYLE, POSTFX_CN,
    postfx_status_text, cpu_percent,
    SettingsPanel, OutputPanel, HotkeyDialog, AboutDialog,
    ScanOverlayWidget, _ModalDialogTopFilter, _SmoothWindowDragFilter,
    _TaskbarCloseFilter, _probe_spout_once, _hud_grid_seg,
    _BPM_RATE_DEADBAND, _BPM_RATE_MIN, _BPM_RATE_MAX, _BPM_LIB_HOLD_SEC,
    _FloatingLibraryWindow, _BorderFrame,
)
from media_workflows import MediaWorkflowController
from music_workflows import MusicWorkflowController
from multistage_controller import MultiStageController
from settings_output_controller import SettingsOutputController
from tempo_octave_controls import OctaveControls


class MainWindow(QMainWindow):
    @property
    def _music_wf(self):
        inst = self.__dict__.get("_music_wf_inst")
        if inst is None:
            inst = MusicWorkflowController(self)
            self.__dict__["_music_wf_inst"] = inst
        return inst

    @property
    def _multi_ctrl(self):
        inst = self.__dict__.get("_multi_ctrl_inst")
        if inst is None:
            inst = MultiStageController(self)
            self.__dict__["_multi_ctrl_inst"] = inst
        return inst

    @property
    def _settings_ctrl(self):
        inst = self.__dict__.get("_settings_ctrl_inst")
        if inst is None:
            inst = SettingsOutputController(self)
            self.__dict__["_settings_ctrl_inst"] = inst
        return inst

    @property
    def _media_wf(self):
        inst = self.__dict__.get("_media_wf_inst")
        if inst is None:
            inst = MediaWorkflowController(self)
            self.__dict__["_media_wf_inst"] = inst
        return inst

    def __init__(self):
        super().__init__()
        # ★ 2026-11-11：GUI 线程比默认高半档，配合引擎线程的 NORMAL，
        #   满载时优先处理点击/重绘（GIL 之外的 OS 调度层面）。
        #   经 output_thread_priority.set_current_priority 正确声明 64 位句柄签名，
        #   避免 GetCurrentThread() 伪句柄被按 32 位截断而静默失效。
        try:
            from output_thread_priority import set_current_priority
            set_current_priority(1)
        except Exception:                                      # noqa: BLE001
            pass
        # ★ 2026-10-19：**主窗口从来没设过图标** —— 标题栏/任务栏一直用 exe 的默认图标，
        #   换了 assets/autovj.ico 也看不出来。这里显式设一次（找不到就跳过，绝不影响启动）。
        try:
            from PySide6.QtGui import QIcon
            import appicon
            _ic = appicon.icon_path("autovj")
            if _ic:
                self.setWindowIcon(QIcon(_ic))
        except Exception:                                        # noqa: BLE001
            pass
        self.setWindowTitle("Easy Reality AutoVJ")
        self.resize(1500, 900)
        self.cfg = Config()
        self._user_output_changed = False
        self._force_all_displays_closed()
        self._migrate_library_paths()
        set_lang(self.cfg["lang"])

        self.audio = AudioEngine()
        self.audio.energy_scale = float(self.cfg["auto"].get("energy_scale", 1.0))  # 实验性：能量伽马校正，config 里改，不占 UI
        self._song_meta_by_id = {}     # song_id -> {path,title,artist,zh}（现场识别查表 / HUD 歌名）
        self._fp_db = None
        self.library = {}
        for p in self.cfg["library"]:
            try:
                self.library[p] = MediaItem(p)
            except Exception:
                pass
        # ★ 2026-11-12：恢复引用模式代理（原文件 + 已转码/代理）
        try:
            from proxy_policy import restore_imports
            restore_imports(self.cfg.data, self.library)
            _proxies = self.cfg.data.get("proxy_paths") or {}
            _pmeta = self.cfg.data.get("proxy_meta") or {}
            for p, pp in _proxies.items():
                m = self.library.get(p)
                if m is None or not pp or not os.path.exists(pp):
                    continue
                m.proxy_path = pp
                meta = _pmeta.get(p) or {}
                if meta:
                    m._codec = meta.get("codec")
                    m._is_dxv = meta.get("is_dxv")
                    m._has_alpha = meta.get("has_alpha")
        except Exception:                                      # noqa: BLE001
            pass
        try:
            load_codec_cache(self.library)
        except Exception:                                      # noqa: BLE001
            pass
        # 恢复每个素材独立的大小/位置
        for p, adj in (self.cfg["clip_adj"] or {}).items():
            m = self.library.get(p)
            if m is not None:
                m.img_scale = float(adj.get("scale", 1.0) or 1.0)
                m.img_x = float(adj.get("x", 0.0) or 0.0)
                m.img_y = float(adj.get("y", 0.0) or 0.0)
                m.img_rot = float(adj.get("rot", 0.0) or 0.0)
        # 恢复每个素材的 tag 与多重角色
        # ★★ 2026-10-30 用户「大砍刀」：老配置里的素材标签是 CLIP 打的内容词
        #   （霓虹/激光/烟雾…）+ 亮度三档，这些词**已经没有任何地方会产出**了。
        #   不清掉的话，素材格上还会显示「霓虹·激光·烟雾」，用户会以为没砍干净。
        #   这里做一次**加载期迁移**：只留「动态三档 + 频闪 + 铺满/局部」，
        #   并把清洗结果写回 cfg（顺带删掉指向已不存在素材的条目）。
        _KEEP_TAGS = set(DYNAMIC_TAGS) | set(COVERAGE_TAGS)
        _ct = self.cfg["clip_tags"] or {}
        _cleaned = {}
        _dropped = 0
        for p, tags in _ct.items():
            m = self.library.get(p)
            if m is None and not isinstance(tags, list):
                continue
            keep = [t for t in (tags or []) if t in _KEEP_TAGS] if isinstance(tags, list) else []
            _dropped += (len(tags) if isinstance(tags, list) else 0) - len(keep)
            if keep:
                _cleaned[p] = keep
            if m is not None:
                m.tags = keep
        if _dropped:
            self.cfg["clip_tags"] = _cleaned
            try:
                self.cfg.save()
            except Exception:                                  # noqa: BLE001
                pass
            print("[素材] 迁移旧标签：清掉 %d 条已废弃的内容/亮度词" % _dropped)
        # ★★ 2026-10-31（用户：「图片不要打标」）：历史上给**静态图片**打过的
        #   动态/铺满标签全部作废 —— 截图里那两张黑图就顶着「低动态·局部」。
        #   静态图没有"动态"可言，留着只会让它在动态筛选/换池里乱入。
        #   ⚠ 只动自动标签（`clip_tags`），手动标签（`clip_tags_manual`）不碰。
        _img_cleared = 0
        for _p, _m in self.library.items():
            if _m.kind != "image":
                continue
            if _m.tags:
                _m.tags = []
                self.cfg["clip_tags"].pop(_p, None)
                _img_cleared += 1
            if _p in (self.cfg["clip_score"] or {}):
                self.cfg["clip_score"].pop(_p, None)
        if _img_cleared:
            try:
                self.cfg.save()
            except Exception:                                  # noqa: BLE001
                pass
            print("[素材] 图片不打标：清掉 %d 张图的旧动态标签" % _img_cleared)
        # ★ 2026-10-30（用户「给素材打分 0-1」）：动态分（老库没有这个键 ⇒ 全是 None，
        #   等一次「扫描素材」补齐；不影响任何现有行为）
        # ⚠ `Config` **没有 `.get()`**（项目铁律）—— `load()` 是 `deep_merge`，
        #   缺键也会有默认值，所以直接下标；写成 `.get()` 会在启动时 AttributeError，
        #   症状是「有进程没窗口 / 启动失败弹窗」（2026-10-30 实机验证抓到过一次）。
        for p, sc in (self.cfg["clip_score"] or {}).items():
            m = self.library.get(p)
            if m is not None:
                try:
                    m.score = float(sc)
                except (TypeError, ValueError):
                    pass
        # 恢复旧库中仍受支持的人工修正，不引入已废弃的内容词。
        for p, tags in (self.cfg.data.get("clip_tags_manual") or {}).items():
            m = self.library.get(p)
            if m is not None and m.kind == "video" and isinstance(tags, list):
                m.manual_tags = [t for t in tags if isinstance(t, str) and t in _KEEP_TAGS]
        for p, tags in (self.cfg["clip_tags_disabled"] or {}).items():
            m = self.library.get(p)
            if m is not None and isinstance(tags, list):
                m.disabled_tags = [t for t in tags if t in _KEEP_TAGS]
        for p, roles in (self.cfg["clip_roles"] or {}).items():
            m = self.library.get(p)
            if m is not None and isinstance(roles, dict):
                fg, bg = bool(roles.get("fg")), bool(roles.get("bg"))
                if fg and bg:
                    fg = False          # 历史双角色归一：背景优先（铺满场景倾向背景）
                if not fg and not bg and roles.get("mg"):
                    bg = True           # 旧「中景」迁移为背景
                m.roles = {"fg": fg, "bg": bg}
        # ★ 2026-11-19：角色/标签一致性修复。
        #   局部/带透明素材必须是前景；有标签但没角色的素材自动补角色，
        #   保证每个已打标、未排除的素材都能进入某个自动图层池。
        _role_fixed = 0
        for _p, _m in self.library.items():
            if getattr(_m, "excluded", False) or (self.cfg["clip_excluded"] or {}).get(_p):
                continue
            try:
                _tg = set(_m.tags or [])
                _alpha = bool(getattr(_m, "_has_alpha", False))
                if not _alpha and getattr(_m, "kind", "") == "video":
                    try:
                        _alpha = os.path.exists(_m._thumb_path(".png"))
                    except Exception:                          # noqa: BLE001
                        pass
                if _m.roles.get("bg") and (COVERAGE_PART in _tg or _alpha):
                    _m.roles = {"fg": True, "bg": False}
                    self.cfg["clip_roles"][_p] = dict(_m.roles)
                    _role_fixed += 1
                elif _tg and not any(_m.roles.values()):
                    from tagger import auto_roles
                    _cov = (1.0 if COVERAGE_FULL in _tg
                            else (0.0 if COVERAGE_PART in _tg else None))
                    _dyn = bool(set(_tg) & {DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER})
                    _m.roles = auto_roles(_m.kind, _alpha, coverage=_cov, dynamic=_dyn)
                    self.cfg["clip_roles"][_p] = dict(_m.roles)
                    _role_fixed += 1
            except Exception:                                  # noqa: BLE001
                pass
        if _role_fixed:
            try:
                self.cfg.save()
            except Exception:                                  # noqa: BLE001
                pass
            print("[素材] 角色/标签一致性修复：%d 个" % _role_fixed)
        for p, _v in (self.cfg["clip_excluded"] or {}).items():
            m = self.library.get(p)
            if m is not None:
                m.excluded = True
        for p, _v in (self.cfg["clip_scanned"] or {}).items():
            m = self.library.get(p)
            if m is not None:
                m.scanned = bool(_v)
                if self.cfg.data.get("clip_unverified", {}).get(p):
                    m._thumbnail_companion_checked = True

        self._cur_layer = 0
        # ★ 2026-10-30 用户「大砍刀」：曲风→画面标签映射整条删除
        #   （`match_engine.set_custom_visual_map` / cfg["genre_visual_map"] 都不再使用）。
        self.engine = AutoVJEngine(self.cfg, self.audio.state, self.library)
        # ★ 2026-10-17：把**音频引擎本体**也给引擎（第二个参数只是它的 state）。
        #   码表自动跟拍要读 `_recognizer_engine.current_song_id`（电荷条确认后稳定的 id），
        #   `state.recognized_song_id` 会被逐拍覆写 ⇒ 只靠 state 会采到 -1 而永不接管。
        try:
            self.engine.set_audio_engine(self.audio)
        except Exception as _e:                                  # noqa: BLE001
            print("[码表] 注入音频引擎失败：%s" % _e)
        self.engine.rebuild_from_cfg()
        # ★★ 2026-11-02（用户「看一下今天00.00之后的日志 能量大部分时候貌似还是很低」）：
        #   `cue_health.log` 是**环形裁剪**的（超 120KB 只留最后一段）—— 昨晚 23:50 启动、
        #   01:14 退出，日志只剩 01:00:56 之后，**00:00–01:00 的能量曲线直接没了**，
        #   于是"那段到底低不低"根本无法回答。
        #   ⇒ 每次运行另落一个 `energy_YYYYMMDD.csv`（1 秒一行，不裁剪），
        #     字段能把"能量低"拆开：`energy` 低但 `level` 正常 = 算法问题；
        #     `level` 也是 0 = 电平被清零；`blk_delta=0` = **采集根本没喂数据**。
        #   ⚠ 纯旁路：daemon 线程，任何异常只记在自己身上，绝不影响演出。
        try:
            from energy_log import EnergyCsvLogger
            from config import app_base_dir as _abd
            self._energy_log = EnergyCsvLogger(
                self.audio.state, _abd(),
                tier_fn=lambda: getattr(self.engine, "_last_energy_tier", "-"),
                blk_fn=lambda: getattr(getattr(self.audio, "_analyzer", None), "blk", -1),
                interval=1.0)
            self._energy_log.start()
        except Exception as _e:                                  # noqa: BLE001
            self._energy_log = None
            print("[能量日志] 启动失败（不影响演出）：%s" % _e)
        # 引擎主循环移入独立线程：合成/后处理不再与 GUI 抢线程（卡顿根因修复）。
        # frame_ready 跨线程自动变 queued 投递，GUI 只做贴图。
        from PySide6.QtCore import QThread, QMetaObject
        self.engine_thread = QThread(self)
        self.engine_thread.setObjectName("engineThread")
        self.engine.moveToThread(self.engine_thread)
        try:
            # ★ 2026-11-08：**不要**给渲染线程提系统优先级。
            #   曾试过 QThread.Priority.HighPriority，但本机实测 tick 抖动的主因是
            #   显示器绘制被 0ms 定时器饿死（见 `_on_engine_frame`），不是解码线程抢 CPU。
            #   提高引擎线程优先级反而会让 GUI 重绘更容易被挤，现场更卡。
            self.engine_thread.start()
        except Exception:
            pass
        # ⚠⚠ 主循环的启动**必须确保在引擎线程里执行**：QTimer 只能在它所属线程里启动，
        # 跨线程调 `timer.start()` 会**静默失败**（只在 stderr 留一条 Qt 警告）——
        # 结果是主循环完全不跑：不合成、不切素材、不解码，画面全黑而 CPU 近乎为零。
        # 实测复现（tools/eco_diag.py）：原先用 `engine_thread.started.connect(self.engine.start)`，
        # 在 PySide6 里槽可能被按 QueuedConnection 投递回**主线程**执行 → `start()` 里
        # `self.timer.start(...)` 跨线程调用 → `isActive()` 永远是 False。
        # 改用 `QMetaObject.invokeMethod(..., Qt.QueuedConnection)`：它明确以
        # **接收者对象的线程**（引擎线程）为准，不依赖信号的连接推断。
        QMetaObject.invokeMethod(self.engine, "start", Qt.QueuedConnection)
        self.audio.state.ndi_feed = self._ndi_audio_feed

        self.out_win = OutputWindow(self.cfg)
        try:
            self.out_win.visibility_changed.connect(self._sync_frame_consumers)
        except Exception:                                      # noqa: BLE001
            pass
        # ★ 2026-11-16（用户：多屏多路每块屏要能设不同输出显示器）：
        #   `out_win` 继续当**主屏**的输出窗；其余屏按需创建独立 OutputWindow。
        #   `out_wins` = {screen_id: OutputWindow}；只有 display != 关闭 的屏才在里面。
        self.out_wins = {}
        # sid -> (display, 是否全屏/窗口模式)，避免每次 apply 都重新 showFullScreen
        # （2026-11-17：用户报 UI 按键要等几秒；重复 showFullScreen 是主因之一）
        self._out_win_state = {}
        self._display_timer = QTimer(self)
        # ★ 2026-11-25（真机：输出窗口只有 15~22 帧，引擎却是 29 帧）：
        #   QTimer 默认是 CoarseTimer，33ms 会被 Windows 15.6ms 时钟量化成
        #   31.2/46.8ms，实测输出窗口只剩 ~17 帧。输出帧定时器必须用 PreciseTimer。
        self._display_timer.setTimerType(Qt.PreciseTimer)
        # ★ 2026-11-25（两块屏 30fps）：33ms 标称 30.3Hz，任何一次 GUI 重绘延迟都会
        #   掉到 25fps；改成 30ms（33.3Hz）留出相位余量，引擎没有新帧时按对象身份跳过。
        # ★ 2026-11-26：15ms 轮询（每帧两次机会）。引擎帧按 31~33ms 到达，
        #   30ms 定时器遇到任何一次 GUI 重绘延迟就漏掉一整帧（现场 22~27/s）。
        #   同帧按对象身份判重，轮询加倍不会重复上传纹理。
        try:
            _dt_ms = int(os.environ.get("AUTOVJ_DISPLAY_MS", "15") or 15)
        except (TypeError, ValueError):
            _dt_ms = 15
        self._display_timer.setInterval(max(10, min(100, _dt_ms)))
        self._display_timer.timeout.connect(self._on_display_windows_tick)
        self._display_timer.start()
        # 输出窗口与预览统一走一个 slot（帧在引擎侧，这里只收序号后各自去取）
        self._drawn_seq = -1
        # ★ 2026-11-08 二修：帧回调改为**直接绘制**（见 `_on_engine_frame`）。
        #   旧注释保留在这里作历史：以前用 0ms 单发合并，反而被重绘事件饿死。
        self._pending_seq = -1
        self._draw_scheduled = False
        self._last_draw_t = 0.0
        self._out_gap_log_t = 0.0
        self._out_gap_max = 0.0
        self._out_gap_n = 0
        # 输出窗口是否完全盖住主窗（全屏同屏时预览/状态刷新纯属浪费）
        self._cover_main = False
        self._cover_check_t = 0.0
        # 预览面板中心是否被输出窗盖住（比"整窗盖住"更宽松，二屏/窗口化也适用）
        self._preview_cover = False
        self._preview_cover_t = 0.0
        # ★ 2026-11-03：库内 BPM 的**短时保持**（见 `_bpm_text`）。
        #   `lib_bpm` 真机会在 140 / 0 之间穿插跳（19:13 实测 163 行里 43% 为 0），
        #   不保持的话 HUD 会在 `167.4` / `168` / `--` 三种形态间闪。
        #   元组是 `(值, 墙钟秒, recognized_song_id)`；`(0.0, 0.0, -1)` = 还没有值。
        self._bpm_lib_hold = (0.0, 0.0, -1)
        self._bpm_last_display = ""
        # 自动图层素材池被重算 → 刷新对应图层行的素材格
        self.engine.auto_layers_changed.connect(self._on_auto_layers_changed)
        # 模态对话框打开时，临时解除输出窗口置顶，避免对话框被置顶输出窗口挡住导致卡死
        self._dialog_filter = _ModalDialogTopFilter(self)
        QApplication.instance().installEventFilter(self._dialog_filter)
        # ★ 2026-11-02：任务栏「关闭窗口」在模态对话框打开时也要能退出（见类注释）
        try:
            self._taskbar_close = _TaskbarCloseFilter(self)
            from PySide6.QtCore import QAbstractEventDispatcher
            _disp = QAbstractEventDispatcher.instance()
            if _disp is not None:
                _disp.installNativeEventFilter(self._taskbar_close)
        except Exception:                                        # noqa: BLE001
            self._taskbar_close = None
        # ★ 2026-11-08：标题栏拖动改为普通鼠标消息（避免 Windows 模态移动循环卡住帧派发）
        try:
            from PySide6.QtCore import QAbstractEventDispatcher
            self._smooth_drag = _SmoothWindowDragFilter()
            _disp = QAbstractEventDispatcher.instance()
            if _disp is not None:
                _disp.installNativeEventFilter(self._smooth_drag)
        except Exception:                                        # noqa: BLE001
            self._smooth_drag = None
        # 全局禁用「滚轮切换」：见 MainWindow.eventFilter（下拉框/滑条/数值框吞掉 Wheel）
        QApplication.instance().installEventFilter(self)

        # 这一段初始化会连着触发几十次配置落盘（每次 dump+fsync+备份 170KB），
        # 实测占主窗口构造时间的四成以上。用批量模式合并成一次写。
        with self.cfg.batch():
            self._enforce_kv_top()      # ★ 读档顺序可能把 KV 挤下去 ⇒ 建 UI 前先纠正，避免行索引错位
            self._build_ui()
            # 多屏输出开关：上次关闭前进过多屏模式，启动时直接恢复
            try:
                if bool((self.cfg["output"] or {}).get("multi_enabled", False)):
                    self.toggle_multi_output(True, startup=True)
            except Exception:
                pass
            if self._enforce_kv_top():
                self.refresh_all_layer_blocks()
            self._build_hotkeys()
            self._load_settings_to_ui()
            # ★ 2026-11-26（用户：每次打开都把显示器输出改成关闭）：UI/多屏卡片
            #   构建过程中会把非主屏 display 写回 -1；这里在 UI 全部建完后再压一次，
            #   并立即刷新引擎计划，保证本次启动绝不弹任何输出窗。
            self._force_all_displays_closed()
            try:
                _cb = self.output_panel.screen_combo
                _cb.blockSignals(True)
                _cb.setCurrentIndex(0)
                _cb.blockSignals(False)
            except Exception:                                  # noqa: BLE001
                pass
            self._init_recognizer()
        # ★ 启动后**延迟**把上次绑定的码表重新装载回图层（不能在构造里做：load 要走 zip + 解包）。
        #   ⚠ `is_cuesheet` / `cuesheet_id` 随图层持久化，但**表本身不持久化** ⇒ 不恢复的话，
        #     重启后图层仍是"码表图层"却没有表（`_cue_sheet is None`）：既不出画，也没有任何
        #     提示（`cue_health.log` 里 `sheet=0`）。用户会以为"码表丢了"。
        try:
            from PySide6.QtCore import QTimer as _QT
            _QT.singleShot(300, self._restore_cue_sheets)
            # ★ 2026-11-25：每次启动自动收起所有显示器/输出窗口（单屏、多屏都收起）。
            #   NDI/Spout 的发送配置不动；只关“窗口/显示器”这一路。
            _QT.singleShot(0, self._startup_close_outputs)
            _QT.singleShot(300, self._startup_close_outputs)
            _QT.singleShot(900, self._startup_close_outputs)
            _QT.singleShot(1800, self._startup_close_outputs)
            _QT.singleShot(3000, self._startup_close_outputs)
        except Exception:                                        # noqa: BLE001
            pass

        # ★ 2026-11-12：素材库有「未打标视频」时，「扫描素材」按钮绿色呼吸；
        #   全部打标后自动熄灭。独立计时器：演出中也要提示，不能跟 btn_run 的停表。
        self._scan_breath_t0 = time.perf_counter()
        self._scan_breath_n = -1
        self._scan_breath_count_t = 0.0
        self._scan_breath_active = False
        self._scan_breath_timer = QTimer(self)
        self._scan_breath_timer.setInterval(2000)
        self._scan_breath_timer.timeout.connect(self._scan_breath_tick)
        self._scan_breath_timer.start()

        # ★ 2026-11-12（用户：切页再回来进度条没了）：打标进度放到**状态栏**，
        #   跟页面解耦；切到演出台/曲库/码表再回来仍然在。
        self.scan_bar = QProgressBar(self)
        self.scan_bar.setMaximumWidth(280)
        self.scan_bar.setTextVisible(True)
        self.scan_bar.setFormat("打标 %v/%m")
        self.scan_bar.hide()
        self.proxy_bar = QProgressBar(self)
        self.proxy_bar.setMaximumWidth(280)
        self.proxy_bar.setTextVisible(True)
        self.proxy_bar.setFormat("转码 %v/%m")
        self.proxy_bar.hide()
        self.music_bar = QProgressBar(self)
        self.music_bar.setMaximumWidth(280)
        self.music_bar.setTextVisible(True)
        self.music_bar.setFormat("曲库 %v/%m")
        self.music_bar.hide()
        # ★ 2026-11-16（用户：导入曲库包看不见进度）：和打标/转码/扫曲库同一块
        #   右下角状态栏；导入开始显示，完成/失败自动收起。
        self.erlib_bar = QProgressBar(self)
        self.erlib_bar.setMaximumWidth(280)
        self.erlib_bar.setTextVisible(True)
        self.erlib_bar.setFormat("导入 %v/%m")
        self.erlib_bar.hide()
        self.codec_bar = QProgressBar(self)
        self.codec_bar.setMaximumWidth(280)
        self.codec_bar.setTextVisible(True)
        self.codec_bar.setFormat("编码扫描 %v/%m")
        self.codec_bar.setToolTip("正在检测素材编码（GPU 解码需要）")
        self.codec_bar.hide()
        try:
            self.statusBar().addPermanentWidget(self.erlib_bar)
            self.statusBar().addPermanentWidget(self.music_bar)
            self.statusBar().addPermanentWidget(self.proxy_bar)
            self.statusBar().addPermanentWidget(self.scan_bar)
            self.statusBar().addPermanentWidget(self.codec_bar)
        except Exception:                                      # noqa: BLE001
            pass

        # 动态标签升级：v4=三档动态+coverage v2；v5=顺序读全片修复 DXV seek 失效导致的动态误判；
        # v6=亮度分档（暗基调/中亮度/亮基调，全片中位数口径）+ 废止旧的「明亮/昏暗/中等」。
        # 启动时后台补扫一次（只跑帧差，不跑 CLIP）。悬浮提示卡让重扫进度可见，不再误以为卡死。
        # Legacy version markers alone do not mean videos need analyzing again.
        # Do not create a scan worker/overlay when every asset already has results.
        try:
            legacy_tag_version = int(self.cfg["dyn_tag_ver"] or 0)
        except (TypeError, ValueError, OverflowError):
            legacy_tag_version = 0
        _startup_scan = (pick_unscanned(self.library) if legacy_tag_version < 6 else [])
        if _startup_scan:
            self._dyn_scan = DynTagScanThread(self, paths=_startup_scan)
            self._dyn_scan.finished.connect(self._on_dyn_scan_done)
            self._scan_overlay = ScanOverlayWidget(self, "正在扫描素材库… 0/0")
            self._dyn_scan.progress.connect(self._scan_overlay.update_progress)
            self._dyn_scan.finished.connect(self._scan_overlay.finish)
            self._dyn_scan.start()
        else:
            # ★ 2026-11-12（用户：导入和打标分开）：不再在启动 2.5 秒后自动补扫。
            #   未打标素材保持原样，素材库「扫描素材」按钮绿色呼吸，由用户手动触发。
            #   （`_auto_scan_unscanned` 保留，供以后做成可选设置。）
            pass

        # 素材缺失提醒：换了目录没拷「素材库」文件夹时，画面会全黑，明确告诉用户原因
        missing = sum(1 for p in self.library if not os.path.exists(p))
        if self.library and missing == len(self.library):
            QMessageBox.warning(
                self, T("素材文件缺失"),
                Tf("素材库里的 {} 个素材文件全部找不到。\n\n请连接原素材盘或恢复文件原路径。\n修改素材存储目录仅影响后续导入，不会自动搬移已有素材。\n需要更换路径时，可在数据管理中导入并重定位工程包。", len(self.library)))
        elif missing:
            self.statusBar().showMessage(
                Tf("⚠ 有 {} 个素材文件缺失（红框「文件丢失」），请连接原素材盘或检查文件原路径。", missing), 10000)

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self._update_status)
        self.status_timer.start(500)

        self.thumb_worker = None
        self.thumb_backfill = None

        # ---- 主线程心跳 + 卡顿看门狗 ----
        # 卡死（"未响应"）时把**所有线程的调用栈**写进 %LOCALAPPDATA%\AutoVJ\ui_stall.log，
        # 下次不用靠猜。详见 src/stallwatch.py。
        self._hb = {"t": time.perf_counter()}
        self._hb_timer = QTimer(self)
        # ★ 2026-11-08 二修：心跳从 500ms 提到 100ms，供 150ms 级掉帧取证使用。
        #   只是写一个 float，开销可忽略；3 秒级看门狗的逻辑完全不变。
        self._hb_timer.setInterval(100)
        self._hb_timer.timeout.connect(self._heartbeat)
        self._hb_timer.start()
        self._watchdog = None
        self._lag_watch = None
        try:
            import stallwatch
            self._watchdog = stallwatch.StallWatchdog(self._hb)
            self._watchdog.start()
            # ★ 2026-11-08：用户报「码表演出还是掉帧」。加一个轻量取证：
            #   主线程停顿 >150ms 时记一行「毫秒 + 引擎阶段 + 主线程栈」，
            #   下次日志能直接指出是重绘、锁、还是引擎阶段。
            self._lag_watch = stallwatch.UiLagWatchdog(
                self._hb,
                phase_fn=lambda: getattr(self.engine, "_phase", "?"),
                running_fn=lambda: bool(getattr(self.engine, "running", False)))
            self._lag_watch.start()
        except Exception:
            pass

        # 启动后补生成缺失的缩略图（导入中崩溃 / 清过缓存 / 手工拷进来的库都会缺图）。
        # 延迟 1.5s 再跑，先让界面画出来；后台线程生成，不卡界面。
        QTimer.singleShot(1500, self._start_thumb_backfill)
        # 再晚一点普查素材编码（GPU 解码要先知道「是不是 DXV」）；错开是为了别和
        # 缩略图补扫一起抢 IO。没开 GPU 解码时这个函数直接返回，不做无用扫描。
        QTimer.singleShot(3000, self._start_codec_probe)
        # 一次性校正 alpha 判定（修好 av.open 的 GBK bug）—— 等缩略图补扫跑完再动，
        # 因为它要重建一部分缩略图文件，和补扫同时写会打架。
        QTimer.singleShot(6000, self._start_alpha_migration)
        # ★ 2026-11-17（用户：按 UI 键要等几秒才切过去，上一轮出现的）：
        #   v22 的「按钮不保留焦点」用了 `focusChanged -> singleShot(clearFocus)`。
        #   在真实窗口/全屏输出窗存在时，这会反复触发 Windows 的焦点激活切换，
        #   按钮点下去后主线程要等焦点链走完，表现就是「点一下要等几秒」。
        #   ⇒ 改成**只吞空格键**（见 `eventFilter`），不再动焦点。
        # 自动按已保存配置开始采集（主界面可直接演出）
        if self.cfg["audio"].get("source_type"):
            self.start_audio(silent=True)

    # ================= UI 构建 =================
    def _style_top_bar(self):
        """顶部主控制条外框与状态栏胶囊、原生标题栏跟随主题刷新。"""
        v = theme.V
        bar = getattr(self, "_top_bar_frame", None)
        if bar is not None:
            bar.setStyleSheet(
                f"QFrame#stageTopBar{{background:{v('surface_bar')};"
                f"border:none;border-bottom:1px solid {v('border')};border-radius:0;}}")
        btn = getattr(self, "btn_run", None)
        if btn is not None:
            btn.setStyleSheet(
                f"background:{v('live')};color:#fff;"
                f"border:1px solid {v('live_border')};border-radius:6px;"
                f"font-weight:600;padding:4px 16px;")
        for sep in (getattr(self, "_gpu_sep", None),
                    getattr(self, "_audio_sep", None),
                    getattr(self, "_more_sep", None)):
            if sep is not None:
                sep.setStyleSheet(f"background:{v('border')};border:none;")
        theme.apply_titlebar(self)

    def _style_statusbar(self):
        """底部状态栏胶囊标签（带安全边距避开右下角拖拽角）。"""
        v = theme.V
        pill = (
            f"background:{v('pill_bg')};color:{v('text')};"
            f"border:none;border-radius:5px;"
            f"padding:3px 9px;font-size:11px;"
        )
        muted_pill = (
            f"background:{v('pill_bg')};color:{v('muted')};"
            f"border:none;border-radius:5px;"
            f"padding:3px 9px;font-size:11px;"
        )
        for lbl, st in ((getattr(self, "lbl_status", None), pill),
                        (getattr(self, "lbl_section", None), pill),
                        (getattr(self, "lbl_bpm", None), muted_pill),
                        (getattr(self, "lbl_energy", None), muted_pill),
                        (getattr(self, "lbl_cpu", None), muted_pill)):
            if lbl is not None:
                lbl.setStyleSheet(st)

    def _style_gpu_button(self):
        """工具条上的「GPU 解码」开关：主题感知样式 + 选中态高亮（亮着 = 已开启）"""
        v = theme.V
        self.btn_gpu.setStyleSheet(
            f"QPushButton{{padding:2px 11px;border:1px solid {v('border')};"
            f"background:{v('btn')};color:{v('text')};border-radius:6px;}}"
            f"QPushButton:hover{{background:{v('btn_hov')};border-color:{v('muted')};}}"
            f"QPushButton:checked{{background:{v('accent_soft')};color:{v('accent_text')};"
            f"border-color:{v('accent_border')};font-weight:bold;}}")

    def _layer_panels(self):
        """所有活着的图层栈（"N 份图层配置"的唯一列表来源）。

        `self.layers_panel` = **主屏那一份**（启动即存在，几何/布局代码仍按它做锚点，
        语义相当于"active/primary"）；多屏模式下其它屏各自的栈在 `_screen_panels`。
        任何要"对所有块生效"的动作都必须走 `_layers_call()` / `refresh_all_layer_blocks()`，
        不要直接调某一块的内部方法。
        """
        out = [self.layers_panel]
        for p in list(getattr(self, "_screen_panels", {}).values()):
            if p is not None and p is not self.layers_panel:
                out.append(p)
        return [p for p in out if p is not None]

    def _apply_single_stage_layer_filter(self):
        """单屏演出台只显示**主屏自己的**图层（多屏时由各块自己过滤）。

        ★ 2026-11-11（用户：独立屏幕的图层会加到单屏这边，不应该）：
          以前退出多屏/启动时固定 `set_layer_ids(None)` ⇒ 引擎里所有屏的图层
          都冒到单屏演出台。现在主屏有正式 `layers` 绑定时按它过滤；
          `layers=None`（老配置/明确全部）才显示全部。
        """
        try:
            if self._multi_ui_active():
                return
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            all_ids = [str(l.lid) for l in self.engine.layers]
            if cfg is not None:
                used = [str(x) for x in _om.main_output_layers(cfg, all_ids)]
                self.layers_panel.set_layer_ids(
                    None if used == all_ids else used)
            else:
                self.layers_panel.set_layer_ids(None)
        except Exception as e:                                    # noqa: BLE001
            self._log_ui_error("_apply_single_stage_layer_filter", e)

    def refresh_all_layer_blocks(self):
        """**唯一**的重建入口：所有图层块按当前过滤集重建（加/删/换序图层后调它）。

        ⚠ 各块**不要**自己连 `main` 的业务信号去 rebuild —— 一律由这里统一广播，
          否则一次结构变化会触发 N 次重建（闪 + 重复分配）。
        """
        # 单屏演出台先按主屏归属收紧过滤（多屏时不动，各块由 _panel_for_screen 管）
        self._apply_single_stage_layer_filter()
        return self._layers_call("rebuild")

    def _tick_playing_highlight(self):
        # Output window paints on the GUI thread; updating covered layer grids
        # synchronously stalls those paints right after a clip switch.
        try:
            if self._covered_by_output():
                return
        except Exception:                                     # noqa: BLE001
            pass
        self._layers_call("refresh_playing")

    def _layers_call(self, name, *args, **kwargs):
        """对**所有**图层栈调用同一个方法（一处改动 → 所有块同步）。

        ⚠ N 份面板共享同一份 `engine.layers`，所以这里只做"刷新类"广播调用，**不**
          重复连接信号（每个面板内部按行连一次 `dropped/reordered/cross_moved/menu_requested`
          → 同一个 `main` 方法）⇒ 一次点击只写一次数据，不会触发 N 次。
        """
        res = []
        for p in self._layer_panels():
            fn = getattr(p, name, None)
            if not callable(fn):
                continue
            try:
                res.append(fn(*args, **kwargs))
            except Exception:                                     # noqa: BLE001
                continue
        return res

    def _style_multi_out_button(self):
        """工具条上的「多屏输出」开关：**与 `btn_gpu` 完全同一套配色**（用户第 7 条）。

        亮着 = 多屏输出已开启（蓝底 + 蓝描边 + 浅蓝字），关掉 = 普通按钮。
        ⚠ 不要自创配色：用户要求"和左边 GPU 解码一样的蓝色描边+蓝底"。
        """
        v = theme.V
        try:
            self.btn_multi_out.setStyleSheet(
                f"QPushButton{{padding:2px 11px;border:1px solid {v('border')};"
                f"background:{v('btn')};color:{v('text')};border-radius:6px;}}"
                f"QPushButton:hover{{background:{v('btn_hov')};border-color:{v('muted')};}}"
                f"QPushButton:checked{{background:{v('accent_soft')};color:{v('accent_text')};"
                f"border-color:{v('accent_border')};font-weight:bold;}}")
        except Exception:                                         # noqa: BLE001
            pass

    def _style_kind_buttons(self):
        """主题感知的筛选按钮样式（注册进 theme，切换亮暗时重设；**两页都覆盖**）"""
        v = theme.V
        btns = list(self.kind_group.buttons())
        g2 = getattr(self, "kind_group2", None)
        if g2 is not None:
            btns += list(g2.buttons())
        for b in btns:
            b.setStyleSheet(
                f"QPushButton{{padding:2px 10px;border:1px solid {v('border')};"
                f"background:{v('btn')};color:{v('text')};border-radius:6px;}}"
                f"QPushButton:hover{{background:{v('btn_hov')};}}"
                f"QPushButton:checked{{background:{v('accent_soft')};color:{v('accent_text')};"
                f"border-color:{v('accent_border')};font-weight:bold;}}")

    def _style_grid(self):
        """演出台那份素材库网格的样式（全屏那份见 `_style_lib_full`）。"""
        self.grid.setStyleSheet(
            f"QListWidget{{background:{theme.V('panel2')};"
            f"border:1px solid {theme.V('border')};}}")

    # ================= 全局事件过滤 =================
    def _filter_global_controls(self, obj, ev):
        """全局禁用「滚轮切换」（2026-10-18 用户要求：滚轮误触太烦）。

        下拉框（QComboBox）/ 滑条（QSlider）/ 数值框（QAbstractSpinBox）上的滚轮
        **一律吞掉**，避免"想滚动页面，结果改了分辨率/强度/音量"。

        ⚠ 为什么 `return True` 而不是 `ev.ignore()`：ignore 会把事件冒泡给父级 ⇒
          外面那层 QScrollArea 接着滚，等于"滚一下页面跟着跳"，比误改数值还烦。
        ⚠ 只拦这三类；QScrollArea / QListWidget / QTableWidget 的滚动完全不受影响
          （QScrollBar 是 QAbstractSlider，不是 QSlider，故意不拦）。
        ⚠ 禁用状态的控件不拦：让鼠标"路过"时父级滚动区照常滚。
        """
        # ★ 2026-11-17：只吞「按钮拥有焦点时的空格」——
        #   阻止空格再次触发上一次点击的按钮，但**不碰焦点**，避免窗口激活切换卡顿。
        if ev.type() == QEvent.KeyPress and ev.key() == Qt.Key.Key_Space:
            try:
                if isinstance(QApplication.focusWidget(), QAbstractButton):
                    return True
            except Exception:                                  # noqa: BLE001
                pass
        if ev.type() == QEvent.Wheel:
            try:
                if isinstance(obj, (QComboBox, QSlider, QAbstractSpinBox)) and obj.isEnabled():
                    return True
            except Exception:                                  # noqa: BLE001
                pass
        # ★ S5 #8（用户第 8 条）：「选中此屏」按钮删掉后，选中靠**点块体/标题**触发
        _sid = getattr(obj, "_multi_screen_id", None)
        if _sid and ev.type() == QEvent.MouseButtonPress:
            st = getattr(self, "output_studio", None)
            if st is not None:
                try:
                    st.select_screen(_sid)
                except Exception:                              # noqa: BLE001
                    pass
            return True
        return False

    def _build_ui(self):
        self.main_view = QWidget()
        self.setCentralWidget(self.main_view)

        mv = QVBoxLayout(self.main_view)
        mv.setContentsMargins(6, 6, 6, 4)
        mv.setSpacing(6)

        # ---- 顶部工具条（装入深炭主控条容器，清晰区分导航条） ----
        self._top_bar_frame = QFrame()
        self._top_bar_frame.setObjectName("stageTopBar")
        tb = QHBoxLayout(self._top_bar_frame)
        tb.setContentsMargins(10, 8, 10, 8)
        tb.setSpacing(8)
        from start_button import StartButton
        self.btn_run = StartButton(tr("start"))
        self.btn_run.set_running(self.engine.running)
        self.btn_run.setProperty("_i18nDynamic", True)   # 文本随运行状态变化
        self.btn_run.setMinimumHeight(32)
        self.btn_run.setStyleSheet(
            f"background:{theme.V('live')};color:#fff;"
            f"border:1px solid {theme.V('live_border')};border-radius:6px;"
            f"font-weight:600;padding:4px 16px;")
        self.btn_run.clicked.connect(self.toggle_run)
        tb.addWidget(self.btn_run)

        self._build_playback_controls(tb)
        self.btn_next = QPushButton(tr("next_scene"))
        self.btn_next.setMinimumHeight(32)
        self.btn_next.clicked.connect(self.engine.next_scene)
        tb.addWidget(self.btn_next)

        # Retain the existing synchronized state for settings and live locks.
        self.btn_gpu = QPushButton("GPU 加速", self)
        self.btn_gpu.hide()
        self.btn_gpu.setCheckable(True)
        self.btn_gpu.setMinimumHeight(32)
        self.btn_gpu.setToolTip('用显卡解码 DXV 并加速部分后期效果。不支持时自动使用 CPU。DXV 解码在下次切换素材时生效。')
        self.btn_gpu.toggled.connect(self.set_gpu_decode)
        self._style_gpu_button()
        theme.register(self, self._style_gpu_button)

        # ★ 2026-11-08（用户要求）：多屏输出总开关。关闭时演出台保持原样；
        #   打开后整个演出台切到多屏输出布局（预览工作区 + 图层 + 素材库）。
        self.btn_multi_out = QPushButton("多屏输出", self)
        self.btn_multi_out.hide()
        self.btn_multi_out.setCheckable(True)
        self.btn_multi_out.setMinimumHeight(32)
        self.btn_multi_out.setToolTip("打开多屏输出：上方棋盘格预览，下方保留演出台图层和素材库")
        self.btn_multi_out.toggled.connect(self.toggle_multi_output)
        # ★ 2026-11-09（用户第 7 条）：开启态要和左边「GPU 解码」一个样（蓝底蓝描边），
        #   别再靠文字后面的 "✓" 表示状态。
        self._style_multi_out_button()
        theme.register(self, self._style_multi_out_button)

        # 音源（按钮 + 迷你电平）
        self._audio_sep = QFrame()
        self._audio_sep.setFixedWidth(1)
        self._audio_sep.setAttribute(Qt.WA_StyledBackground, True)
        self._audio_sep.setStyleSheet(f"background:{theme.V('border')};border:none;")
        tb.addWidget(self._audio_sep)
        self.btn_audio = QPushButton("音频与 DJ")
        self.btn_audio.setMinimumHeight(32)
        self.btn_audio.clicked.connect(self.open_audio_dialog)
        tb.addWidget(self.btn_audio)
        self.octave_controls = OctaveControls(self)
        self.octave_controls.hide()
        self.mini_level = MiniLevel()
        tb.addWidget(self.mini_level)


        tb.addStretch(1)
        # ---- 右端：工具入口 ----
        # ★ 2026-09-27 收纳（用户选）：主题 / 语言 / 快捷键 / 关于 →「⋯ 更多」。
        # ★ 2026-09-28 再收纳（用户要求）：「🎵 音乐曲库 / 曲风映射」也挪去第 2 个界面
        #   「曲库 · 曲风」—— 它们属于"演出前准备"，不该占着现场工具条。
        #   现在工具条 = [开始|黑场|冻结|暂停自动|下一素材] │ [音源 电平] │ [GPU 解码] │ [⋯ 更多]

        # 主题按钮保留为**隐藏控件**：`_sync_theme_btn()` 仍要靠它同步文案，
        # ⋯ 菜单里的「主题」动作转发到它 ⇒ 行为与原来逐字一致（不是重写一遍逻辑）。
        self.btn_theme = QPushButton(T("亮色") if theme.current() == "dark" else T("暗色"), self)
        self.btn_theme.setProperty("_i18nDynamic", True)   # 随主题/语言变化，动态重建
        self.btn_theme.setToolTip("切换亮色/暗色主题")
        self.btn_theme.clicked.connect(self.toggle_theme)
        self.btn_theme.hide()

        # ★ 用户反馈（2026-09-27）：① 光一个「⋯」不知道是什么 ⇒ 写成「⋯ 更多」；
        #   ② **不能**跟「音乐曲库 / 曲风映射」并排 —— 那两个是**曲库工具**，
        #   这里是**主题 / 语言 / 快捷键 / 关于**这类设置项，放一起会被误当成同一组。
        #   所以中间加一条竖分隔线，让它单独成组、落在最右。
        more_sep = QFrame()
        more_sep.setFixedWidth(1)
        more_sep.setAttribute(Qt.WA_StyledBackground, True)
        more_sep.setStyleSheet(f"background:{theme.V('border')};border:none;")
        self._more_sep = more_sep
        tb.addWidget(more_sep)
        self.btn_more = QPushButton("⋯ 更多")
        self.btn_more.setMinimumHeight(32)
        self.btn_more.setToolTip('日志、数据管理与关于')
        self._more_menu = QMenu(self)
        self.btn_settings = QPushButton("设置")
        self.btn_settings.setMinimumHeight(32)
        self._settings_menu = QMenu(self.btn_settings)
        self.btn_settings.setMenu(self._settings_menu)
        tb.addWidget(self.btn_settings)
        self.act_theme = self._settings_menu.addAction("")
        self.act_theme.triggered.connect(lambda: self.btn_theme.click())
        self._lang_menu = self._settings_menu.addMenu(tr("language"))
        self.act_lang_zh = self._lang_menu.addAction("中文")
        self.act_lang_zh.setCheckable(True)
        self.act_lang_zh.triggered.connect(lambda: self.switch_lang(0))
        self.act_lang_en = self._lang_menu.addAction("English")
        self.act_lang_en.setCheckable(True)
        self.act_lang_en.triggered.connect(lambda: self.switch_lang(1))
        self._settings_menu.addSeparator()
        self.act_hotkey = self._settings_menu.addAction(tr("hotkeys"))
        self.act_hotkey.triggered.connect(self.open_hotkeys)
        # ★ 2026-10-18 用户要求：加「导出全部日志…」—— 现场出问题时不折腾用户找目录，
        #   导出脱敏摘要，不包含用户配置。
        self.act_export_logs = self._more_menu.addAction(T("导出全部日志…"))
        self.act_data = self._more_menu.addAction("打开数据文件夹")
        self.act_data.triggered.connect(self._open_data_dir)
        self.act_data_management = self._more_menu.addAction(T("数据管理…"))
        from data_management import open_data_management
        self.act_data_management.triggered.connect(lambda: open_data_management(self))
        self.act_export_logs.setToolTip(T("打包脱敏日志摘要，不含配置文件"))
        self.act_export_logs.triggered.connect(self.export_logs)
        self.act_about = self._more_menu.addAction(tr("about"))
        self.act_about.setToolTip(T("版本信息、第三方组件、反馈渠道"))
        self.act_about.triggered.connect(self.open_about)
        # ★ 码表入口**只从第 4 个页签进**（用户明确：2026-10「更多里面的删了」）。
        #   原来这里有一个「码表（演出端）…」弹窗项，已删除 —— 不要再加回来。
        from dj_monitor import Controls
        from release_center import install as install_release_center
        self._dj_controls = Controls(self, tb)
        install_release_center(self, self._more_menu)
        self.btn_more.setMenu(self._more_menu)
        tb.addWidget(self.btn_more)
        self._stage_toolbar = tb            # #11：单屏时三开关要挂在它末尾
        self._sync_more_menu()
        self._style_top_bar()
        theme.register(self, self._style_top_bar)
        mv.addWidget(self._top_bar_frame)

        # ---- 主区（两界面容器，见 _build_pages）----
        main_split = QSplitter(Qt.Horizontal)
        main_split.setHandleWidth(6)
        left_split = QSplitter(Qt.Vertical)
        left_split.setHandleWidth(6)

        self.layers_panel = LayerStackPanel(self)          # 红 + 黄
        left_split.addWidget(self.layers_panel)
        # ★ 2026-11-09（用户第 10 条）：多屏模式下**每块屏一个图层栈**。
        #   `layers_panel` 永远是"主屏那一份"（启动即存在，其它代码都靠它）；
        #   其余屏幕的栈按需创建，存在 `_screen_panels[sid]`，退出多屏时销毁。
        self._screen_panels = {}
        # 行高在所有屏的栈之间保持同步（在 B 块里拖行高，A 块也要变；块高跟着重算）
        try:
            self.layers_panel.row_height_changed.connect(self._on_panel_row_height)
        except Exception:                                         # noqa: BLE001
            pass

        # 演出台 = 图层 + 预览 + 素材库。
        # ★ 2026-09-28 用户要求把素材库**留在主界面**：「不然我怎么手动添加素材」——
        #   而且素材库与图层同页，才能把缩略图**直接拖进图层**（跨页拖拽在 Qt 里做不到）。
        bottom = QSplitter(Qt.Horizontal)
        bottom.setHandleWidth(6)
        self.preview_panel = PreviewPanel(self)            # 绿
        bottom.addWidget(self.preview_panel)
        self.library_panel = self._build_library()         # 蓝
        bottom.addWidget(self.library_panel)
        bottom.setSizes([560, 520])
        left_split.addWidget(bottom)
        left_split.setSizes([430, 380])
        # 保存演出台原始布局控件：多屏输出开关关闭时原样恢复
        self._stage_left_split = left_split
        self._stage_bottom = bottom
        main_split.addWidget(left_split)

        right = QWidget()
        right.setMinimumWidth(300)
        right.setMaximumWidth(430)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(4)
        # ★ 2026-11-09（用户第 11 条）：多屏模式下这块右侧设置要按"该屏边框色"描一圈，
        #   改用轻量自绘 _BorderFrame，选屏换色时只重绘边框，绝不触发整列 setStyleSheet re-polish。
        right_frame = _BorderFrame(bg_token="card")
        right_frame.setObjectName("stageRightFrame")
        # ★ S8 #13：右侧列收紧（304/434 → 288/410），压低"预览与设置之间的缝"
        right_frame.setMinimumWidth(288)
        right_frame.setMaximumWidth(410)
        _rf = QVBoxLayout(right_frame)
        _rf.setContentsMargins(6, 6, 6, 6)
        _rf.setSpacing(4)
        # 多屏模式的作用域提示（复制屏幕时显示"请选择原屏幕 xxx"）
        self.lbl_multi_scope = QLabel("")
        self.lbl_multi_scope.setWordWrap(True)
        self.lbl_multi_scope.setStyleSheet("font-weight:600;padding:3px 6px;")
        self.lbl_multi_scope.hide()
        scope_row = QHBoxLayout()
        scope_row.addWidget(self.lbl_multi_scope, 1)
        self.btn_follow_global = QPushButton("恢复跟随全局")
        self.btn_follow_global.hide()
        self.btn_follow_global.clicked.connect(self._confirm_follow_global)
        scope_row.addWidget(self.btn_follow_global)
        rv.addLayout(scope_row)
        right_scroll = QScrollArea()
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_scroll.setWidgetResizable(True)
        right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        right_scroll.setObjectName("stageSettingsScroll")
        self.settings = SettingsPanel(self)                # 白：行为模式/效果/逐拍
        right_scroll.setWidget(self.settings)
        rv.addWidget(right_scroll, 1)
        self.output_panel = OutputPanel(self)              # 右下角：输出设置
        # ★ S3 #5（用户第 5 条）：「屏幕设置」一栏 —— 选中切分屏幕时出现，
        #   和「画面效果 / 性能 / 输出设置」同级（都在右侧同一列），放该屏的 UV/源屏/分辨率。
        #   ⚠ 它和输出设置都挂在 `right_frame` 上（**不是** `right` 内部）：
        #     复制屏/切分屏要把上面那组设置整块置灰，但这块必须仍然可编辑。
        self.screen_setup_box = self._build_screen_setup_box()
        _rf.addWidget(right, 1)
        # ★ V3（用户第 3 条）：**性能 + 输出设置**合并成右下角独立一块（不带屏幕色描框）；
        #   单路时「屏幕设置（源屏/分辨率/UV）」也在这块里。
        self.bottom_right_box = QWidget()
        _brl = QVBoxLayout(self.bottom_right_box)
        _brl.setContentsMargins(0, 0, 0, 0)
        _brl.setSpacing(4)
        self._bottom_right_layout = _brl
        _brl.addWidget(self.screen_setup_box, 0)
        _brl.addWidget(self.output_panel, 0)
        _rf.addWidget(self.bottom_right_box, 0)
        main_split.addWidget(right_frame)
        main_split.setSizes([1150, 360])
        # 记住这两块：多屏模式下要把它们搬进多屏页（同一个对象，不复制）
        self._stage_right = right
        self._stage_right_frame = right_frame
        self._stage_main_split = main_split
        self._build_pages(main_split)
        mv.addWidget(self.pages, 1)
        # ★ #11：单屏启动即把三开关收进容器并挂到工具栏末尾
        try:
            self._build_preview_toggles()
            self._place_preview_toggles(False)
        except Exception:                                          # noqa: BLE001
            pass

        # ---- 状态栏 ----
        sb = QStatusBar()
        sb.setContentsMargins(6, 2, 18, 4)
        self.setStatusBar(sb)
        self.lbl_status = QLabel(tr("ready"))
        self.lbl_section = LiveSectionLabel()
        self.lbl_bpm = QLabel("BPM --")
        self.lbl_energy = QLabel(tr("energy") + " --")
        self.lbl_cpu = QLabel("CPU --")
        self.lbl_warn = QLabel("")
        self.lbl_warn.setStyleSheet(f"color:{theme.V('danger')};font-weight:bold;")
        self.btn_skip_verification = QPushButton(T("跳过校验"))
        self.btn_skip_verification.setObjectName("skipImportVerification")
        self.btn_skip_verification.setToolTip(T("仅跳过本次导入的视频内容校验，直接使用已有伴随分析。请确认素材与伴随文件对应；稍后可在数据管理中重新校验。"))
        self.btn_skip_verification.clicked.connect(self._skip_import_verification)
        self.btn_skip_verification.hide()
        for w in (self.lbl_status, self.lbl_warn, self.btn_skip_verification,
                  self.lbl_section, self.lbl_bpm, self.lbl_energy, self.lbl_cpu):
            sb.addPermanentWidget(w)
        self._style_statusbar()
        theme.register(self, self._style_statusbar)

        # ★ 播放高亮（图层里正在用的素材打金黄底）改由**独立定时器**刷新：
        #   以前它挂在 _update_preview 里（每 6 帧一次），而那条路只在**预览帧到达**时跑 ——
        #   换页 / 关预览 / 引擎不产帧时高亮就整个不动了（用户反馈过）。
        self._hl_timer = QTimer(self)
        self._hl_timer.timeout.connect(self._tick_playing_highlight)
        self._hl_timer.start(1000)
        self.engine.frame_ready.connect(self._on_engine_frame)
        try:
            self.engine.native_display_changed.connect(
                self._on_native_display_changed)
        except Exception:                                      # noqa: BLE001
            pass
        self.refresh_grid()
        self.refresh_all_layer_blocks()
        self._fill_tag_combo()
        self.preview_panel.chk_hud.setChecked(bool(self.cfg["ui"].get("hud", True)))
        self.preview_panel._sync_overlays()
        self.preview_panel.chk_hud.toggled.connect(
            lambda s: self.engine_cfg("ui", "hud", bool(s)))

    # ================= 两界面（演出台 / 素材·曲库·曲风）=================
    def _style_page_buttons(self):
        """两界面页签样式（主题感知；注册进 theme，切亮暗时重设）。"""
        v = theme.V
        for b in getattr(self, "_page_btns", []):
            b.setStyleSheet(
                f"QPushButton{{padding:7px 14px;border:none;border-bottom:2px solid transparent;"
                f"background:transparent;color:{v('muted')};border-radius:0;}}"
                f"QPushButton:hover{{background:transparent;color:{v('text')};"
                f"border-bottom-color:{v('border')};}}"
                f"QPushButton:checked{{background:transparent;color:{v('text')};"
                f"border-bottom:2px solid {v('accent_border')};font-weight:600;}}")

    def _build_pages(self, show_split):
        """★ 主区拆成**两界面**（`QStackedWidget`），共用同一个引擎。

        为什么拆（用户反馈「看起来乱乱的」）：演出控制与素材整理是**两个完全不同的
        场合**（现场 / 演出前准备），混在一屏里互相挤。拆开后每页都能占满宽度，
        页签常显、一键来回切。
        """
        self.pages = QStackedWidget()

        # ---- 页签条（常显）----
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 0, 10, 0)
        bar.setSpacing(2)
        self._page_group = QButtonGroup(self)
        self._page_btns = []
        for i, (txt, tip) in enumerate((
                ("演出台", "现场：预览 / 图层 / 效果 / 输出"),
                ("素材库", "全屏管理素材：搜索 / 筛选 / 导入 / 扫描素材（演出台那份原样不动）"),
                ("音乐曲库", "演出前准备：导入音乐 + 扫描分析（指纹 / 节拍网格 / 能量段落）"),
                ("码表", "演出前准备：管理 .ercue 码表（查看 / 添加 / 删除 / 定位）"))):
            b = QPushButton(T(txt))
            b.setCheckable(True)
            b.setMinimumHeight(28)
            b.setToolTip(T(tip))
            b.clicked.connect(lambda _c=False, ii=i: self.switch_page(ii))
            self._page_group.addButton(b, i)
            self._page_btns.append(b)
            bar.addWidget(b)
        # ★ 2026-11-11（用户）：把「配置 / 配置管理 / 画面设置 / 预览 / HUD」
        #   放到**码表页签后面**（页签行常显，单屏也能直接切配置）。
        #   多屏时这一组隐藏，改由 `_top_bar_host` 里的 OutputStudio 顶栏显示。
        self._preview_toolbar_host = QWidget()
        _ph = QHBoxLayout(self._preview_toolbar_host)
        _ph.setContentsMargins(10, 0, 0, 0)
        _ph.setSpacing(6)
        self._preview_toolbar_host.hide()
        bar.addWidget(self._preview_toolbar_host, 0)
        # ★ 2026-11-09（用户第 1 条）：多屏控制条的**落脚点**。
        #   页签行是常显的 ⇒ 这里平时是空容器（`hide()` + 零尺寸，看不见也点不到），
        #   打开多屏输出时把 `OutputStudio.top_bar` 这一个控件搬进来（stretch 之前）。
        self._top_bar_host = QWidget()
        _host = QHBoxLayout(self._top_bar_host)
        _host.setContentsMargins(10, 0, 0, 0)
        _host.setSpacing(6)
        self._top_bar_host.hide()
        bar.addWidget(self._top_bar_host, 0)
        bar.addStretch(1)
        self._style_page_buttons()
        theme.register(self, self._style_page_buttons)
        self.main_view.layout().addLayout(bar)

        # ---- 第 1 页：演出台（图层 + 预览 + 设置 + 输出，原样）----
        p1 = QWidget()
        l1 = QVBoxLayout(p1)
        l1.setContentsMargins(0, 0, 0, 0)
        # 演出台内部再用一个 QStackedWidget：正常布局 / 多屏输出布局
        self.perf_stack = QStackedWidget()
        self.perf_stack.addWidget(show_split)
        l1.addWidget(self.perf_stack)
        self.pages.addWidget(p1)

        # ---- 第 2 页：素材库（**全屏副本**；演出台那份原样不动）----
        self.pages.addWidget(self._build_library_page())

        # ---- 第 3 页：曲库 · 曲风（演出前准备；素材库在演出台）----
        p2 = QWidget()
        l2 = QVBoxLayout(p2)
        l2.setContentsMargins(12, 12, 12, 12)
        l2.setSpacing(8)
        # ★ 标题行（2026-10-30 用户「大砍刀」：右上角的「曲风映射…」按钮已删除）
        head = QHBoxLayout()
        t2 = QLabel(T("音乐曲库"))
        t2.setStyleSheet("font-weight:600;font-size:18px;color:" + theme.V("text") + ";")
        head.addWidget(t2)
        head.addStretch(1)
        l2.addLayout(head)
        self.lbl_p2_desc = QLabel(T(
            '导入音乐并扫描 BPM、节拍网格和能量段落。'))
        self.lbl_p2_desc.setWordWrap(True)
        self.lbl_p2_desc.setStyleSheet("color:" + theme.V("muted") + ";font-size:12px;")
        l2.addWidget(self.lbl_p2_desc)
        # ★ 用户要求：曲库管理**从弹窗改成整页**，左边加排序/筛选（见 MusicLibraryPanel）。
        #   ⚠ 面板的成员名与旧弹窗刻意对齐（refresh/progress/lbl/btn_scan/list）⇒
        #     主窗口里那些「扫描进度 / 刷新列表」的代码直接复用，并把 music_dialog 指过来。
        self.music_panel = MusicLibraryPanel(self)
        self.music_dialog = self.music_panel
        # ⚠ stretch=1 且**后面不能再有 addStretch**（否则面板只拿一半高度）
        l2.addWidget(self.music_panel, 1)
        self.lbl_p2_stat = QLabel("")
        self.lbl_p2_stat.setStyleSheet("color:" + theme.V("muted") + ";font-size:11px;")
        l2.addWidget(self.lbl_p2_stat)
        self.pages.addWidget(p2)
        self._sync_p2_stat()

        # ---- 第 4 页：码表管理（2026-10 用户要求：与演出台/素材库/曲库并列的独立页签）----
        self.pages.addWidget(self._build_cue_page())

        try:
            idx = int(self.cfg["ui"].get("page", 0) or 0)
        except Exception:                                         # noqa: BLE001
            idx = 0
        if idx == 4:
            idx = 0            # v24 的输出页已合并成演出台开关，旧页码回演出台
        # ⚠ 上界是 3（四页：演出台 / 素材库 / 曲库·曲风 / 码表）。老配置里的值一律钳回合法范围，
        #   否则 setCurrentIndex 会切到不存在的页，界面一片空白。
        self.switch_page(idx if 0 <= idx <= 3 else 0, save=False)

    # ================= 多屏输出总开关（2026-11-08 用户要求） =================
    def _build_multi_stage(self):
        return self._multi_ctrl._build_multi_stage()

    def _on_studio_selection(self, sid=""):
        return self._multi_ctrl._on_studio_selection(sid)

    def _flush_studio_selection(self):
        return self._multi_ctrl._flush_studio_selection()

    # ---------- 用户第 10 条：每屏一块图层配置块 ----------
    def _panel_for_screen(self, s, cfg):
        return self._multi_ctrl._panel_for_screen(s, cfg)

    @staticmethod
    def _ensure_panel_rows(p):
        return MultiStageController._ensure_panel_rows(p)

    def _fit_block_height(self, blk, panel):
        return self._multi_ctrl._fit_block_height(blk, panel)

    def _block_column(self, screen, cfg):
        return self._multi_ctrl._block_column(screen, cfg)

    def _screen_block_info(self, cfg, screen):
        return self._multi_ctrl._screen_block_info(cfg, screen)

    def _snapshot_layer_panel_style(self, panel):
        return self._multi_ctrl._snapshot_layer_panel_style(panel)

    def _restore_layer_panel_style(self, panel):
        return self._multi_ctrl._restore_layer_panel_style(panel)

    def _make_screen_block(self, s, cfg, all_ids, panel):
        return self._multi_ctrl._make_screen_block(s, cfg, all_ids, panel)

    def _toggle_screen_layer(self, screen, lid, on):
        return self._multi_ctrl._toggle_screen_layer(screen, lid, on)

    # ---------- 块区高度：默认按块数自动分配 ----------
    def _on_block_vsplit_moved(self, *_a):
        return self._multi_ctrl._on_block_vsplit_moved(*_a)

    #: 用户拖过分隔条后记下的比例 {sid: p}（切配置/退出多屏时清空）
    _blocks_split_ratio = None

    def _block_sid(self, wdg):
        return self._multi_ctrl._block_sid(wdg)

    def _record_block_ratios(self):
        return self._multi_ctrl._record_block_ratios()

    @staticmethod
    def _distribute_by_ratio(weights, target, lo=150, hi=320, rounds=3):
        return MultiStageController._distribute_by_ratio(weights, target, lo, hi, rounds)

    def _natural_block_h(self, blk):
        return self._multi_ctrl._natural_block_h(blk)

    def _apply_block_ratios(self):
        return self._multi_ctrl._apply_block_ratios()

    def _on_blocks_split_moved(self, *_a):
        return self._multi_ctrl._on_blocks_split_moved(*_a)

    def _fill_main_block(self):
        return self._multi_ctrl._fill_main_block()

    def _on_blocks_cols_moved(self, *_a):
        return self._multi_ctrl._on_blocks_cols_moved(*_a)

    def _on_blocks_split_config_switch(self, *_a):
        return self._multi_ctrl._on_blocks_split_config_switch(*_a)

    def _auto_size_blocks_split(self, force=False):
        return self._multi_ctrl._auto_size_blocks_split(force)

    def _on_panel_row_height(self, h):
        return self._multi_ctrl._on_panel_row_height(h)

    def _flush_pending(self):
        return self._multi_ctrl._flush_pending()

    def _rebuild_multi_blocks(self, force=False):
        return self._multi_ctrl._rebuild_multi_blocks(force)

    def _refresh_block_styles(self, cfg):
        return self._multi_ctrl._refresh_block_styles(cfg)

    def _restore_stage_panels(self):
        return self._multi_ctrl._restore_stage_panels()

    def _detach_library_from_float(self):
        return self._multi_ctrl._detach_library_from_float()

    def _move_panels_to_multi(self):
        return self._multi_ctrl._move_panels_to_multi()

    def _debounce_commit(self, spin, slot):
        return self._multi_ctrl._debounce_commit(spin, slot)

    def _build_screen_setup_box(self):
        return self._multi_ctrl._build_screen_setup_box()

    def _fill_screen_setup(self, cfg, screen):
        return self._multi_ctrl._fill_screen_setup(cfg, screen)

    def _open_crop_dialog(self):
        return self._multi_ctrl._open_crop_dialog()

    def _on_screen_setup_changed(self, *_a):
        return self._multi_ctrl._on_screen_setup_changed(*_a)

    def _place_perf_section(self, to_bottom):
        return self._multi_ctrl._place_perf_section(to_bottom)

    def _refresh_output_name_labels(self):
        return self._multi_ctrl._refresh_output_name_labels()

    def _build_preview_toggles(self):
        return self._multi_ctrl._build_preview_toggles()

    def _build_preview_overlay(self):
        return self._multi_ctrl._build_preview_overlay()

    def _refresh_single_cfg_combo(self):
        return self._multi_ctrl._refresh_single_cfg_combo()

    def _on_single_config_combo(self, idx):
        return self._multi_ctrl._on_single_config_combo(idx)

    def _apply_output_config_selection(self, cid):
        return self._multi_ctrl._apply_output_config_selection(cid)

    def _apply_active_output_config_single(self):
        return self._multi_ctrl._apply_active_output_config_single()

    def _after_output_configs_changed(self):
        return self._multi_ctrl._after_output_configs_changed()

    def _single_cfg_new(self):
        return self._multi_ctrl._single_cfg_new()

    def _single_cfg_duplicate(self):
        return self._multi_ctrl._single_cfg_duplicate()

    def _single_cfg_rename(self):
        return self._multi_ctrl._single_cfg_rename()

    def _single_cfg_delete(self):
        return self._multi_ctrl._single_cfg_delete()

    def _position_preview_overlay(self, *_a):
        return self._multi_ctrl._position_preview_overlay(*_a)

    def _sync_preview_overlay_visibility(self, *_a):
        return self._multi_ctrl._sync_preview_overlay_visibility(*_a)

    def _place_preview_toggles(self, multi):
        return self._multi_ctrl._place_preview_toggles(multi)

    def _sync_multi_right(self, *_a):
        return self._multi_ctrl._sync_multi_right(*_a)

    def _host_top_bar(self, on):
        return self._multi_ctrl._host_top_bar(on)

    def toggle_multi_output(self, on, startup=False):
        return self._multi_ctrl.toggle_multi_output(on, startup)

    def _build_cue_page(self):
        """第 4 页：码表管理（列表 + 添加/删除/定位/刷新 + 双击详情 + 右键绑图层）。

        ⚠ 面板在 `src/cue_page.py`：主窗已经 5 千行，不再往这里堆；
          失败必须可见（不许静默把界面变成白板）。
        """
        try:
            import cue_page
            self.cue_panel = cue_page.CueSheetPanel(self)
        except Exception as e:                                    # noqa: BLE001
            w = QWidget()
            lv = QVBoxLayout(w)
            lv.setContentsMargins(12, 12, 12, 12)
            lv.addWidget(QLabel(Tf("码表页加载失败：{}", "%s: %s"
                                   % (type(e).__name__, e))))
            lv.addStretch(1)
            self.cue_panel = w
        return self.cue_panel

    def _build_library_page(self):
        """第 2 页：**全屏素材库**（演出台那份原样不动，这里是复制出来的一份）。

        ★ 用户要求：页签做成「演出台 / 素材库 / 曲库·曲风」，演出台的素材库不要动，
          在素材库页**再复制一个出来**，相当于有个能全屏操作的地方。

        ⚠ 两页**共用同一套筛选状态**（类型/角色/标签/搜索词）：任何一个控件改了都会
          同步到另一页（`_sync_lib_controls`），否则两页显示不一致会更迷惑。
        ⚠ 跨页拖拽在 Qt 里要求两端同时可见 ⇒ **拖素材进图层仍然只能在演出台做**；
          这一页给的是：搜索 / 筛选 / 导入 / 双击播放到当前图层 / 右键菜单。
        """
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        t = QLabel(T("素材库"))
        t.setStyleSheet("font-weight:600;font-size:18px;color:" + theme.V("text") + ";")
        lay.addWidget(t)
        self.lbl_lib2_desc = QLabel(T(
            '双击素材发送到当前图层。拖放请在演出台操作。'))
        self.lbl_lib2_desc.setWordWrap(True)
        self.lbl_lib2_desc.setStyleSheet("color:" + theme.V("muted") + ";font-size:12px;")
        lay.addWidget(self.lbl_lib2_desc)

        # ---- 筛选条（与演出台同一套状态）----
        fbar = QHBoxLayout()
        self.kind_group2 = QButtonGroup(self)
        for i, name in enumerate(("全部", "图片", "视频")):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setFixedHeight(24)
            b.clicked.connect(lambda _c=False, ii=i: self.set_kind_filter(ii))
            self.kind_group2.addButton(b, i)
            fbar.addWidget(b)
        # 「分类」放在动态/角色之前：全部 / 常用 / 已排除 / 未扫描 / 文件丢失
        # （每项带当前数量；两页共用 cat_filter 与最近一次计数）
        fbar.addWidget(QLabel("分类"))
        self.cat_combo2 = self._make_lib_category_combo()
        fbar.addWidget(self.cat_combo2, 0)
        # ★ 2026-10-30 用户「大砍刀」：标签筛选按钮删除后，**动态筛选必须留着**
        #   （用户第 1 时间就问「素材的动态选择过滤怎么没了」—— 动态扫描留着就是为了筛）。
        #   这里给一个专用下拉：全部 / 低动态 / 中动态 / 高动态 / 频闪。
        fbar.addWidget(QLabel("动态"))
        self.dyn_combo2 = ArrowComboBox()
        self.dyn_combo2.addItems(["全部", DYNAMIC_LOW, DYNAMIC_MID,
                                 DYNAMIC_HIGH, DYNAMIC_FLICKER])
        self.dyn_combo2.setToolTip(_FILTER_TIP)
        self.dyn_combo2.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.dyn_combo2.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.dyn_combo2.currentIndexChanged.connect(self.set_dyn_filter)
        fbar.addWidget(self.dyn_combo2, 0)
        fbar.addWidget(QLabel("角色"))
        self.role_combo2 = ArrowComboBox()
        self.role_combo2.addItems(["全部", "前景", "背景"])
        self.role_combo2.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.role_combo2.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.role_combo2.currentIndexChanged.connect(self.set_role_filter)
        fbar.addWidget(self.role_combo2, 0)
        fbar.addWidget(QLabel("数量:"))
        self.lbl_lib_count2 = QLabel("0")
        fbar.addWidget(self.lbl_lib_count2)
        fbar.addStretch(1)      # 同上：紧凑左对齐，别把下拉拉到满屏宽
        lay.addLayout(fbar)

        # ---- 搜索 + 导入 + 打标 ----
        sbar = QHBoxLayout()
        self.search_box2 = QLineEdit()
        self.search_box2.setPlaceholderText("搜索文件名 / 标签")
        self.search_box2.setClearButtonEnabled(True)
        # ★ 2026-10-19：改走**防抖**（每敲一键重建整表，千级素材会顿）
        self.search_box2.textChanged.connect(
            lambda t, s=None: self._on_search_debounced(t, self.search_box2))
        sbar.addWidget(self.search_box2, 1)
        b1 = QPushButton(tr("import_folder"))
        b1.clicked.connect(self.import_folder)
        b2 = QPushButton(tr("import_files"))
        b2.clicked.connect(self.import_files)
        b3 = QPushButton("扫描素材")
        b3.setToolTip('后台扫描素材标签，支持继续扫描。')
        b3.clicked.connect(lambda: self.scan_tags())
        self.btn_scan_compact = b3          # ★ 未打标素材存在时绿色呼吸
        from scan_review import open_review
        review = QPushButton(T("异常素材"))
        review.setObjectName("scanIssuesButton")
        review.clicked.connect(lambda: open_review(self))
        for b in (b1, b2, b3, review):
            sbar.addWidget(b)
        lay.addLayout(sbar)

        # ---- 大网格 ----
        self.grid_full = LibraryGrid(self)
        self.grid_full.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.grid_full.remove_from_layer.connect(self.remove_from_all_layers)
        self.grid_full.files_dropped.connect(self._import_paths)
        self.grid_full.apply_thumb_size(int(self.cfg["ui"].get("thumb_size", 1)))
        lay.addWidget(self.grid_full, 1)
        self._setup_preview()
        self._lib_full_dirty = True
        self._style_lib_full()
        theme.register(self, self._style_lib_full)
        return w

    def _style_lib_full(self):
        """全屏素材库网格的样式（主题感知）。"""
        try:
            self.grid_full.setStyleSheet(
                f"QListWidget{{background:{theme.V('panel2')};"
                f"border:1px solid {theme.V('border')};}}")
        except Exception:                                         # noqa: BLE001
            pass

    def _on_search_debounced(self, text, src):
        """搜索防抖：180ms 内连续输入只真正刷新一次。

        旧行为是 `textChanged` 直连 `_on_search_changed` —— 每敲一个键就重建整张表
        （千级素材时每次几十毫秒），连着敲五个字就卡五下。
        失败时**降级直达**（宁可慢，也不能把搜索搞坏）。
        """
        try:
            self._search_pending = (text, src)
            t = getattr(self, "_search_timer", None)
            if t is None:
                from PySide6.QtCore import QTimer
                t = QTimer(self)
                t.setSingleShot(True)
                t.setInterval(180)
                t.timeout.connect(self._apply_search_pending)
                self._search_timer = t
            t.start()
        except Exception:                                        # noqa: BLE001
            self._on_search_changed(text, src)

    def _apply_search_pending(self):
        """防抖到期：把最后一次输入真正应用下去。"""
        p = getattr(self, "_search_pending", None)
        if not p:
            return
        self._search_pending = None
        self._on_search_changed(p[0], p[1])

    def _on_search_changed(self, text=None, src=None):
        """任一页的搜索框改动 ⇒ 写进共享状态、同步另一页、刷新两份网格。

        ⚠ 别用 `hasFocus()` 判断"是谁改的"：两个框都没焦点时（程序化 setText、失焦、
          离屏测试）就永远不会更新 `lib_kw` ⇒ 搜索失效（实测踩到）。这里由信号**显式
          把来源控件传进来**（`textChanged` 连接处带 `src=`）。
        """
        if src is not None:
            self.lib_kw = text or ""
        else:
            for ed in (getattr(self, "search_box", None),
                       getattr(self, "search_box2", None)):
                if ed is not None and ed.text() != getattr(self, "lib_kw", ""):
                    self.lib_kw = ed.text() or ""
                    break
        self.refresh_grid()

    def _make_lib_category_combo(self):
        """创建「分类」下拉（两页同序：全部/常用/已排除/未扫描/文件丢失 + 数量）。"""
        cb = ArrowComboBox()
        cb.setToolTip(_LIB_CATEGORY_TIP)
        cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        cb.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        counts = getattr(self, "_lib_cat_counts", (0,) * LIB_CATEGORY_COUNT)
        for i, label in enumerate(LIB_CATEGORY_LABELS):
            n = int(counts[i]) if i < len(counts) else 0
            cb.addItem(f"{T(label)} ({n})")
            cb.setItemData(i, label, i18n._ITEM_ROLE)
        cb.currentIndexChanged.connect(self.set_cat_filter)
        return cb

    def _apply_lib_category_labels(self):
        """按当前语言与最近一次计数刷新两页「分类」下拉文案（不重新扫描磁盘）。"""
        counts = getattr(self, "_lib_cat_counts", (0,) * LIB_CATEGORY_COUNT)
        cf = int(getattr(self, "cat_filter", 0) or 0)
        for cb in (getattr(self, "cat_combo", None), getattr(self, "cat_combo2", None)):
            if cb is None:
                continue
            cb.blockSignals(True)
            try:
                for i, label in enumerate(LIB_CATEGORY_LABELS):
                    if i >= cb.count():
                        continue
                    n = int(counts[i]) if i < len(counts) else 0
                    cb.setItemText(i, f"{T(label)} ({n})")
                    cb.setItemData(i, label, i18n._ITEM_ROLE)
                cb.setCurrentIndex(max(0, min(cb.count() - 1, cf)))
            finally:
                cb.blockSignals(False)

    def _apply_lib_category_counts(self, counts):
        """由媒体工作流在刷新网格时调用：保存计数并统一更新两页的下拉文案。"""
        self._lib_cat_counts = tuple(int(n) for n in counts)
        self._apply_lib_category_labels()

    def _sync_lib_controls(self):
        """把共享的筛选状态镜像到**两页**的控件上（避免两页显示不一致）。"""
        try:
            kf = int(self.kind_filter)
            rf = int(self.role_filter)
            for grp in (getattr(self, "kind_group", None), getattr(self, "kind_group2", None)):
                if grp is None:
                    continue
                for i, b in enumerate(grp.buttons()):
                    b.blockSignals(True)
                    b.setChecked(i == kf)
                    b.blockSignals(False)
            for cb in (getattr(self, "role_combo", None), getattr(self, "role_combo2", None)):
                if cb is None:
                    continue
                cb.blockSignals(True)
                cb.setCurrentIndex(max(0, min(cb.count() - 1, rf)))
                cb.blockSignals(False)
            # 动态筛选：两页共用同一个 `dyn_filter`（0~4 对应 全部/低/中/高/频闪）
            # 兼容旧代码直接写 5/6（旧动态下拉的 已排除/未扫描）：转成新分类状态。
            df = int(getattr(self, "dyn_filter", 0) or 0)
            if df in (5, 6):
                self.cat_filter = (LIB_CAT_EXCLUDED if df == 5
                                   else LIB_CAT_UNSCANNED)
                self.dyn_filter = 0
                df = 0
            df = max(0, min(4, df))
            for cb in (getattr(self, "dyn_combo", None), getattr(self, "dyn_combo2", None)):
                if cb is None:
                    continue
                cb.blockSignals(True)
                cb.setCurrentIndex(max(0, min(cb.count() - 1, df)))
                cb.blockSignals(False)
            # 分类筛选：两页共用 cat_filter；文案/数量由最近一次计数刷新
            self._apply_lib_category_labels()
            kw = getattr(self, "lib_kw", "")
            for ed in (getattr(self, "search_box", None), getattr(self, "search_box2", None)):
                if ed is None or ed.text() == kw:
                    continue
                ed.blockSignals(True)
                ed.setText(kw)
                ed.blockSignals(False)
        except Exception:                                         # noqa: BLE001
            pass

    def _sync_p2_stat(self):
        """第 2 页的曲库概况（只读一行）：已导入多少首、其中多少首有节拍网格。"""
        try:
            # ⚠ Config 没有 .get()（只有 __getitem__）—— 记过的坑
            lib = list(self.cfg["music_library"] or [])
            meta = self.cfg["music_meta"] or {}
            with_grid = sum(1 for p in lib
                            if isinstance(meta.get(p), dict) and meta[p].get("grid"))
            self.lbl_p2_stat.setText(Tf(
                '曲库：{} 首 · 已有节拍网格 {} 首',
                len(lib), with_grid))
        except Exception:                                         # noqa: BLE001
            pass

    def switch_page(self, i, save=True):
        """切到页面之一（页签条走这里；码表页也支持外部跳转）。"""
        try:
            self._flush_pending()
        except Exception:                                          # noqa: BLE001
            pass
        try:
            i = max(0, min(3, int(i)))
        except Exception:                                         # noqa: BLE001
            i = 0
        self.pages.setCurrentIndex(i)
        if i == 2 and getattr(self, "_build_badges_dirty", False):
            self.music_panel.refresh()
            self._build_badges_dirty = False
        # ⚠ 全屏素材库那份是"不可见就不填充、先标脏"的（见 refresh_grid）⇒ 切过来时补上
        if i == 1 and getattr(self, "_lib_full_dirty", False):
            try:
                self._populate_grid(self.grid_full, getattr(self, "lbl_lib_count2", None))
                self._lib_full_dirty = False
            except Exception:                                     # noqa: BLE001
                pass
        if i == 0 and getattr(self, "_lib_main_dirty", False):
            try:
                self._populate_grid(self.grid, getattr(self, "lbl_lib_count", None))
                self._lib_main_dirty = False
            except Exception:                                     # noqa: BLE001
                pass
        if getattr(self, "grid_full", None) is not None:
            self._sync_lib_controls()
        # ★ 码表页：切过来才去算「片段」列（要全量读包，启动路径绝不能碰）
        if i == 3:
            panel = getattr(self, "cue_panel", None)
            for fn_name in ("refresh", "ensure_frag_counts"):
                fn = getattr(panel, fn_name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:                             # noqa: BLE001
                        pass
        # ★ 离开输出页（不再有独立输出页）时按预览/输出窗口实际可见性恢复帧消费者
        try:
            self._sync_frame_consumers()
        except Exception:                                         # noqa: BLE001
            pass
        for k, b in enumerate(getattr(self, "_page_btns", [])):
            b.setChecked(k == i)
        if save:
            try:
                if int(self.cfg["ui"].get("page", -1) or -1) != i:
                    self.cfg["ui"]["page"] = i
                    self.cfg.save()
            except Exception:                                     # noqa: BLE001
                pass

    # ================= 浮动素材库 + 收藏夹（2026-11-08） =================
    def _setup_library_float(self):
        """把演出台底部的素材库搬进一个可拖动浮动窗口，并在顶部加收藏夹栏。"""
        if getattr(self, "_lib_float", None) is not None:
            return
        win = _FloatingLibraryWindow(self)
        lay = QVBoxLayout(win)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        bar.addWidget(QLabel("收藏夹"))
        self.fav_combo = QComboBox()
        self.fav_combo.setMinimumWidth(130)
        self.fav_combo.currentIndexChanged.connect(self._on_favorite_changed)
        bar.addWidget(self.fav_combo, 1)
        for text, cb, tip in (
                ("＋新建", self.new_favorite, "新建收藏夹"),
                ("重命名", self.rename_favorite, "重命名当前收藏夹"),
                ("删除", self.delete_favorite, "删除当前收藏夹（不删素材）"),
                ("加入选中", self.add_to_favorite, "把素材库中选中的素材加入当前收藏夹"),
                ("移除", self.remove_from_favorite, "把选中素材从当前收藏夹移除")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(cb)
            bar.addWidget(b)
        self.chk_fav_only = QCheckBox("只看收藏夹")
        self.chk_fav_only.setToolTip('仅显示当前收藏夹的素材')
        self.chk_fav_only.toggled.connect(self._apply_favorite_filter)
        bar.addWidget(self.chk_fav_only)
        lay.addLayout(bar)
        # 把演出台底部那份素材库面板搬进来（同一个对象，筛选状态/拖拽都保留）
        try:
            self.library_panel.setParent(None)
        except Exception:
            pass
        # ★ S7 #12（用户第 12 条）：reparent 之后素材库内容区会塌（控件挤成一行、网格几乎空白）。
        #   根因是它离开 QSplitter 后没有任何尺寸约束：
        #   ① 进度条（thumb_bar）还留着 640×480 的旧尺寸，横在上面把行压扁；
        #   ② 面板 min size 被 `_detach_library_from_float` 清成 0×0，布局可以压到很扁。
        #   这里把它恢复成"和演出台一致"：进度条固定矮、面板给最小尺寸、网格保证最小高度。
        self.library_panel.setMinimumSize(380, 240)
        try:
            tb = getattr(self.library_panel, "thumb_bar", None)
            if tb is None:
                tb = getattr(self, "thumb_bar", None)
            if tb is not None:
                tb.setMaximumHeight(14)
                tb.setMinimumHeight(0)
                tb.hide()
        except Exception:                                          # noqa: BLE001
            pass
        try:
            self.grid.setMinimumHeight(240)
        except Exception:                                          # noqa: BLE001
            pass
        lay.addWidget(self.library_panel, 1)
        self._lib_float = win
        geo = (self.cfg["ui"] or {}).get("library_float")
        try:
            if isinstance(geo, (list, tuple)) and len(geo) == 4:
                win.setGeometry(int(geo[0]), int(geo[1]), max(420, int(geo[2])),
                                max(260, int(geo[3])))
            else:
                win.resize(620, 460)
        except Exception:
            win.resize(620, 460)
        self._refresh_favorites_ui()
        vis = bool((self.cfg["ui"] or {}).get("library_float_visible", False))
        if vis:
            win.show()
        # reparent 后必须显式让布局重算一次（否则控件保持旧几何 ⇒「挤成一行」）
        try:
            self.library_panel.updateGeometry()
            if self.library_panel.layout() is not None:
                self.library_panel.layout().activate()
            win.layout().activate()
            win.resize(max(win.width(), 700), max(win.height(), 520))
        except Exception:                                          # noqa: BLE001
            pass
        # ★ 死代码清理（QA 确认）：这里以前调一个"同步按钮勾选态"的私有方法，
        #   去同步「📚 素材库 / 📚 隐藏素材库」那个开关；但那个开关**在 src/ 里
        #   从来没有被创建过**（4 处使用、0 处创建），整段被 try/except 吞掉。
        #   既然按钮不存在 ⇒ 方法与其调用一并删除，别再让人以为有这个入口。

    def _restore_library_from_float(self):
        """把素材库面板从浮窗**还给演出台**（单屏模式用；多屏下块区本来不放素材库）。

        ★ BUG-C′（QA 抓到）：这段还原逻辑原来只写在 `toggle_library_float()` 的
          `if win.isVisible(): win.hide(); …` 分支里，而 `_FloatingLibraryWindow.closeEvent()`
          （用户点窗口右上角 **X**）走的是 `ev.ignore(); self.hide(); _save_library_float(False)`
          —— **绕过还原** ⇒ 同一个缺陷两条关闭路径行为不一致：单屏下点 X 就把素材库丢了。
          抽成函数给两条路径共用，以后加第三条关闭路径也不会再漏。
        """
        try:
            _multi = bool(getattr(self, "_multi_page", None) is not None
                          and self.perf_stack.currentWidget() is self._multi_page)
            if _multi:
                return          # 多屏：块区不放素材库，保持现状（下次打开由装回逻辑处理）
            self._detach_library_from_float()
            self.library_panel.setParent(None)
            self._stage_bottom.addWidget(self.library_panel)
            self._stage_bottom.setSizes([560, 520])
            self.library_panel.setMinimumSize(0, 0)
        except Exception as e:                                     # noqa: BLE001
            self._log_ui_error("restore_library_from_float", e)

    def toggle_library_float(self):
        try:
            if getattr(self, "_lib_float", None) is None:
                self._setup_library_float()
            win = self._lib_float
            if win.isVisible():
                win.hide()
                # ★ BUG-C / BUG-C′：关窗时要把面板还回演出台（单屏），
                #   具体逻辑在 `_restore_library_from_float()` 里，X 关窗那条路径也调它。
                self._restore_library_from_float()
            else:
                # ★ BUG-A（QA 抓到，`4da9c32` 起就有）：退出多屏时
                #   `_restore_stage_panels()` → `_detach_library_from_float()` 会把
                #   `library_panel` 从浮窗布局里摘掉、塞回演出台的 QSplitter。
                #   这里只 show 不装回去 ⇒ **第二次打开是 700×520 的空窗口**
                #   （只剩「收藏夹」那一条）。所以显示之前无条件装回。
                try:
                    _lay = win.layout()
                    if _lay is not None and _lay.indexOf(self.library_panel) < 0:
                        self.library_panel.setParent(None)
                        _lay.addWidget(self.library_panel, 1)
                    # ★ BUG-D：装回之后必须**恢复最小尺寸**（S7 #12 当初就是靠它防"挤成一行"）。
                    #   `_detach_library_from_float()` 会把它清成 0×0，不补回来的话
                    #   用户把浮窗拖小就能把素材库压扁。
                    self.library_panel.setMinimumSize(380, 240)
                    self.grid.setMinimumHeight(240)
                except Exception as e:                             # noqa: BLE001
                    self._log_ui_error("toggle_library_float.attach", e)
                win.show()
                win.raise_()
                win.activateWindow()
                # ★ S7 #12：每次重新打开都重算一次布局（防止沿用旧几何挤成一行）
                try:
                    self.library_panel.updateGeometry()
                    if self.library_panel.layout() is not None:
                        self.library_panel.layout().activate()
                    win.layout().activate()
                except Exception:                                  # noqa: BLE001
                    pass
            # （原"同步按钮勾选态"那步已删：它同步的按钮从未被创建）
        except Exception:
            pass

    def _save_library_float(self, visible=None):
        try:
            win = getattr(self, "_lib_float", None)
            if win is None:
                return
            ui = self.cfg.data.setdefault("ui", {})
            g = win.geometry()
            ui["library_float"] = [int(g.x()), int(g.y()), int(g.width()), int(g.height())]
            ui["library_float_visible"] = bool(win.isVisible() if visible is None else visible)
            self.cfg.save()
            # （原"同步按钮勾选态"那步已删：它同步的按钮从未被创建）
        except Exception:
            pass

    def _favorites(self):
        ui = self.cfg.data.setdefault("ui", {})
        favs = ui.setdefault("favorites", [])
        if not isinstance(favs, list):
            favs = ui["favorites"] = []
        return favs

    def _active_favorite(self):
        favs = self._favorites()
        aid = str(((self.cfg.data.get("ui") or {}).get("active_favorite") or ""))
        for f in favs:
            if f.get("id") == aid:
                return f
        return None

    def _refresh_favorites_ui(self):
        try:
            favs = self._favorites()
            aid = str(((self.cfg.data.get("ui") or {}).get("active_favorite") or ""))
            self.fav_combo.blockSignals(True)
            self.fav_combo.clear()
            if not favs:
                self.fav_combo.addItem("（还没有收藏夹）", "")
            for f in favs:
                self.fav_combo.addItem(f.get("name") or "收藏夹", f.get("id"))
            idx = self.fav_combo.findData(aid)
            self.fav_combo.setCurrentIndex(max(0, idx))
            self.fav_combo.blockSignals(False)
            self.chk_fav_only.blockSignals(True)
            self.chk_fav_only.setChecked(bool((self.cfg.data.get("ui") or {}).get("favorite_filter", False)))
            self.chk_fav_only.blockSignals(False)
            self._apply_favorite_filter()
        except Exception:
            pass

    def new_favorite(self):
        name, ok = QInputDialog.getText(self, "新建收藏夹", "名称：", text="演出")
        if not ok or not name.strip():
            return
        favs = self._favorites()
        fid = "fav_%d" % (int(time.time() * 1000) & 0x7fffffff)
        favs.append({"id": fid, "name": name.strip(), "clips": []})
        self.cfg.data.setdefault("ui", {})["active_favorite"] = fid
        self.cfg.save()
        self._refresh_favorites_ui()

    def rename_favorite(self):
        f = self._active_favorite()
        if not f:
            return
        name, ok = QInputDialog.getText(self, "重命名收藏夹", "名称：", text=f.get("name") or "")
        if ok and name.strip():
            f["name"] = name.strip()
            self.cfg.save()
            self._refresh_favorites_ui()

    def delete_favorite(self):
        f = self._active_favorite()
        if not f:
            return
        if QMessageBox.question(self, "删除收藏夹",
                                "确定删除「%s」？只删收藏夹，不删素材。" % f.get("name")) != QMessageBox.Yes:
            return
        ui = self.cfg.data.setdefault("ui", {})
        ui["favorites"] = [x for x in self._favorites() if x.get("id") != f.get("id")]
        ui["active_favorite"] = ""
        self.cfg.save()
        self._refresh_favorites_ui()

    def _selected_clip_paths(self):
        paths = []
        for grid in (getattr(self, "grid", None), getattr(self, "grid_full", None)):
            if grid is None:
                continue
            for li in grid.selectedItems():
                if li.isHidden():
                    continue
                it = li.data(Qt.UserRole)
                p = getattr(it, "path", "")
                if p and p not in paths:
                    paths.append(p)
        if not paths:
            # 没有多选时，取当前素材格
            grid = getattr(self, "grid", None)
            li = grid.currentItem() if grid is not None else None
            if li is not None and not li.isHidden():
                it = li.data(Qt.UserRole)
                p = getattr(it, "path", "")
                if p:
                    paths.append(p)
        return paths

    def add_to_favorite(self):
        f = self._active_favorite()
        if not f:
            self.new_favorite()
            f = self._active_favorite()
        if not f:
            return
        paths = self._selected_clip_paths()
        if not paths:
            QMessageBox.information(self, "加入收藏夹", "先在素材库里选中素材，再点「加入选中」。")
            return
        clips = set(f.get("clips") or [])
        clips.update(paths)
        f["clips"] = list(clips)
        self.cfg.save()
        self._apply_favorite_filter()
        self.statusBar().showMessage("已加入收藏夹「%s」：%d 个素材" % (f.get("name"), len(paths)), 4000)

    def remove_from_favorite(self):
        f = self._active_favorite()
        if not f:
            return
        paths = set(self._selected_clip_paths())
        if not paths:
            return
        f["clips"] = [p for p in (f.get("clips") or []) if p not in paths]
        self.cfg.save()
        self._apply_favorite_filter()

    def _on_favorite_changed(self, idx):
        try:
            fid = self.fav_combo.itemData(idx) or ""
            self.cfg.data.setdefault("ui", {})["active_favorite"] = fid
            self.cfg.save()
            self._apply_favorite_filter()
        except Exception:
            pass

    def _apply_favorite_filter(self, *_):
        try:
            f = self._active_favorite()
            only = bool(self.chk_fav_only.isChecked()) if hasattr(self, "chk_fav_only") else False
            self.cfg.data.setdefault("ui", {})["favorite_filter"] = bool(only)
            self.lib_favorite_paths = set(f.get("clips") or []) if (only and f) else None
            self.cfg.save()
            self.refresh_grid()
        except Exception:
            pass

    # ================= 素材悬停实时预览 =================
    def _setup_preview(self):
        if getattr(self, "_preview_card", None) is None:
            self._preview_card = PreviewHoverCard(self)
            self._preview_views = {}
            self._preview_pending = None
            self._preview_pos = None
            self._preview_hover_timer = QTimer(self)
            self._preview_hover_timer.setSingleShot(True)
            self._preview_hover_timer.setInterval(450)
            self._preview_hover_timer.timeout.connect(self._show_preview_pending)
        for attr in ("grid", "grid_full"):
            g = getattr(self, attr, None)
            if g is None:
                continue
            try:
                vp = g.viewport()
                if vp in self._preview_views:
                    continue
                g.setMouseTracking(True)
                vp.installEventFilter(self)
                self._preview_views[vp] = g
            except Exception:                                  # noqa: BLE001
                pass

    def eventFilter(self, obj, ev):
        if self._filter_global_controls(obj, ev):
            return True
        try:
            if getattr(self, "_preview_views", None) and obj in self._preview_views:
                g = self._preview_views.get(obj)
                if ev.type() == QEvent.Type.MouseMove:
                    try:
                        pos = ev.position().toPoint()
                        item = g.itemAt(pos) if g is not None else None
                    except Exception:                          # noqa: BLE001
                        item = None
                    m = item.data(Qt.UserRole) if item is not None else None
                    if m is None:
                        self._hide_preview()
                    elif item is not getattr(self, "_preview_item", None):
                        self._hide_preview()
                        self._preview_item = item
                        self._preview_grid = g
                        self._preview_pending = item
                        self._preview_pos = ev.globalPosition().toPoint()
                        self._preview_hover_timer.start()
                    return False
                if ev.type() in (QEvent.Type.Leave, QEvent.Type.Wheel,
                                 QEvent.Type.Hide):
                    self._hide_preview()
        except Exception:                                      # noqa: BLE001
            pass
        return super().eventFilter(obj, ev)

    def _show_preview_pending(self):
        item = getattr(self, "_preview_pending", None)
        pos = getattr(self, "_preview_pos", None)
        self._preview_pending = None
        if item is None or pos is None:
            return
        try:
            m = item.data(Qt.UserRole)
        except Exception:                                      # noqa: BLE001
            return
        if m is None:
            return
        self._preview_item = item
        detail = self._item_tooltip(m)
        g = getattr(self, "_preview_grid", None)
        tw = th = 0
        try:
            if g is not None:
                sz = g.iconSize()
                tw, th = sz.width(), sz.height()
        except Exception:
            tw = th = 0
        self._preview_card.show_for(m, detail, pos, tw, th)

    def _hide_preview(self):
        self._preview_pending = None
        self._preview_item = None
        if getattr(self, "_preview_hover_timer", None) is not None:
            self._preview_hover_timer.stop()
        if getattr(self, "_preview_card", None) is not None:
            self._preview_card.hide_card()

    def _open_data_dir(self):
        from app_paths import data_root
        d = str(data_root())
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
        except Exception:
            QMessageBox.information(self, "Easy Reality AutoVJ", d)

    def _clear_previews(self):
        self._hide_preview()
        clear_previews()
        self.statusBar().showMessage(T("预览缓存已清理"), 5000)

    def _rebuild_previews(self, item=None, pos=None):
        """Compatibility entry for the former rebuild action; now opens live playback."""
        card = getattr(self, "_preview_card", None)
        item = item or (getattr(card, "_item", None) if card else None)
        if card is not None and item is not None:
            self._hide_preview()
            card.show_for(item, self._item_tooltip(item), pos if pos is not None else card.pos())

    def _build_library(self):
        """蓝色区：素材库（标签 + 导入 + 网格）"""
        self.lbl_lib_count = QLabel("0")
        w = QWidget()
        w.setAttribute(Qt.WA_StyledBackground, True)
        w.setProperty("stageCard", True)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(5)
        self.kind_filter = 0   # 0 全部 / 1 图片 / 2 视频
        self.role_filter = 0   # 0 全部 / 1 前景 / 2 背景
        # 分类筛选：0 全部 / 1 已扫描 / 2 排除扫描 / 3 未扫描 / 4 文件丢失
        self.cat_filter = 0
        # 动态筛选：0 全部 / 1 低动态 / 2 中动态 / 3 高动态 / 4 频闪
        # （2026-10-30「大砍刀」后只剩动态/频闪/铺满度三组标签，动态筛选是最常用的一维）
        self.dyn_filter = 0
        self.lib_kw = ""       # 搜索词（两页共用，见 _build_library_page）
        self._lib_cat_counts = (0,) * LIB_CATEGORY_COUNT
        bar = QHBoxLayout()
        t = QLabel("素材库")
        t.setStyleSheet("color:" + theme.V("muted") + ";font-weight:bold;")
        bar.addWidget(t)
        # ★ 2026-10-30：标签筛选按钮删除（同上），但**动态筛选保留**
        self.tag_selected = set()      # 保留字段：老配置/其它调用点仍会读它
        # 「分类」放在动态/角色之前：全部 / 常用 / 已排除 / 未扫描 / 文件丢失
        bar.addWidget(QLabel("分类"))
        self.cat_combo = self._make_lib_category_combo()
        bar.addWidget(self.cat_combo, 0)
        bar.addWidget(QLabel("动态"))
        self.dyn_combo = ArrowComboBox()
        self.dyn_combo.addItems(["全部", DYNAMIC_LOW, DYNAMIC_MID,
                                DYNAMIC_HIGH, DYNAMIC_FLICKER])
        self.dyn_combo.setToolTip(_FILTER_TIP)
        self.dyn_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.dyn_combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.dyn_combo.currentIndexChanged.connect(self.set_dyn_filter)
        bar.addWidget(self.dyn_combo, 0)
        bar.addWidget(QLabel("角色"))
        self.role_combo = ArrowComboBox()
        self.role_combo.addItems(["全部", "前景", "背景"])
        self.role_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.role_combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.role_combo.currentIndexChanged.connect(self.set_role_filter)
        bar.addWidget(self.role_combo, 0)
        bar.addWidget(QLabel("数量:"))
        bar.addWidget(self.lbl_lib_count)
        # ★ 2026-10-30 用户「分的太开了」：QComboBox 默认 Expanding 会把整行撑满，
        #   两个下拉一放就变成"标签和下拉之间隔着半个屏幕"。下拉固定宽度 + 末尾 stretch
        #   ⇒ 一排控件紧凑左对齐，右边留白。
        bar.addStretch(1)
        lay.addLayout(bar)

        # 图片/视频筛选 + 搜索 + 扫描打标
        fbar = QHBoxLayout()
        self.kind_group = QButtonGroup(self)
        self.kind_filter = 0   # 0 全部 / 1 图片 / 2 视频
        for i, name in enumerate(("全部", "图片", "视频")):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setFixedHeight(22)
            b.clicked.connect(lambda _c=False, ii=i: self.set_kind_filter(ii))
            self.kind_group.addButton(b, i)
            fbar.addWidget(b)
        self._style_kind_buttons()
        theme.register(self, self._style_kind_buttons)   # 主题切换时重设 widget 级样式
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("搜索文件名 / 标签")
        self.search_box.setClearButtonEnabled(True)
        # ⚠ 两页共用一个搜索词（`lib_kw`）；同步逻辑见 _on_search_changed/_sync_lib_controls
        self.search_box.textChanged.connect(
            lambda t, s=None: self._on_search_debounced(t, self.search_box))
        fbar.addWidget(self.search_box, 1)
        self.btn_scan = QPushButton("扫描素材")
        self.btn_scan.setToolTip('后台扫描素材标签，支持继续扫描。')
        self.btn_scan.clicked.connect(lambda: self.scan_tags())
        fbar.addWidget(self.btn_scan)
        lay.addLayout(fbar)

        row = QHBoxLayout()
        b1 = QPushButton(tr("import_folder"))
        b1.clicked.connect(self.import_folder)
        b2 = QPushButton(tr("import_files"))
        b2.clicked.connect(self.import_files)
        row.addWidget(b1)
        row.addWidget(b2)
        lay.addLayout(row)
        self.grid = LibraryGrid(self)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # 背景比缩略图纯黑底亮一档，黑底素材缩略图才有轮廓（不能写 ::item，否则背景高亮失效）
        self._style_grid()
        theme.register(self, self._style_grid)
        self.grid.remove_from_layer.connect(self.remove_from_all_layers)
        self.grid.files_dropped.connect(self._import_paths)
        idx = int(self.cfg["ui"].get("thumb_size", 1))
        self.grid.apply_thumb_size(idx)
        self.thumb_bar = QProgressBar()
        self.thumb_bar.hide()
        lay.addWidget(self.thumb_bar)
        lay.addWidget(self.grid, 1)
        self._setup_preview()
        return w

    # ================= 快捷键 =================
    def _build_hotkeys(self):
        actions = {
            "toggle_run": self.toggle_run,
            "blackout": self.toggle_blackout,
            "freeze": self.toggle_freeze,
            "pause_auto": self.toggle_pause_auto,
            "next_scene": self.engine.next_scene,
            "sync_beat": self.sync_beat,
            "toggle_order_mode": self.toggle_order_mode,
            "toggle_beat_mode": self.toggle_beat_mode,
            "intensity_up": lambda: self._nudge_intensity(1),
            "intensity_down": lambda: self._nudge_intensity(-1),
            "manual_transition": self.engine.manual_transition,
            "output_fullscreen": self.out_win.toggle_fullscreen,
            "toggle_ui": self.toggle_ui,
            "color_bypass": self.toggle_color_bypass,
            "panic_reset": self.panic_reset,
            "mark_build": self._edit_live_build,
            "unmark_build": lambda: self._edit_live_build(True),
        }
        self.hotkeys = HotkeyManager(self, actions, self.cfg)

    def _edit_live_build(self, remove=False):
        from live_build import edit_current
        try:
            message = edit_current(self, remove)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Live Build Up edit failed")
            message = T("演出标记修改失败，请检查曲库")
        self.statusBar().showMessage(message, 4500)
        if self.music_panel.isVisible() and getattr(self, "_build_badges_dirty", False):
            self.music_panel.refresh()
            self._build_badges_dirty = False

    def sync_beat(self):
        ok = self.audio.sync_beat()
        text = (T("已请求同步到第一拍") if ok
                else T("音源未运行，请先启用音频输入后再同步"))
        self.statusBar().showMessage(text, 3500)

    # ================= 音源 =================
    def _heal_fp_ids_bg(self, db):
        """把「旧路径 id」的指纹改挂到当前 id（仅在有确凿证据时）。"""
        try:
            import hashlib as _hl
            import soundfile as _sf
            import numpy as _np
            allow = self._allowed_song_ids()
            try:
                rows = db.conn.execute(
                    "SELECT song_id, COUNT(*) FROM fingerprints GROUP BY song_id "
                    "HAVING COUNT(*)>1000").fetchall()
            except Exception:                                    # noqa: BLE001
                return
            have = {int(s) for (s, _n) in rows}
            orphans = sorted(have - allow - set(getattr(getattr(self, "engine", None), "_cue_aliases", {})))
            if not orphans or len(orphans) > 8:
                return
            try:
                lib = list(self.cfg["music_library"] or [])
            except Exception:                                    # noqa: BLE001
                return
            fixed = 0
            for path in lib:
                try:
                    sid = local_song_id(str(path), self.cfg["music_meta"].get(path))
                except Exception:                                # noqa: BLE001
                    continue
                if sid in have or not os.path.isfile(path):
                    continue
                try:
                    info = _sf.info(path)
                    d, sr = _sf.read(path, dtype="float32", always_2d=True,
                                     start=int(30 * info.samplerate),
                                     frames=int(6 * info.samplerate))
                    d = d.mean(axis=1)
                    if sr != 48000:
                        n = int(len(d) * 48000 / sr)
                        d = _np.interp(_np.linspace(0, len(d) - 1, n),
                                       _np.arange(len(d)), d).astype(_np.float32)
                except Exception:                                # noqa: BLE001
                    continue
                for old in list(orphans):
                    try:
                        db.set_allowed({old})
                        _s, votes, off = db.match(d, 48000)
                    except Exception:                            # noqa: BLE001
                        continue
                    if votes >= 100 and abs(float(off) - 30.0) < 2.0:
                        try:
                            db.conn.execute(
                                "UPDATE fingerprints SET song_id=? WHERE song_id=?",
                                (sid, old))
                            db.conn.commit()
                            fixed += 1
                            orphans.remove(old)
                            print("[识别] 指纹 id 自愈：%s ｜ %d → %d（票数 %d）"
                                  % (os.path.basename(str(path))[:40], old, sid, votes))
                        except Exception as e:                   # noqa: BLE001
                            print("[识别] 指纹 id 自愈写入失败：%s" % e)
                        break
            if fixed:
                print("[识别] 指纹 id 自愈完成：%d 首" % fixed)
        except Exception as e:                                   # noqa: BLE001
            print("[识别] 指纹 id 自愈异常：%s" % e)
        finally:
            try:
                db.set_allowed(self._allowed_song_ids())
            except Exception:                                    # noqa: BLE001
                pass

    def _lib_bpm_of(self, sid):
        """`song_id → 库内 BPM`（供识别线程做 BPM 一致性校验）。

        ⚠ 本方法在**识别线程**里被逐窗调用 ⇒ 必须无锁、无 IO、只读：
          · 只读 `engine._song_grid_lookup`（`set_song_grids` 整体替换引用，GIL 下原子）；
          · 拿不到（没网格 / sid 不在库里）返回 0.0 ⇒ 调用方跳过校验，不误杀。
        """
        try:
            g = (getattr(self.engine, "_song_grid_lookup", None) or {}).get(int(sid)) or {}
            b = float(g.get("bpm") or 0.0)
            if b > 0.0:
                return b
        except Exception:                                        # noqa: BLE001
            pass
        # ★ 2026-10-27：**码表包内嵌曲**（本机没有音频文件 ⇒ 没有 grid）走 `fp_songs.bpm`。
        #   没有这一条，C 组那种「包内曲目被误匹配」的场景 BPM 校验永远拿不到库内 BPM
        #   （实测 `brel=none`，判据等于关着）。
        #   缓存策略：按 `fp_songs` 条数失效（导新包条数必变）⇒ 不用每窗都重建字典。
        try:
            fs = (self.cfg["cue"] or {}).get("fp_songs") or {}
            n = len(fs)
            cache = getattr(self, "_fp_song_bpm_cache", None)
            if cache is None or cache[0] != n:
                m = {}
                for _k, _v in fs.items():
                    try:
                        _sid = int(_v.get("song_id") or 0)
                        _b = float(_v.get("bpm") or 0.0)
                        if _sid and _b > 0.0:
                            m[_sid] = _b
                    except (TypeError, ValueError):
                        continue
                cache = (n, m)
                self._fp_song_bpm_cache = cache
            return float(cache[1].get(int(sid), 0.0) or 0.0)
        except Exception:                                        # noqa: BLE001
            return 0.0

    def _allowed_song_ids(self):
        """当前**真实存在**的曲目 id：曲库（music_meta 记的 song_id）+ 码表内嵌曲目。

        ⚠ `self.cfg` 是 `Config` 对象，**没有 .get()**，只能下标读取。
        指纹库会残留历史条目（歌已从曲库移除、指纹还在）。不设白名单时，
        放一首不在曲库的歌会被匹配到这些过期 id ⇒ 界面报出一首"不存在"的歌。
        """
        import hashlib as _hl
        ids = set()
        try:
            _lib = self.cfg["music_library"] or []
        except Exception:                                        # noqa: BLE001
            _lib = []
        _visible_lib = {str(p) for p in _lib if isinstance(p, str) and p}
        try:
            _meta = self.cfg["music_meta"] or {}
        except Exception:                                        # noqa: BLE001
            _meta = {}
        for _p, _v in (_meta.items() if isinstance(_meta, dict) else []):
            if str(_p) not in _visible_lib:
                continue                    # 已从曲库管理删除的歌，不再允许识别
            try:
                ids.add(int(_v.get("song_id")))
            except Exception:                                    # noqa: BLE001
                pass
        # ★ 2026-11-25：本机优先。曲库管理里可见的本地曲目按文件名建立
        #   「同名 → 本机 song_id」；导入包里同名的重复项不再加入白名单，
        #   避免指纹库两条一模一样时随到导入包 ID（用户要求：本地 > 曲包 > 码表）。
        _local_sid_by_name = {}
        for _p in _lib:
            if not isinstance(_p, str) or not _p:
                continue
            try:
                _m = _meta.get(_p) if isinstance(_meta, dict) else None
                _sid = int(_m.get("song_id")) if isinstance(_m, dict) else 0
            except Exception:                                    # noqa: BLE001
                _sid = 0
            if _sid:
                _local_sid_by_name[os.path.basename(_p).lower()] = _sid
        for _p in _lib:
            if isinstance(_p, str) and _p:
                try:
                    ids.add(local_song_id(_p, _meta.get(_p)))
                except Exception:                                # noqa: BLE001
                    pass
        try:
            _fp = (self.cfg["cue"] or {}).get("fp_songs") or {}
        except Exception:                                        # noqa: BLE001
            _fp = {}
        for _v in (_fp.values() if isinstance(_fp, dict) else []):
            try:
                ids.add(int(_v.get("song_id")))
            except Exception:                                    # noqa: BLE001
                pass
        # ★★ 导入的曲库（ERLIB 曲库分析包）**也是有效曲目**：
        #   它们的指纹在指纹库里，但 id 不在 music_meta 里。漏掉它们 =
        #   导入的 50 首歌永远认不出（用户 2026-10-22 指出）。
        try:
            import imported_lib as _il
            from config import app_base_dir as _abd
            _cn = _il.open_meta(_abd())
            try:
                for (_sid, _fn) in _cn.execute("SELECT song_id, file_name FROM songs"):
                    try:
                        if _fn and os.path.basename(str(_fn)).lower() in _local_sid_by_name:
                            continue        # 本机已有同名曲目 ⇒ 本地优先，跳过导入重复项
                        ids.add(int(_sid))
                    except Exception:                            # noqa: BLE001
                        pass
            finally:
                _cn.close()
        except Exception:                                        # noqa: BLE001
            pass
        for cue_id, imported_id in getattr(getattr(self, "engine", None), "_cue_aliases", {}).items():
            if imported_id in ids:
                ids.discard(cue_id)
        return ids

    def start_audio(self, silent=False):
        source = getattr(getattr(self, "_dj_controls", None), "source", None)
        if source is not None and source.settings.get("dj_only"):
            return
        a = self.cfg["audio"]
        t = a.get("source_type", "system")
        dev = a.get("device_name", "") or ""
        # 占位文本不能当设备名（语言切换后占位符可能是半角括号/英文）
        if dev.startswith(("（", "(")) or dev.startswith(("正在", "Scanning")):
            dev = ""
        try:
            self.audio.set_input_gain(bool(a.get("gain_enabled", False)),
                                      float(a.get("gain_db", 0.0) or 0.0))
        except Exception:                                      # noqa: BLE001
            pass
        self.audio.start(t, dev, mono=bool(self.cfg["audio"].get("mono", True)),
                         sr=int(self.cfg["audio"].get("sample_rate", 0) or 0),
                         ch0=int(self.cfg["audio"].get("asio_ch0", 0) or 0),
                         ch1=int(self.cfg["audio"].get("asio_ch1", 1) or 1))
        self.cfg["audio"].update({"source_type": t, "device_name": dev})
        self.cfg.save()

    def apply_audio_settings(self, source_type, device, sr, mono, ch0=0, ch1=1,
                             gain_enabled=False, gain_db=0):
        """音源对话框应用：保存配置并重启采集

        ⚠ 原来的 `gain` 参数已去掉（2026-09-25）：那个滑块没接进分析链路，
        而且能量算法对整体增益免疫（实测 0.5~4x 完全无差别），留着只会误导。
        ★ 1.2 Beta1：`gain_enabled/gain_db` 是**采集后的数字增益**，已接进
        `_capture_loop`（只影响分析/表头，不改 NDA 音频透传）。
        """
        upd = {"source_type": source_type, "device_name": device,
               "sample_rate": int(sr), "mono": bool(mono),
               "gain_enabled": bool(gain_enabled),
               "gain_db": float(max(-12, min(12, int(gain_db))))}
        if source_type == "asio":
            upd["asio_ch0"], upd["asio_ch1"] = int(ch0), int(ch1)
        self.cfg["audio"].update(upd)
        self.cfg.save()
        try:
            self.audio.set_input_gain(bool(gain_enabled), float(gain_db))
        except Exception:                                      # noqa: BLE001
            pass
        source = getattr(getattr(self, "_dj_controls", None), "source", None)
        if source is None or not source.settings.get("dj_only"):
            self.audio.start(source_type, device, mono=mono, sr=int(sr), ch0=ch0, ch1=ch1)

    def _make_audio_dialog(self):
        dialog = AudioSourceDialog(self)
        controls = self.octave_controls
        dialog.add_octave_controls(controls)
        controls.setToolTip(T("倍频修正立即生效"))
        controls.show()
        def detach(*_):
            controls.hide()
            controls.setParent(self)
        dialog.finished.connect(detach)
        return dialog

    def open_audio_dialog(self):
        dialog = self._make_audio_dialog()
        dialog.exec()
        dialog.deleteLater()

    # ================= 运行控制 =================
    def _scan_breath_tick(self):
        """素材库有未打标视频时，「扫描素材」按钮绿色呼吸；全部打标后熄灭。

        统计口径与 `pick_unscanned()` 完全一致：
          · 只算 video（**静态图片 / GIF 都不打标，不算**）
          · `excluded=True`（右键“排除自动打标/匹配”的 logo/PV）**也算** ——
            它们会进代理检测/扫描，只是不写标签
          · 已 `scanned` 的不算（老配置回退看 tags/score）
        """
        # ★ 2026-12-04：这个定时器 80ms 一跳，旧实现每次都全库 `pick_unscanned`
        #   （624 个素材循环 + `is_scanned`）。库大时 12.5Hz 的全库扫描会持续占用
        #   GUI 线程，点击事件只能排队。计数不需要这么实时：最多 2 秒刷一次，
        #   呼吸动画仍按 80ms 走。
        now = time.perf_counter()
        if now - float(getattr(self, "_scan_breath_count_t", 0.0) or 0.0) >= 2.0:
            self._scan_breath_count_t = now
            try:
                self._scan_breath_n = len(pick_unscanned(self.library))
            except Exception:                                  # noqa: BLE001
                self._scan_breath_n = 0
        n = int(getattr(self, "_scan_breath_n", 0) or 0)
        btns = [b for b in (getattr(self, "btn_scan", None),
                            getattr(self, "btn_scan_compact", None)) if b is not None]
        if n <= 0:
            if getattr(self, "_scan_breath_active", False):
                for b in btns:
                    try:
                        b.setStyleSheet("")
                        b.setToolTip('后台扫描素材标签，支持继续扫描。')
                    except Exception:                          # noqa: BLE001
                        pass
                self._scan_breath_active = False
                self._scan_breath_n = 0
            return
        if n != getattr(self, "_scan_breath_n", -1):
            self._scan_breath_n = n
            for b in btns:
                try:
                    b.setToolTip("还有 %d 个视频未打标 —— 点击扫描（后台、可续扫）" % n)
                except Exception:                              # noqa: BLE001
                    pass
            ss = ("background:" + theme.V("accent_soft") +
                  ";color:" + theme.V("live_border") +
                  ";border:1px solid " + theme.V("accent_border") +
                  ";border-radius:4px;font-weight:600;")
            for btn in btns:
                try:
                    btn.setStyleSheet(ss)
                except Exception:                              # noqa: BLE001
                    pass
            self._scan_breath_active = True

    def _confirm_show_exit(self):
        if not self.engine.running:
            return True
        if getattr(self, "_exit_prompt", None) is not None:
            self._exit_prompt.raise_()
            return False
        prompt = QMessageBox(self)
        self._exit_prompt = prompt
        try:
            prompt.setWindowTitle("Easy Reality AutoVJ")
            prompt.setIcon(QMessageBox.Question)
            prompt.setText(T("软件正在运行，是否确认退出？"))
            confirm = prompt.addButton(T("确认退出"), QMessageBox.AcceptRole)
            cancel = prompt.addButton(T("取消"), QMessageBox.RejectRole)
            prompt.setDefaultButton(cancel)
            prompt.setEscapeButton(cancel)
            prompt.exec()
            return prompt.clickedButton() is confirm
        finally:
            self._exit_prompt = None
            prompt.deleteLater()

    def toggle_run(self):
        if not self._confirm_show_exit():
            return
        # Stop immediately, before audio startup can enter a modal event loop.
        self.btn_run.set_running(True)
        try:
            if not self.engine.running and not self.audio.state.running:
                self.start_audio()
            running = self.engine.toggle_run()
        finally:
            self.btn_run.set_running(self.engine.running)
        if running is None:  # engine lock timeout: keep the existing show controls
            return
        # ★★ 2026-10-07：NDI 音频跟「开始自动 VJ」绑定（用户要求）。
        #   未开始时一个样本都不推（连静音都不推）。这里同步给采集侧 +
        #   转发线程侧（两处都读同一个 `audio.state.ndi_running`）。
        #   ⚠ 必须在 `toggle_run()` **之后**同步：`engine.toggle_run` 是幂等翻转，
        #     用它的返回值（= 翻转后的真实状态）而不是 `not running`。
        try:
            self.audio.state.ndi_running = bool(running)
        except Exception:                                      # noqa: BLE001
            pass
        self.btn_run.setText(tr("stop") if running else tr("start"))
        # 停止只停"自动切换"，输出/预览始终实时（画面照常播放）
        self.lbl_status.setText(tr("running") if running
                                else tr("stopped") + T("（自动切换已停，画面实时）"))
        # 输出设置门控：显示窗口/重置大小/输出显示器仅在「开始」后可操作
        try:
            self.output_panel.set_gate(running)
        except Exception:
            pass
        # ★ 2026-11-25：GPU 解码/GPU 合成开关在运行中锁死（停止后才能改）
        for _ctl in (getattr(self, "btn_gpu", None),
                     getattr(getattr(self, "settings", None), "chk_gpu", None)):
            try:
                _ctl.setEnabled(not running)
            except Exception:                                  # noqa: BLE001
                pass
        # ★ S1 #1：运行中不许切多屏/切模式（现场切错会黑屏）
        try:
            self._sync_multi_controls()
        except Exception:                                         # noqa: BLE001
            pass
        if running:
            # 2026-11-26：停止再开始后，只在音频已经静音/未运行时重启采集；
            # 不改变引擎的静默待机策略（待机 2fps 是正常行为）。
            try:
                _st = self.audio.state
                if (not _st.running) or float(getattr(_st, "silent_sec", 0.0) or 0.0) >= 1.0:
                    self.start_audio()
            except Exception:                                  # noqa: BLE001
                pass
            try:
                self.engine.resume_after_vj_start()
            except Exception:                                  # noqa: BLE001
                pass
            try:
                self._sync_frame_consumers()
            except Exception:                                  # noqa: BLE001
                pass
            # ★ 2026-11-25：开始 VJ **不再自动打开显示器/输出窗口**。
            #   用户要求启动后所有屏幕/窗口输出保持关闭，要看画面自己点「输出」。
            #   已经手动打开的输出窗口才重新套一次几何/全屏设置。
            try:
                if self.out_win.isVisible():
                    self.apply_output_screen()
                    self.out_win.raise_()
            except Exception:                                  # noqa: BLE001
                pass
        else:
            # 停止：自动关闭所有输出窗口（主界面预览仍在实时显示）
            try:
                for _w in (self.out_wins or {}).values():
                    _w.hide()
            except Exception:                                  # noqa: BLE001
                pass
            if self.out_win.isVisible():
                self.out_win.hide()
            # 停止后不再为隐藏的多路窗口复制帧；下次开始 `apply_output_screen()` 会重登记。
            try:
                self.engine.set_display_routes(set())
            except Exception:                                  # noqa: BLE001
                pass
            try:
                self.engine.set_frame_consumers(
                    bool(self.preview_panel.preview_on())
                    or self._any_output_window_visible())
            except Exception:
                pass
            # Flush outstanding rows and allow missing thumbnails to be generated after stop.
            _pend = bool(getattr(self, "_auto_sync_pending", None))
            _defer = bool(getattr(self, "_live_missing_thumbs", False))
            if _pend or _defer:
                self._auto_sync_pending = set()
                self._live_missing_thumbs = False
                try:
                    self.refresh_all_layer_blocks()
                except Exception as e:                         # noqa: BLE001
                    self._log_ui_error("toggle_run.deferred_layer_sync", e)

    def _ensure_audio_after_start(self):
        """开始 VJ 1.5s 后兜底：音频线程假运行/无电平时重启采集，复位待机。"""
        try:
            if not bool(getattr(self.engine, "running", False)):
                return
            st = self.audio.state
            _sil = float(getattr(st, "silent_sec", 0.0) or 0.0)
            _lvl = float(getattr(st, "level", 1.0) or 0.0)
            if (not st.running) or _sil >= 1.0 or _lvl < 0.002:
                self.start_audio()
                try:
                    self.engine.resume_after_vj_start()
                except Exception:                              # noqa: BLE001
                    pass
                try:
                    self._sync_frame_consumers()
                except Exception:                              # noqa: BLE001
                    pass
        except Exception:                                      # noqa: BLE001
            pass

    def toggle_blackout(self):
        self.engine.set_blackout(not self.engine.blackout)
        self._sync_output_hold_buttons()

    def toggle_freeze(self):
        self.engine.set_freeze(not self.engine.freeze)
        self._sync_output_hold_buttons()

    def _build_playback_controls(self, layout):
        for key, callback in (("blackout", self.toggle_blackout),
                              ("freeze", self.toggle_freeze),
                              ("pause_auto", self.toggle_pause_auto)):
            button = QPushButton(tr(key))
            button.setMinimumHeight(32)
            button.setObjectName(key + "Toggle")
            button.setCheckable(True)
            button.setChecked(bool(getattr(self.engine, key)))
            setattr(self, "btn_" + key, button)
            button.clicked.connect(callback)
            layout.addWidget(button)

    def _sync_output_hold_buttons(self):
        # Read the engine state so shortcuts and unsuccessful lock attempts agree.
        for key in ("blackout", "freeze", "pause_auto"):
            button = getattr(self, "btn_" + key, None)
            if button is not None:
                button.setChecked(bool(getattr(self.engine, key)))

    def toggle_pause_auto(self):
        self.engine.set_pause_auto(not self.engine.pause_auto)
        self._sync_output_hold_buttons()

    def toggle_order_mode(self):
        """顺序/随机切换（作用于逐拍交替的成对挑素材；常规/快切模式不使用该项）"""
        if (self._params_target_screen() or {}).get("type") in ("copy", "split"):
            return
        try:
            cur = 1 if self.settings.beat_pick.currentIndex() == 0 else 0
        except Exception:                                      # noqa: BLE001
            cur = 1
        self.beat_cfg("pick_mode", "seq" if cur == 0 else "rand")
        try:
            self.settings.beat_pick.blockSignals(True)
            self.settings.beat_pick.setCurrentIndex(cur)
        finally:
            try:
                self.settings.beat_pick.blockSignals(False)
            except Exception:                                  # noqa: BLE001
                pass
        try:
            if not self.settings.chk_beat_alt.isChecked():
                self.lbl_status.setText(
                    tr("order_mode_beat_only") + "　" + self.lbl_status.text())
        except Exception:                                      # noqa: BLE001
            pass

    def toggle_beat_mode(self):
        """Ctrl+T：开关「逐拍交替」（独立开关，不再改素材切换节奏）。

        当前作用域跟随设置面板：单屏=全局；多屏选中某块屏=该屏的 params.beat。
        """
        if (self._params_target_screen() or {}).get("type") in ("copy", "split"):
            return
        try:
            cur = bool(self.settings.chk_beat_alt.isChecked())
        except Exception:                                      # noqa: BLE001
            cur = False
        self.beat_cfg("enabled", not cur)
        try:
            self.settings.chk_beat_alt.blockSignals(True)
            self.settings.chk_beat_alt.setChecked(not cur)
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            try:
                self.settings.chk_beat_alt.blockSignals(False)
            except Exception:                                  # noqa: BLE001
                pass
        try:
            self.settings.sync_beat_section()
        except Exception:                                      # noqa: BLE001
            pass
        self.lbl_status.setText(
            ("逐拍交替：开" if not cur else "逐拍交替：关")
            + "（仅前景层 · 仅 Drop 段）　" + self.lbl_status.text())

    def _nudge_intensity(self, d):
        # 5 档（关闭/低/中/高/极高）；配置里 -1=关闭、0~3=低~极高；
        # 下拉索引 = 配置值 + 1。setCurrentIndex 会触发 currentIndexChanged → 写回配置
        control = self.settings.intensity
        control.setCurrentIndex(max(0, min(control.count() - 1, control.currentIndex() + int(d))))
        self.statusBar().showMessage(T("画面跟拍缩放") + " · " + control.currentText(), 2000)

    def toggle_lock(self):
        self.engine.lock_clip()

    def toggle_ui(self):
        """Ctrl+H：隐藏/恢复界面。

        ★ 2026-10-18 审计修复：旧实现 `setVisible(False)` 之后**无法恢复** ——
          没有托盘图标、任务栏按钮一起消失，而热键是 WindowShortcut（窗口不可见就收不到），
          默认还不是全局 ⇒ 一旦按下就只能去任务管理器结束进程。
          改成"最小化"：任务栏还在，点一下/Alt+Tab 就能回来，语义对现场也是安全的。
        """
        if self.isVisible() and not self.isMinimized():
            self.showMinimized()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def panic_reset(self):
        """紧急恢复：把配置与**运行时**一起复位到默认（Ctrl+Shift+R）。

        ⚠ 2026-10-10 审计：旧实现只 `cfg.reset()`（清空配置里的 library/layers/clip_tags…），
          但内存里的 `self.library` / `engine.layers` 原样保留 ⇒「界面显示」与「配置」不一致：
          之后任意一次 save 会把内存里的旧曲库又写回配置（"恢复默认"形同虚设），或反之
          重启后素材库/图层列表整体消失。这里选「**两者都复位**」，以"界面显示与配置一致"为准。
        """
        if QMessageBox.warning(
                self, T("重置软件设置和图层"),
                T("将恢复默认设置并清空图层和素材库列表。磁盘文件会保留。确定重置吗？"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.cfg.reset()
        # 运行时一并复位。⚠ `engine.library` 与 `self.library` 是**同一个 dict 对象**
        #   （见 engine.__init__ `self.library = media_library`），必须**原地 clear**，
        #   不能 `self.library = {}` 重新赋值（那样引擎还指着旧 dict ⇒ 又对不上）。
        try:
            self.library.clear()
        except Exception:                                        # noqa: BLE001
            self.library = {}
        self._cur_layer = 0
        self.engine.rebuild_from_cfg()
        self.refresh_grid()            # 素材库网格清空，与 cfg["library"] == [] 一致
        self._fill_tag_combo()
        self.refresh_all_layer_blocks()
        self.hotkeys.apply()
        self.lbl_warn.setText("")
        QMessageBox.information(
            self, tr("app_name"),
            T("已恢复默认")
            + "（设置、图层与素材库列表均已复位；素材文件仍保留在磁盘上）")

    # ================= 设置同步 =================
    def _multi_ui_active(self):
        return self._settings_ctrl._multi_ui_active()

    def _migrate_main_screen_params_to_global(self):
        return self._settings_ctrl._migrate_main_screen_params_to_global()

    def _params_target_screen(self):
        return self._settings_ctrl._params_target_screen()

    def store_screen_param(self, sec, key, val):
        return self._settings_ctrl.store_screen_param(sec, key, val)

    def _reload_spectrum(self):
        return self._settings_ctrl._reload_spectrum()

    def _reload_screen_params_ui(self):
        return self._settings_ctrl._reload_screen_params_ui()

    def _confirm_follow_global(self):
        screen = self._params_target_screen()
        if not screen or screen.get("type") != "independent":
            return
        question = T("清除此屏的独立演出设置并跟随全局？素材和输出位置不会改变。")
        if (QMessageBox.question(self, T("恢复跟随全局"), question,
                                 QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
                and self._params_target_screen() is screen):
            self.clear_screen_param()

    def clear_screen_param(self, sec=None):
        return self._settings_ctrl.clear_screen_param(sec)

    def engine_cfg(self, sec, key, val):
        # ★ U7：单路且选中了某块屏 ⇒ 只改这块屏（写 override），不影响其它屏
        return self._settings_ctrl.engine_cfg(sec, key, val)

    def set_energy_scale(self, scale):
        return self._settings_ctrl.set_energy_scale(scale)

    def beat_cfg(self, key, val):
        return self._settings_ctrl.beat_cfg(key, val)

    def kv_cfg(self, key, val):
        return self._settings_ctrl.kv_cfg(key, val)

    def color_cfg(self, key, val):
        return self._settings_ctrl.color_cfg(key, val)

    def set_color_palette(self, name):
        return self._settings_ctrl.set_color_palette(name)

    def toggle_color_bypass(self):
        return self._settings_ctrl.toggle_color_bypass()

    def set_postfx(self, key, field, val):
        return self._settings_ctrl.set_postfx(key, field, val)

    def set_postfx_auto(self, on):
        return self._settings_ctrl.set_postfx_auto(on)

    def set_postfx_master(self, on):
        return self._settings_ctrl.set_postfx_master(on)

    def set_postfx_mode(self, i):
        return self._settings_ctrl.set_postfx_mode(i)

    def set_postfx_global(self, v):
        return self._settings_ctrl.set_postfx_global(v)

    def set_postfx_hold(self, i):
        return self._settings_ctrl.set_postfx_hold(i)

    def open_postfx_detail(self, key):
        return self._settings_ctrl.open_postfx_detail(key)

    def set_solo(self, idx, on, screen_id=None):
        return self._settings_ctrl.set_solo(idx, on, screen_id=screen_id)

    def save_layers(self, idx=None, refresh_playing=True):
        return self._settings_ctrl.save_layers(idx, refresh_playing)

    def set_intensity(self, i):
        # 下拉索引 0=关闭 / 1~4=低~极高；配置存 -1 / 0~3
        return self._settings_ctrl.set_intensity(i)

    def set_render_fps(self, i):
        return self._settings_ctrl.set_render_fps(i)

    def set_gpu_decode(self, s):
        return self._settings_ctrl.set_gpu_decode(s)

    def set_mode_selection(self, i):
        return self._settings_ctrl.set_mode_selection(i)

    def set_transition(self, i):
        return self._settings_ctrl.set_transition(i)

    def _screen_using_display(self, disp, screen):
        return self._settings_ctrl._screen_using_display(disp, screen)

    def _bound_screen_for_output(self):
        return self._settings_ctrl._bound_screen_for_output()

    def _commit_screen_output(self, screen):
        return self._settings_ctrl._commit_screen_output(screen)

    def set_resolution(self, i):
        # ★ BUG-C：用户正在这个可编辑框里打字（敲到与预置项同名）时，
        #   下拉的 currentIndexChanged 也会触发；此时**不要**回填/改写输入框。
        return self._settings_ctrl.set_resolution(i)

    def set_resolution_text(self, text):
        return self._settings_ctrl.set_resolution_text(text)

    def set_custom_resolution(self, w, h):
        return self._settings_ctrl.set_custom_resolution(w, h)

    def set_aspect_lock(self, s):
        return self._settings_ctrl.set_aspect_lock(s)

    def set_borderless(self, s):
        return self._settings_ctrl.set_borderless(s)

    def set_always_top(self, s):
        return self._settings_ctrl.set_always_top(s)

    def set_output_screen(self, i):
        return self._settings_ctrl.set_output_screen(i)

    def set_spout_enabled(self, s):
        return self._settings_ctrl.set_spout_enabled(s)

    def set_ndi_enabled(self, s):
        return self._settings_ctrl.set_ndi_enabled(s)


    def set_output_alpha(self, s):
        return self._settings_ctrl.set_output_alpha(s)

    def _ndi_audio_feed(self, pcm, sr):
        return self._settings_ctrl._ndi_audio_feed(pcm, sr)

    def _sync_frame_consumers(self, *_):
        return self._settings_ctrl._sync_frame_consumers(*_)

    def _any_output_window_visible(self):
        return self._settings_ctrl._any_output_window_visible()

    def _on_display_windows_tick(self):
        return self._settings_ctrl._on_display_windows_tick()

    def _startup_close_outputs(self):
        return self._settings_ctrl._startup_close_outputs()

    def _hide_extra_output_windows(self):
        return self._settings_ctrl._hide_extra_output_windows()

    def _on_native_display_changed(self, on):
        return self._settings_ctrl._on_native_display_changed(on)

    def _ensure_multi_output_windows(self):
        return self._settings_ctrl._ensure_multi_output_windows()

    def apply_output_screen(self, screen=None):
        # ★ 2026-11-26：只有**原生 GLFW 输出窗**才需要把 Qt 输出窗藏起来。
        #   GPU 渲染进程已启用但 native=False（窗口模式/未绑定显示器）时，
        #   Qt 输出窗仍应正常显示；以前只判断 render_process_active()，
        #   单屏/窗口模式下会把输出窗一起藏掉，表现为“打不开显示器输出”。
        return self._settings_ctrl.apply_output_screen(screen)

    def reset_window_size(self):
        return self._settings_ctrl.reset_window_size()

    def _load_settings_to_ui(self):
        # ★ 2026-11-26：主屏幕 = 全局设置。先把旧主屏 params 搬进全局（幂等）。
        return self._settings_ctrl._load_settings_to_ui()

    # ================= 素材 =================
    def import_folder(self):
        return self._media_wf.import_folder()

    def import_files(self):
        return self._media_wf.import_files()

    def _inject_song_grids(self):
        """本机与导入网格共享可信度门槛。人工标注优先，旧 local 不接管演出。"""
        from imported_lib import trusted_grid
        manual_clears = set()
        meta = self.cfg["music_meta"] or {}
        # ★ 2026-11-25：只在「曲库管理里仍然可见」的本地曲目才注入网格/标记；
        #   已经从曲库删掉、看不到了的歌，不允许再用旧 meta 偷偷生效。
        try:
            _visible_lib = {str(x) for x in (self.cfg["music_library"] or [])}
        except Exception:                                      # noqa: BLE001
            _visible_lib = set()
        out = {}
        # song_id → 曲目路径：手动「八拍相位翻转」要按路径持久化到 cfg["music_meta"][path]
        self._grid_path_by_sid = {}
        try:
            import beatgrid as _bg
        except Exception:                                        # noqa: BLE001
            _bg = None
        for p, m in meta.items():
            if not isinstance(m, dict):
                continue
            if str(p) not in _visible_lib:
                continue
            sid = m.get("song_id")
            g = m.get("grid")
            if not sid or not isinstance(g, dict):
                continue
            manual = m.get("grid_manual") if isinstance(m.get("grid_manual"), dict) else None
            # ★ 合并用户手工标注（架构 §6.1：grid 算法产物 + grid_manual 用户产物 → effective_grid）
            g_eff = _bg.effective_grid(g, manual) if _bg is not None else dict(g)
            # 用户显式标注过（BPM/八拍/分段）⇒ 用户产物可信，跳过 src/conf 门槛（仍校验 beat_len）；
            # 无手工标注 ⇒ 沿用原 src/conf 门槛（零回归）。
            user_marked = bool(manual and (
                manual.get("segments") or manual.get("anchors")
                or (float(manual.get("bpm_manual") or 0.0) > 0)))
            try:
                bl = float(g_eff.get("beat_len") or 0.0)
                anchor = float(g_eff.get("anchor"))
                conf = float(g.get("conf") or 0.0)
            except Exception:
                continue
            if not trusted_grid(g, bl, anchor, conf, user_marked):
                continue
            if g.get("build_origin") == "manual" and not (m.get("build_ups") or m.get("build_up")):
                manual_clears.add(sid)
            item = {"bpm": g_eff.get("bpm"), "beat_len": bl, "anchor": anchor,
                    "conf": conf, "src": g_eff.get("src") or g.get("src"),
                    "dur": g.get("dur"),
                    # 手动八拍相位翻转（见 engine.flip_phrase_now）：存的是开关标记，
                    # 注入时换算成 4 拍偏移。落盘键故意放在 grid **外面**（同级的
                    # `grid_flip`），否则重扫重建 grid 时会被覆盖掉。
                    "flip": 4.0 if m.get("grid_flip") else 0.0,
                    # ★ 2026-11-24：手动 Build Up（多个标记），引擎据此闪白
                    "build_up": m.get("build_ups") or m.get("build_up")}
            if g_eff.get("segments"):
                item["segments"] = g_eff["segments"]
            if g_eff.get("anchors"):
                item["anchors"] = g_eff["anchors"]
            out[sid] = item
            self._grid_path_by_sid[sid] = p
        # ★ 2026-11-25：曲库管理里只显示一条，但同一文件可能有「本机 + 导入包」两个 song_id。
        #   以**本机可见条目**为准：按文件名把它的 Build Up 同步给导入包识别 ID，
        #   避免引擎认到隐藏 ID 时看不到/不生效。
        _bu_by_name = {}
        _local_sid_by_name = {}
        for _p, _m in meta.items():
            if str(_p) not in _visible_lib:
                continue
            if isinstance(_m, dict) and (_m.get("build_ups") or _m.get("build_up")):
                _bu_by_name[os.path.basename(str(_p)).lower()] = (
                    _m.get("build_ups") or _m.get("build_up"))
            try:
                _lsid = int((_m or {}).get("song_id") or 0)
            except Exception:                                  # noqa: BLE001
                _lsid = 0
            if _lsid:
                _local_sid_by_name[os.path.basename(str(_p)).lower()] = _lsid
        # ★★ 2026-10-08（erlib 第二步）：合并「导入的曲库分析包」里的离线网格。
        #   导入的歌在本机**没有文件**，所以不可能出现在 `cfg["music_meta"]` 里；
        #   它们单独存在 `imported_lib`（按 song_id 索引）。
        #   ⚠ 本机曲库**优先**：同一个 song_id 两边都有时以本机为准
        #     （本机扫的是真实文件，DJ 那边可能扫的是另一个版本）。
        try:
            from config import app_base_dir
            import imported_lib as _IL
            _imp = _IL.lookup_grids(app_base_dir())
            _imp_names = _IL.lookup_file_names(app_base_dir())
            _imp_bu_sid, _imp_bu_name = _IL.lookup_build_ups(app_base_dir())
            for _sid, _g in _imp.items():
                if _sid in out:
                    continue
                _fn = _imp_names.get(int(_sid), "")
                _fn_key = os.path.basename(str(_fn)).lower() if _fn else ""
                _local_sid = _local_sid_by_name.get(_fn_key) if _fn_key else None
                _bu = _g.get("build_up") or _imp_bu_sid.get(int(_sid)) or (
                    _imp_bu_name.get(_fn_key) if _fn_key else None)
                if _local_sid:
                    # 本机已有同名曲目 ⇒ 网格仍以本机为准，但 Build Up 是
                    # “这首歌的手工标记”，必须从导入包补到本机 song_id 上；
                    # 否则 DJ 机导出的标记在演出机永远不生效。
                    if (_local_sid in out and _local_sid not in manual_clears
                            and not out[_local_sid].get("build_up") and _bu):
                        out[_local_sid]["build_up"] = _bu
                    continue
                _manual = _g.get("manual") if isinstance(_g.get("manual"), dict) else None
                _gel = _bg.effective_grid(_g, _manual) if _bg is not None else dict(_g)
                _item = {"bpm": _gel.get("bpm"), "beat_len": _gel.get("beat_len"),
                         "anchor": _gel.get("anchor"), "conf": _g.get("conf"),
                         "src": _gel.get("src") or _g.get("src"),
                         "dur": _g.get("dur"), "flip": _g.get("flip") or 0.0,
                         "build_up": _bu}
                if _gel.get("segments"):
                    _item["segments"] = _gel["segments"]
                if _gel.get("anchors"):
                    _item["anchors"] = _gel["anchors"]
                if _g.get("build_origin") == "manual":
                    _item["build_up"] = _g.get("build_up")
                elif not _item.get("build_up"):
                    _bu = _bu_by_name.get(os.path.basename(str(_fn)).lower()) if _fn else None
                    if _bu:
                        _item["build_up"] = _bu
                out[_sid] = _item
            # 网格被 src/conf 门槛过滤掉、但包里有 Build Up 的歌：
            # 只要本机有同名曲目且本机没标记，也把手工标记补过去。
            for _fn_key, _bu in _imp_bu_name.items():
                _local_sid = _local_sid_by_name.get(_fn_key)
                if (_local_sid in out and _local_sid not in manual_clears
                        and not out[_local_sid].get("build_up")):
                    out[_local_sid]["build_up"] = _bu
            if _imp:
                print("[曲库] 合并导入包：+%d 条离线网格" % len(_imp))
        except Exception:                                        # noqa: BLE001
            pass
        try:
            self.engine.set_song_grids(out)
        except Exception:
            pass
        # ★★ 2026-10-31（用户「erlib 的扫描要和 eravj 一样」）：把**导入包里的能量段落**
        #   也注入引擎。原来只有本机曲库有段落（`cfg["music_meta"][path]`），导入的歌
        #   文件不在本机、没有 path ⇒ 没有段落色带、也不按段落切素材（"不一样"）。
        #   ⚠ 本机优先：同一 sid 两边都有时用本机的（本机扫的是真实文件）。
        try:
            from config import app_base_dir as _abd
            import imported_lib as _IL2
            _secm = {}
            for _sid, _t in _IL2.lookup_sections(_abd()).items():
                if _sid in self._grid_path_by_sid:
                    continue
                _secm[int(_sid)] = _t
            self.engine.set_song_sections(_secm)
            if _secm:
                print("[曲库] 合并导入包：+%d 条段落表" % len(_secm))
        except Exception:                                        # noqa: BLE001
            pass
        return len(out)

    def _restore_cue_sheets(self):
        """启动 300ms 后：把**每个码表图层各自绑定**的表装回引擎。

        ★ 2026-12-01（需求：码表按图层独立绑定）：引擎现在是每层各一份码表运行时
          （`engine.set_cue_sheet(..., layer=lay)` / `CueLayerState`），所以逐层恢复：
          每个 `is_cuesheet` 图层按自己的 `cuesheet_path`（老工程只有 `cuesheet_id`
          文件名时按码表索引解析成完整路径并补写 `cuesheet_path`）装载自己的表，
          两个图层同时跑、互不影响。
          · 老工程迁移：更老版本把"唯一一张在用的表"存在 `cfg["cue"]` 的全局字段里
            （`sheet_path` / `sheet` / `cuesheet`）——现在绑定是图层属性，迁移到
            **第一个码表图层**，不报错、不丢配置。
          · 只装表、不选曲目（`track=None`）——曲目由认歌决定，那时会自动选；
          · 表不在索引里 / 文件被移走 ⇒ 跳过并记一行，**绝不弹窗**；
          · 全程 try/except：一张表坏了不影响别的图层，更不影响启动。
        """
        try:
            ents = []
            try:
                ents = list((self.cfg["cue"] or {}).get("sheets") or [])
            except Exception:                                    # noqa: BLE001
                ents = []
            try:
                media_dir = str((self.cfg["cue"] or {}).get("media_dir") or "")
            except Exception:                                    # noqa: BLE001
                media_dir = ""
            import cue_layer_sync as _cls
            import cuesheet as _cs
            lays = [lay for lay in (getattr(self.engine, "layers", None) or [])
                    if getattr(lay, "is_cuesheet", False)]
            if not lays:
                return
            # ★ 老工程迁移（全局唯一码表字段 → 第一个码表图层）
            try:
                legacy = ""
                cue_cfg = self.cfg["cue"] or {}
                for _k in ("sheet_path", "sheet", "cuesheet"):
                    _v = str(cue_cfg.get(_k) or "").strip()
                    if _v:
                        legacy = _v
                        break
                bound = [l for l in lays
                         if str(getattr(l, "cuesheet_id", "") or "").strip()
                         or str(getattr(l, "cuesheet_path", "") or "").strip()]
                if legacy and not bound:
                    _p0 = _cls.resolve_path(legacy, ents)
                    if _p0:
                        _mig = lays[0]
                        _mig.cuesheet_path = _p0
                        _mig.cuesheet_id = os.path.basename(_p0)
                        _mig.is_cuesheet = True
                        print("[码表] 老工程迁移：全局码表 %s → 图层 %s"
                              "（各层绑定独立，迁移到第一个码表图层）"
                              % (os.path.basename(_p0), getattr(_mig, "name", "") or "?"))
                        try:
                            self.save_layers()
                        except Exception:                        # noqa: BLE001
                            pass
            except Exception:                                    # noqa: BLE001
                pass
            n_ok, n_all = 0, 0
            for lay in lays:
                cid = str(getattr(lay, "cuesheet_id", "") or "").strip()
                p = _cls.migrate_binding(lay, ents)
                n_all += 1
                if not p:
                    print("[码表] 启动恢复跳过：图层 %s（%s）—— 包不在索引 / 文件不存在"
                          % (getattr(lay, "name", "") or "?", cid or "未绑定"))
                    continue
                try:
                    overrides = ((self.cfg["cue"] or {})
                                 .get("media_overrides", {}).get(p, {}))
                    sheet, info = _cs.load(p, media_dir=media_dir or None,
                                           media_overrides=overrides)
                    self.engine.set_cue_sheet(
                        sheet, media_paths=info.get("present_media") or {},
                        track=None, layer=lay,
                        sheet_id=cid or os.path.basename(p), sheet_path=p)
                    n_ok += 1
                    print("[码表] 图层 %s → %s（本层独立装载，%d 轨；不影响其他码表图层）"
                          % (getattr(lay, "name", "") or "?", os.path.basename(p),
                             len(getattr(sheet, "tracks", None) or [])))
                except Exception as e:                            # noqa: BLE001
                    print("[码表] 启动恢复失败：图层 %s（%s）（%s: %s）"
                          % (getattr(lay, "name", "") or "?", cid or p,
                             type(e).__name__, e))
            if n_ok:
                try:
                    _txt = self.engine.cue_layer_bindings_text()
                    if _txt:
                        print("[码表] 各图层绑定：" + _txt)
                        self.engine._cue_health("[码表] 各图层绑定：" + _txt)
                except Exception:                          # noqa: BLE001
                    pass
                print("[码表] 启动恢复 %d/%d 张（每个码表图层各装各的表，同时运行）"
                      % (n_ok, n_all))
                # ★★ 2026-11-06：装表是在启动 300ms 后做的，而 `layers_panel.rebuild()`
                #   早就跑过了 ⇒ 码表图层的素材行**还是空的**（用户看到"码表行没有缩略图"）。
                #   装完必须重填那些行（`sync_layer` 会按 `cue_media_paths(lay)` 建格子）。
                # ★ 2026-11-30：广播到**每一块屏**的面板（主屏只是其中一块）。
                try:
                    for _i, _lay in enumerate(self.engine.layers):
                        if getattr(_lay, "is_cuesheet", False):
                            self._layers_call("refresh_header", _i)
                            self._layers_call("sync_layer", _i)
                    self._layers_call("refresh_playing")
                except Exception:                                # noqa: BLE001
                    pass
        except Exception:                                        # noqa: BLE001
            pass

    def _merge_imported_song_meta(self):
        """把**导入包**的歌并入 `_song_meta_by_id`（HUD 歌名用）。返回并入条数。

        ★★ 2026-10-31（用户「怎么输出预览不显示我在放那首歌」）：
          导入包的歌没有本机文件、不在 `cfg["music_meta"]` 里，只有
          `imported_meta.db` 里那一条（按 song_id）。识别能命中（指纹在库里），
          但 HUD 查 `_song_meta_by_id` 查不到 ⇒ 输出预览里没有 🎵 歌名。

        ⚠ 只补 title/artist（曲风已下线，别再复活）；
        ⚠ 已存在的 sid **不覆盖**（本机曲库 / 码表包的信息更全，优先保留）。
        """
        from config import app_base_dir
        import imported_lib as _IL
        added = 0
        for sid, m in (_IL.song_meta_by_sid(app_base_dir()) or {}).items():
            if sid in self._song_meta_by_id:
                continue
            self._song_meta_by_id[sid] = m
            added += 1
        return added

    def _merge_cue_song_meta(self):
        """把 `cfg["cue"]["fp_songs"]` 的曲目并入 `_song_meta_by_id`（HUD 歌名 / 曲风查表）。

        为什么必须有它（2026-10-17 用户报「识别出来了 HUD 怎么不显示歌名」）：
          码表包带来的歌**不在本机曲库**（`cfg["music_meta"]`）里 —— 它在指纹库里用的是
          **合成 id** `int(md5("fp:"+fp_id)[:8],16)`（`cue_fp_pack.fp_song_id()`）。
          而 `_song_meta_by_id` 原来只从 `music_meta` + `imported_lib` 构建
          ⇒ 歌认出来了（`recognized_song_id` = 合成 id），查表却是空的
          ⇒ HUD 退化到"只显示曲风"（码表歌连曲风都没有 ⇒ 整行空白）。
          ⚠ 这是**同一件事的两套 id 空间**没打通，不是 HUD 绘制问题。

        幂等：本机曲库已有同 id 的**不覆盖**（本机信息优先，与 `imported_lib` 的合并策略一致）。
        返回新增条数（0 ⇒ 无变化、不写配置）。
        """
        n = 0
        try:
            songs = (self.cfg["cue"] or {}).get("fp_songs") or {}
        except Exception:                                        # noqa: BLE001
            songs = {}
        # Recompute after either import order, outside the audio and render loops.
        import imported_lib, sqlite3
        from config import app_base_dir
        try:
            aliases = imported_lib.cue_aliases(app_base_dir(), songs)
        except (OSError, sqlite3.Error) as exc:
            print("[码表] 同曲查询失败", exc)
            aliases = {}
        engine = getattr(self, "engine", None)
        if engine is not None:
            engine._cue_imp_cache = None
            try:
                engine._cue_import_index()  # warm outside the render loop
            except (OSError, sqlite3.Error) as exc:
                print("[码表] 导入库索引更新失败", exc)
            engine._cue_aliases = aliases
            # The render thread invalidates each layer by alias snapshot identity.
        for _fp, rec in list(songs.items()):
            rec = rec or {}
            try:
                sid = int(rec.get("song_id"))
            except (TypeError, ValueError):
                continue
            if sid in self._song_meta_by_id:
                continue
            self._song_meta_by_id[sid] = {
                "path": "",
                "title": str(rec.get("title") or "") or str(_fp),
                "artist": str(rec.get("artist") or ""),
                "genres": [],
                "cue": True,        # 来源标记：HUD 据此显示艺人而不是曲风（码表歌没有曲风）
            }
            n += 1
        if n:
            print("[码表] 歌名映射 +%d 首（来自码表包）" % n)
        return n

    def _init_recognizer(self):
        """曲库就绪后启用现场识别：建指纹库 + song_id→meta 映射（无库则跳过）"""
        from config import app_base_dir
        # 离线节拍网格：与指纹库无关，先注入（曲库即算好，演出中只查表）
        try:
            self._inject_song_grids()
        except Exception:
            pass
        db_path = storage_join(app_base_dir(), "fingerprints.db")
        if not os.path.exists(db_path):
            return
        meta = self.cfg["music_meta"] or {}
        for p, m in meta.items():
            sid = m.get("song_id")
            if sid:
                self._song_meta_by_id[sid] = {
                    "path": p,
                    "title": m.get("title") or os.path.basename(p),
                    "artist": m.get("artist") or "",
                    "genres": m.get("genres") or [],
                }
        # ★ 2026-10-30 用户「大砍刀」：原「合并导入包的曲风」整块删除
        #   （`imported_lib.lookup_genres` 已随曲风链路一并移除）。
        #   `_song_meta_by_id` 仍由本机曲库 + 码表包提供，HUD 歌名照常显示。
        # ★★ 2026-10-31 修正（用户「怎么输出预览不显示我在放那首歌」）：
        #   上面那句话对**导入包的歌**不成立 —— 它们不在 `cfg["music_meta"]` 里
        #   （本机没文件，按 song_id 存在 `imported_meta.db`）⇒ 认出来了、HUD 却没有
        #   「🎵 歌名」那一行（截图：在放 `(10) [天音] Fly Anima.flac`，只显示 BPM/能量）。
        #   曲风不恢复（那刀是对的），只补 **title/artist**。
        try:
            self._merge_imported_song_meta()
        except Exception as _e:                                  # noqa: BLE001
            print("[识别] 合并导入包歌名失败：%s" % _e)
        # ★ 2026-10-17：码表包带来的歌（合成 id）也并入 —— 否则认出来但 HUD 查不到歌名
        try:
            self._merge_cue_song_meta()
        except Exception as _e:                                  # noqa: BLE001
            print("[码表] 合并歌名映射失败：%s" % _e)
        if not self._song_meta_by_id:
            return
        try:
            from fp import FingerprintDB
            if self._fp_db is not None:      # 重建：关闭旧连接，扫描后拿最新数据
                try:
                    self._fp_db.close()
                except Exception:
                    pass
            self._fp_db = FingerprintDB(db_path)
            # ★★ 只让"当前曲库里真实存在"的歌参与匹配（防假阳性）
            try:
                _n = self._fp_db.set_allowed(self._allowed_song_ids())
                print("[识别] 有效曲目 %d 个（其余历史指纹不参与匹配）" % _n)
            except Exception as _e:                              # noqa: BLE001
                print("[识别] 白名单设置失败：%s" % _e)
            self.audio.set_recognizer(self._fp_db)
            try:
                self.audio.set_allowed_provider(self._allowed_song_ids)
            except Exception:                                    # noqa: BLE001
                pass
            # ★★ 2026-10-27（C 组误识别 C：B 站 200BPM 快歌误锁到 142BPM 的歌）：注入
            #   「song_id → 库内 BPM」提供者，识别线程用它跟实时 bpm_display 做一致性校验。
            #   取值口径与注入给引擎的网格**同一份**（`_song_grid_lookup` 装的就是
            #   `effective_grid` 的产物，已含 `grid_manual.bpm_manual` 的手工覆盖）⇒
            #   用户改过 BPM 的曲子，校验用的也是改后的值，不会自相矛盾。
            # ★ 2026-10-27：老数据迁移 —— `fp_songs` 以前漏存包内曲目的 `bpm`，
            #   这里按 `sheet` 分组解一次 `.ercue` 的 `cuesheet.json` 补齐（幂等、只补缺的），
            #   补到就落盘。放在注入 provider **之前**，保证第一次识别就能用上。
            try:
                import cue_fp_pack as _cfp
                _nfix = _cfp.migrate_fp_song_bpm(self.cfg)
                if _nfix:
                    self.cfg.save()
                    print("[识别] 包内曲目 BPM 补齐 %d 条（供 BPM 一致性校验）" % _nfix)
            except Exception as _e:                              # noqa: BLE001
                print("[识别] 包内曲目 BPM 迁移失败（不影响识别）：%s" % _e)
            try:
                self.audio.set_song_bpm_provider(self._lib_bpm_of)
            except Exception:                                    # noqa: BLE001
                pass
            # ★★ 2026-10-22：**指纹 id 自愈**（后台线程，绝不卡启动）。
            #   背景：历史扫描时若路径写法变过（`<盘符>://` vs `<盘符>:/`），同一条曲目在库里
            #   会存成**旧的 song_id**；白名单只认"按当前路径算出的 id" ⇒ 该曲永远
            #   命中哈希却 0 票（局域网实测：hit=208/217、raw=0）。
            #   这里用库内文件实测一次，证据足够（票数≥100 且 offset≈取样点）才改挂。
            try:
                import threading as _th
                _th.Thread(target=self._heal_fp_ids_bg, args=(self._fp_db,),
                           name="fp-id-heal", daemon=True).start()
            except Exception:                                    # noqa: BLE001
                pass
            # ★ 启动时**一次性对账**（把历史遗留的"撞车"清掉）：以前"先导码表、后加曲库"
            #   会在库里留下两份指纹（合成 id + 路径 id）⇒ 票数被拆一半 ⇒ 时认时不认。
            #   ⚠ 启动路径**必须零重活**：它只比 `cfg["cue"]["fp_songs"]` 的键与
            #     `music_meta` 的 fp_id 集合，撞车才动库；**不解包、不解码音频**。
            #     没有撞车时 0 删除、0 写盘（所以不会"每次启动都改一次配置"）。
            try:
                import cue_fp_pack as _cfp
                _rec = _cfp.reconcile_dupes(self.cfg, self._fp_db)
                if _rec.get("dropped"):
                    print("[码表] 启动对账：清掉 %d 首与本机曲库撞车的合成指纹（%d 行）"
                          % (len(_rec.get("dropped") or []), int(_rec.get("rows", 0) or 0)))
            except Exception:                                    # noqa: BLE001
                pass
        except Exception as e:                                   # noqa: BLE001
            # ⚠ 2026-10-10 审计：以前这里是 `pass` —— 指纹库打不开（损坏/被占用/路径异常）时
            #   现场识别**静默失效**（认不出歌 → 拿不到精确曲风与离线八拍网格），
            #   而且零线索、无从排查。现在补：① 控制台 ② engine_error.log（本文件已有先例）
            #   ③ 复用 audio.state.error 给出用户可见提示（lbl_warn 会显示）。
            print("[识别] 指纹库初始化失败：%s" % e)
            try:
                import traceback
                from config import app_base_dir as _abd
                with open_log(storage_join(_abd(), "engine_error.log"),
                          "a", encoding="utf-8") as _f:
                    _f.write("[%s] 指纹库初始化失败：%s\n%s\n"
                             % (time.strftime("%Y-%m-%d %H:%M:%S"), e,
                                traceback.format_exc()))
            except Exception:                                    # noqa: BLE001
                pass
            # 用户可见提示：复用**已有**的 `audio.state.error` 字段（不新造字段）。
            # 它在 `_update_status` 里经 `snap["error"]` 显示到 `lbl_warn`。
            try:
                self.audio.state.error = "指纹库不可用，现场识别已关闭"
            except Exception:                                    # noqa: BLE001
                pass
            # 与旧实现行为一致：识别器未绑定 ⇒ 现场识别不启用。
            self._fp_db = None

    def open_music_library(self):
        return self._music_wf.open_music_library()

    def import_erlib_package(self):
        return self._music_wf.import_erlib_package()

    def _on_erlib_progress(self, a, b, s):
        return self._music_wf._on_erlib_progress(a, b, s)

    def _ask_import_duplicates(self, pkg_path):
        return self._music_wf._ask_import_duplicates(pkg_path)

    def _on_erlib_imported(self, st, n_old):
        return self._music_wf._on_erlib_imported(st, n_old)

    def _on_erlib_failed(self, msg):
        return self._music_wf._on_erlib_failed(msg)

    def import_music_dir(self):
        return self._music_wf.import_music_dir()

    def import_music_files(self):
        return self._music_wf.import_music_files()

    def _add_music(self, paths):
        return self._music_wf._add_music(paths)

    def _scan_busy(self):
        return self._music_wf._scan_busy()

    def _on_music_progress(self, done, total, path=""):
        return self._music_wf._on_music_progress(done, total, path)

    def _on_music_scan_done(self, *_a):
        return self._music_wf._on_music_scan_done(*_a)

    def scan_music(self, force=False):
        return self._music_wf.scan_music(force)

    # ------------------------------------------------------------------ 查重
    def find_duplicate_music(self, auto=False):
        return self._music_wf.find_duplicate_music(auto)

    def _show_duplicate_dialogs(self, pairs):
        return self._music_wf._show_duplicate_dialogs(pairs)

    def rescan_music(self, path):
        return self._music_wf.rescan_music(path)

    def show_music_info(self, path):
        return self._music_wf.show_music_info(path)

    def show_clear_music_analysis(self):
        return self._music_wf.show_clear_music_analysis()

    def _analysis_keep_paths(self):
        return self._music_wf._analysis_keep_paths()

    def _analysis_keep_fp_ids(self, keep_paths=None):
        return self._music_wf._analysis_keep_fp_ids(keep_paths)

    def clear_music_analysis(self):
        return self._music_wf.clear_music_analysis()

    def remove_music(self, path):
        return self._music_wf.remove_music(path)

    def remove_music_many(self, paths):
        return self._music_wf.remove_music_many(paths)

    def _drop_fingerprints(self, sids):
        return self._music_wf._drop_fingerprints(sids)

    def _schedule_drop_fingerprints(self, sids):
        return self._music_wf._schedule_drop_fingerprints(sids)

    def _show_spout_unavailable(self, err):
        return self._settings_ctrl._show_spout_unavailable(err)

    def _set_spout_checkbox(self, checked, enabled=None):
        return self._settings_ctrl._set_spout_checkbox(checked, enabled=enabled)

    def _run_spout_probe_then(self, on_result):
        return self._settings_ctrl._run_spout_probe_then(on_result)

    def _force_all_displays_closed(self):
        """启动时把所有输出显示统一设为「关闭（不弹出输出窗口）」。

        用户要求：不论单屏还是多屏配置，每次打开软件都不要自动弹显示器输出；
        Spout/NDI 路由保持原样。关闭值 = display -2 / output.screen -2。
        """
        changed = False
        try:
            o = self.cfg.data.setdefault("output", {})
            if int(o.get("screen", -2) if o.get("screen") is not None else -2) != -2:
                o["screen"] = -2
                changed = True
        except Exception:                                      # noqa: BLE001
            pass
        try:
            for cfg in (self.cfg.data.get("output", {}).get("configs") or []):
                for s in (cfg.get("screens") or []):
                    try:
                        if int(s.get("display", -2) if s.get("display") is not None
                               else -2) != -2:
                            s["display"] = -2
                            changed = True
                    except Exception:                          # noqa: BLE001
                        s["display"] = -2
                        changed = True
        except Exception:                                      # noqa: BLE001
            pass
        if changed:
            try:
                self.cfg.save()
            except Exception:                                  # noqa: BLE001
                pass

    def _migrate_library_paths(self):
        return self._media_wf._migrate_library_paths()

    def library_dir(self):
        return self._media_wf.library_dir()

    def set_library_dir(self):
        return self._media_wf.set_library_dir()

    def _get_import_strategy(self):
        return self._media_wf._get_import_strategy()

    def _ask_import_strategy(self):
        return self._media_wf._ask_import_strategy()

    def _ask_duplicate_import(self, dupes):
        return self._media_wf._ask_duplicate_import(dupes)

    def _purge_for_replace(self, old_path, delete_file=False):
        return self._media_wf._purge_for_replace(old_path, delete_file)

    def _copy_into_lib(self, src, lib, delete_after=False):
        return self._media_wf._copy_into_lib(src, lib, delete_after)

    def _import_paths(self, paths):
        return self._media_wf._import_paths(paths)

    def _copy_into_lib_silent(self, src, lib, delete_after=False):
        return self._media_wf._copy_into_lib_silent(src, lib, delete_after)

    def _on_import_scanned(self, n):
        return self._media_wf._on_import_scanned(n)

    def _on_import_progress(self, processed, total, path, verification):
        return self._media_wf._on_import_progress(processed, total, path, verification)

    def _on_import_batch(self, items):
        return self._media_wf._on_import_batch(items)

    def _append_grid_items(self, items):
        return self._media_wf._append_grid_items(items)

    def _on_import_done(self, new_n, skip_n):
        return self._media_wf._on_import_done(new_n, skip_n)

    def _skip_import_verification(self):
        return self._media_wf._skip_import_verification()

    def _on_import_failed(self, msg):
        return self._media_wf._on_import_failed(msg)

    def _thumbs_done(self):
        return self._media_wf._thumbs_done()

    def _on_thumb_progress(self, done, total):
        return self._media_wf._on_thumb_progress(done, total)

    # ---- 缺缩略图的补扫（启动 / 清缓存后 / 导入中断后）----
    def _heartbeat(self):
        """主线程心跳：卡顿看门狗靠它判断主线程有没有卡住（见 src/stallwatch.py）。"""
        self._hb["t"] = time.perf_counter()

    def _start_thumb_backfill(self, items=None):
        return self._media_wf._start_thumb_backfill(items)

    def _foreground_media_work(self):
        return self._media_wf._foreground_media_work()

    # ---- 素材编码普查（GPU 解码的前提）----
    def _start_codec_probe(self):
        return self._media_wf._start_codec_probe()

    def _on_codec_probe_progress(self, done, total):
        return self._media_wf._on_codec_probe_progress(done, total)

    def _on_codec_probe_done(self, n):
        return self._media_wf._on_codec_probe_done(n)

    def _on_codec_probe_finished(self):
        return self._media_wf._on_codec_probe_finished()

    # ---- 一次性校正 alpha 判定（修好 av.open GBK bug 的收尾）----
    def _start_alpha_migration(self, tries=0):
        return self._media_wf._start_alpha_migration(tries)

    def _finish_alpha_migration(self, n_alpha=0, n_plain=0):
        return self._media_wf._finish_alpha_migration(n_alpha, n_plain)

    def _on_backfill_progress(self, done, total):
        return self._media_wf._on_backfill_progress(done, total)

    def _on_backfill_done(self, n):
        return self._media_wf._on_backfill_done(n)

    def _fill_tag_combo(self):
        return self._media_wf._fill_tag_combo()

    def refresh_grid(self, icons_only=False, *, updated_paths=None):
        return self._media_wf.refresh_grid(icons_only, updated_paths=updated_paths)

    def _populate_grid(self, grid, count_lbl, icons_only=False, *, updated_paths=None):
        return self._media_wf._populate_grid(grid, count_lbl, icons_only, updated_paths=updated_paths)

    def _schedule_library_refresh(self):
        return self._media_wf._schedule_library_refresh()


    def _exists_cached(self, path):
        return self._media_wf._exists_cached(path)

    def _item_text(self, it):
        return self._media_wf._item_text(it)

    def _item_tooltip(self, it):
        return self._media_wf._item_tooltip(it)

    def _tint_role(self, li, it):
        return self._media_wf._tint_role(li, it)

    def refresh_lib_category_counts(self):
        return self._media_wf.refresh_lib_category_counts()

    def set_kind_filter(self, i):
        return self._media_wf.set_kind_filter(i)

    def set_cat_filter(self, i):
        return self._media_wf.set_cat_filter(i)

    def set_dyn_filter(self, i):
        return self._media_wf.set_dyn_filter(i)

    def set_role_filter(self, i):
        return self._media_wf.set_role_filter(i)

    def toggle_role(self, key, items):
        return self._media_wf.toggle_role(key, items)

    def toggle_exclude(self, items):
        return self._media_wf.toggle_exclude(items)

    def reveal_in_explorer(self, path):
        return self._media_wf.reveal_in_explorer(path)

    def _scan_scope_items(self, paths=None, force=False):
        # ★ 2026-11-25：excluded 视频也要进代理检测/转码（只影响打标/匹配）；
        #   图片/GIF 永远不在此列。
        return self._media_wf._scan_scope_items(paths, force)

    def _ask_proxy_plan(self, plan):
        return self._media_wf._ask_proxy_plan(plan)

    def _on_proxy_plan(self, plan):
        # ★ 2026-11-21：**绝不能在这里 `self._proxy_scan = None`**。
        #   `done` 是 ProxyScanWorker.run() 里 emit 的，此时 QThread 还在运行；
        #   Python 丢掉最后一个引用 ⇒ PySide 立刻析构 QThread ⇒ Qt
        #   qFatal("QThread: Destroyed while thread is still running") ⇒ abort
        #   （0xc0000409 / Qt6Core.dll，用户实测导入后点扫描就闪退）。
        #   引用保持到下一次扫描；`scan_tags()` 已有 isRunning() 互斥，不会叠加。
        return self._media_wf._on_proxy_plan(plan)

    def _on_proxy_scan_failed(self, msg):
        # 同上：不能清引用（QThread 仍在 run() 里）。
        return self._media_wf._on_proxy_scan_failed(msg)

    def _start_proxy(self, plan, req):
        return self._media_wf._start_proxy(plan, req)

    def _on_proxy_progress(self, done, total, name, eta):
        return self._media_wf._on_proxy_progress(done, total, name, eta)

    def _on_proxy_file_done(self, src, dst, ok, meta):
        return self._media_wf._on_proxy_file_done(src, dst, ok, meta)

    def _on_proxy_paused(self, paused):
        return self._media_wf._on_proxy_paused(paused)

    def _on_proxy_finished(self, ok, fail, last, req):
        # ★ 2026-11-21：ProxyConvertWorker.finished 是自定义信号（run() 末尾 emit），
        #   此时线程仍在运行；在这里清空引用会析构 QThread ⇒ Qt abort。保持引用。
        return self._media_wf._on_proxy_finished(ok, fail, last, req)

    def _start_tag_scan(self, paths, force, quiet, items):
        return self._media_wf._start_tag_scan(paths, force, quiet, items)

    def scan_tags(self, paths=None, force=False, quiet=False):
        return self._media_wf.scan_tags(paths, force, quiet)

    def _on_scan_progress(self, done, total):
        return self._media_wf._on_scan_progress(done, total)

    def _hide_codec_bar(self):
        return self._media_wf._hide_codec_bar()

    def _show_scan_issues(self, worker, quiet=False):
        return self._media_wf._show_scan_issues(worker, quiet)

    def _on_scan_done(self):
        return self._media_wf._on_scan_done()

    def _auto_scan_unscanned(self):
        return self._media_wf._auto_scan_unscanned()

    def _on_dyn_scan_done(self):
        return self._media_wf._on_dyn_scan_done()

    def show_cache_info(self):
        return self._media_wf.show_cache_info()

    def clear_thumb_cache(self):
        return self._media_wf.clear_thumb_cache()

    def remove_media(self, item):
        return self._media_wf.remove_media(item)

    def confirm_remove_media(self, items):
        return self._media_wf.confirm_remove_media(items)

    def open_import_settings(self):
        return self._media_wf.open_import_settings()

    # ================= 图层操作 =================
    def add_to_layer(self, layer_idx, items):
        if not (0 <= layer_idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[layer_idx]
        if getattr(lay, "auto_mode", False):
            return  # 自动图层素材由「角色 + 动态档」自动填充，不接受手动拖入
        for m in items:
            if m and m not in lay.clips:
                lay.append_clip(m)
        if lay.cur < 0 and lay.clips and lay.fixed < 0:
            self.engine._switch_layer_to(lay, 0, instant=True)
        self.save_layers()
        self._layers_call("sync_layer", layer_idx)

    def play_to_layer(self, layer_idx, items):
        """加入图层并立即切到该素材"""
        self.add_to_layer(layer_idx, items)
        if not (0 <= layer_idx < len(self.engine.layers)) or not items:
            return
        lay = self.engine.layers[layer_idx]
        try:
            idx = lay.clips.index(items[0])
        except ValueError:
            return
        self.engine._switch_layer_to(lay, idx)
        self._layers_call("refresh_playing")

    def _drop_from_layer(self, layer_idx, item):
        """把素材从指定图层移除（同一素材在别的图层里不受影响）"""
        if not (0 <= layer_idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[layer_idx]
        if item not in lay.clips:
            return
        try:
            _di = lay.clips.index(item)
        except ValueError:
            return
        was_cur = (0 <= lay.cur < len(lay.clips) and lay.clips[lay.cur] is item)
        lay.remove_clip_at(_di)
        if lay.cur == _di:
            lay.cur = -1
            lay.prev_idx = -1
        elif lay.cur > _di:
            lay.cur -= 1
        if lay.prev_idx == _di:
            lay.prev_idx = -1
        elif lay.prev_idx > _di:
            lay.prev_idx -= 1
        if lay.cur >= len(lay.clips):
            lay.cur = -1
            lay.prev_idx = -1
        # 仅当该素材不再被本层任何播放器使用，才释放解码器
        still_used = (lay.player is not None and lay.player.path == item.path)
        if not still_used and not was_cur:
            pp = lay.cache.pop(item.path, None)
            if pp is not None and pp is not lay.player and pp is not lay.prev_player:
                pp.close()
        self._layers_call("sync_layer", layer_idx)

    def remove_from_layer(self, layer_idx, item):
        """从指定图层移除（素材格右键 / 素材库菜单带图层时使用）"""
        self._drop_from_layer(layer_idx, item)
        self.save_layers()

    def remove_from_all_layers(self, item):
        """从所有图层移除（素材库右键"从所有图层移除"用）。
        单图层异常不中断其余图层（否则批量删除时会留下残留）"""
        for i in range(len(self.engine.layers)):
            try:
                self._drop_from_layer(i, item)
            except Exception:
                pass
        self.save_layers()

    def remove_item_everywhere(self, item):
        self.remove_from_all_layers(item)

    def clips_dropped_to_layer(self, layer_idx, paths):
        """素材库/资源管理器拖入图层行"""
        items = []
        for p in paths:
            m = self.library.get(p)
            if m is None:
                try:
                    m = MediaItem(p)
                    if not m.kind:
                        continue
                    self.library[p] = m
                except Exception:
                    continue
            items.append(m)
        if not items:
            return
        self.cfg["library"] = list(self.library.keys())
        self.add_to_layer(layer_idx, items)
        self.refresh_grid()
        self._fill_tag_combo()

    def clips_cross_moved(self, from_idx, to_idx, paths):
        """图层间互拖：从 from 移除，加入 to"""
        if not (0 <= from_idx < len(self.engine.layers)) or not (0 <= to_idx < len(self.engine.layers)):
            return
        src = self.engine.layers[from_idx]
        dst = self.engine.layers[to_idx]
        if getattr(src, "auto_mode", False) or getattr(dst, "auto_mode", False):
            return  # 自动图层素材自动管理，不支持手动互拖
        items = []
        for p in paths:
            for _si, m in enumerate(list(src.clips)):
                if m.path == p:
                    xf = dict(src.clip_xform(_si))
                    src.remove_clip_at(_si)
                    if src.cur == _si:
                        src.cur = -1
                        src.prev_idx = -1
                    elif src.cur > _si:
                        src.cur -= 1
                    if src.prev_idx == _si:
                        src.prev_idx = -1
                    elif src.prev_idx > _si:
                        src.prev_idx -= 1
                    items.append((m, xf))
                    break
        self._layers_call("sync_layer", from_idx)
        if items:
            for m, xf in items:
                # 目标层已有同一素材 ⇒ **直接覆盖它的属性**（用户要求）
                try:
                    _ti = dst.clips.index(m)
                except ValueError:
                    _ti = -1
                if _ti >= 0:
                    dst.set_clip_xform(_ti, xf)
                else:
                    dst.append_clip(m, xf)
            if dst.cur < 0 and dst.clips and dst.fixed < 0:
                self.engine._switch_layer_to(dst, 0, instant=True)
            self.save_layers()
            self._layers_call("sync_layer", to_idx)
        else:
            self.save_layers()

    def clips_reorder_request(self, layer_idx, paths, drop_row):
        """行内拖动排序：把 paths 中的素材移动到 drop_row 位置（transform 跟着走）"""
        if not (0 <= layer_idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[layer_idx]
        lay.ensure_clip_xforms()
        want = set(paths)
        src_rows = [i for i, m in enumerate(lay.clips) if m.path in want]
        if not src_rows:
            return
        moving = [(lay.clips[i], dict(lay.clip_xforms[i])) for i in src_rows]
        rest = [(m, dict(lay.clip_xforms[i]))
                for i, m in enumerate(lay.clips) if i not in set(src_rows)]
        # drop_row 是**拖动前**的行号：减掉它前面被移走的条目
        ins = int(drop_row) - sum(1 for i in src_rows if i < int(drop_row))
        ins = max(0, min(len(rest), ins))
        merged = rest[:ins] + moving + rest[ins:]
        lay.clips = [m for m, _xf in merged]
        lay.clip_xforms = [dict(xf) for _m, xf in merged]
        cur_item = lay.clips[lay.cur] if 0 <= lay.cur < len(lay.clips) else None
        if cur_item is not None:
            lay.cur = lay.clips.index(cur_item)
        self.save_layers()
        self._layers_call("sync_layer", layer_idx)

    def clips_reordered(self, layer_idx, order):
        if not (0 <= layer_idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[layer_idx]
        if len(order) != len(lay.clips):
            return
        lay.ensure_clip_xforms()
        _xf_by_id = {id(m): dict(lay.clip_xforms[i])
                     for i, m in enumerate(lay.clips)}
        cur_item = lay.clips[lay.cur] if 0 <= lay.cur < len(lay.clips) else None
        lay.clips = list(order)
        lay.clip_xforms = [dict(_xf_by_id.get(id(m), lay._default_clip_xform(m)))
                           for m in lay.clips]
        if cur_item in lay.clips:
            lay.cur = lay.clips.index(cur_item)
        self.save_layers()

    def on_layer_pick(self, idx):
        self._cur_layer = idx

    def _add_build_up_action(self, menu, lay):
        from layer_policy import effect_target
        if not effect_target(lay):
            return
        from build_up_fx import participates
        action = menu.addAction(T("参与 Build Up 效果"))
        action.setObjectName("layerBuildUp")
        action.setCheckable(True)
        action.setChecked(participates(lay))
        if getattr(lay, "lock_motion", False):
            from build_up_fx import LOCKED_HINT
            action.setEnabled(False)
            action.setToolTip(T(LOCKED_HINT))
            return

        def change(checked):
            if not effect_target(lay) or getattr(lay, "lock_motion", False):
                return
            lay.build_up_enabled = bool(checked)
            self.save_layers()
        action.triggered.connect(change)

    def _screen_dict_by_id(self, screen_id):
        if not screen_id:
            return None
        try:
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            return _om.screen_by_id(cfg, str(screen_id)) if cfg else None
        except Exception:                                          # noqa: BLE001
            return None

    def _main_screen_dict(self):
        try:
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            return _om.main_screen(cfg) if cfg else None
        except Exception:                                          # noqa: BLE001
            return None

    def _layer_vis_state(self, lay, screen_id=None):
        """返回图层在指定屏幕上的小眼睛状态；单屏/未给屏时回退主屏配置。"""
        from layer_policy import layer_visible_on_screen
        scr = self._screen_dict_by_id(screen_id) if (screen_id and self._multi_ui_active()) else None
        if scr is None:
            scr = self._main_screen_dict()
        return layer_visible_on_screen(scr, lay)

    def _layer_solo_state(self, lay, screen_id=None):
        """返回图层在指定屏幕上的 Solo 状态；单屏/未给屏时回退主屏配置。"""
        from layer_policy import layer_solo_on_screen
        scr = self._screen_dict_by_id(screen_id) if (screen_id and self._multi_ui_active()) else None
        if scr is None:
            scr = self._main_screen_dict()
        return layer_solo_on_screen(scr, lay)

    def _prune_screen_layer_state(self, scr, keep_ids):
        """清理已不在本屏的 layer_vis / solo_layer，避免重新挂回时复活旧状态。"""
        if not isinstance(scr, dict):
            return
        keep = {str(x) for x in (keep_ids or ())}
        lv = scr.get("layer_vis")
        if isinstance(lv, dict):
            for k in [k for k in list(lv.keys()) if str(k) not in keep]:
                lv.pop(k, None)
        sid = str(scr.get("solo_layer") or "")
        if sid and sid not in keep:
            scr["solo_layer"] = ""

    def _commit_screen_layers(self, scr, ordered_ids, cfg=None):
        """统一提交屏幕图层成员/顺序变更：清理残留状态、落盘、下发并刷新。"""
        if not isinstance(scr, dict):
            return
        ordered = [str(x) for x in (ordered_ids or [])]
        scr["layers"] = ordered
        scr["layers_bound"] = True
        self._prune_screen_layer_state(scr, ordered)
        try:
            self.engine.push_layers_to_cfg_now()
        except Exception:                                      # noqa: BLE001
            pass
        self.cfg.save()
        try:
            self.engine.set_output_config(cfg)
        except Exception:                                      # noqa: BLE001
            pass
        self._refresh_blocks_after_binding()
        self._layers_call("refresh_header")
        try:
            if hasattr(self, "output_studio") and self.output_studio is not None:
                self.output_studio.refresh_all()
        except Exception:                                      # noqa: BLE001
            pass

    def set_layer_visible(self, idx, visible, screen_id=None):
        """切换图层显隐：多屏复用图层按屏幕独立控制，不互相影响；独享或单屏直接改图层本体。"""
        if not (0 <= idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[idx]
        lid = str(getattr(lay, "lid", "") or "")
        vis = bool(visible)
        if screen_id and self._multi_ui_active() and len(self._layer_screens(lid)) >= 2:
            try:
                import output_model as _om
                cfg = _om.active_config(self.cfg.data)
                scr = _om.screen_by_id(cfg, str(screen_id)) if cfg else None
                if scr is not None and str(scr.get("type") or "") in ("main", "independent"):
                    lv = scr.get("layer_vis")
                    if not isinstance(lv, dict):
                        lv = {}
                        scr["layer_vis"] = lv
                    lv[lid] = vis
                    self.cfg.save()
                    try:
                        _upd = getattr(self.engine, "update_screen_layer_state", None)
                        if not (callable(_upd) and _upd(str(screen_id), layer_vis={lid: vis})):
                            self.engine.set_output_config(cfg)
                    except Exception:                              # noqa: BLE001
                        pass
                    self._layers_call("refresh_header", idx)
                    return
            except Exception as e:                                 # noqa: BLE001
                self._log_ui_error("set_layer_visible.screen", e)
        lay.visible = vis
        try:
            scr = self._screen_dict_by_id(screen_id)
            if scr is None and not self._multi_ui_active():
                import output_model as _om
                _cfg0 = _om.active_config(self.cfg.data)
                scr = _om.main_screen(_cfg0) if _cfg0 else None
            if isinstance(scr, dict) and isinstance(scr.get("layer_vis"), dict):
                scr["layer_vis"].pop(lid, None)
        except Exception:                                          # noqa: BLE001
            pass
        self.save_layers(idx, refresh_playing=False)

    def _layer_screens(self, lid):
        """返回当前多屏活动配置中使用了 `lid` 的可编辑屏幕 `[(sid, screen_dict), ...]`。"""
        if not lid:
            return []
        try:
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            if not cfg:
                return []
            all_ids = [str(l.lid) for l in (self.engine.layers or [])]
            target = str(lid)
            used = []
            for s in (cfg.get("screens") or []):
                if str(s.get("type") or "") not in ("main", "independent"):
                    continue
                if target in set(_om.effective_layers(cfg, s, all_ids)):
                    used.append((str(s.get("id") or ""), s))
            return used
        except Exception:                                          # noqa: BLE001
            return []

    def set_layer_on_screen(self, lid, sid, enabled):
        """将图层 `lid` 复用挂载到屏幕 `sid`（enabled=True）或仅从该屏移除（enabled=False）。"""
        if not lid or not sid:
            return False
        try:
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            if not cfg:
                return False
            scr = _om.screen_by_id(cfg, str(sid))
            if scr is None or str(scr.get("type") or "") not in ("main", "independent"):
                return False
            all_ids = [str(l.lid) for l in (self.engine.layers or [])]
            lid_s = str(lid)
            if lid_s not in set(all_ids):
                return False
            cur = [str(x) for x in _om.effective_layers(cfg, scr, all_ids)]
            if enabled:
                if lid_s in cur:
                    return False
                # 插入到合适位置（尊重 KV 置顶与全局相对顺序）
                ord_map = {x: i for i, x in enumerate(all_ids)}
                tgt_ord = ord_map.get(lid_s, len(all_ids))
                ins = len(cur)
                for pos, x in enumerate(cur):
                    if ord_map.get(x, len(all_ids)) > tgt_ord:
                        ins = pos
                        break
                cur.insert(ins, lid_s)
            else:
                if lid_s not in cur:
                    return False
                cur = [x for x in cur if x != lid_s]
            self._commit_screen_layers(scr, cur, cfg=cfg)
            return True
        except Exception as e:                                     # noqa: BLE001
            self._log_ui_error("set_layer_on_screen", e)
            return False

    def reuse_layers_to_screen(self, target_sid):
        """弹出「复用已有图层」对话框：勾选任意已有图层挂载到 `target_sid`（共享实例）。"""
        try:
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            if not cfg:
                return
            scr = _om.screen_by_id(cfg, str(target_sid or "")) or _om.main_screen(cfg)
            if scr is None or str(scr.get("type") or "") not in ("main", "independent"):
                return
            layers = list(self.engine.layers or [])
            if not layers:
                return
            all_ids = [str(l.lid) for l in layers]
            cur_order = [str(x) for x in _om.effective_layers(cfg, scr, all_ids)]
            cur_set = set(cur_order)
            main = _om.main_screen(cfg)
            main_ids = set(_om.effective_layers(cfg, main, all_ids)) if main is not None else set()

            dlg = QDialog(self)
            dlg.setWindowTitle(Tf("复用图层到「{}」", str(scr.get("name") or "屏幕")))
            dlg.setMinimumWidth(360)
            v = QVBoxLayout(dlg)
            tip = QLabel(T("勾选要在本屏显示的图层（与原屏共享同一图层，切换素材与进度严格同步、零额外解码）："))
            tip.setWordWrap(True)
            tip.setStyleSheet("color:#888;font-size:11px;")
            v.addWidget(tip)

            # 快捷一键按钮：主屏全选 / 主屏不含码表 / 清空
            qbar = QHBoxLayout()
            btn_m_nocue = QPushButton(T("同步主屏（不含码表）"))
            btn_m_all = QPushButton(T("同步主屏全部"))
            btn_clear = QPushButton(T("清空"))
            is_main = (main is not None and str(scr.get("id")) == str(main.get("id")))
            btn_m_nocue.setVisible(not is_main and bool(main_ids))
            btn_m_all.setVisible(not is_main and bool(main_ids))
            qbar.addWidget(btn_m_nocue)
            qbar.addWidget(btn_m_all)
            qbar.addWidget(btn_clear)
            qbar.addStretch(1)
            v.addLayout(qbar)

            lst = QListWidget()
            lst.setMinimumHeight(200)
            items = []
            for lay in layers:
                lid = str(lay.lid)
                tags = []
                if getattr(lay, "is_cuesheet", False):
                    tags.append(T("码表"))
                elif getattr(lay, "is_kv", False):
                    tags.append("Kv")
                elif getattr(lay, "auto_mode", False):
                    tags.append(T("自动"))
                else:
                    tags.append(T("手动"))
                used = self._layer_screens(lid)
                used_txt = "、".join(str(s.get("name") or sid) for sid, s in used) if used else T("未挂载")
                it = QListWidgetItem("%s  [%s]  (%s)" % (lay.name, "/".join(tags), used_txt))
                it.setData(Qt.UserRole, lid)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if lid in cur_set else Qt.Unchecked)
                lst.addItem(it)
                items.append((it, lid, bool(getattr(lay, "is_cuesheet", False))))
            v.addWidget(lst, 1)

            def _apply_preset(want_ids):
                ws = set(want_ids)
                for it, lid, _is_cue in items:
                    it.setCheckState(Qt.Checked if lid in ws else Qt.Unchecked)

            btn_m_nocue.clicked.connect(
                lambda _c=False: _apply_preset(
                    [lid for _it, lid, is_cue in items if lid in main_ids and not is_cue]))
            btn_m_all.clicked.connect(lambda _c=False: _apply_preset(main_ids))
            btn_clear.clicked.connect(lambda _c=False: _apply_preset(()))

            bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            bb.accepted.connect(dlg.accept)
            bb.rejected.connect(dlg.reject)
            v.addWidget(bb)
            if dlg.exec() != QDialog.Accepted:
                return
            chosen = {lid for it, lid, _c in items if it.checkState() == Qt.Checked}
            # 保留原本已在本屏的图层顺序，新勾入的按全局顺序追加/插入
            new_order = [x for x in cur_order if x in chosen]
            ord_map = {x: i for i, x in enumerate(all_ids)}
            for x in sorted((chosen - set(new_order)), key=lambda k: ord_map.get(k, len(all_ids))):
                tgt_ord = ord_map.get(x, len(all_ids))
                ins = len(new_order)
                for pos, cur_x in enumerate(new_order):
                    if ord_map.get(cur_x, len(all_ids)) > tgt_ord:
                        ins = pos
                        break
                new_order.insert(ins, x)
            self._commit_screen_layers(scr, new_order, cfg=cfg)
        except Exception as e:                                     # noqa: BLE001
            self._log_ui_error("reuse_layers_to_screen", e)

    def _add_screen_reuse_menu(self, menu, lay, screen_id=None):
        """在图层右键菜单注入「显示到屏幕 ▸」与「仅从本屏移除」项，返回 (screen_acts, detach_act, shared_n)。"""
        screen_acts = []
        a_detach = None
        lid = str(getattr(lay, "lid", "") or "")
        used = self._layer_screens(lid)
        shared_n = len(used)
        if not self._multi_ui_active():
            return screen_acts, a_detach, shared_n
        try:
            import output_model as _om
            cfg = _om.active_config(self.cfg.data)
            editable = [s for s in ((cfg or {}).get("screens") or [])
                        if str(s.get("type") or "") in ("main", "independent")]
        except Exception:                                          # noqa: BLE001
            editable = []
        if len(editable) < 2:
            return screen_acts, a_detach, shared_n
        used_sids = {sid for sid, _s in used}
        menu.addSeparator()
        sub = menu.addMenu(T("显示到屏幕（图层复用）"))
        sub.setToolTipsVisible(True)
        for s in editable:
            sid = str(s.get("id") or "")
            nm = str(s.get("name") or sid)
            a = sub.addAction(nm)
            a.setCheckable(True)
            a.setChecked(sid in used_sids)
            a.setToolTip(T("勾选后本图层将同步显示在该屏幕（共享同一实例、零额外解码）"))
            screen_acts.append((a, sid, sid in used_sids))
        if screen_id and str(screen_id) in used_sids and shared_n >= 2:
            a_detach = menu.addAction(T("仅从本屏移除"))
            a_detach.setToolTip(T("只把本图层从当前屏幕隐藏移除，其他复用此图层的屏幕不受影响"))
        return screen_acts, a_detach, shared_n

    def _cue_layer_menu(self, idx, lay, gpos, _no_exec=False, screen_id=None):
        """码表图层的右键菜单 —— 只列**对它真正生效**的项。

        为什么单独一套（用户 2026-10-17：「码表图层的右键菜单应该和其他图层不一样」）：
          码表图层的画面 100% 来自 `.ercue` —— 片段何时进出、转场、混合、不透明度、
          crop、变速**全部在编排端定好**。ERA 这边只剩「容器级」的几个开关有意义。

        生效（列出）：
          · 重命名
          · 无声音时隐藏本层 —— `_compose` 对码表层同口径处理
          · Solo —— 同上
          · 上移 / 下移 —— 决定它与其它 ERA 图层的合成顺序
          · 卸下码表 —— 只清运行时（解码器全关），图层保留
          · 删除图层

        不生效或有害（**故意不列**）：
          · 固定播放本层当前素材 —— 码表没有"当前素材"，一帧里可能同时有多个子层
          · 自动匹配模式 / 图层角色 —— 会重建素材池，**直接把码表顶掉**
          · 播放速度 —— 每段素材的 `speed` 在码表里；这里的 `lay.speed` 没人读
          · 保留透明通道 —— 子层 alpha 由码表素材自身决定（`_CueSubLayer` 恒 True）
          · 锁定画面 —— 码表本来就不吃能量脉冲/漂移（`_draw_layer` 的 pulse 恒 1.0）
          · 复制素材池到新图层 / 重置本层设置 —— 没有素材池，语义不成立
        """
        m = QMenu(self)
        m.setToolTipsVisible(True)
        a_ren = m.addAction("重命名…")
        a_sil = m.addAction("无声音时隐藏本层")
        a_sil.setCheckable(True)
        a_sil.setChecked(bool(lay.hide_silent))
        a_solo = m.addAction("Solo")
        a_solo.setToolTip(T("只显示本层（多屏模式下仅对当前屏幕生效）"))
        a_solo.setCheckable(True)
        _is_solo = self._layer_solo_state(lay, screen_id=screen_id)
        a_solo.setChecked(_is_solo)
        m.addSeparator()
        self._add_build_up_action(m, lay)
        a_unmount = m.addAction("卸下码表（变回普通图层）")
        a_unmount.setToolTip(T("清掉本次装载的码表，并把这个图层变回普通图层（会保存）；"
                              "下次启动不会再自动装回来"))
        _scr_acts, a_detach, _shared_n = self._add_screen_reuse_menu(m, lay, screen_id=screen_id)
        m.addSeparator()
        _del_txt = (Tf("彻底删除图层（影响 {} 屏）", _shared_n)
                    if _shared_n >= 2 else "删除图层")
        a_del = m.addAction(theme.danger_icon(), _del_txt)   # ★ 红点标记危险项
        a_del.setEnabled(len(self.engine.layers) > 1)

        i18n.retranslate(m)     # 临时菜单：弹出前刷语言
        if _no_exec:
            return m
        act = m.exec(gpos)
        if act is None:
            return
        for _sa, _tsid, _was_on in _scr_acts:
            if act is _sa:
                self.set_layer_on_screen(getattr(lay, "lid", None), _tsid, not _was_on)
                return
        if a_detach is not None and act is a_detach:
            self.set_layer_on_screen(getattr(lay, "lid", None), screen_id, False)
            return
        if act == a_ren:
            self._cur_layer = idx
            self.layer_rename()
        elif act == a_sil:
            lay.hide_silent = not lay.hide_silent
            self._layers_call("refresh_header", idx)
            self.save_layers()
        elif act == a_solo:
            self.set_solo(idx, not _is_solo, screen_id=screen_id)
        elif act == a_unmount:
            # ★ 走**同一条**卸下路径（`cue_ui.unbind_layer`）：它负责清运行时 +
            #   `is_cuesheet=False` + 落盘。这里若自己去碰引擎的卸载方法，就成了"第二条
            #   卸下路径"，两处行为迟早分叉（GUI 线程直接关解码器也不合铁律 13）。
            try:
                from cue_ui import unbind_layer
                unbind_layer(self, lay)
            except Exception as e:                               # noqa: BLE001
                print("[码表] 卸下失败：%s: %s" % (type(e).__name__, e))
            self._layers_call("refresh_header", idx)
        elif act == a_del:
            self._cur_layer = idx
            self.layer_del()

    def layer_menu(self, idx, gpos, _no_exec=False, screen_id=None):
        """图层右键菜单。`_no_exec=True` 只构建不弹出（离线取证用）。"""
        """图层右键菜单（**码表图层走另一套**，见 `_cue_layer_menu`）。"""
        if not (0 <= idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[idx]
        if getattr(lay, "is_cuesheet", False):
            return self._cue_layer_menu(idx, lay, gpos, _no_exec=_no_exec, screen_id=screen_id)
        m = QMenu(self)
        m.setToolTipsVisible(True)      # ★ 长条目拆短后，括号里的说明挪进悬停提示
        a_ren = m.addAction("重命名…")
        # ★ 2026-11-26（用户）：手动图层恢复「停止切换素材」；自动层/Kv 不显示，
        #   码表图层走另一套菜单。勾选后「下一素材」只跳过这一层，不影响别的层。
        a_stop = None
        if (not bool(getattr(lay, "auto_mode", False))
                and not bool(getattr(lay, "is_kv", False))):
            a_stop = m.addAction("停止切换素材")
            a_stop.setCheckable(True)
            a_stop.setChecked(bool(getattr(lay, "stop_switch", False)))
            a_stop.setToolTip(T("勾选后，点「下一素材」时本层不会切换。\n"
                                "只对手动图层生效；Kv 图层有自己的切换速度设置，不受影响。"))
        from layer_policy import effect_target
        a_sil = None
        if effect_target(lay):
            a_sil = m.addAction("无声音时隐藏本层")
            a_sil.setCheckable(True)
            a_sil.setChecked(bool(lay.hide_silent))
            a_sil.setToolTip(T("静音时停止显示本层（无声音时隐藏）"))
        # ★ 2026-11-16（用户要求）：删掉「静音时暂停播放」——只保留「无声音时隐藏本层」。
        #   旧配置里 pause_silent=True 的层在加载时会被强制关掉（见 engine.rebuild_from_cfg）。
        a_solo = m.addAction("Solo")
        a_solo.setToolTip(T("只显示本层（多屏模式下仅对当前屏幕生效）"))
        a_solo.setCheckable(True)
        _is_solo = self._layer_solo_state(lay, screen_id=screen_id)
        a_solo.setChecked(_is_solo)
        m.addSeparator()
        sp = m.addMenu("播放速度")
        sp_acts = []
        for name, v in (("0.5x", 0.5), ("1x", 1.0), ("1.5x", 1.5), ("2x", 2.0)):
            a = sp.addAction(name)
            a.setCheckable(True)
            a.setChecked(abs(float(getattr(lay, "speed", 1.0) or 1.0) - v) < 1e-6)
            sp_acts.append((a, v))
        a_lock = None
        if effect_target(lay):
            a_lock = m.addAction("锁定画面")
            a_lock.setToolTip(T("开启「锁定画面」后，本层不随能量脉冲缩放、不随氛围漂移，也不参与 Build Up 效果。素材选择不受影响。"))
            a_lock.setCheckable(True)
            a_lock.setChecked(bool(getattr(lay, "lock_motion", False)))
            self._add_build_up_action(m, lay)
        a_alpha = m.addAction("保留透明通道")
        a_alpha.setToolTip(T("保留素材自带的 alpha 通道（透明区域）"))
        a_alpha.setCheckable(True)
        a_alpha.setChecked(bool(getattr(lay, "use_alpha", True)))
        m.addSeparator()
        a_copy = m.addAction("复制素材池到新图层")
        a_rst = m.addAction("重置本层设置")
        _scr_acts, a_detach, _shared_n = self._add_screen_reuse_menu(m, lay, screen_id=screen_id)
        m.addSeparator()
        _del_txt = (Tf("彻底删除图层（影响 {} 屏）", _shared_n)
                    if _shared_n >= 2 else "删除图层")
        a_del = m.addAction(theme.danger_icon(), _del_txt)   # ★ 红点标记危险项
        a_del.setEnabled(len(self.engine.layers) > 1)
        # Kv 主视觉图层：不参与自动匹配/角色，也不允许复制（全局唯一）
        if getattr(lay, "is_kv", False):
            a_copy.setEnabled(False)

        i18n.retranslate(m)     # 临时菜单：弹出前刷语言
        if _no_exec:
            return m
        act = m.exec(gpos)
        if act is None:
            return
        for _sa, _tsid, _was_on in _scr_acts:
            if act is _sa:
                self.set_layer_on_screen(getattr(lay, "lid", None), _tsid, not _was_on)
                return
        if a_detach is not None and act is a_detach:
            self.set_layer_on_screen(getattr(lay, "lid", None), screen_id, False)
            return
        if act == a_lock:
            lay.lock_motion = not bool(getattr(lay, "lock_motion", False))
            self._layers_call("refresh_header", idx)
            self.save_layers()
        elif act == a_alpha:
            lay.use_alpha = not bool(getattr(lay, "use_alpha", True))
            self._layers_call("refresh_header", idx)
            self.save_layers()
        elif act == a_ren:
            self._cur_layer = idx
            self.layer_rename()
        elif act == a_stop and a_stop is not None:
            lay.stop_switch = not bool(getattr(lay, "stop_switch", False))
            self.save_layers()
        elif act == a_sil:
            lay.hide_silent = not lay.hide_silent
            self.save_layers()
        elif act == a_solo:
            self.set_solo(idx, not _is_solo, screen_id=screen_id)
        elif act in [a for a, _v in sp_acts]:
            for a, v in sp_acts:
                if a is act:
                    lay.speed = v
            self._layers_call("refresh_header", idx)
            self.save_layers()
        elif act == a_copy:
            self._copy_layer_pool(idx)
        elif act == a_rst:
            lay.blend, lay.opacity, lay.speed = "normal", 1.0, 1.0
            lay.hide_silent, lay.pause_silent, lay.solo, lay.fixed = False, False, False, -1
            lay.stop_switch = False
            lay.img_scale, lay.img_x, lay.img_y = 1.0, 0.0, 0.0
            lay.use_alpha = True
            lay.lock_motion = False
            lay.build_up_enabled = None
            lay.visible = True
            self._layers_call("refresh_header", idx)
            self.save_layers()
        elif act == a_del:
            self._cur_layer = idx
            self.layer_del()

    def _set_layer_type(self, idx, auto):
        """切换图层类型（手动/自动匹配）。类型切换会重建图层头（角色按钮显隐）。"""
        if not (0 <= idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[idx]
        if getattr(lay, "is_kv", False):
            return    # Kv 主视觉图层固定为待机层，不切换类型
        lay.auto_mode = bool(auto)
        if auto:
            lay.role = lay.role or "bg"
            # 立即匹配一次，让自动图层马上有画面
            self.engine._refresh_auto_layers(self.audio.state.snapshot(), force=True)
        self._sync_layers()

    def _set_layer_role(self, idx, role):
        """切换图层角色（前景/背景），自动图层立即重新匹配"""
        if not (0 <= idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[idx]
        if getattr(lay, "is_kv", False):
            return    # Kv 主视觉图层无前景/背景角色
        lay.role = role
        if getattr(lay, "auto_mode", False):
            self.engine._refresh_auto_layers(self.audio.state.snapshot(), force=True)
        # save_layers(idx) 会广播 refresh_header；这里不再单独刷一遍。
        self.save_layers(idx)

    def toggle_layer_role(self, idx):
        """图层头角色按钮点击：前景 ↔ 背景"""
        if not (0 <= idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[idx]
        self._set_layer_role(idx, "bg" if lay.role == "fg" else "fg")

    def refresh_layer_row(self, i, j):
        ls = self.engine.layers
        if not (0 <= i < len(ls)) or not (0 <= j < len(ls)):
            return
        ls[i], ls[j] = ls[j], ls[i]
        self._cur_layer = j
        # ★ 交换可能把某个图层顶到 KV 上面 ⇒ 立刻纠正（表现为"KV 不能被越过"）
        self._enforce_kv_top()
        self._sync_layers()

    def move_layer_drag(self, lid, src_sid=None, dst_sid=None,
                        anchor_lid=None, side="before"):
        """拖动图层：改全局顺序；跨屏时把该层从源屏移到目标屏。

        ★ 2026-11-18（用户：图层左边开关那块加拖动；多屏可从一块屏拖到另一块）：
          · 顺序 = `engine.layers` 的位置（index 0 = 最上层；合成时 `reversed` 画）；
          · **只动顺序 / 所属屏幕**：素材池、透明度、混合、码表绑定等全部原样；
          · 跨屏只改 `screen["layers"]` 成员关系，不复制图层对象（同一层跟着走）。
        """
        try:
            ls = list(self.engine.layers)
            idx = -1
            for i, l in enumerate(ls):
                if str(getattr(l, "lid", "")) == str(lid):
                    idx = i
                    break
            if idx < 0:
                return False
            lay = ls[idx]
            if anchor_lid and str(anchor_lid) == str(lid):
                return False
            # 1) 多屏模式下同屏内拖拽：只调整本屏自己的 screen["layers"] 顺序，
            #    不动全局 engine.layers 与其他屏幕的自定义叠放顺序，彻底避免跨屏行索引错位。
            _lid_s = str(lid)
            _same_screen = bool(src_sid and dst_sid and str(src_sid) == str(dst_sid))
            _per_screen_only = (_same_screen and self._multi_ui_active())
            changed = False
            if _per_screen_only:
                try:
                    import output_model as _om
                    cfg = _om.active_config(self.cfg.data)
                    scr = _om.screen_by_id(cfg, dst_sid) if cfg else None
                    if scr is not None and str(scr.get("type")) in ("main", "independent"):
                        all_ids = [str(l.lid) for l in self.engine.layers]
                        order = [str(x) for x in _om.effective_layers(cfg, scr, all_ids)]
                        if _lid_s in order:
                            order.remove(_lid_s)
                        if anchor_lid and str(anchor_lid) in order:
                            ai = order.index(str(anchor_lid))
                            if str(side) == "after":
                                ai += 1
                        else:
                            ai = len(order)
                        order.insert(max(0, min(len(order), ai)), _lid_s)
                        # KV 永远置顶
                        kv_ids = [str(l.lid) for l in self.engine.layers if getattr(l, "is_kv", False)]
                        for _k in reversed(kv_ids):
                            if _k in order:
                                order.remove(_k)
                                order.insert(0, _k)
                        scr["layers"] = order
                        scr["layers_bound"] = True
                        self.engine.set_output_config(cfg)
                        changed = True
                except Exception as e:                             # noqa: BLE001
                    self._log_ui_error("move_layer_drag.per_screen", e)
            else:
                # 全局顺序：先摘出来，再按锚点插入
                ls.pop(idx)
                if anchor_lid:
                    ai = len(ls)
                    for i, l in enumerate(ls):
                        if str(getattr(l, "lid", "")) == str(anchor_lid):
                            ai = i
                            break
                    if str(side) == "after":
                        ai += 1
                else:
                    ai = len(ls)
                ls.insert(max(0, min(len(ls), ai)), lay)
                self.engine.layers[:] = ls
                # KV 永远置顶（与右键"上移/下移"同一兜底）
                self._enforce_kv_top()
                try:
                    self._cur_layer = self.engine.layers.index(lay)
                except ValueError:
                    pass
                # 单屏演出台拖动（无屏 id）：主屏显式 layers 顺序也要跟随全局顺序
                if not (src_sid and dst_sid):
                    try:
                        import output_model as _om
                        cfg = _om.active_config(self.cfg.data)
                        main = _om.main_screen(cfg) if cfg else None
                        if main is not None and main.get("layers") is not None:
                            all_ids = [str(l.lid) for l in self.engine.layers]
                            members = set(str(x) for x in _om.effective_layers(cfg, main, all_ids))
                            main["layers"] = [x for x in all_ids if x in members]
                            if self._multi_ui_active():
                                self.engine.set_output_config(cfg)
                    except Exception as e:                         # noqa: BLE001
                        self._log_ui_error("move_layer_drag.main_sync", e)
                # 2) 同步目标屏（同屏/跨屏）的 screen["layers"] 顺序与成员关系
                if src_sid and dst_sid:
                    try:
                        import output_model as _om
                        cfg = _om.active_config(self.cfg.data)
                        src = _om.screen_by_id(cfg, src_sid) if cfg else None
                        dst = _om.screen_by_id(cfg, dst_sid) if cfg else None
                        all_ids = [str(l.lid) for l in self.engine.layers]
                        if str(src_sid) != str(dst_sid):
                            if dst is not None and str(dst.get("type")) in ("main", "independent"):
                                if src is not None and str(src.get("id")) != str(dst.get("id")):
                                    cur = [str(x) for x in _om.effective_layers(cfg, src, all_ids)
                                           if str(x) != _lid_s]
                                    src["layers"] = cur
                                    src["layers_bound"] = True
                                    self._prune_screen_layer_state(src, cur)
                                cur2 = [str(x) for x in _om.effective_layers(cfg, dst, all_ids)
                                        if str(x) != _lid_s]
                                if anchor_lid and str(anchor_lid) in cur2:
                                    ai2 = cur2.index(str(anchor_lid)) + (1 if str(side) == "after" else 0)
                                else:
                                    ai2 = len(cur2)
                                cur2.insert(max(0, min(len(cur2), ai2)), _lid_s)
                                dst["layers"] = cur2
                                dst["layers_bound"] = True
                                self._prune_screen_layer_state(dst, cur2)
                                self.engine.set_output_config(cfg)
                                changed = True
                        elif dst is not None and str(dst.get("type")) in ("main", "independent"):
                            # 同屏非共享层：同步把本屏 layers 按新全局顺序重排
                            cur2 = set(_om.effective_layers(cfg, dst, all_ids))
                            dst["layers"] = [x for x in all_ids if x in cur2]
                            self.engine.set_output_config(cfg)
                            changed = True
                    except Exception as e:                             # noqa: BLE001
                        self._log_ui_error("move_layer_drag.membership", e)
            # 3) 落盘 + 刷新所有图层栈（多屏时连块一起重建，过滤器才跟着变）
            try:
                self.engine.push_layers_to_cfg_now()
            except Exception:                                      # noqa: BLE001
                pass
            self.cfg.save()
            try:
                if changed and self._multi_ui_active():
                    self._rebuild_multi_blocks(force=True)
                else:
                    self.refresh_all_layer_blocks()
            except Exception as e:                                 # noqa: BLE001
                self._log_ui_error("move_layer_drag.refresh", e)
            return True
        except Exception as e:                                     # noqa: BLE001
            self._log_ui_error("move_layer_drag", e)
            return False

    @staticmethod
    def _layer_insert_index(is_kv, is_cue, n):
        """新建图层的插入位置（None = 追加到末尾）。

        · Kv 主视觉层   ⇒ 0（最上层）
        · 码表图层      ⇒ 0（随后的 `_enforce_kv_top()` 把 KV 顶回 0，它就落在 **1**，
                          也就是"除 KV 以外的最上层"）
        · 其它图层      ⇒ None（追加到最底，保持原有习惯）

        ★ 单独抽出来是为了能无头断言（`tools/cue_layer_order_test.py`），
          否则这条规则只能靠"点开界面看一眼"。
        """
        if is_kv or is_cue:
            return 0
        return None

    def _enforce_kv_top(self):
        """KV 图层**永远**在 index 0（最上层），其余图层相对顺序不变。

        为什么需要（用户 2026-10-17「kv 图层永远强制置顶」）：
          只在新建时 `insert(0)` 是不够的 —— 复制、上移、删除、读档都能把它挤下去。
          而 KV 是"待机层"（无声音切入 / 有声音切出），一旦被别的图层盖住就等于失效，
          而且**从界面上看不出来**（图层还在，只是被压住了）。
        ⚠ 用"按对象身份重定位 `_cur_layer`"的方式，避免搬运后选中项跳到别的层。
        """
        try:
            ls = getattr(self.engine, "layers", None)
            if not ls:
                return
            kv = -1
            for i, l in enumerate(ls):
                if getattr(l, "is_kv", False):
                    kv = i
                    break
            if kv <= 0:              # 没有 KV（-1）或已在顶层（0）⇒ 什么都不做
                return False
            cur = int(getattr(self, "_cur_layer", 0) or 0)
            cur_obj = ls[cur] if 0 <= cur < len(ls) else None
            ls.insert(0, ls.pop(kv))
            if cur_obj is not None:
                try:
                    self._cur_layer = ls.index(cur_obj)
                    return True
                except ValueError:
                    pass
            self._cur_layer = 0
            return True
        except Exception:                                        # noqa: BLE001
            return False

    def _copy_layer_pool(self, idx):
        lay = self.engine.layers[idx]
        new = Layer(lay.name + " 副本")
        new.clips = list(lay.clips)
        lay.ensure_clip_xforms()
        new.clip_xforms = [dict(x) for x in lay.clip_xforms[:len(new.clips)]]
        new.opacity, new.blend = lay.opacity, lay.blend
        new.speed, new.hide_silent = lay.speed, lay.hide_silent
        new.pause_silent = lay.pause_silent
        new.stop_switch = bool(getattr(lay, "stop_switch", False))
        new.fixed = lay.fixed
        self.engine.layers.insert(idx, new)
        self._enforce_kv_top()
        self._sync_layers()

    def clip_menu(self, layer_idx, media, gpos, _no_exec=False):
        """素材格右键菜单。

        `_no_exec=True`：只**构建**菜单并返回，不弹出（供离线 UI 取证脚本截图，
        避免在无窗口环境里 `QMenu.exec()` 永久阻塞）。日常路径永远是 False。
        """
        if not (0 <= layer_idx < len(self.engine.layers)):
            return
        lay = self.engine.layers[layer_idx]
        is_auto = getattr(lay, "auto_mode", False)
        m = QMenu(self)
        a_play = m.addAction("播放此素材")
        a_play.setEnabled(media is not None and not is_auto)   # 自动图层素材由自动匹配管理
        # ★ 2026-11-26（用户要求）：右键菜单不再放「手动切换素材」；
        #   手动切换只保留主界面「下一素材」按钮/快捷键，以及这里的「播放此素材」。
        # ★ 2026-10-25：素材菜单的每一项都是"对**这一格**做事"，「播放此素材」
        #   已经能把这层切到任意一格；"顺移下一个"是重复操作，所以从不放在这里。
        a_size = m.addAction("素材大小与位置…")
        a_size.setEnabled(media is not None)
        # ★ 2026-11-26（用户要求）：删除「停止切换本层素材」。
        m.addSeparator()
        a_rm = m.addAction(theme.danger_icon(), "从本层移除")
        a_rm.setEnabled(media is not None and not is_auto)
        mv = m.addMenu("移到其他图层")
        mv_acts = []
        for i, l2 in enumerate(self.engine.layers):
            if i == layer_idx:
                continue
            # ★ 2026-11-11（用户图5：「这里面不能有码表图层」）：
            #   码表是容器层，素材由 .ercue 包接管，不能把普通素材"移进去"。
            if getattr(l2, "is_cuesheet", False):
                continue
            a = mv.addAction(l2.name)
            mv_acts.append((a, i))
        m.addSeparator()
        a_lay = m.addAction("图层设置…")
        # 菜单是临时构造的短命对象，弹出前刷一次语言（词表机制）
        i18n.retranslate(m)
        if _no_exec:
            return m
        act = m.exec(gpos)
        if act is None:
            return
        if act == a_size and media is not None:
            from panels import ImageAdjustDialog
            try:
                _ci = lay.clips.index(media)
            except ValueError:
                _ci = -1
            if _ci >= 0:
                ImageAdjustDialog(self, lay, _ci).exec()
        elif act == a_play and media is not None:
            try:
                self.engine._switch_layer_to(lay, lay.clips.index(media))
                self._layers_call("refresh_playing")
            except ValueError:
                pass
        elif act == a_rm and media is not None:
            self.remove_from_layer(layer_idx, media)
        elif act == a_lay:
            self.layer_menu(layer_idx, gpos)
        else:
            for a, i in mv_acts:
                if a is act and media is not None:
                    try:
                        _si = lay.clips.index(media)
                    except ValueError:
                        _si = -1
                    if _si >= 0:
                        xf = dict(lay.clip_xform(_si))
                        lay.remove_clip_at(_si)
                        if lay.cur == _si:
                            lay.cur = -1
                            lay.prev_idx = -1
                        elif lay.cur > _si:
                            lay.cur -= 1
                        dst = self.engine.layers[i]
                        try:
                            _ti = dst.clips.index(media)
                        except ValueError:
                            _ti = -1
                        if _ti >= 0:
                            dst.set_clip_xform(_ti, xf)   # 已有 ⇒ 覆盖属性
                        else:
                            dst.append_clip(media, xf)
                        if dst.cur < 0 and dst.clips and dst.fixed < 0:
                            self.engine._switch_layer_to(dst, 0, instant=True)
                        self.save_layers()
                        self._layers_call("sync_layer", layer_idx)
                        self._layers_call("sync_layer", i)
                    break

    def _next_layer_name(self):
        """生成不重复的默认图层名：图层 N（N = 已用编号最大值 + 1）"""
        import re
        used = set()
        for l in self.engine.layers:
            m = re.match(r"^图层\s*(\d+)$", l.name or "")
            if m:
                used.add(int(m.group(1)))
        n = 1
        while n in used:
            n += 1
        return Tf("图层 {}", n)

    def layer_add(self, target_sid=None):
        """新建图层。`target_sid` = 在哪块屏里点的「+ 图层」（None=单屏演出台）。

        ★ 2026-11-09（用户：「每一个图层、每一个屏幕的图层自己建」）：
          新层**只归属目标屏**（写进该屏的 `layers`），其它屏不挂；
          `target_sid=None`（单屏演出台）⇒ 归**主屏**，否则切到多屏就看不见它。
        """
        default = self._next_layer_name()
        dlg = NewLayerDialog(self, default)
        if dlg.exec() != QDialog.Accepted:
            return
        name, auto, role, is_kv, is_cue = dlg.result_data()
        # Kv 主视觉图层：全局唯一，已存在则提醒并中止
        if is_kv and self.engine.kv_layer() is not None:
            QMessageBox.information(
                self, T("Kv 主视觉图层已存在"),
                "Kv 主视觉图层全局只能有一个。\n请先删除现有的 Kv 图层，再添加新的。")
            return
        # ★ 码表图层：**先选表再建层**（用户要求：新建时就要能选"应用哪一张码表"）。
        #   没有码表 ⇒ 直接提示去第 4 页签导入，不建一个空壳层（避免用户看到"码表图层但不接管"）。
        sheet_entry = None
        if is_cue:
            try:
                import cue_page
                sheet_entry = cue_page.pick_sheet(
                    self, self, T("新建「码表图层」—— 选择这张图层要应用的码表："))
            except Exception as e:                                # noqa: BLE001
                QMessageBox.warning(self, T( T("码表")),
                                    Tf("打开码表列表失败：{}", "%s: %s"
                                       % (type(e).__name__, e)))
                return
            if sheet_entry is None:
                return
        lay = Layer((name or ("Kv 主视觉" if is_kv
                              else ("码表图层" if is_cue else default))).strip())
        lay.auto_mode = auto
        lay.is_kv = is_kv
        lay.role = role
        # 码表图层是"容器层"：画面由码表接管 ⇒ 先标好类型与绑定的包名
        # （`Layer.to_dict` 已持久化这两个字段，见 engine.py）
        if is_cue:
            lay.is_cuesheet = True
            lay.cuesheet_id = os.path.basename(str(sheet_entry.get("path") or ""))
        # 「自动图层应该跟着音乐走」：新建**自动**图层默认勾选「无声音时隐藏本层」。
        # ★ 2026-11-26（用户）：新建**手动**图层也默认勾选「无声音时隐藏本层」
        #   和「停止切换素材」。Kv/码表层不套用这两个默认值（Kv 有自己的切换速度）。
        if auto and not is_kv:
            lay.hide_silent = True
        elif not is_kv and not is_cue:
            lay.hide_silent = True
            lay.stop_switch = True
        if role == "fg" and not is_kv:
            lay.blend = "add"   # 前景（特效/覆盖）默认用"添加"混合，叠加发光才正常
        _at = self._layer_insert_index(is_kv, is_cue, len(self.engine.layers))
        if _at is None:
            self.engine.layers.append(lay)   # 其它图层：新建在已有图层下面（最底层）
        else:
            self.engine.layers.insert(_at, lay)
        if is_kv:
            self.engine._kv_last_t = time.perf_counter()
        # ★ KV 永远强制置顶（新建/复制/上移/删除/读档都会走这里兜底）
        self._enforce_kv_top()
        # ★ 归属到目标屏（新建的层只属于这块屏；不再"引擎里有就等于所有屏都有"）
        try:
            import output_model as _om
            _cfg = _om.active_config(self.cfg.data)
            _tgt = _om.screen_by_id(_cfg, target_sid) if target_sid else None
            if _tgt is None:
                _tgt = _om.main_screen(_cfg)
            if _tgt is not None:
                _lst = _tgt.get("layers")
                if _lst is None:                 # 老配置还没绑定 ⇒ 以"当前全部"为底再追加
                    _lst = [str(l.lid) for l in self.engine.layers if str(l.lid) != str(lay.lid)]
                else:
                    _lst = [str(x) for x in _lst if str(x) != str(lay.lid)]
                if is_kv:
                    _lst.insert(0, str(lay.lid))
                elif is_cue:
                    _kv_set = {str(getattr(l, "lid", "")) for l in self.engine.layers
                               if getattr(l, "is_kv", False)}
                    _ins = 0
                    while _ins < len(_lst) and _lst[_ins] in _kv_set:
                        _ins += 1
                    _lst.insert(_ins, str(lay.lid))
                else:
                    _lst.append(str(lay.lid))
                _tgt["layers"] = _lst
                _tgt["layers_bound"] = True
                try:
                    self.engine.push_layers_to_cfg_now()
                except Exception:                                  # noqa: BLE001
                    pass
                self.cfg.save()
                self._refresh_blocks_after_binding()   # 块要按新归属重算过滤集
                # 新增图层立即进入演出计划（单屏/多屏同一套）
                try:
                    self.engine.set_output_config(_cfg)
                except Exception as _e:
                    self._log_ui_error("layer_add.push_plan", _e)
        except Exception as e:                                    # noqa: BLE001
            self._log_ui_error("layer_add.bind_screen", e)
        # ★ 2026-11-26：不再在 GUI 线程立即 _refresh_auto_layers(force=True)。
        #   它会同步匹配 + 打开解码器（大素材几百 ms~1 秒），和加图层重建叠在一起
        #   就是软件卡十几秒。新层 clips 为空，引擎下一帧（≤33ms）会自动补池；
        #   用户几乎无感，但 GUI 不会再被解码器初始化卡住。
        try:
            self._cur_layer = self.engine.layers.index(lay)
        except ValueError:
            self._cur_layer = 0
        self._sync_layers()
        # 码表图层：装表（导入/校验/绑曲/素材目录/报错全走 cue_ui 的**唯一实现**）
        if is_cue and sheet_entry is not None:
            try:
                import cue_ui
                _lv = []
                _ok, msg = cue_ui.load_and_bind(
                    self, str(sheet_entry.get("path") or ""), lay, parent=self,
                    out_level=_lv)
            except Exception as e:                                # noqa: BLE001
                _ok, msg = False, "装载码表失败：%s: %s" % (type(e).__name__, e)
                _lv = []
            self._layers_call("refresh_header", self._cur_layer)
            try:
                self.save_layers()
            except Exception:                                     # noqa: BLE001
                pass
            page = getattr(self, "cue_panel", None)
            fn = getattr(page, "refresh", None)
            if callable(fn):
                try:
                    fn()
                except Exception:                                 # noqa: BLE001
                    pass
            if msg:
                # ★ 2026-11-02：成功 + 补充说明用信息图标，只有真问题才用警告
                if _lv and _lv[0] == "info":
                    QMessageBox.information(self, T(T("码表")), msg)
                else:
                    QMessageBox.warning(self, T(T("码表")), msg)

    def _refresh_blocks_after_binding(self):
        """图层的**屏幕归属**变了 ⇒ 各块的过滤集必须重算，否则新层/删掉的层不反映到块里。

        ⚠ 必须推迟到事件循环下一轮：调用点常常是块里「+ 图层」按钮的 clicked 回调，
          直接重建会把这个按钮（连同它的面板）在信号处理栈上销毁。
        """
        from PySide6.QtCore import QTimer as _QT
        _QT.singleShot(0, self._refresh_blocks_after_binding_now)

    def _refresh_multi_block_filters(self):
        """多屏页：只更新各块的图层过滤集（不销毁/重建整块）。

        ★ 2026-11-26（用户：加/删图层卡十几秒）：加/删图层只改变
          `screens[].layers` 过滤集，屏幕数量/布局没变。以前走
          `_rebuild_multi_blocks(force=True)` ⇒ 把所有块/面板销毁重建，
          237ms~1.4s 起步，缩略图多时更久。现在只调 `panel.set_layer_ids()`
          （面板内部按 lid 增量复用行），并更新签名，避免下一帧又整块重建。
        """
        try:
            import output_model as _om
            st = getattr(self, "output_studio", None)
            if st is None:
                return False
            cfg = st.active_config()
            if not cfg:
                return False
            blocks = getattr(self, "_multi_blocks", None) or []
            if not blocks:
                return False
            all_ids = [str(l.lid) for l in self.engine.layers]
            for sid, blk, _body in blocks:
                s = _om.screen_by_id(cfg, str(sid))
                if s is None:
                    continue
                used = [str(x) for x in _om.effective_layers(cfg, s, all_ids)]
                filt = None if used == all_ids else used
                if str(s.get("type") or "") == "main":
                    panel = getattr(self, "layers_panel", None)
                else:
                    panel = (getattr(self, "_screen_panels", None) or {}).get(str(sid))
                if panel is None:
                    return False
                panel.screen_id = str(sid)
                panel.set_layer_ids(filt)
                self._ensure_panel_rows(panel)
                try:
                    self._fit_block_height(blk, panel)
                except Exception:                          # noqa: BLE001
                    pass
            screens = list(cfg.get("screens") or [])
            sig = tuple(str(s.get("id")) for s in screens)
            filt_sig = tuple(
                (str(s.get("id")), str(s.get("type")), str(s.get("source_id") or ""),
                 tuple(str(x) for x in (s.get("layers") or []))
                 if s.get("layers") is not None else None)
                for s in screens)
            self._multi_block_sig = (sig, filt_sig)
            try:
                self._refresh_block_styles(cfg)
            except Exception:                              # noqa: BLE001
                pass
            self._layers_call("refresh_header")
            self._layers_call("refresh_playing")
            return True
        except Exception as e:                             # noqa: BLE001
            self._log_ui_error("_refresh_multi_block_filters", e)
            return False

    def _refresh_blocks_after_binding_now(self):
        try:
            _multi = bool(getattr(self, "_multi_page", None) is not None
                          and self.perf_stack.currentWidget() is self._multi_page)
            if _multi:
                if not self._refresh_multi_block_filters():
                    self._rebuild_multi_blocks(force=True)
            else:
                self.refresh_all_layer_blocks()
        except Exception as e:                                    # noqa: BLE001
            self._log_ui_error("_refresh_blocks_after_binding_now", e)

    def _unbind_layer_everywhere(self, lid):
        """删除图层后，把它从**所有屏**的 `layers` 里摘掉（别留悬空 id）。"""
        if lid is None:
            return
        try:
            import output_model as _om
            n = _om.unbind_layer(lid, data=self.cfg.data)
            if n:
                self.cfg.save()
                self._refresh_blocks_after_binding()
        except Exception as e:                                    # noqa: BLE001
            self._log_ui_error("_unbind_layer_everywhere", e)

    def layer_del(self, _confirm_shared=True):
        if len(self.engine.layers) <= 1 or not (0 <= self._cur_layer < len(self.engine.layers)):
            return
        lay_cur = self.engine.layers[self._cur_layer]
        if _confirm_shared and self._multi_ui_active():
            used = self._layer_screens(getattr(lay_cur, "lid", None))
            if len(used) >= 2:
                names = "、".join(str(s.get("name") or sid) for sid, s in used)
                ans = QMessageBox.question(
                    self, T("确认彻底删除共享图层"),
                    Tf("图层「{}」当前被 {} 个屏幕共用（{}）。\n"
                       "彻底删除后所有屏幕都会失去该图层；如果只想从某一块屏隐藏，请用右键「仅从本屏移除」。\n\n"
                       "确定要彻底删除吗？", lay_cur.name, len(used), names),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if ans != QMessageBox.Yes:
                    return
        lay = self.engine.layers.pop(self._cur_layer)
        lay.close_all()
        self._unbind_layer_everywhere(getattr(lay, "lid", None))
        self._cur_layer = 0
        self._enforce_kv_top()
        self._sync_layers()

    def layer_move(self, d):
        self.refresh_layer_row(self._cur_layer, self._cur_layer + d)

    def layer_rename(self):
        if not (0 <= self._cur_layer < len(self.engine.layers)):
            return
        lay = self.engine.layers[self._cur_layer]
        name, ok = QInputDialog.getText(self, T("重命名图层"), tr("layer_name"), text=lay.name)
        if ok and name.strip():
            lay.name = name.strip()
            self._layers_call("refresh_header", self._cur_layer)
            self.save_layers()

    def quick_mode(self):
        while len(self.engine.layers) > 1:
            lay = self.engine.layers.pop()
            lay.close_all()
            self._unbind_layer_everywhere(getattr(lay, "lid", None))
        self._cur_layer = 0
        self._sync_layers()

    def _sync_layers(self):
        self.engine.push_layers_to_cfg_now()
        self.cfg.save()
        self.refresh_all_layer_blocks()
        self._cur_layer = min(self._cur_layer, max(0, len(self.engine.layers) - 1))
        # Kv 设置区随 Kv 图层增删显隐
        try:
            self.settings.sync_kv_section()
        except Exception:
            pass

    @staticmethod
    def _log_ui_error(where, exc=None):
        """把 UI 层被**吞掉**的异常写一行到 `ui_stall.log`（带函数名 + 堆栈）。

        ★ P0 BUG-1 的教训：`_auto_size_blocks_split` 里一个 `NameError` 被外层
        `except: pass` 吞了整整一轮，"块区高度不再自动分配"这种症状完全静默。
        从此这几个调用点至少留一条日志，别再无声无息。
        """
        try:
            import traceback
            base = None
            try:
                base = app_base_dir()
            except Exception:                                     # noqa: BLE001
                base = tempfile.gettempdir()
            path = storage_join(str(base), "ui_stall.log")
            with open_log(path, "a", encoding="utf-8") as f:
                f.write("[%s] %s: %r\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                           where, exc))
                if exc is not None:
                    f.write(traceback.format_exc() + "\n")
        except Exception:                                         # noqa: BLE001
            pass

    def _sync_multi_controls(self):
        """★ S1 #1（用户第 1 条）：VJ 运行中**禁用**「多屏输出」开关与「模式」下拉。

        为什么：运行中切多屏/切单路会重建整条输出计划（发送端/画布全重建），
        现场一按就可能黑一下或掉帧。停止 VJ 后恢复可用。
        判据（QA 会验）：运行中两个控件都是灰的、点了没反应，tooltip 为「停止 VJ 后才能切换」。
        """
        try:
            running = bool(self.engine.running)
        except Exception:                                         # noqa: BLE001
            running = False
        try:
            self.single_mode_combo.setEnabled(not running)
            self.single_cfg_menu.setEnabled(not running)
            self.btn_multi_out.setEnabled(not running)
            self.btn_multi_out.setToolTip(
                T("停止 VJ 后才能切换") if running else
                T("关闭：普通演出台（原图层/预览/素材库）\n"
                  "打开：多屏输出工作区 + 同一套图层和素材库"))
        except Exception:                                         # noqa: BLE001
            pass
        st = getattr(self, "output_studio", None)
        if st is not None:
            try:
                st.btn_cfg_menu.setEnabled(not running)
                st.mode_combo.setEnabled(not running)
                st.mode_combo.setToolTip(
                    T("停止 VJ 后才能切换") if running else
                    T("多路：每块屏幕独立 NDI/Spout 输出\n"
                      "单路：多屏拼成一张大画布，只发一路（在「输出画布…」里排布）"))
            except Exception:                                     # noqa: BLE001
                pass

    def _on_auto_layers_changed(self, idxs):
        """Merge repeated changes. Live rows load cache misses asynchronously."""
        if not hasattr(self, "_auto_sync_pending"):
            self._auto_sync_pending = set()
        self._auto_sync_pending.update(int(i) for i in (idxs or ()))
        t = getattr(self, "_auto_sync_timer", None)
        if t is None:
            from PySide6.QtCore import QTimer as _QT
            t = _QT(self)
            t.setSingleShot(True)
            t.setInterval(180)
            t.timeout.connect(self._flush_auto_layers_sync)
            self._auto_sync_timer = t
        if not t.isActive():
            t.start()

    def _flush_auto_layers_sync(self):
        idxs = sorted(getattr(self, "_auto_sync_pending", set()) or [])
        self._auto_sync_pending = set()
        # ★ 2026-11-26：多屏输出优化后，演出中也要同步自动图层素材池。
        #   `sync_layer` 只重建**路径真的变了**的行，缩略图用已有缓存；缺图交给后台补。
        #   随后立刻重刷黄框，保证新池里正在播放的那个格子马上高亮。
        for i in idxs:
            try:
                self._layers_call("sync_layer", i)
            except Exception:                                  # noqa: BLE001
                pass
        if idxs:
            try:
                self._layers_call("refresh_playing", idxs)
            except Exception:                                  # noqa: BLE001
                pass

    # ================= 输出/语言 =================
    def show_output(self):
        self.out_win.show()
        self.out_win.raise_()
        self.apply_output_screen()
        try:
            self.engine.set_frame_consumers(
                bool(self.preview_panel.preview_on()) or self.out_win.isVisible())
        except Exception:
            pass

    def open_hotkeys(self):
        HotkeyDialog(self).exec()

    def open_about(self):
        if getattr(self, "_about_dialog", None) is None:
            self._about_dialog = AboutDialog(self)
        self._about_dialog.exec()

    def export_logs(self):
        """仅导出允许的日志摘要，配置和原始路径保留在本机。"""
        from diagnostic_export import export_archive
        import version as _v

        base = os.path.dirname(CONFIG_FILE)
        stamp = time.strftime("%Y%m%d_%H%M")
        # 默认目录 = 桌面。用 QStandardPaths 而不是 ~/Desktop：桌面被 OneDrive 重定向时
        # 后者会指向一个空目录（用户找不到文件，还以为没导出）。
        from PySide6.QtCore import QStandardPaths
        desktop = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
        if not desktop or not os.path.isdir(desktop):
            desktop = os.path.expanduser("~")
        path, _sel = QFileDialog.getSaveFileName(
            self, T("导出全部日志"),
            os.path.join(desktop, "AutoVJ日志_%s.zip" % stamp),
            T("Zip 压缩包 (*.zip)"))
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"

        # Filtering old multi-MB logs must not hold up the live UI. Only the
        # parent-owned timer touches Qt widgets; the worker also survives close.
        import queue
        from PySide6.QtCore import QRunnable, QThreadPool
        result = queue.SimpleQueue()
        folders = (base, data_root(), data_root() / "logs")

        class ExportLogs(QRunnable):
            def run(self):
                try:
                    result.put(export_archive(path, folders, getattr(_v, "APP_VERSION", "dev")))
                except Exception as exc:
                    result.put(exc)

        timer = QTimer(self)
        def poll():
            try:
                outcome = result.get_nowait()
            except queue.Empty:
                return
            timer.stop()
            timer.deleteLater()
            self.act_export_logs.setEnabled(True)
            if isinstance(outcome, Exception):
                QMessageBox.warning(self, T("导出全部日志"), T("导出失败：") + str(outcome))
            else:
                QMessageBox.information(
                    self, T("导出全部日志"),
                    (T("已导出 %d 个脱敏日志文件到：") % outcome) + "\n\n" + path)

        self.act_export_logs.setEnabled(False)
        timer.timeout.connect(poll)
        timer.start(100)
        QThreadPool.globalInstance().start(ExportLogs())

    def open_cuesheet(self):
        """码表（演出端）：轻量对话框（导入 / 最近 / 状态 / 绑图层 / 手动起拍 / 卸下）。

        UI 逻辑全在 `src/cue_ui.py`：这里只做"打开"，避免主窗继续膨胀。
        失败必须可见（不许静默）—— 对话框打不开也要弹一句。

        ⚠ 入口：第 4 页签「码表」→「更多操作…」。**「⋯ 更多」里的旧菜单项已删除**
          （用户 2026-10 明确要求），但对话框本身**保留**：手动起拍/最近文件都在里面。
        """
        try:
            import cue_ui
            cue_ui.open_cuesheet_dialog(self)
        except Exception as e:                                    # noqa: BLE001
            QMessageBox.warning(self, T("码表"), "打开码表对话框失败：%s: %s"
                                % (type(e).__name__, e))

    def open_cuesheet_page(self):
        """跳到第 4 个页签「码表」（供其它入口/脚本调用）。"""
        self.switch_page(3)

    def switch_lang(self, i):
        """语言即时切换：不重启，直接重建全部界面文本。"""
        set_lang("zh" if i == 0 else "en")
        self.cfg["lang"] = i18n.lang()
        self.cfg.save()
        self.retranslate_ui()

    def retranslate_ui(self):
        """把界面所有文本刷成当前语言（含面板、输出窗口、折叠分区、动态状态行）。

        机制：i18n.retranslate 遍历控件树，按登记的「中文原文」查词表替换；
        带数值/随状态变化的动态文本（运行按钮、主题按钮、状态行、显示器下拉、
        图层头）无法靠静态词表还原，由 _sync_dynamic_texts 单独重建。
        """
        try:
            i18n.retranslate(self)
        except Exception:
            pass
        # 「分类」下拉项带数量，i18n.retranslate 不处理动态数字，显式按当前计数重建
        try:
            self._apply_lib_category_labels()
        except Exception:
            pass
        try:
            i18n.retranslate(self.out_win)
        except Exception:
            pass
        # 折叠分区标题与箭头图标需显式重建
        for sec in getattr(self.settings, "_sections", {}).values():
            try:
                sec.retranslate()
            except Exception:
                pass
        # 色卡按钮（文本/tooltip 含色名，动态）
        try:
            self.settings.retranslate_palette()
        except Exception:
            pass
        if getattr(self, "_dj_controls", None):
            self._dj_controls.retranslate()
        # 倍频状态标签（「÷2 → 140.0 / 等待 BPM / 确认中」是动态文本）
        try:
            self.octave_controls.update_status(self.octave_controls.status)
        except Exception:
            pass
        for panel in (getattr(self, "output_panel", None),
                      getattr(self, "cue_panel", None)):
            try:
                if panel is not None and hasattr(panel, "retranslate"):
                    panel.retranslate()
            except Exception:
                pass
        self._sync_dynamic_texts()

    def _sync_color_bypass_btn(self):
        v = bool(self.cfg["color"].get("bypass", False))
        self.settings.btn_color_bypass.setText(
            T("已旁路（显示原片）") if v else T("Bypass：原片 / 调色"))
        self.settings.btn_color_bypass.setToolTip(
            T("一键在「调色版」和「原片」之间闪切（热键也可）"))

    def _sync_dynamic_texts(self):
        """语言切换后需要整体重建的动态文本（含运行状态/数值，词表无法覆盖）"""
        running = bool(getattr(self.engine, "running", False))
        self.btn_run.setText(("■ " + tr("stop")) if running else ("▶ " + tr("start")))
        self._sync_theme_btn()
        self._sync_color_bypass_btn()
        self.lbl_status.setText(tr("running") if running
                                else tr("stopped") + T("（自动切换已停，画面实时）"))
        try:
            self._sync_multi_controls()      # ★ S1 #1：启动/切语言时也按运行状态上锁
        except Exception:                                         # noqa: BLE001
            pass
        try:
            self._layers_call("refresh_header")      # 图层名 tooltip / 不透明度 / 角色按钮
        except Exception:
            pass
        try:
            self._update_status()                   # 状态行 / HUD / 能量与颜色提示
        except Exception:
            pass

    def toggle_theme(self):
        name = theme.toggle(QApplication.instance())
        self.cfg["theme"] = name
        self.cfg.save()
        self._sync_theme_btn()
        # 素材格文字色由 `_tint_role` 按当前主题写入 ⇒ 切主题后要重刷一次
        try:
            self.refresh_grid()
        except Exception:                                      # noqa: BLE001
            pass

    def _sync_theme_btn(self):
        """主题按钮文本（随主题与语言变化，动态文本，不能靠 i18n 静态记录）"""
        self.btn_theme.setText(T("亮色") if theme.current() == "dark" else T("暗色"))
        self.btn_theme.setToolTip(T("切换亮色/暗色主题"))
        self._sync_more_menu()

    def _sync_more_menu(self):
        """「⋯」收纳菜单的文案与勾选态（菜单项不参与控件树 retranslate，必须显式同步）。

        由 `_sync_theme_btn()` 带出来 ⇒ 切主题、切语言、retranslate_ui 三条路径都会走到。
        """
        try:
            self.act_theme.setText(T("亮色") if theme.current() == "dark" else T("暗色"))
            self._lang_menu.setTitle(tr("language"))
            self.act_lang_zh.setChecked(i18n.lang() == "zh")
            self.act_lang_en.setChecked(i18n.lang() != "zh")
            self.act_hotkey.setText(tr("hotkeys"))
            self.act_export_logs.setText(T("导出全部日志…"))
            self.act_data.setText(T("打开数据文件夹"))
            self.act_data_management.setText(T("数据管理…"))
            self.act_about.setText(tr("about"))
            self.btn_more.setToolTip(T("日志、数据管理与关于"))
        except Exception:
            pass

    # ================= 预览/状态 =================
    def moveEvent(self, e):
        # ★ 2026-11-08：拖动窗口不再暂停预览。旧实现每次 moveEvent 都把
        # `_drag_pause_until` 推到 0.25s 后，连续拖动 = 预览一直不刷新（看起来卡死）。
        # 预览 0.25 分辨率下每帧只有约 1ms，正常跟着画即可。
        super().moveEvent(e)

    def resizeEvent(self, e):
        # 缩放窗口同样不再暂停预览；重活（布局/缩略图）由各自的定时器节流。
        super().resizeEvent(e)

    def _on_engine_frame(self, seq=-1):
        """引擎帧到达：**只收到一个序号**，帧去引擎侧取最新的。

        为什么这么改（2026-09-26 内存雪崩）：旧写法每帧把一个 8MB 的 QImage 投进主线程队列，
        主线程一卡就积压（实测 30 秒 +3.2GB，涨到 15GB 把整机拖垮）。
        现在队列里只有 int；重复序号（队列积压时会有很多）直接跳过，不重复绘制。

        ★★ 2026-11-08 二修（用户："显示器输出码表演出还是掉帧"）：
        旧实现把绘制丢给 `QTimer.singleShot(0, ...)`，原意是合并同一轮的多条通知。
        实测 1920×1080 输出窗口时，**零毫秒定时器会被连续的重绘事件饿死**：
        30fps 的引擎只画出 20fps，`[OUT]` 间隙 p95 112ms、max 269ms。
        改为在信号回调里**直接画**：信号本身已经排队到 GUI 线程，天然串行；
        积压时第一个回调画最新帧，后面的回调按 `seq <= _drawn_seq` 直接跳过，
        合并效果不变，但不再多经一层定时器。实测同一场景：30.0 draws/s、
        间隙 p95 48ms、max 84ms（无 >100ms）。
        """
        try:
            seq = int(seq)
        except Exception:
            seq = -1
        if seq <= self._drawn_seq:
            return
        # 防御：万一将来从非 GUI 线程发来，仍然编组回 GUI 线程，绝不跨线程画控件。
        try:
            if QThread.currentThread() is not self.thread():
                # ★ 2026-11-26：把序号也存下来。以前只置 `_draw_scheduled`，
                #   `singleShot` 回调用的是**旧** `_pending_seq`，重 UI 停顿后
                #   可能直接判"已画过"返回 ⇒ 预览停住不再更新。
                if seq > int(getattr(self, "_pending_seq", -1)):
                    self._pending_seq = seq
                if not self._draw_scheduled:
                    self._draw_scheduled = True
                    QTimer.singleShot(0, self._draw_latest_frame)
                return
        except Exception:
            pass
        self._pending_seq = seq
        self._draw_latest_frame()

    def _visible_output_windows(self):
        windows = [getattr(self, "out_win", None)]
        windows.extend((getattr(self, "out_wins", None) or {}).values())
        return [w for w in windows if w is not None and w.isVisible() and not w.isMinimized()]

    def _covered_by_output(self):
        """输出窗口是否**完全盖住主窗**（全屏同屏 / 无边窗口包住主窗）。

        ★ 2026-11-08 二修：主窗被盖住时，预览缩放和 500ms 状态刷新全是白烧
          GUI 线程（预览 4~9ms/帧、状态 7ms/次），而用户根本看不见。
          缓存 0.4s，窗口拖动/切换全屏后最多 0.4s 自动跟上。
        """
        now = time.perf_counter()
        if now - float(getattr(self, "_cover_check_t", 0.0) or 0.0) < 0.4:
            return bool(getattr(self, "_cover_main", False))
        self._cover_check_t = now
        cover = False
        try:
            wins = self._visible_output_windows()
            if wins and self.isVisible() and not self.isMinimized():
                # 取主窗中心点，看实际最上层窗口是不是**任意一个**输出窗
                # （多屏多路时不是主屏那个 out_win，而是 out_wins 里的窗口）。
                on_top = None
                try:
                    pt = self.mapToGlobal(self.rect().center())
                    wgt = QApplication.widgetAt(pt)
                    on_top = wgt.window() if wgt is not None else None
                except Exception:
                    on_top = None
                if on_top is not None and on_top in wins:
                    _is_full = bool(on_top.isFullScreen())
                    try:
                        if hasattr(on_top, "is_output_fullscreen"):
                            _is_full = bool(_is_full or on_top.is_output_fullscreen())
                    except Exception:                              # noqa: BLE001
                        pass
                    if _is_full:
                        try:
                            s1, s2 = on_top.screen(), self.screen()
                            # 必须是**同一块物理屏**；只比较 geometry 会把
                            # 另一块同分辨率的显示器误判成盖住主窗（双 1080p 必现），
                            # 引擎于是停发 GUI 预览帧，主界面就黑屏/定格。
                            cover = bool(s1 is not None and s2 is not None
                                         and s1 is s2)
                        except Exception:
                            cover = False
                    else:
                        cover = on_top.frameGeometry().contains(self.frameGeometry())
        except Exception:
            cover = False
        self._cover_main = cover
        return cover

    def _preview_covered(self):
        """预览面板中心点是否被输出窗盖住（输出窗窗口化/二屏也能正确判断）。

        用 `QApplication.widgetAt` 做真实 Z 序点测试：比整窗几何包含宽松，
        也不会把"主窗被 Alt+Tab 提到输出窗上面"误判成被盖住。缓存 0.4s。
        """
        now = time.perf_counter()
        if now - float(getattr(self, "_preview_cover_t", 0.0) or 0.0) < 0.4:
            return bool(getattr(self, "_preview_cover", False))
        self._preview_cover_t = now
        got = False
        try:
            wins = self._visible_output_windows()
            pv = getattr(getattr(self, "preview_panel", None), "view", None)
            if (wins and pv is not None
                    and pv.isVisible() and pv.width() > 1 and pv.height() > 1):
                pt = pv.mapToGlobal(pv.rect().center())
                wgt = QApplication.widgetAt(pt)
                got = bool(wgt is not None and wgt.window() in wins)
        except Exception:
            got = False
        self._preview_cover = got
        return got

    def _draw_latest_frame(self):
        self._draw_scheduled = False
        seq = self._pending_seq
        # 信号排队期间引擎可能已发布多帧。先读发布序号再取图，
        # 否则读图期间到达的新帧会被误记为已画，跳过它的通知。
        seq = max(seq, getattr(self.engine, "_frame_seq", seq))
        if seq <= self._drawn_seq:
            return
        now = time.perf_counter()
        gap = (now - self._last_draw_t) if self._last_draw_t else 0.0
        backlog = seq - self._drawn_seq if self._drawn_seq >= 0 else 0
        ow = getattr(self, "out_win", None)
        _has_single_ow = bool(ow is not None and not getattr(self, "out_wins", None))
        _ow_vis = False
        if _has_single_ow:
            try:
                _ow_vis = bool(ow.isVisible())
            except Exception:                                  # noqa: BLE001
                _ow_vis = False
        _running = bool(getattr(self.engine, "running", False))
        # 主预览与 OutputStudio 预览帧率上限（默认 ≤30fps，遵循用户设置的更低 fps）。
        _pv_cap = 30.0
        if _running:
            try:
                _cfg = getattr(self, "cfg", None)
                _cdata = getattr(_cfg, "data", _cfg) if _cfg is not None else None
                if isinstance(_cdata, dict):
                    _pv_cfg = (_cdata.get("ui") or {}).get("preview") or {}
                    _pv_cap = float(_pv_cfg.get("fps", 30) or 30)
            except (TypeError, ValueError, AttributeError):
                _pv_cap = 30.0
            _pv_cap = max(1.0, min(30.0, _pv_cap))
        # 无可见 Qt 单屏输出窗时（例如仅 Spout/NDI/原生 GLFW 输出），本回调仅服务预览，
        # 按预览帧率上限合并/节流，防止 60fps 信号轰炸 GUI 主线程。
        _aux_min_gap = (1.0 / _pv_cap) * 0.85 if _running else 0.0
        if _running and not _ow_vis and _aux_min_gap > 0.0:
            _prev_aux = float(getattr(self, "_aux_draw_t", 0.0) or 0.0)
            if _prev_aux > 0.0 and (now - _prev_aux) < _aux_min_gap:
                self._drawn_seq = seq
                return
        img = self.engine.latest_frame()
        if img is None:
            return
        self._drawn_seq = seq
        _probe = os.environ.get("AUTOVJ_DRAW_PROBE") == "1"
        _t0 = time.perf_counter()
        # ★ 2026-11-16：多屏多路时，每个输出窗由 `_on_display_windows_tick`
        #   按**自己的屏**喂帧；这里不能再把"当前选中屏"的帧塞给主屏窗口。
        if _has_single_ow:
            try:
                _full = None
                try:
                    _full = self.engine.latest_output_frame()
                except Exception:                              # noqa: BLE001
                    _full = None
                # 只喂原生帧；拿不到就保持上一帧，绝不把 480×270 预览图
                # 送进 1080p 输出窗（那就是“糊”的来源）。
                if _full is not None:
                    ow.set_frame(_full)
            except Exception:
                pass
        _t1 = time.perf_counter()
        # ★ 2026-11-25（真机：输出窗口全屏盖住主窗时，GUI 预览/输出页仍在
        #   每帧重绘，把 GUI 线程拖到 13~16 帧）：主窗被输出窗完全盖住时，
        #   这些绘制用户根本看不见，直接跳过，把 GUI 时间留给输出窗口。
        _cover = False
        try:
            _cover = self._covered_by_output()
        except Exception:                                      # noqa: BLE001
            _cover = False
        try:
            self.engine.set_gui_covered(_cover)
        except Exception:                                      # noqa: BLE001
            pass
        if not _cover:
            # ★ 2026-12-01（用户：单屏模式用「窗口输出」时，不点那个输出窗，它的
            #   帧率就掉到十几帧；点一下让它盖住主窗反而正常）：
            #   输出窗**可见但没盖住主窗**时，预览和输出页限到 ≤15fps，把 GUI 时间
            #   优先留给输出窗；无输出窗时按预览上限（≤30fps）节流，输出窗喂帧不受影响。
            _now2 = time.perf_counter()
            _aux_ok = True
            if _ow_vis:
                _ow_aux_cap = min(15.0, _pv_cap) if _running else 15.0
                _aux_ok = (_now2 - float(getattr(self, "_aux_draw_t", 0.0) or 0.0)) >= (1.0 / _ow_aux_cap)
            elif _running and _aux_min_gap > 0.0:
                _prev_aux = float(getattr(self, "_aux_draw_t", 0.0) or 0.0)
                _aux_ok = (_prev_aux <= 0.0) or ((_now2 - _prev_aux) >= _aux_min_gap)
            if _aux_ok:
                self._aux_draw_t = _now2
                # The 500 ms status timer can skip beats. Reuse the 10 Hz engine snapshot.
                if getattr(self, "_hud_base", None):
                    self._refresh_build_up_hud(self.engine.ui_snapshot() or {})
                self._update_preview(img, allow=not self._preview_covered())
                _t2 = time.perf_counter()
                try:
                    os_obj = getattr(self, "output_studio", None)
                    if os_obj is not None:
                        os_obj.on_frame()
                except Exception:
                    pass
            else:
                _t2 = time.perf_counter()
        else:
            _t2 = time.perf_counter()
        _t3 = time.perf_counter()
        if _probe:
            import stallwatch as _sw
            _sw.log_line("[DRAW] total=%.0f ow=%.0f preview=%.0f studio=%.0f "
                         "img=%dx%d visible=%s" %
                         ((_t3 - _t0) * 1000.0, (_t1 - _t0) * 1000.0,
                          (_t2 - _t1) * 1000.0, (_t3 - _t2) * 1000.0,
                          img.width(), img.height(), bool(self.isVisible())))
        self._last_draw_t = time.perf_counter()

        # 真实的「显示帧间隔」取证：短于阈值的抖动不记；每 2 秒最多记一行，
        # 无 Qt 输出窗时按预览帧率上限抬高阈值，避免低预览 fps 误报 [OUT] 慢帧。
        try:
            _out_thresh = 0.12 if _ow_vis else max(0.12, (1.0 / _pv_cap) * 2.5)
            if gap > _out_thresh and _running:
                self._out_gap_max = max(self._out_gap_max, gap)
                self._out_gap_n += 1
                if now - self._out_gap_log_t >= 2.0:
                    snap = {}
                    try:
                        snap = self.engine.ui_snapshot() or {}
                    except Exception:
                        pass
                    view = "?"
                    w = h = 0
                    if ow is not None:
                        try:
                            view = ow.debug_backend()
                            w, h = ow.width(), ow.height()
                        except Exception:
                            pass
                    import stallwatch
                    stallwatch.log_line(
                        "[OUT] 显示帧间隔 %.0fms（2s 最差 %.0fms，>120ms 共 %d 次）"
                        " backlog=%d 视图=%s 窗口=%dx%d tick=%.0fms tick_gap=%.0fms"
                        % (gap * 1000.0, self._out_gap_max * 1000.0, self._out_gap_n,
                           max(0, backlog), view, w, h,
                           float(snap.get("tick_ms", -1) or -1),
                           float(snap.get("tick_gap_ms", -1) or -1)))
                    self._out_gap_log_t = now
                    self._out_gap_max = 0.0
                    self._out_gap_n = 0
        except Exception:
            pass

    def _update_preview(self, img, allow=True):
        # 2026-11-26：预览必须一直可见；输出窗改用 GPU 纹理视图，
        # 不再通过暂停预览来换帧率。
        self.preview_panel.set_frame(img, allow=allow)
        # Beat cells need the preview cadence: 500ms skips beats above 120 BPM.
        bgv = (self.engine.ui_snapshot() or {}).get("grid_view")
        self.preview_panel.update_grid(bgv[0] if bgv else None,
                                       bgv[1] if bgv else None)
        # ⚠ 播放高亮**不在这里刷**：已交给独立的 1 秒定时器（`self._hl_timer`）。
        #   这条旧通路是"每 6 帧 ≈10fps 重建整张高亮表"，而预览帧在换页/隐藏时根本不来
        #   ⇒ 既白烧 CPU（图层多时每轮遍历所有格子）又不可靠。别再搬回来。

    def _bpm_text(self, snap, prefix="BPM "):
        """BPM 显示文案。**永远只显示原曲 BPM**，变速倍率另由 `_rate_text` 拼在后面。

        用 bpm_display（未锁定也可有值）而不是 bpm（只有锁定值）。
        `bpm` 只在「众数 ∈ [115,185] 且足够集中」时才 >0，所以慢歌 / 极快曲 /
        被估成半速的曲子会**一直显示 0**（用户 2026-09-24 报的现象）。
        `bpm_display` 由票数≥10 且集中度≥0.40 就发布，未锁定时前面加「≈」区分。

        最后一个有效显示值在本窗口内保留；重新分析、换歌或静音时仅以「≈」显示，
        不写回音频状态或作为新歌的已确认 BPM。尚无有效值时显示「判断中」。

        ★★ 2026-10-28（用户报「本地分析 185 / 实时 182~183」）：
          认出歌以后优先显示 **`lib_bpm`（库内 BPM，离线整曲细扫）**——
          实时自相关在 fps≈86 时 1 帧就有 3.6 BPM 粒度，收敛值会低 1~2 BPM
          （实测 185.00 vs 181.5，集中度 4.02 vs 1.35、命中率 52% vs 31%）。
          库内值更准且与网格一致，所以不再挂「≈」。

        ★★★ 2026-11-03 第一轮（用户报「显示 140 不对呀，你肯定要按照真实来显示啊」）：
          当时把 `lib_bpm × r` 乘出来写进 BPM 位（1.20× ⇒ 167.5）。
          **此方案已被推翻**，见下一段。

        ★★★ 2026-11-03 第三轮（用户：「记得看 KVJ 是怎么搞的」）：
          竞品 `kumoSleeping/KVJ`（同作者的 QML + Rust 播放器）把**两个数分开**：
            · 跟随条：`"×" + rate.toFixed(3)`        ⇒ `×1.196`
            · 「对速」助手：`percent(rate)`          ⇒ `+19.6%`
            · BPM 只出现在时间轴的「BPM 段」，**永远是原曲值**
            · 文档原话：「最近 3 秒的观测拟合成一条直线，斜率就是速度；
              差不到 1% 不改速度、只修位置」
          用户选 A 方案 ⇒ 本函数回到**直接返回 `lib`（原曲值）**，
          倍率后缀由 `_rate_text` 负责（两处调用点各自拼一次）。
          这样做的好处：变速时 BPM 位不再跳小数，
          「原曲多快」和「推了多少」两个信息都还在，且各自语义干净。

        ⚠ 只有**演出台的 HUD 和底部状态栏**走这里；码表页 / 曲目页 / 素材库里的
          BPM 是**编辑语义**，必须保持原曲值（现在天然一致了，别再去乘 r）。

        健壮性（本函数挂在 500ms 的 QTimer 上，抛一次异常界面就停更）：
          `snap` 非 dict / 缺键 / 值为 None / 非数 一律安全回落，
          最差情况退化成「只显示兜底值」，绝不让异常冒出去。

        ★★★ 2026-11-03 第二轮（真机 energy CSV 取证）：**库内 BPM 短时保持**。
          1.20× 相位 19:11–19:13 逐秒核对：`lib_bpm` 163 行里 93 行 = 140、**70 行 = 0**
          （43% 时间为 0），跳变是**穿插**的（19:12:27 掉 → 19:12:28 回来 → 19:12:37 又掉）。
          后果：同一首歌同一个 BPM，显示会在 `140.0`（lib）/ `168`（兜底锁定）/
          `--`（兜底无值）三种**形态**之间反复闪 —— 位数和小数点在跳，
          现场盯着看很明显（用户抓的正是"闪"）。
          做法：`lib > 0` 时把 `(值, 墙钟, song_id)` 记在实例上；`lib <= 0` 且
          「距上次 ≤ `_BPM_LIB_HOLD_SEC` 秒」且「还是同一首歌」⇒ 沿用上次的 lib。
          超时 / 换歌 ⇒ 不再作为已确认库内值保持；下面只用「≈」保留最后显示值。
          ⚠ 保持的是「原曲 BPM」这个属性 —— 与是否变速、倍率多少**无关**。
          ⚠ 计时用墙钟 `time.time()`；时钟回拨（`ts > now`）或 `ts <= 0` 一律**不保持**。
          ⚠ 保持值只在 `MainWindow` 实例上、只在 GUI 线程读写 ⇒ 不加锁、不开线程。
        """
        if not isinstance(snap, dict):
            snap = {}
        if snap.get("dj_action"):
            if snap["dj_action"] == "fade":
                return "DJ · " + T("已暂停")
            if snap["dj_action"] == "hold":
                return "DJ · " + T("保持")
            tempo = snap.get("dj_bpm")
            if type(tempo) in (float, int) and 10 <= tempo <= 500:
                return prefix + f"{tempo:.1f} · DJ"
            return prefix + "— · DJ"
        try:
            lib = float(snap.get("lib_bpm") or 0.0)
        except (TypeError, ValueError):
            lib = 0.0
        if isinstance(snap.get("lib_bpm"), bool) or not math.isfinite(lib):
            lib = 0.0
        # ---------------- 库内 BPM 短时保持（详见 docstring 第二轮） ----------------
        # 库内确认只对同一首歌短时有效；跨歌的最后显示值只能以「≈」兜底。
        sid_now = snap.get("recognized_song_id", -1)
        try:
            _hold = getattr(self, "_bpm_lib_hold", None)
        except Exception:                                        # noqa: BLE001
            _hold = None
        now = time.time()
        if lib > 0:
            # 真值到了：直接用，并记下「值 + 墙钟 + 歌 id」
            try:
                self._bpm_lib_hold = (lib, now, sid_now)
            except Exception:                                    # noqa: BLE001
                pass
        else:
            # 掉 0：`_BPM_LIB_HOLD_SEC`（4.5s）内沿用上次的值。四个条件缺一不可：
            #   h_lib > 0   —— 没有有效值就没得保持
            #   0 < h_ts    —— ts 为 0/负数说明没有记录（也挡住时钟回拨到 0 的情况）
            #   h_ts <= now —— 时钟回拨（记录时间在未来）⇒ 不信任，宁可不保持
            #   h_sid == sid_now —— 换歌立即失效
            try:
                h_lib, h_ts, h_sid = _hold
                if (float(h_lib) > 0 and 0.0 < float(h_ts) <= now
                        and (now - float(h_ts)) <= _BPM_LIB_HOLD_SEC
                        and h_sid == sid_now):
                    lib = float(h_lib)
            except (TypeError, ValueError):
                pass
        if lib > 0:
            # ★ 第三轮：**原曲值，不乘倍率**。库内值本身准 ⇒ 不挂「≈」。
            #   倍率后缀由调用点用 `self._rate_text(snap)` 拼上（两处，各自一次）。
            self._bpm_last_display = "%.1f" % lib
            return prefix + self._bpm_last_display
        for raw in (snap.get("bpm_display"), snap.get("bpm")):
            try:
                v = float(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(raw, bool) and math.isfinite(v) and v > 0:
                self._bpm_last_display = "%.0f" % v
                return prefix + ("" if snap.get("bpm_locked") else "≈") + self._bpm_last_display
        last = getattr(self, "_bpm_last_display", "")
        return prefix + ("≈" + last if last else T("判断中"))

    def _rate_text(self, snap, prefix=" ×"):
        """变速倍率后缀，形如 ` ×1.196`。没变速 / 没测到 ⇒ 返回空串（不占地方）。

        KVJ 口径（3 位小数，与它跟随条的 `"×" + rate.toFixed(3)` 对齐）。
        调用点形如 `self._bpm_text(snap) + self._rate_text(snap)`，所以这里**自带前导空格**，
        空串时整段消失，不会在 BPM 后面留一个孤零零的空格。

        规则（缺一不可）：
          · `recognized_rate` 缺失 / None / 非数（含 bool、字符串）/ NaN ⇒ `""`
          · 越界（不在 `[_BPM_RATE_MIN, _BPM_RATE_MAX]`）⇒ `""`（当没测到，不显示假值）
          · `|r - 1.0| < _BPM_RATE_DEADBAND`（1%）⇒ `""`（和 KVJ「差不到 1% 不改速度」对齐）
          · 否则 `" ×%.3f" % r`，例如 ` ×1.196` / ` ×0.796`

        ⚠ **不做保持**：倍率是测出来的**瞬时量**，掉了就消失 —— 显示一个过期的假倍率
          比不显示更糟（DJ 已经推回 1.0× 了，HUD 还挂着 ×1.196 会直接误导手上动作）。
          BPM 位之所以要保持，是因为「原曲 BPM」是**歌曲属性**，没测到时它仍然为真；
          两者语义不同，别把 `_bpm_lib_hold` 那套搬过来。

        ⚠ 本函数与 `_bpm_text` 同挂 500ms QTimer ⇒ 只读快照字典，
          **不做 IO、不循环、不加锁、不开线程**，异常一律吞掉返回空串（抛一次界面就停更）。
        """
        if not isinstance(snap, dict):
            return ""
        try:
            r = snap.get("recognized_rate", 1.0)
            # ⚠ 只接受**真正的数值**：快照里 `recognized_rate` 一直是 float，
            #   出现字符串说明上游另有问题 —— 显示层不猜，一律当「没测到」。
            #   （`bool` 也排除：`True` 当 1.0 只是碰巧对，语义上不是倍率。）
            if isinstance(r, bool) or not isinstance(r, (int, float)):
                return ""
            r = float(r)
            if r != r:                                  # NaN（非数）
                return ""
            if not (_BPM_RATE_MIN <= r <= _BPM_RATE_MAX):
                return ""                               # 越界 / 中间态 / inf
            if abs(r - 1.0) < _BPM_RATE_DEADBAND:
                return ""                               # 1% 以内：不动
            return "%s%.3f" % (prefix, r)
        except (TypeError, ValueError):
            return ""

    def _refresh_build_up_hud(self, status, force=False):
        visible = self.engine.running and not getattr(self.engine, "blackout", False)
        beats = status.get("build_up_cd") if visible else None
        section = status.get("section_cd") if visible and not getattr(self.engine, "pause_auto", False) else None
        if (not force and beats == getattr(self, "_hud_build_up_cd", None)
                and section == getattr(self, "_hud_section_cd", None)):
            return
        self._hud_build_up_cd = beats
        self._hud_section_cd = section
        hud = self._hud_base
        if section is not None:
            header, sep, details = hud.partition("\n")
            hud = header + Tf("  |  距下一段 {} 拍", section) + sep + details
        if beats is not None:
            hud += "\n" + (Tf("距下一次 Build Up 演出还有 {} 拍", beats)
                           if beats else T("Build Up 演出中"))
        self.preview_panel.update_hud(hud)
        # ★ 2026-11-11（用户图2）：多屏预览区右上角也要有同一份 HUD。
        try:
            _st_hud = getattr(self, "output_studio", None)
            if _st_hud is not None:
                _st_hud.set_hud(hud)
        except Exception:                                      # noqa: BLE001
            pass

    def _update_status(self):
        self._sync_output_hold_buttons()
        # ★ 2026-11-08 二修：主窗被全屏输出完全盖住时，这里的标签/HUD 更新
        #   一个像素都看不见，却每 500ms 在 GUI 线程花约 7ms（含布局）——
        #   正好会拖慢输出窗口的重绘。盖住时直接跳过；露出后下一个 500ms 周期自动补上。
        if self._covered_by_output():
            return
        self._media_wf.refresh_scan_pause()
        # 非阻塞取音频状态快照：若音频锁暂忙直接沿用上次缓存，绝不阻塞 GUI 主线程；
        # 若单测在实例上覆写了 snapshot() 则尊重覆写。
        _st = self.audio.state
        _try_snap = (None if "snapshot" in getattr(_st, "__dict__", ())
                     else getattr(_st, "snapshot_try", None))
        _raw_snap = _try_snap() if callable(_try_snap) else _st.snapshot()
        if _raw_snap is None:
            _cached = getattr(self, "_last_audio_snap", None)
            if _cached is None:
                return
            snap = dict(_cached)
        else:
            self._last_audio_snap = dict(_raw_snap)
            snap = dict(_raw_snap)
        # ★ 倍频修正（朋友提交）：本分支已移除整套敲拍/MIDI/手动混合 BPM 控件，
        #   只保留倍频开关与范围；状态由引擎每 tick 算好，这里无锁读。
        status = self.engine.ui_snapshot() or {}
        octave = status.get("octave", {})
        from dj_hud import dj_display, song_line
        source = getattr(getattr(self, "_dj_controls", None), "source", None)
        dj = dj_display(source)
        if dj:
            snap.update(dj)
        elif not snap.get("running") or snap.get("silent_sec", 0) >= 2:
            snap["recognized_song_id"] = -1
        self.octave_controls.update_status(octave)
        self.lbl_section.update_audio(
            snap, section_info=getattr(self.engine, "_sec_info", None))
        _bpm_txt = self._bpm_text(snap) + self._rate_text(snap)
        if self.lbl_bpm.text() != _bpm_txt:
            self.lbl_bpm.setText(_bpm_txt)
        _energy_txt = f"{tr('energy')} {snap['energy']:.2f}"
        if self.lbl_energy.text() != _energy_txt:
            self.lbl_energy.setText(_energy_txt)
        # 系统 CPU 占比限频至每 2 秒采样一次并去重更新，降低 500ms 定时抖动。
        _now_st = time.perf_counter()
        if (_now_st - float(getattr(self, "_cpu_pct_t", 0.0) or 0.0) >= 2.0
                or not hasattr(self, "_cpu_pct_val")):
            self._cpu_pct_t = _now_st
            try:
                self._cpu_pct_val = float(cpu_percent())
            except Exception:                                  # noqa: BLE001
                self._cpu_pct_val = float(getattr(self, "_cpu_pct_val", 0.0) or 0.0)
        _cpu_txt = f"CPU {self._cpu_pct_val:.0f}%"
        if self.lbl_cpu.text() != _cpu_txt:
            self.lbl_cpu.setText(_cpu_txt)
        self.mini_level.set_level(snap.get("level", 0.0))
        _aud_tip = T("音源设置\n当前：") + (snap.get("device_desc") or T("未采集"))
        if self.btn_audio.toolTip() != _aud_tip:
            self.btn_audio.setToolTip(_aud_tip)

        m = self.engine.mode
        # ★★ 这里**必须走无锁快照**（`modes_snapshot`），不能调 `manual_mode()`：
        #   本函数挂在 500ms 的 QTimer 上，而 `manual_mode()` 是 `@_locked` ⇒
        #   每 0.5 秒主线程去抢引擎渲染锁，一帧慢就卡 2 秒 ⇒ 界面"卡成幻灯片"
        #   （2026-10-08 用户报「软件非常卡」的直接原因之一）。
        #   `modes_snapshot()` 只读 cfg/mode/mode_scores，GIL 下原子，零等待。
        try:
            snap_mode = self.engine.modes_snapshot()
            is_manual = bool(snap_mode.get("manual"))
        except Exception:                                        # noqa: BLE001
            is_manual = False
        # ★★★ 2026-11-06（用户：「这个当前节奏的显示也要改」）：
        #   原来只写「常规切（自动）」——看不出**到底谁在决定什么时候换**：有段落表时其实是
        #   段落边界在驱动，写"常规切"会让人以为还在按 16 拍排期。
        #   现在按**实际驱动**写，并带上还剩几拍：
        #     当前节奏：自动 · 跟随段落「drop 3」 · 还有 12 拍
        #     当前节奏：自动 · 常规切 16 拍 · 还有 5 拍
        #     当前节奏：不自动切换（手动）
        #   ⚠ 数据一律走 `ui_snapshot()`（无锁快照，铁律 13），绝不去抢引擎锁。
        _ui = status
        _kind = _ui.get("switch_kind")
        _cd = _ui.get("switch_cd")
        _secn = str(_ui.get("sec_name") or "")
        if m == SWITCH_MANUAL:
            self.settings.lbl_cur_mode.setText(T("当前节奏：不自动切换（手动）"))
        else:
            _parts = []
            if not is_manual:
                _parts.append(T("自动"))
            if _kind == "section" and _secn:
                _parts.append(Tf("跟随段落「{}」", T(_secn)))
            else:
                _parts.append(T(MODE_LABELS.get(m, m)))
            # 没点「开始」时拍钟不走，倒计时会恒显示 0 拍（像是在催人）⇒ 改说"未开始"
            if not bool(getattr(self.engine, "running", False)):
                _parts.append(T("未开始"))
            elif self.engine.pause_auto:
                _parts.append(T("自动切换已暂停"))
            elif _cd is not None:
                _parts.append(Tf("还有 {} 拍", int(_cd)))
            self.settings.lbl_cur_mode.setText(
                Tf("当前节奏：{}", " · ".join(_parts)))

        # 颜色渲染状态提示（能量档 + 当前颜色 + 轮换倒计时 / 休眠原因）
        cfr = getattr(self.engine, "color_fx", None)
        if cfr is not None:
            ci = cfr.info
            # 阈值直接取 colorfx 的常量，避免两处各写一套（0.4 以下不渲染）
            from colorfx import TIER_LOW as _CL, TIER_HIGH as _CH
            _e = ci.get("E", 0)
            tier = T("低") if _e < _CL else (T("中") if _e < _CH else T("高"))
            txt = ci.get("state") or ""
            if ci.get("name"):
                txt = Tf("自动换色中（{}，剩余 {} 秒后轮换）",
                         T(ci["name"]), f"{ci['remain']:.0f}")
            else:
                txt = T(txt)
            self.settings.lbl_color_state.setText(Tf("当前能量：{}　{}", tier, txt))

        # 后处理状态提示：显示"当前模式下实际生效的效果与强度"
        # 只读引擎每帧写好的普通 dict（未加锁，GIL 下原子），不抢渲染锁。
        try:
            self.settings.lbl_postfx_state.setText(
                postfx_status_text(getattr(self.engine, "_postfx_info", None)))
        except Exception:                                        # noqa: BLE001
            pass

        # ★★ 本函数所有"引擎取值"**一律走无锁只读快照**，绝不调 `@_locked` 方法：
        #   `_update_status` 挂在 500ms 的 QTimer 上，而 `@_locked` 会 `acquire(timeout=2.0)`
        #   去抢引擎渲染锁（`_tick` 整帧持有）⇒ 主线程每 0.5 秒被卡一次，一帧慢就等 2 秒，
        #   表现就是"软件非常卡"（2026-10-08 事故）。
        #   本函数涉及的引擎取值共 4 个，全部必须走快照，别改回带锁版本：
        #     ① `modes_snapshot()`（上面已用，替代 `manual_mode()`）
        #     ②③④ `ui_snapshot()`（下面取一次，含 switch_cd / phrase_cd / grid_view）
        #   ⚠ 别再改回 `manual_mode()` / `switch_countdown()` / `phrase_countdown()` /
        #     `beat_grid_view()` —— 它们都是 `@_locked`，会重新引入卡顿。
        _us = {}
        try:
            _us = self.engine.ui_snapshot() or {}
        except Exception:                                        # noqa: BLE001
            _us = {}

        # Both previews share the same playhead. Tempo and energy live in the status bar.
        hud = f"{T(MODE_LABELS.get(m, m))}"
        if not self.engine.running:
            hud += "  |  " + T("未开始")
        elif self.engine.pause_auto:
            hud += "  |  " + T("自动切换已暂停")
        # 网格模式：附带「距下一个八拍头还有几拍（几秒）」——VJ 现场据此判断八拍对齐
        # 跟音乐合不合。仅在全局开关「节拍网格」打开且认出的歌有网格时才有值
        # （phrase_countdown 内部走同一个 _grid_state 门控，关闭/无网格/未识别返回 None）。
        # 复用本 HUD 的刷新节奏，不新增定时器、不新增每帧重活。
        pc = _us.get("phrase_cd")
        if pc is not None and snap.get("dj_action") != "fade":
            pb, ps = pc
            hud += Tf("  |  距八拍头 {} 拍（{} 秒）", "%.1f" % pb, "%.1f" % ps)
        # T05②：有分段 / 多锚时追加「当前段」——现场一眼看出此刻用的是哪一段
        # （BPM 与锚点都是引擎**当前实际生效**的那一组，不是按进度猜的）。
        # 无分段/多锚（老曲目）时 `_hud_grid_seg` 返回空串 ⇒ HUD 逐字不变。
        if not dj:
            hud += _hud_grid_seg(_us)
        line = song_line(snap, self._song_meta_by_id, getattr(self.audio.state, "genre_tags", None))
        if line:
            hud += "\n" + line
        # ★ 2026-10-18（用户："多层编排还是没在 era 里看见"）：
        #   码表是**容器层**，一帧里可能同时画好几层，肉眼很难判断"是只有一层，还是多层都在"。
        #   这里把实况直接写在 HUD 上：`🎬 码表 3层 · 2在播`。
        #   `cuesheet_status()` 是**无锁只读快照**（白名单内），500ms 一次开销可忽略。
        try:
            _cs = self.engine.cuesheet_status() or {}
            if _cs.get("loaded") and _cs.get("active_layers"):
                hud += "\n%s %d层 · %d在播" % (
                    T("码表"), int(_cs.get("sub_states", 0) or 0),
                    int(_cs.get("sub_active", 0) or 0))
        except Exception:                                        # noqa: BLE001
            pass
        self._hud_base = hud
        self._refresh_build_up_hud(_us, force=True)
        if source is not None and source.settings.get("dj_only"):
            self.lbl_warn.setText("" if dj else T("等待 DJ 数据"))
        elif snap["error"]:
            self.lbl_warn.setText(snap["error"])
        elif snap.get("lan_failed"):
            # 局域网音源失败：**不自动回退**系统声音，必须显式告诉用户当前没声
            self.lbl_warn.setText(snap["lan_failed"])
        elif snap.get("lan_info"):
            # ★ 局域网音源已连上：常显对端 IP（用户要求"能看见源的 IP"）。
            #   关掉设置对话框也能一眼确认连的是哪台机器 / 延迟是否正常。
            self.lbl_warn.setText(snap["lan_info"])
        elif self.engine.running and snap["silent_sec"] > 5:
            self.lbl_warn.setText(tr("no_sound_hint"))
        else:
            self.lbl_warn.setText("")

    def _close_output_windows(self):
        timer = getattr(self, "_display_timer", None)
        if timer is not None:
            timer.stop()
        windows = list((getattr(self, "out_wins", None) or {}).values())
        primary = getattr(self, "out_win", None)
        if primary is not None:
            windows.append(primary)
        self.out_wins, self._out_win_state, self.out_win = {}, {}, None
        seen = set()
        for window in windows:
            if id(window) in seen:
                continue
            seen.add(id(window))
            try:
                window.close()
                window.deleteLater()
            except RuntimeError as exc:
                self._log_ui_error("Close output window", exc)

    def closeEvent(self, ev):
        if not self._confirm_show_exit():
            ev.ignore()
            return
        self._closing = True
        from scan_review import close_review, finish_scan_records
        close_review(self)
        if getattr(self, "_dj_controls", None):
            self._dj_controls.shutdown()
        try:
            self._flush_pending()
        except Exception:                                          # noqa: BLE001
            pass
        # ★★ 2026-11-02（用户：「输出窗口打开了，关闭主窗口时输出窗口不会一起关闭」）：
        #   输出窗口是**独立顶层窗口** —— `OutputWindow(self.cfg)` 创建时没传 parent，
        #   主窗口关闭不会带走它，退出后任务栏还留着一个「Easy Reality Output」黑窗口。
        #   这里显式关掉（它自己的 closeEvent 会保存几何，正常走）。
        self._close_output_windows()
        # ★ 浮动素材库也是独立顶层窗口：先保存几何再隐藏/销毁
        try:
            _lf = getattr(self, "_lib_float", None)
            if _lf is not None:
                self._save_library_float(False)
                _lf.hide()
                _lf.deleteLater()
                self._lib_float = None
        except Exception:                                        # noqa: BLE001
            pass
        # ★ 2026-11-02：先停能量日志线程（1Hz 写盘，退出时别让它跟 cfg.save() 撞）。
        try:
            _el = getattr(self, "_energy_log", None)
            if _el is not None:
                _el.stop()
        except Exception:                                        # noqa: BLE001
            pass
        # ★ 2026-10-19：合并写盘窗口里可能还有未落盘的改动 —— 退出前强制写一次。
        try:
            self.cfg.flush()
        except Exception:                                        # noqa: BLE001
            pass
        # ★ 2026-10-10 审计修复：**先把所有后台线程停下来，最后再落盘**。
        #   原来只停了 thumb_worker/thumb_backfill，其余后台扫描线程（dyn/tag/music/
        #   import/erlib/codec/alpha）未停未 join —— 退出时它们仍可能与主线程并发
        #   调 cfg.save()（退出瞬间最容易撞上）。
        # 1) 先给所有后台线程发停止信号（并发进行、不阻塞）：有 cancel() 的先 cancel()，
        #    有 stop() 的再调 stop()，最后统一 requestInterruption()。
        if getattr(self, "_preview_card", None) is not None:
            self._hide_preview()
            self._preview_card.shutdown()
        refresh_timer = getattr(self, "_library_refresh_timer", None)
        if refresh_timer is not None:
            refresh_timer.stop()
        _bg_threads = ("_dyn_scan", "_tag_scan", "_music_scan", "_erlib_imp",
                       "_import_worker", "codec_probe", "alpha_mig",
                       "thumb_worker", "thumb_backfill",
                       # ★ 2026-11-21：这几个 QThread 以前没停/没等，退出瞬间可能
                       #   被父对象析构 ⇒ "QThread: Destroyed while running" abort。
                       "_proxy_scan", "_proxy_worker")
        for attr in _bg_threads:
            w = getattr(self, attr, None)
            if w is None:
                continue
            try:
                if hasattr(w, "cancel"):
                    w.cancel()
            except Exception:                                    # noqa: BLE001
                pass
            try:
                if hasattr(w, "stop"):
                    w.stop()
            except Exception:                                    # noqa: BLE001
                pass
            try:
                w.requestInterruption()
            except Exception:                                    # noqa: BLE001
                pass
        # 2) 再逐个带超时等它们退出（**绝不无限等**；任一线程不可停也不影响关闭）
        for attr in _bg_threads:
            w = getattr(self, attr, None)
            if w is None:
                continue
            try:
                if w.isRunning():
                    w.wait(1500)
                    if w.isRunning():
                        _orphan_thread(w)
            except Exception:                                    # noqa: BLE001
                pass
        # 3) 心跳看门狗（普通守护线程）：停掉，免得退出时它还在抓栈写日志
        try:
            wd = getattr(self, "_watchdog", None)
            if wd is not None and hasattr(wd, "stop"):
                wd.stop()
        except Exception:                                        # noqa: BLE001
            pass
        try:
            lw = getattr(self, "_lag_watch", None)
            if lw is not None and hasattr(lw, "stop"):
                lw.stop()
        except Exception:                                        # noqa: BLE001
            pass
        # 4) 线程都停了，再落盘（此时后台线程已不会再并发写 config）
        self.save_layers()
        # GL resources must be released on their owning thread before it exits.
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        if hasattr(self, "engine_thread") and self.engine_thread.isRunning():
            QMetaObject.invokeMethod(self.engine, "shutdown", _Qt.QueuedConnection)
            self.engine_thread.wait(2000)
            if self.engine_thread.isRunning():
                _orphan_thread(self.engine_thread)
        else:
            self.engine.close()
        self.audio.shutdown()
        try:
            finish_scan_records(self)
        except Exception as exc:
            self._log_ui_error("Final scan records", exc)
        try:
            self.cfg.quiesce()
        except Exception as exc:
            self._data_request = None
            self._log_ui_error("Final configuration save", exc)
            QMessageBox.warning(self, T("数据管理"), Tf("最终保存失败，请保留数据目录并查看日志：\n{}", exc))
        if hasattr(self.cfg, "companions"):
            self.cfg.companions.stop()
