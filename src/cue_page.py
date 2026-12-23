# -*- coding: utf-8 -*-
"""码表**管理页**（演出端第 4 个页签）+ 只读详情窗 + 「选一张表」选择器。

════════════════════════════════════════════════════════════════════════
为什么单独一个模块
════════════════════════════════════════════════════════════════════════
用户原话（2026-10）：
  「在演出台、素材库、曲库、曲风旁边有一个单独的码表管理选项。可以查看文件、删除、
    添加等等这些管理码表。然后在图层的新建里面有一个码表图层，可以选择码表。」

⇒ 第 4 个页签 = **列表式管理**（添加 / 删除 / 定位 / 刷新 + 双击详情 + 右键绑图层）。

三条硬约束（别改回去）
--------------------
1. **编排不在这里**：本页只做「文件级管理 + 绑到图层」，**不做时间轴编排**
   （编排在 Easy Reality Cue）。历史上把编排形态搬进主程序出现过"码表把主程序拖垮"。
2. **删除 = 从列表移除，不删磁盘文件**（用户要求「删除这些管理码表」= 移出清单）。
   真要删文件请用「定位文件」自己去资源管理器删 —— 这里绝不替用户删包。
3. **导入/绑定的唯一实现**在 `cue_ui.load_and_bind()`：本页与图层头下拉都调它，
   不在本模块再写一套（两套迟早分叉）。

数据来源
--------
列表**不自己扫盘**，一律读 `engine.cue_index()`（`cfg["cue"]["sheets"]`，只存摘要）。
「片段总数」摘要里没有（不在本模块另写一套扫描逻辑）⇒ 用公开 API
`cuesheet.load()` 读一次后按 `(mtime, size)` 缓存在本模块，**只在包变了才重读**。
素材缩略图同样来自 `cuesheet.load()` 填好的 `sheet.thumbs`（包内 `thumbs/<clip_id>.png`，
由 `cuesheet.extract_thumbs()` 幂等解到 `<包>.thumbs/`）—— 本模块只负责显示。
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QMenu, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QSplitter,
                               QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import cue_fp_pack
import cuesheet
from i18n import T, Tf
from panels import I18nDialog, I18nWidget

#: abspath → ((mtime, size), 片段总数)；包变了（mtime/size 不同）才重读
_FRAG_CACHE: dict[str, tuple] = {}

CUE_PAGE_INDEX = 3          # 第 4 个页签（0=演出台 1=素材库 2=曲库·曲风 3=码表）

# 导入码表后「本机已有同一首」弹窗的**详细说明**。
# ★ 提成模块级常量：它是 i18n 的 key，中文原文必须与 `i18n_map.ZH2EN` **逐字一致**
#   （内联多行字符串很容易改文案时忘了同步）。测试 `_test_cue_same_song.py` 直接查它。
SAME_SONG_DETAIL = (
    "判定方式：按音频指纹内容比对（不依赖文件名或封装格式）。\n"
    "同一首歌换专辑、换容器或重新压制后，仍可通过指纹内容大面积重合自动认出。\n"
    "\n"
    "这些歌不会在曲库里重复出现：本机那一条会标上「码表：表名」并用颜色区分\n"
    "（青绿 = 这张表正在演出中，灰 = 未装载）。\n"
    "演出时画面用码表的编排；BPM / 段落仍用本机的分析结果。"
)


# ==========================================================================
# 小工具
# ==========================================================================
def fmt_size(n):
    """文件大小 → 自动单位（B / KB / MB / GB）。非法值返回 "—"。"""
    try:
        v = float(n)
    except Exception:                                            # noqa: BLE001
        return "—"
    if v < 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024.0 or unit == "TB":
            if unit == "B":
                return "%d B" % int(v)
            return "%.1f %s" % (v, unit)
        v /= 1024.0
    return "—"


def fmt_mtime(ts):
    """mtime → "YYYY-MM-DD HH:MM"；非法值返回 "—"。"""
    try:
        t = float(ts)
    except Exception:                                            # noqa: BLE001
        return "—"
    if t <= 0:
        return "—"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
    except Exception:                                            # noqa: BLE001
        return "—"


def _stat_key(path):
    """`(mtime, size)`；取不到返回 None（文件不存在/无权限）。"""
    try:
        st = os.stat(str(path))
        return (float(st.st_mtime), int(st.st_size))
    except OSError:
        return None


def sheet_frag_count(path):
    """这张码表一共有多少个片段（全曲所有层的 items 合计）。

    返回：
      · `>= 0` = 真实片段数（`0` 是合法的"空表"）
      · `-1`   = **读不了**（包损坏 / 被删 / 没权限）⇒ 界面显示 "—"，**绝不抛异常**

    ⚠ 只读**一次**并缓存：键是 `(mtime, size)`，包没变就直接返回缓存值。
      码表可能有上千片段，全量 `cuesheet.load()` 几十~几百 ms ⇒ 绝不每次刷新都读。
    ⚠ **防御**：`load()` 抛异常时把这个包记成 `-1`（不冒充 0）——
      否则一行坏包会让用户以为"这张表没有片段"，或者把整个列表带崩。
    """
    p = os.path.abspath(str(path or ""))
    key = _stat_key(p)
    if key is None:
        return -1
    hit = _FRAG_CACHE.get(p)
    if hit is not None and hit[0] == key:
        return int(hit[1])
    try:
        sheet, _info = cuesheet.load(p, resolve_embedded=False)
        n = 0
        for t in (getattr(sheet, "tracks", None) or []):
            for ly in (getattr(t, "layers", None) or []):
                n += len(getattr(ly, "items", None) or [])
    except Exception:                                            # noqa: BLE001
        n = -1                      # 读不了 ⇒ 记成"未知"，不冒充 0
    _FRAG_CACHE[p] = (key, n)
    return n


def bound_layer_names(owner, entry):
    """哪些图层绑着这张码表（返回图层名列表）。"""
    out = []
    engine = getattr(owner, "engine", None)
    lays = list(getattr(engine, "layers", None) or []) if engine is not None else []
    p = os.path.abspath(str((entry or {}).get("path") or ""))
    base = os.path.basename(p)
    title = str((entry or {}).get("title") or "")
    for ly in lays:
        if not getattr(ly, "is_cuesheet", False):
            continue
        cid = str(getattr(ly, "cuesheet_id", "") or "")
        if cid and (cid == base or cid == title or cid == p):
            out.append(str(getattr(ly, "name", "?") or "?"))
    return out


def bound_layer_names_all(owner):
    """所有码表图层的名字（状态行用）。"""
    out = []
    engine = getattr(owner, "engine", None)
    for ly in list(getattr(engine, "layers", None) or []):
        if getattr(ly, "is_cuesheet", False):
            out.append(str(getattr(ly, "name", "?") or "?"))
    return out


def sheet_entries(owner):
    """取索引里的全部码表摘要（**不扫盘**）。引擎/索引不可用时返回 []。"""
    engine = getattr(owner, "engine", None)
    idx = None
    try:
        fn = getattr(engine, "cue_index", None)
        if callable(fn):
            idx = fn()
    except Exception:                                            # noqa: BLE001
        idx = None
    entries = list(getattr(idx, "entries", None) or [])
    # 只保留带路径的（索引本身就有过滤，这里再兜一层防脏配置）
    return [e for e in entries if isinstance(e, dict) and e.get("path")]


def sheet_label(entry):
    """列表 / 下拉 / 对话框标题里显示的码表名：**文件名优先** → 包内标题 → 路径。

    ★★ 2026-10-30（用户：「为什么 曲库和图层的码表名字不一样 检查一下 ercue」）：
      实测 `测试151.ercue` 的**文件名**是 `测试151.ercue`，而包内 `cuesheet.json`
      的 `title` 是 **`测试11`**（与文件名不符，像导出时手滑）。
      曲库那边一直用 `os.path.basename()`（`cue_index.covered_paths` /
      `library_rows` 的 `sheet_name`），而这里原来**优先用 `title`**
      ⇒ 同一个包在「码表页 / 图层下拉」叫「测试11」、在「曲库来源列」叫
      「测试151.ercue」，用户根本对不上。

      统一口径 = **文件名**，理由：
        · 用户是在文件系统里管理码表的，按文件名找最快；
        · 曲库的来源列 / 来源筛选 / 图例**已经全用文件名**（改一处比改五处稳）；
        · `title` 是包内元数据，可能是导出工具写残的（本例就是）。
      `title` 并没丢：`sheet_tooltip()` 把它（以及路径、曲目数）带进 tooltip。
    """
    e = entry or {}
    b = os.path.basename(str(e.get("path") or "")).strip()
    if b:
        return b
    return str(e.get("title") or "").strip() or str(e.get("path") or "?")


def sheet_tooltip(entry):
    """码表项的 tooltip：**包内标题**（可能和文件名不同）+ 曲目数 + 完整路径。

    ★ 存在的意义就是"名字统一之后，原本的信息别丢"：文件名与 `title` 不一致时
      （实测 `测试151.ercue` 的 title 是 `测试11`），用户能在这里看到。
    """
    e = entry or {}
    p = str(e.get("path") or "")
    t = str(e.get("title") or "").strip()
    n = 0
    try:
        n = int(e.get("n_tracks", 0) or 0)
    except (TypeError, ValueError):
        n = 0
    lines = [Tf("文件：{}", os.path.basename(p) or p)]
    if t and t != os.path.basename(p):
        lines.append(Tf("包内标题：{}", t))
    if n:
        lines.append(Tf("曲目：{} 首", n))
    if p:
        lines.append(p)
    return "\n".join(lines)


# ==========================================================================
# 素材缩略图带（详情页用；零解码，只读已落盘的小 PNG）
# ==========================================================================
class SheetThumbStrip(QWidget):
    """一条横向的素材缩略图带：**当前码表用到的**每个素材一格（等比缩放，不拉伸）。

    数据来自 `cuesheet.load()` 解出的 `sheet.thumbs = {clip_id: png 绝对路径}`
    （包内 `thumbs/<clip_id>.png`，长边 ≤256 的小图）。

    三条硬约束（别改回去）
    --------------------
    1. **没有图就画占位**（灰底 +「无图」），不能留空洞 —— 老包整包都没有 `thumbs/`，
       连占位都没有就变成"一条空白"，用户会以为界面坏了。
    2. **主线程只读小 PNG**（`QPixmap(路径)`，毫秒级）。**绝不为了显示去解码视频**：
       那会抢 GPU 解码器、卡住演出台。
    3. **换表/删表/刷新必须先 `clear()`**（`set_sheet()` 内部已先清）：本项目反复出过
       "上一张表的图还挂在上面"的残留 bug。
    """

    THUMB_W = 96            # 目标显示尺寸（等比缩放到这个框里，不拉伸）
    THUMB_H = 54

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cells: list[QLabel] = []        # 每格一个 QLabel（有图 = pixmap，无图 = 文字占位）
        self.clip_ids: list[str] = []        # 与 `cells` 一一对应
        self._placeholder: list[bool] = []   # 与 `cells` 一一对应：True = 占位格
        #: 当前码表用到的素材总数 / 其中有缩略图的数量（给外部断言与状态行用）
        self.n_total = 0
        self.n_with_thumb = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._host = QWidget(self)
        self._row = QHBoxLayout(self._host)
        self._row.setContentsMargins(2, 2, 2, 2)
        self._row.setSpacing(6)
        self._row.addStretch(1)             # 格子插在 stretch 左边 ⇒ 左对齐、不铺满

        self._scroll = QScrollArea(self)
        self._scroll.setWidget(self._host)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 只占一条的高度（横向滚动条 16 + 上下留白），不跟曲目表抢空间
        self._scroll.setFixedHeight(self.THUMB_H + 20)
        self._scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        outer.addWidget(self._scroll)

    # ---------------- 查询 ----------------
    def count(self):
        """当前格子数（= 用到的素材数，含占位）。"""
        return len(self.cells)

    def placeholder_count(self):
        """占位格数量（= 没有缩略图的素材数）。"""
        return sum(1 for x in self._placeholder if x)

    def pixmaps(self):
        """各格的 `QPixmap`（占位格是空 QPixmap）；给自检断言"确实画出了图"。"""
        out = []
        for lb in self.cells:
            try:
                pm = lb.pixmap()
            except Exception:                                    # noqa: BLE001
                pm = None
            out.append(pm if pm is not None else QPixmap())
        return out

    # ---------------- 构建 ----------------
    def clear(self):
        """清掉全部旧图控件（换表 / 删表 / 刷新前必调）。"""
        for lb in self.cells:
            try:
                self._row.removeWidget(lb)
                lb.setParent(None)
                lb.deleteLater()
            except Exception:                                    # noqa: BLE001
                pass
        self.cells = []
        self.clip_ids = []
        self._placeholder = []
        self.n_total = 0
        self.n_with_thumb = 0

    def set_sheet(self, sheet):
        """按码表重建整条带（`sheet=None` ⇒ 只剩空带）。返回格子数。"""
        self.clear()
        if sheet is None:
            return 0
        used = set()
        try:
            used = set(sheet.all_used_clip_ids() or set())
        except Exception:                                        # noqa: BLE001
            used = set()
        for cid in self._ordered_clip_ids(sheet, used):
            self._add_cell(sheet, cid)
        self.n_total = len(self.cells)
        self.n_with_thumb = self.n_total - self.placeholder_count()
        return self.n_total

    @staticmethod
    def _ordered_clip_ids(sheet, used):
        """用到的 clip_id 排序：先按素材清单顺序（用户视角最自然），再补漏网的。"""
        order = []
        for m in (getattr(sheet, "media", None) or []):
            cid = str(getattr(m, "clip_id", "") or "")
            if cid and cid in used and cid not in order:
                order.append(cid)
        for cid in sorted(c for c in used if c not in order):
            order.append(cid)
        return order

    def _add_cell(self, sheet, clip_id):
        """加一格：有缩略图 ⇒ 等比缩放后的图；没有 ⇒ 灰底「无图」占位。"""
        name, path = self._clip_name_and_thumb(sheet, clip_id)
        lb = QLabel(self._host)
        lb.setFixedSize(self.THUMB_W, self.THUMB_H)
        lb.setAlignment(Qt.AlignCenter)
        lb.setScaledContents(False)          # ★ 关键：不拉伸，等比缩放（否则图会变形）
        pm = self._load_pixmap(path)
        if pm.isNull():
            lb.setText(T("无图"))
            lb.setStyleSheet("background:%s;color:%s;border:1px solid %s;"
                             "font-size:11px;"
                             % (_v("bg", "#1e1e1e"), _muted_color(),
                                _v("border", "#3a3a3a")))
            lb.setToolTip(Tf("素材：{} ｜ 片段 ID：{}\n没有缩略图（老码表包可能不带 thumbs/）",
                             name or clip_id, clip_id))
            self._placeholder.append(True)
        else:
            lb.setPixmap(pm.scaled(self.THUMB_W, self.THUMB_H,
                                   Qt.KeepAspectRatio, Qt.SmoothTransformation))
            lb.setStyleSheet("background:%s;border:1px solid %s;"
                             % (_v("panel", "#252525"), _v("border", "#3a3a3a")))
            lb.setToolTip(Tf("素材：{} ｜ 片段 ID：{}", name or clip_id, clip_id))
            self._placeholder.append(False)
        self.cells.append(lb)
        self.clip_ids.append(clip_id)
        self._row.insertWidget(len(self.cells) - 1, lb)   # 插在 stretch 之前

    @staticmethod
    def _clip_name_and_thumb(sheet, clip_id):
        """取 `(素材名, 缩略图路径)`；任何一步取不到都给安全默认值（"" / ""）。"""
        name, path = "", ""
        try:
            fn = getattr(sheet, "thumb_path", None)
            if callable(fn):
                path = str(fn(clip_id) or "")
        except Exception:                                        # noqa: BLE001
            path = ""
        try:
            fn = getattr(sheet, "media_by_id", None)
            m = fn(clip_id) if callable(fn) else None
            name = str(getattr(m, "name", "") or "") if m is not None else ""
        except Exception:                                        # noqa: BLE001
            name = ""
        return name, path

    @staticmethod
    def _load_pixmap(path):
        """读**已落盘的小 PNG**（毫秒级）。文件不在 / 不是图 / 损坏 ⇒ 空 QPixmap。

        ⚠ 只走 `QPixmap(路径)`（磁盘解码），**不碰视频解码器**。
        """
        p = str(path or "")
        if not p or not os.path.isfile(p):
            return QPixmap()
        try:
            pm = QPixmap(p)
        except Exception:                                        # noqa: BLE001
            return QPixmap()
        return pm if pm is not None else QPixmap()


# ==========================================================================
# 「选一张表」——新建码表图层 / 右键绑到图层 共用
# ==========================================================================
def pick_sheet(owner, parent=None, prompt=""):
    """让用户从索引里选一张码表；取消 / 列表为空 ⇒ None。

    ⚠ 列表为空时必须给出**下一步怎么走**（用户提示「码表为空」最容易卡住）：
      指向第 4 个页签的「添加…」按钮，而不是只说"没有码表"。
    """
    entries = sheet_entries(owner)
    if not entries:
        QMessageBox.information(
            parent or (owner if isinstance(owner, QWidget) else None),
            T("码表"),
            T('尚无码表。请在「码表」页导入 .ercue 包。'))
        return None
    dlg = QDialog(parent or (owner if isinstance(owner, QWidget) else None))
    dlg.setWindowTitle(T("选择码表"))
    dlg.setMinimumWidth(420)
    lay = QVBoxLayout(dlg)
    lay.addWidget(QLabel(prompt or T("选择这张图层要应用的码表：")))
    cmb = QComboBox(dlg)
    for e in entries:
        cmb.addItem("%s ｜ %s ｜ %s"
                    % (sheet_label(e),
                       Tf("{} 首", int(e.get("n_tracks", 0) or 0)),
                       os.path.basename(str(e.get("path") or ""))), e)
    lay.addWidget(cmb)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
    bb.button(QDialogButtonBox.Ok).setText(T("确定"))
    bb.button(QDialogButtonBox.Cancel).setText(T("取消"))
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    if dlg.exec() != QDialog.Accepted:
        return None
    return cmb.currentData()


# ==========================================================================
# 只读详情窗
# ==========================================================================
class CueDetailPanel(I18nWidget):
    """码表详情（**只读**，**内嵌在码表页右侧**）：表名 / 画布 / 曲目 / 素材清单。

    ⚠ 2026-10-19 用户要求：不再弹独立窗口，直接放主页右侧（左列表 / 右详情）。
    ⚠ **不做编排编辑**（red line）：这里只"看"，改编排请用 Easy Reality Cue 打开再导出。
    """

    def __init__(self, owner, entry, parent=None):
        super().__init__(parent or (owner if isinstance(owner, QWidget) else None))
        self.owner = owner
        self.entry = dict(entry or {})
        self.path = os.path.abspath(str(self.entry.get("path") or ""))
        self.sheet = None
        self.err = ""
        self.setMinimumWidth(360)
        self._build()
        self.show_entry(entry)

    # ---------------- 构建 ----------------
    def _build(self):
        self.setWindowTitle(Tf("码表详情 — {}", sheet_label(self.entry)))
        self.setProperty("_i18nDynamic", True)     # 标题含表名（用户数据）
        root = QVBoxLayout(self)

        self.lbl_head = QLabel("")
        self.lbl_head.setWordWrap(True)
        self.lbl_head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.lbl_head)

        self.lbl_err = QLabel("")
        self.lbl_err.setWordWrap(True)
        self.lbl_err.setStyleSheet("color:#b05a5a;")
        root.addWidget(self.lbl_err)

        # ---- 素材缩略图（包内 `thumbs/<clip_id>.png`；老包没有 ⇒ 全占位，不报错）----
        self.lbl_thumbs = QLabel(T("素材缩略图"))
        root.addWidget(self.lbl_thumbs)
        self.thumb_strip = SheetThumbStrip(self)
        root.addWidget(self.thumb_strip)

        root.addWidget(QLabel(T("曲目（含 BPM 与每层片段数）")))
        self.tbl_tracks = QTableWidget(0, 6, self)
        self.tbl_tracks.setHorizontalHeaderLabels(
            [T("曲目"), T("艺术家"), T("BPM"), T("时长"), T("层 / 片段"), T("每层片段数")])
        self.tbl_tracks.verticalHeader().setVisible(False)
        self.tbl_tracks.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_tracks.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_tracks.setAlternatingRowColors(True)
        hh = self.tbl_tracks.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        # ⚠ 关掉"拉伸最后一列"：它和下面的 resizeColumnsToContents 叠加会把末列拉成一大片空白，
        #   看上去像"少了一列"。列宽一律按内容算。
        hh.setStretchLastSection(False)
        root.addWidget(self.tbl_tracks, 1)

        root.addWidget(QLabel(T("内嵌素材清单")))
        self.tbl_media = QTableWidget(0, 4, self)
        self.tbl_media.setHorizontalHeaderLabels(
            [T("文件名"), T("片段 ID"), T("时长"), T("透明 / 内嵌")])
        self.tbl_media.verticalHeader().setVisible(False)
        self.tbl_media.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_media.setAlternatingRowColors(True)
        self.tbl_media.horizontalHeader().setStretchLastSection(False)
        root.addWidget(self.tbl_media, 1)


    def show_entry(self, entry):
        """切换到这个码表（内嵌面板用；同一面板反复复用）。"""
        self.entry = dict(entry or {})
        _raw = str(self.entry.get("path") or "").strip()
        self.path = os.path.abspath(_raw) if _raw else ""
        self.sheet = None
        self.err = ""
        self.missing = []
        if not self.path:
            # 未选中：给一句引导，不做"文件不存在"的报错（内嵌面板常态）
            try:
                self.lbl_head.setText(T("在左侧选择一个码表查看详情"))
                self.lbl_err.setText("")
                self.tbl_tracks.setRowCount(0)
                self.tbl_media.setRowCount(0)
                self.thumb_strip.clear()
            except Exception:                                    # noqa: BLE001
                pass
            return
        try:
            self._load()
        except Exception as e:                                   # noqa: BLE001
            self.err = str(e)

    # ---------------- 填充 ----------------
    def reload(self, path=None, entry=None):
        """换一张表重读（换表 / 刷新用）：**先清旧图与旧表**，再整条重建。

        返回新表的缩略图格子数。`path` 为空 ⇒ 重读当前路径（相当于"刷新这张表"）。
        ⚠ 必须显式清：`tbl_tracks` / `tbl_media` 的 `setRowCount(0)` 与
          `thumb_strip.clear()` 缺一不可，否则会残留上一张表的行与图。
        """
        if path:
            self.path = os.path.abspath(str(path))
        if entry is not None:
            self.entry = dict(entry or {})
            self.setWindowTitle(Tf("码表详情 — {}", sheet_label(self.entry)))
            self.setProperty("_i18nDynamic", True)
        self.sheet = None
        self.err = ""
        self.lbl_err.setText("")
        self.lbl_head.setText("")
        try:
            self.tbl_tracks.setRowCount(0)
            self.tbl_media.setRowCount(0)
        except Exception:                                        # noqa: BLE001
            pass
        self.thumb_strip.clear()
        self.lbl_thumbs.setText(T("素材缩略图"))
        self._load()
        return self.thumb_strip.count()

    def _load(self):
        """全量读一次包（详情页允许慢一点：用户主动双击才会有这一步）。"""
        # ★ 先清：任何一条失败分支都不许把上一张表的缩略图留在界面上
        self.sheet = None
        self.thumb_strip.clear()
        self.lbl_thumbs.setText(T("素材缩略图"))
        if not os.path.isfile(self.path):
            self.err = Tf("文件不存在：{}", self.path)
            self._fill_head(0, 0)
            return
        try:
            self.sheet, _info = cuesheet.load(self.path, resolve_embedded=False)
        except Exception as e:                                   # noqa: BLE001
            self.err = Tf("读取失败：{}", "%s: %s" % (type(e).__name__, e))
            self._fill_head(0, 0)
            return
        warns = []
        try:
            from version import APP_VERSION_NUM
            w, _miss = cuesheet.capability_report(self.sheet,
                                                 app_version=str(APP_VERSION_NUM))
            warns = list(w or [])
        except Exception:                                        # noqa: BLE001
            warns = []
        self.err = "\n".join(warns)
        self._fill_head(int(getattr(self.sheet, "res_w", 0) or 0),
                        int(getattr(self.sheet, "res_h", 0) or 0))
        self._fill_thumbs()
        self._fill_tracks()
        self._fill_media()

    def _fill_thumbs(self):
        """按 `sheet.thumbs` 重画缩略图带（`set_sheet` 内部已先 `clear()`）。"""
        try:
            n = self.thumb_strip.set_sheet(self.sheet)
        except Exception:                                        # noqa: BLE001
            self.thumb_strip.clear()
            n = 0
        if n <= 0:
            self.lbl_thumbs.setText(T("素材缩略图（这张表没有用到素材）"))
            return
        n_with = int(getattr(self.thumb_strip, "n_with_thumb", 0) or 0)
        self.lbl_thumbs.setText(Tf("素材缩略图（{} 个素材 ｜ {} 张有图）", n, n_with))

    def _fill_head(self, res_w, res_h):
        e = self.entry
        n_frag = sum(len(getattr(ly, "items", None) or [])
                     for t in (getattr(self.sheet, "tracks", None) or [])
                     for ly in (getattr(t, "layers", None) or []))
        lines = [
            Tf("表名：{}", sheet_label(e)),
            Tf("画布：{} × {}", res_w or "—", res_h or "—"),
            Tf("曲目：{} 首 ｜ 片段：{} 个 ｜ 素材：{} 个",
               int(e.get("n_tracks", 0) or 0), n_frag,
               len(getattr(self.sheet, "media", None) or []) if self.sheet else 0),
            Tf("文件：{}", self.path),
            Tf("大小：{} ｜ 修改时间：{}",
               fmt_size(e.get("size")), fmt_mtime(e.get("mtime"))),
            Tf("格式版本：{} ｜ 要求主机版本：{}",
               int(e.get("format_version", 0) or 0),
               str(e.get("min_app_version") or T("无"))),
        ]
        self.lbl_head.setText("\n".join(lines))
        self.lbl_err.setText(self.err)

    def _fill_tracks(self):
        tracks = list(getattr(self.sheet, "tracks", None) or []) if self.sheet else []
        self.tbl_tracks.setRowCount(len(tracks))
        for r, t in enumerate(tracks):
            idn = getattr(t, "identity", None)
            bpm = float(getattr(idn, "bpm", 0.0) or 0.0) if idn is not None else 0.0
            dur = float(getattr(idn, "duration_sec", 0.0) or 0.0) if idn is not None else 0.0
            lays = list(getattr(t, "layers", None) or [])
            per = ["%s:%d" % (str(getattr(ly, "name", "") or ("层%d" % (k + 1))),
                              len(getattr(ly, "items", None) or []))
                   for k, ly in enumerate(lays)]
            total = sum(len(getattr(ly, "items", None) or []) for ly in lays)
            cells = [
                str(getattr(idn, "title", "") or T("(无标题)")) if idn else T("(无标题)"),
                str(getattr(idn, "artist", "") or "") if idn else "",
                ("%g" % bpm) if bpm > 0 else T("无（退化 1 拍=1 秒）"),
                ("%d:%02d" % (int(dur) // 60, int(dur) % 60)) if dur > 0 else "—",
                Tf("{} 层 / {} 片段", len(lays), total),
                "、".join(per) or "—",
            ]
            for c, txt in enumerate(cells):
                it = QTableWidgetItem(txt)
                if c == 2 and bpm <= 0:
                    it.setToolTip(T("这张码表的曲目没填 BPM：按「1 拍 = 1 秒」换算（两端一致，位置不会因此错位）。想按小节查看或对齐时再补 BPM。"))
                self.tbl_tracks.setItem(r, c, it)
        _fit_columns(self.tbl_tracks)
        self.tbl_tracks.horizontalHeader().setStretchLastSection(True)

    def _fill_media(self):
        media = list(getattr(self.sheet, "media", None) or []) if self.sheet else []
        self.tbl_media.setRowCount(len(media))
        for r, m in enumerate(media):
            dur = float(getattr(m, "duration_sec", 0.0) or 0.0)
            flags = []
            if getattr(m, "has_alpha", False):
                flags.append(T("透明"))
            if getattr(m, "embedded", False):
                flags.append(T("内嵌"))
            cells = [
                str(getattr(m, "name", "") or "?"),
                str(getattr(m, "clip_id", "") or "")[:16],
                ("%.2f s" % dur) if dur > 0 else "—",
                " / ".join(flags) or "—",
            ]
            for c, txt in enumerate(cells):
                self.tbl_media.setItem(r, c, QTableWidgetItem(txt))
        _fit_columns(self.tbl_media)
        self.tbl_media.horizontalHeader().setStretchLastSection(True)


# ==========================================================================
# 管理页（第 4 个页签）
# ==========================================================================
class CueSheetPanel(QWidget):
    """码表管理页：列表 + 添加/删除/定位/刷新 + 双击详情 + 右键绑图层。

    `owner` 是主窗（需要 `.cfg` 与 `.engine`）。
    """

    COLS = ("表名", "覆盖曲目", "片段", "大小", "修改时间", "已绑图层")

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.cfg = getattr(owner, "cfg", None)
        self.engine = getattr(owner, "engine", None)
        self._frag_busy = False
        self._build()
        # ★ 码表指纹灌库是**后台线程**（一张表 5 万条 INSERT ≈ 0.3~0.6s，放 GUI 线程会卡住
        #   演出台）；这里只起一个 250ms 的轮询把结果写进状态行。用轮询而不是 Qt 信号，
        #   是为了让 `cue_fp_pack` 保持**零 Qt**（可无头单测）。
        self._fp_timer = QTimer(self)
        self._fp_timer.setInterval(250)
        self._fp_timer.timeout.connect(self._fp_poll)
        self.refresh()

    # ---------------- UI ----------------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        head = QHBoxLayout()
        self.lbl_title = QLabel(T("码表"))
        self.lbl_title.setStyleSheet("font-weight:600;font-size:18px;color:"
                                     + _text_color() + ";")
        head.addWidget(self.lbl_title)
        head.addStretch(1)
        self.btn_add = QPushButton(T("导入码表包"), self)
        self.btn_add.setMinimumHeight(28)
        self.btn_add.setToolTip(T("导入 .ercue 码表包（可多选）"))
        self.btn_add.clicked.connect(self.on_add)
        head.addWidget(self.btn_add)
        self.btn_del = QPushButton(T("删除"), self)
        self.btn_del.setMinimumHeight(28)
        self.btn_del.setToolTip(T("从列表移除，清理解压临时文件（保留 .ercue）"))
        self.btn_del.clicked.connect(self.on_remove)
        head.addWidget(self.btn_del)
        self.btn_locate = QPushButton(T("定位文件"), self)
        self.btn_locate.setMinimumHeight(28)
        self.btn_locate.setToolTip(T('在资源管理器中定位 .ercue 文件'))
        self.btn_locate.clicked.connect(self.on_locate)
        head.addWidget(self.btn_locate)
        self.btn_refresh = QPushButton(T("刷新"), self)
        self.btn_refresh.setMinimumHeight(28)
        self.btn_refresh.setToolTip(T('刷新码表包信息'))
        self.btn_refresh.clicked.connect(self.on_refresh)
        head.addWidget(self.btn_refresh)
        # ★ 这里保留通往「码表（演出端）」轻量对话框的入口：
        #   手动起拍（临时位置源）/ 最近文件 / 定位档位 都在那个对话框里，
        #   删掉入口就等于把 Step5/6 的手动起拍弄丢了（用户报过要用）。
        self.btn_ops = QPushButton(T("更多操作…"), self)
        self.btn_ops.setMinimumHeight(28)
        self.btn_ops.setToolTip(T('最近文件、绑定曲目、手动起拍与定位设置'))
        self.btn_ops.clicked.connect(self.on_open_dialog)
        head.addWidget(self.btn_ops)
        root.addLayout(head)

        self.lbl_desc = QLabel(T(
            '管理已导入的 Cue 包。编辑请使用 Easy Reality Cue。'))
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet("color:" + _muted_color() + ";")
        root.addWidget(self.lbl_desc)

        self.tbl = QTableWidget(0, len(self.COLS), self)
        self.tbl.setHorizontalHeaderLabels([T(c) for c in self.COLS])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSortingEnabled(False)
        self.tbl.doubleClicked.connect(lambda _i: self.on_detail())
        self.tbl.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl.customContextMenuRequested.connect(self._on_context_menu)
        hh = self.tbl.horizontalHeader()
        # ⚠ 最小列宽 88：`ResizeToContents` 在表头文字（「覆盖曲目」「修改时间」）比数据宽时
        #   会把列压到只剩一个字 —— 显式给下限，表名那列再吃剩余宽度。
        hh.setMinimumSectionSize(72)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, len(self.COLS)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        # ★ 2026-10-19 用户要求：**左列表 / 右详情**，不再弹独立窗口。
        self.split = QSplitter(Qt.Horizontal, self)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.tbl)
        self._detail = CueDetailPanel(self.owner, {}, self.split)
        self._detail.setMinimumWidth(420)
        self.split.addWidget(self._detail)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 5)
        self.split.setSizes([460, 760])
        root.addWidget(self.split, 1)
        self.tbl.itemSelectionChanged.connect(self._on_sel_changed)

        # 无码表时的左侧空态提示（可点项目链接）
        self.lbl_empty = QLabel(self.tbl.viewport())
        self.lbl_empty.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction)
        self.lbl_empty.setOpenExternalLinks(True)
        self.lbl_empty.setStyleSheet(
            "color:#9a9a9a;font-size:13px;background:transparent;")
        self.lbl_empty.setText(T("尚无码表。导入 .ercue 包，或使用 "
                                 "<a href='https://github.com/mapotofu25/EasyRealityAutoVJ/releases'>Easy Reality Cue</a> 制作。"))
        self.lbl_empty.hide()

        self.lbl_stat = QLabel("")
        self.lbl_stat.setStyleSheet("color:" + _muted_color() + ";font-size:11px;")
        root.addWidget(self.lbl_stat)

    def _show_empty(self, on):
        try:
            self.lbl_empty.setGeometry(self.tbl.viewport().rect())
            self.lbl_empty.setVisible(bool(on))
            if on:
                self.lbl_empty.raise_()
        except Exception:                                        # noqa: BLE001
            pass

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        try:
            self.lbl_empty.setGeometry(self.tbl.viewport().rect())
            if not self.lbl_empty.isHidden():
                self.lbl_empty.raise_()
        except Exception:                                        # noqa: BLE001
            pass

    # ---------------- 数据 ----------------
    def refresh(self):
        """重建表格（读索引，不扫盘）。

        ⚠ 「片段」列**不在构造时算**：它要全量 `cuesheet.load()`，启动路径绝不能碰
          （一张 169MB 的包能卡住好几秒）。这里只填**已缓存**的值，其余显示 "—"；
          真正的计算由 `ensure_frag_counts()` 在页面**首次可见**时异步补上。
        """
        entries = sheet_entries(self.owner)
        self.tbl.setRowCount(len(entries))
        missing = 0
        for r, e in enumerate(entries):
            path = os.path.abspath(str(e.get("path") or ""))
            alive = os.path.isfile(path)
            if not alive:
                missing += 1
            name = sheet_label(e)
            if not alive:
                name = Tf("{}（文件已丢失）", name)
            n_tr = int(e.get("n_tracks", 0) or 0)
            cells = [
                name,
                Tf("{} 首", n_tr) if n_tr else "—",
                self._frag_text(path, alive),
                fmt_size(e.get("size")) if alive else "—",
                fmt_mtime(e.get("mtime")) if alive else "—",
                "、".join(bound_layer_names(self.owner, e)) or "",
            ]
            for c, txt in enumerate(cells):
                it = QTableWidgetItem(txt)
                it.setData(Qt.UserRole, path)     # 每格都带路径 ⇒ 右键/双击随时能取
                if c == 0:
                    it.setToolTip(path)
                self.tbl.setItem(r, c, it)
        self._sync_stat(len(entries), missing)
        self._show_empty(not entries)
        if not entries:
            try:
                self._detail.show_entry({})
            except Exception:                                  # noqa: BLE001
                pass
        elif self.tbl.rowCount() and self.tbl.currentRow() < 0:
            self.tbl.selectRow(0)

    @staticmethod
    def _frag_text(path, alive):
        """「片段」列文本：只读缓存，未算过 / 读不了都是 "—"（见 refresh 的说明）。"""
        if not alive:
            return "—"
        key = _stat_key(path)
        hit = _FRAG_CACHE.get(path)
        if hit is not None and key is not None and hit[0] == key:
            n = int(hit[1])
            return str(n) if n >= 0 else "—"     # -1 = 包读不了 ⇒ 未知
        return "—"

    def ensure_frag_counts(self):
        """页面可见时补齐「片段」列（异步一次，只读没缓存过的包）。"""
        if self._frag_busy:
            return
        self._frag_busy = True
        QTimer.singleShot(0, self._fill_frags)

    def _fill_frags(self):
        """真正去读包算片段数；读完**只刷表格的数字**（不打断用户当前选择）。"""
        changed = False
        try:
            entries = sheet_entries(self.owner)
        except Exception:                                        # noqa: BLE001
            entries = []
        for e in entries:
            p = os.path.abspath(str(e.get("path") or ""))
            if not os.path.isfile(p):
                continue
            key = _stat_key(p)
            hit = _FRAG_CACHE.get(p)
            if hit is not None and key is not None and hit[0] == key:
                continue
            sheet_frag_count(p)
            changed = True
        self._frag_busy = False
        if not changed:
            return
        # 只更新片段列（重排整表会丢选中/滚动位置）
        for r in range(self.tbl.rowCount()):
            it0 = self.tbl.item(r, 0)
            it2 = self.tbl.item(r, 2)
            if it0 is None or it2 is None:
                continue
            path = str(it0.data(Qt.UserRole) or "")
            it2.setText(self._frag_text(os.path.abspath(path), os.path.isfile(path)))

    def _sync_stat(self, n, missing):
        parts = [Tf("共 {} 张码表", n)]
        if missing:
            parts.append(Tf('{} 个包文件缺失，请定位文件或移除后重新导入。',
                            missing))
        lay = bound_layer_names_all(self.owner)
        if lay:
            parts.append(Tf("已绑图层：{}", "、".join(lay)))
        self.lbl_stat.setText(" ｜ ".join(parts))

    def _sel_paths(self):
        """当前选中的码表路径（多行 ⇒ 多条，去重保序）。"""
        out = []
        for r in sorted({i.row() for i in self.tbl.selectedIndexes()}):
            it = self.tbl.item(r, 0)
            if it is None:
                continue
            p = str(it.data(Qt.UserRole) or "")
            if p and p not in out:
                out.append(p)
        return out

    def _entry_for(self, path):
        for e in sheet_entries(self.owner):
            if os.path.abspath(str(e.get("path") or "")) == os.path.abspath(path):
                return e
        return None

    # ---------------- 码表指纹（包内 fp/*.bin → 指纹库） ----------------
    def _fp_start(self, paths, kind="ingest"):
        """把「灌指纹 / 清指纹」丢到**后台线程**，返回成功排队的张数。

        为什么必须后台：一张真实码表 49462 条哈希，`executemany` + 一次 commit 约
        0.3~0.6s，同步跑会把界面冻住（用户会以为程序卡死）。

        ⚠ 失败**不阻断**导入：灌不进去只意味着"这首没有文件时认不出"，码表本身照常用
          （`cue_fp_pack` 里所有异常都被兜住，作业对象只记 `error` 文案）。
        """
        if self.cfg is None:
            return 0                    # 没有配置就没处记 `fp_songs` 映射，灌了也用不上
        n = 0
        for p in (paths or []):
            try:
                if kind == "drop":
                    job = cue_fp_pack.start_drop(self.cfg, self.owner, p)
                else:
                    job = cue_fp_pack.start_ingest(self.cfg, self.owner, p)
            except Exception as e:                               # noqa: BLE001
                print("[码表] 指纹作业启动失败：%s: %s" % (type(e).__name__, e))
                job = None
            if job is not None:
                n += 1
        if n:
            try:
                self._fp_timer.start()
            except Exception:                                    # noqa: BLE001
                pass
            self._flash(T("正在把码表里的指纹写进指纹库…") if kind == "ingest"
                        else T("正在移除码表指纹…"))
        return n

    def _fp_poll(self):
        """轮询后台作业（纯读属性，不阻塞）；结果写状态行，全部结束就停表。"""
        jobs = []
        try:
            jobs = cue_fp_pack.poll_jobs()
        except Exception:                                        # noqa: BLE001
            jobs = []
        if jobs:
            self._flash(" ｜ ".join(self._fp_text(j) for j in jobs))
            # ★★ 2026-10-30（用户：「导入 时给个弹窗提示？」）：导入后告诉用户
            #   "这张码表里哪些歌本机已经有了"（按**指纹内容重合率**判，不是文件名）。
            #   不提示的话，用户会以为码表里的歌和曲库里的歌是两首，不敢删也不敢用。
            for _j in jobs:
                try:
                    self._same_song_popup(_j)
                except Exception as _e:                          # noqa: BLE001
                    print("[码表] 同曲提示弹窗失败：%s: %s" % (type(_e).__name__, _e))
        try:
            left = cue_fp_pack.pending_jobs()
        except Exception:                                        # noqa: BLE001
            left = 0
        if left <= 0:
            try:
                self._fp_timer.stop()
            except Exception:                                    # noqa: BLE001
                pass
            # ★ 2026-10-17：作业结束 ⇒ 刷新 HUD 歌名映射。
            #   刚导入的码表曲目只有 `cfg["cue"]["fp_songs"]` 里有标题，不刷新的话
            #   要重启程序才显示（用户会以为是"认不出来"）。
            try:
                _m = getattr(self.owner, "_merge_cue_song_meta", None)
                if _m is not None:
                    _m()
                    db = getattr(self.owner, "_fp_db", None)
                    if db is not None:
                        db.set_allowed(self.owner._allowed_song_ids())
                    # ★ 2026-10-30：engine.set_song_genres 已删除（曲风整条砍掉），
                    #   HUD 歌名映射走 `_merge_cue_song_meta` 就够了。
            except Exception:                                    # noqa: BLE001
                pass

    def _same_song_popup(self, job):
        """导入码表后：本机曲库**已经有**的曲目，弹窗列出对应关系。

        为什么要有（用户 2026-10-30：「导入 时给个弹窗提示？」）：
          不提示的话，用户看到曲库里既有一条"本机"的、又知道码表里有同一首，
          会以为是两份东西，要么重复导入、要么不敢删。

        判据是**指纹内容重合率**（`cue_fp_pack.match_pack_local`），不是文件名：
          实测同一文件 100%、同曲不同混音 11.5%、无关曲目 8.7~9.1%，阈值 40%。

        ⚠ 只对 `ingest` 作业弹（`drop` 的 result 是 int，没有 `same`）；
          `poll_jobs()` 取走即移除 ⇒ 每张包只会弹一次，不用额外去重。
        """
        if str(getattr(job, "kind", "")) != "ingest":
            return
        r = getattr(job, "result", None)
        if not isinstance(r, dict):
            return
        same = r.get("same") or {}
        if not same:
            return
        trs = [t for t in (r.get("same_tracks") or [])
               if isinstance(t, dict) and t.get("path")]
        if not trs:
            return
        name = os.path.basename(str(getattr(job, "pkg", "") or ""))
        lines = []
        for t in trs:
            lines.append(Tf("　· {}　←　{}（指纹吻合 {:.0f}%）",
                            (t.get("title") or "?")[:28],
                            os.path.basename(str(t.get("path") or ""))[:40],
                            float(t.get("ratio") or 0.0) * 100.0))
        body = "\n".join(lines)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle(T("导入码表"))
        box.setText(Tf("「{}」里有 {} 首歌，本机曲库已经有同一首：", name, len(trs)))
        box.setInformativeText(body)
        box.setDetailedText(T(SAME_SONG_DETAIL))
        box.setStandardButtons(QMessageBox.Ok)
        box.exec()

    @staticmethod
    def _fp_text(job):
        """一个后台作业 → 一句状态行文案（**文案在本模块**，`cue_fp_pack` 保持零 Qt/零 i18n）。"""
        name = os.path.basename(getattr(job, "pkg", "") or "") or str(getattr(job, "pkg", ""))
        err = str(getattr(job, "error", "") or "")
        if err:
            return Tf("码表指纹处理失败：{}", err)
        if str(getattr(job, "kind", "")) == "drop":
            return Tf("已移除码表指纹：{}（{} 条）", name, int(job.result or 0))
        r = job.result if isinstance(job.result, dict) else {}
        if not r:
            return Tf("码表指纹：{} 读不出曲目", name)
        tracks = int(r.get("tracks", 0))
        hashes = int(r.get("hashes", 0))
        # 导入按 fp_id / MD5 去重，同曲提示按内容相似度匹配，两者可能重叠。
        # 只报告已匹配的本机曲目，并扣除确实写入的数量，避免同一首算两次。
        details = [t for t in r.get("same_tracks") or [] if isinstance(t, dict)]
        reused = sum(bool(t.get("path")) for t in details) or len(r.get("same") or {})
        if details and all("n_query" in t for t in details):
            available = sum(bool(t["n_query"]) for t in details)
            reused = min(reused, max(0, available - tracks))
        if tracks or hashes:
            ms = int(float(r.get("ms", 0.0)))
            if reused:
                return Tf("码表指纹：{}（复用本机 {} 首，新增 {} 首 / {} 条，{} ms）",
                          name, reused, tracks, hashes, ms)
            return Tf("码表指纹已入库：{}（{} 首 / {} 条，{} ms）", name, tracks, hashes, ms)
        if reused:
            return Tf("码表指纹：{}（复用本机 {} 首，无需重复导入）", name, reused)
        return Tf("码表指纹：{} 包里没有指纹（老包，跳过）", name)

    # ---------------- 动作 ----------------
    def on_add(self):
        """添加…：多选导入 .ercue ⇒ 只进列表（绑定用右键「绑到图层…」）。"""
        paths, _ = QFileDialog.getOpenFileNames(
            self, T("导入码表"), "", T("码表包 (*.ercue);;所有文件 (*)"))
        if not paths:
            return
        idx = None
        try:
            idx = self.engine.cue_index() if self.engine is not None else None
        except Exception:                                        # noqa: BLE001
            idx = None
        ok, bad = [], []
        for p in paths:
            done = False
            if idx is not None:
                try:
                    done = idx.add(p) is not None
                except Exception:                                # noqa: BLE001
                    done = False
            if done:
                ok.append(p)
            else:
                bad.append(p)
        if idx is not None:
            try:
                idx.save_cfg(self.cfg)
            except Exception:                                    # noqa: BLE001
                pass
        # ★ 把包里的完整指纹哈希序列灌进演出端指纹库（后台线程）——
        #   没有这一步，歌不在本机曲库时永远认不出（只有 16 hex 的 fp_id 摘要没用）。
        self._fp_start(ok, "ingest")
        self.refresh()
        if bad:
            QMessageBox.warning(
                self, T( T("导入码表")),
                "\n".join([Tf("已导入 {} 张码表。", len(ok)),
                           Tf("以下 {} 个文件不是有效的码表包：", len(bad))] + bad))
        elif ok:
            self._flash(Tf("已导入 {} 张码表。右键一行可以「绑到图层…」。", len(ok)))

    @staticmethod
    def _remove_extracted(p):
        """删除码表时清理它解压出来的临时目录；.ercue 原文件不碰。"""
        import shutil
        for d in (str(p) + ".media", str(p) + "." + cuesheet.THUMB_DIR):
            try:
                if os.path.isdir(d):
                    shutil.rmtree(d, ignore_errors=True)
            except Exception:                                  # noqa: BLE001
                pass

    def on_remove(self):
        """删除：从列表移除，清理解压临时文件；原始 .ercue 不删。"""
        paths = self._sel_paths()
        if not paths:
            QMessageBox.information(self, T( T("删除码表")), T("请先选中要移除的码表。"))
            return
        names = [sheet_label(self._entry_for(p) or {"path": p}) for p in paths]
        box = QMessageBox(self)
        box.setWindowTitle(T("删除码表"))
        box.setIcon(QMessageBox.Question)
        box.setText(Tf("从列表移除以下 {} 张码表？", len(paths))
                    + "\n\n" + "\n".join("· " + n for n in names))
        box.setInformativeText(T('将清理已解压的临时文件，不会删除原始 .ercue 文件。'))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.button(QMessageBox.Yes).setText(T("移除"))
        box.button(QMessageBox.No).setText(T("取消"))
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        idx = None
        try:
            idx = self.engine.cue_index() if self.engine is not None else None
        except Exception:                                        # noqa: BLE001
            idx = None
        if idx is None:
            QMessageBox.warning(self, T( T("删除码表")), T("码表索引不可用，无法移除。"))
            return
        for p in paths:
            try:
                idx.remove(p)
            except Exception:                                    # noqa: BLE001
                pass
        try:
            idx.save_cfg(self.cfg)
        except Exception:                                        # noqa: BLE001
            pass
        # 被移除的表如果正绑在图层上 ⇒ 卸下（否则图层会指向一张已不在列表里的表）
        removed = [os.path.basename(p) for p in paths]
        for lay in list(getattr(self.engine, "layers", None) or []):
            if not getattr(lay, "is_cuesheet", False):
                continue
            if str(getattr(lay, "cuesheet_id", "") or "") in removed:
                try:
                    import cue_ui
                    cue_ui.unbind_layer(self.owner, lay)
                except Exception:                                # noqa: BLE001
                    lay.is_cuesheet = False
                    lay.cuesheet_id = ""
        # 清理解压出来的 .media/.thumbs；.ercue 原文件保留
        for p in paths:
            self._remove_extracted(p)
        # ★ 把这张包灌进指纹库的指纹一起撤掉（后台）——
        #   否则放这首"本机没有文件"的歌时识别器会一直返回一个已经不存在的合成 id。
        self._fp_start(paths, "drop")
        self._after_layers_changed()
        self.refresh()
        self._flash(Tf("已移除 {} 张码表；临时解压目录已清理，.ercue 原文件保留。", len(paths)))

    def on_locate(self):
        """定位文件：在资源管理器里选中（文件不在了就打开其所在目录）。"""
        paths = self._sel_paths()
        if not paths:
            QMessageBox.information(self, T( T("定位文件")), T("请先选中一行。"))
            return
        p = paths[0]
        try:
            if os.path.isfile(p):
                import subprocess
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            else:
                d = os.path.dirname(p)
                if os.path.isdir(d):
                    os.startfile(d)      # noqa: S606  Windows 默认程序打开
                else:
                    QMessageBox.warning(self, T( T("定位文件")),
                                        Tf("文件和目录都不存在了：{}", p))
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, T( T("定位文件")), "%s: %s" % (type(e).__name__, e))

    def on_refresh(self):
        """刷新：按 mtime/size 重读变了的包；**逐层**把磁盘上已变化的在用包重装一遍。

        ★ 2026-12-01（需求：码表按图层独立绑定）：引擎每层各装各的表
          （`CueLayerState`），所以这里逐层判断——哪个图层的包被重新导出过就只重装
          那一个图层，别的图层的播放位置与片段序列完全不受影响。
        """
        stale = []
        try:
            fn = getattr(self.engine, "cue_sheet_disk_changed", None)
            for lay in list(getattr(self.engine, "layers", None) or []):
                if not getattr(lay, "is_cuesheet", False):
                    continue
                if not callable(fn):
                    continue
                try:
                    if fn(lay):
                        stale.append(lay)
                except Exception:                                # noqa: BLE001
                    pass
        except Exception:                                        # noqa: BLE001
            stale = []
        try:
            fn = getattr(self.engine, "cue_index_refresh", None)
            if callable(fn):
                fn()
            else:
                idx = self.engine.cue_index(refresh=True)
                idx.save_cfg(self.cfg)
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, T( T("刷新码表")), "%s: %s" % (type(e).__name__, e))
        _FRAG_CACHE.clear()      # 包可能变了 ⇒ 片段数缓存整体失效（条目少，重建很便宜）
        for lay in stale:
            try:
                p = str((self.engine.cue_layer_status(lay) or {}).get("path") or "")
            except Exception:                                    # noqa: BLE001
                p = ""
            if p and os.path.isfile(p):
                self._reload_engine_sheet(p, lay)
        self.refresh()
        # 下拉名 / 素材格 / 黄底高亮在所有屏上按**各层自己的引擎事实**对齐
        self._after_layers_changed()

    def _reload_engine_sheet(self, path, layer=None):
        """把**某个图层**正在用的、磁盘上已变化的包重新装一遍（实现仍走 `cue_ui.load_and_bind`）。

        `layer` 给定 ⇒ 只重装这个图层；`None` ⇒ 按历史行为找配置里绑这张表的图层。
        """
        engine = self.engine
        base = os.path.basename(str(path))
        if layer is None:
            for lay in list(getattr(engine, "layers", None) or []):
                if not getattr(lay, "is_cuesheet", False):
                    continue
                if layer is None:
                    layer = lay
                if str(getattr(lay, "cuesheet_id", "") or "") == base:
                    layer = lay          # 优先装回配置里就绑这张表的那个图层
                    break
        if layer is None:
            return False
        try:
            import cue_ui
        except Exception as e:                                   # noqa: BLE001
            self._flash(Tf("重载码表失败：{}", str(e)))
            return False
        ok, msg = False, ""
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok, msg = cue_ui.load_and_bind(self.owner, path, layer, parent=self,
                                           ask_media_dir=False, out_level=[])
        except Exception as e:                                   # noqa: BLE001
            ok, msg = False, Tf("重载码表失败：{}", "%s: %s" % (type(e).__name__, e))
        finally:
            QApplication.restoreOverrideCursor()
        if msg:
            self._flash(str(msg))
        return bool(ok)

    def on_detail(self):
        """双击 ⇒ 只读详情。"""
        paths = self._sel_paths()
        if not paths:
            return
        e = self._entry_for(paths[0]) or {"path": paths[0]}
        self._show_detail(e)

    def _on_sel_changed(self):
        paths = self._sel_paths()
        if not paths:
            try:
                self._detail.show_entry({})
            except Exception:                                  # noqa: BLE001
                pass
            return
        e = self._entry_for(paths[0]) or {"path": paths[0]}
        self._show_detail(e)

    def _show_detail(self, entry):
        """把详情显示到右侧面板（不再开窗口）。"""
        try:
            self._detail.show_entry(entry)
        except Exception as e:                                   # noqa: BLE001
            self._flash("详情加载失败：%s" % e)

    def on_open_dialog(self):
        """「更多操作…」⇒ 打开**原有的轻量对话框**（手动起拍/最近/定位档位都在里面）。

        ⚠ 必须复用 `ui_main.open_cuesheet()`（它再调 `cue_ui.open_cuesheet_dialog`）：
          对话框里那套"手动绑歌 + 手动起拍"是 Step5/6 的能力，**不许重写一份**。
        """
        fn = getattr(self.owner, "open_cuesheet", None)
        if callable(fn):
            try:
                fn()
            except Exception as e:                               # noqa: BLE001
                QMessageBox.warning(self, T( T("码表")), "%s: %s" % (type(e).__name__, e))
            self.refresh()

    # ---------------- 右键菜单 ----------------
    def _on_context_menu(self, pos):
        r = self.tbl.rowAt(pos.y())
        if r < 0:
            return
        if r not in {i.row() for i in self.tbl.selectedIndexes()}:
            self.tbl.selectRow(r)
        m = QMenu(self)
        act_bind = m.addAction(T("绑到图层…"))
        m.addSeparator()
        act_del = m.addAction(T('删除'))
        act_locate = m.addAction(T("定位文件"))
        chosen = m.exec(self.tbl.viewport().mapToGlobal(pos))
        if chosen is act_bind:
            self.on_bind()
        elif chosen is act_del:
            self.on_remove()
        elif chosen is act_locate:
            self.on_locate()

    def on_bind(self):
        """绑到图层…：选一个现有图层，把它变成码表图层并装上这张表。"""
        paths = self._sel_paths()
        if not paths:
            QMessageBox.information(self, T( T("绑到图层")), T("请先选中一张码表。"))
            return
        path = paths[0]
        e = self._entry_for(path) or {"path": path}
        lays = list(getattr(self.engine, "layers", None) or [])
        if not lays:
            QMessageBox.information(self, T( T("绑到图层")), T("当前没有图层。"))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(T("绑到图层"))
        dlg.setMinimumWidth(380)
        vl = QVBoxLayout(dlg)
        vl.addWidget(QLabel(Tf("把码表「{}」应用到哪个图层？", sheet_label(e))))
        cmb = QComboBox(dlg)
        for i, ly in enumerate(lays):
            mark = T("（码表层）") if getattr(ly, "is_cuesheet", False) else ""
            cmb.addItem("%d. %s%s" % (i + 1, getattr(ly, "name", "?"), mark), i)
        vl.addWidget(cmb)
        hint = QLabel(T("提示：被绑定的图层会变成「码表图层」，画面由码表接管；"
                        "普通素材不会被删除。"))
        hint.setWordWrap(True)
        hint.setStyleSheet("color:" + _muted_color() + ";font-size:11px;")
        vl.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
        bb.button(QDialogButtonBox.Ok).setText(T("绑定"))
        bb.button(QDialogButtonBox.Cancel).setText(T("取消"))
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        vl.addWidget(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        i = int(cmb.currentData() if cmb.currentData() is not None else 0)
        if not (0 <= i < len(lays)):
            return
        self.bind_to_layer(path, lays[i])

    def bind_to_layer(self, path, layer):
        """把 `path` 装到 `layer`（导入/校验/绑曲/报错全走 `cue_ui.load_and_bind`）。"""
        try:
            import cue_ui
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, T( T("绑到图层")),
                                Tf("加载码表模块失败：{}", str(e)))
            return False
        _lv = []
        ok, msg = cue_ui.load_and_bind(self.owner, path, layer, parent=self, out_level=_lv)
        self._after_layers_changed()
        self.refresh()
        if msg:
            # ★ 2026-11-02：「已装表但此刻没在放歌」是常态 ⇒ 用信息图标；
            #   只有真的需要用户动手（缺素材 / 正在放的不是这首）才用警告。
            if _lv and _lv[0] == "info":
                QMessageBox.information(self, T(T("绑到图层")), msg)
            else:
                QMessageBox.warning(self, T(T("绑到图层")), msg)
        elif ok:
            self._flash(Tf("已把「{}」绑到图层「{}」。",
                           sheet_label(self._entry_for(path) or {"path": path}),
                           getattr(layer, "name", "?")))
        return ok

    # ---------------- 杂项 ----------------
    def _after_layers_changed(self):
        """绑/卸之后：**所有屏**的图层面板徽标（下拉）、素材格与播放高亮必须跟着变。

        ★ 2026-11-30：旧实现只刷 `owner.layers_panel`（主屏那份）⇒ 在码表管理页
          把表绑到 dj 屏的图层后，dj 屏那一行还是旧名字/旧缩略图。这里改走
          `owner._layers_call`（遍历每屏一个的 LayerStackPanel 广播）。
        """
        try:
            self.owner.save_layers()
        except Exception:                                        # noqa: BLE001
            pass
        layers = list(getattr(self.engine, "layers", None) or [])
        call = getattr(self.owner, "_layers_call", None)
        if callable(call):
            for i, lay in enumerate(layers):
                if not getattr(lay, "is_cuesheet", False):
                    continue
                try:
                    call("refresh_header", i)
                    call("sync_layer", i)
                except Exception:                                # noqa: BLE001
                    pass
            try:
                call("refresh_playing")
            except Exception:                                    # noqa: BLE001
                pass
            return
        # 兜底（旧 owner / 测试替身）：退回只刷主屏面板
        panel = getattr(self.owner, "layers_panel", None)
        for fn in (getattr(panel, "refresh_header", None),
                   getattr(panel, "refresh_playing", None)):
            if callable(fn):
                try:
                    fn()
                except Exception:                                # noqa: BLE001
                    pass

    def _flash(self, msg):
        self.lbl_stat.setText(str(msg))

    def retranslate(self):
        """语言切换：表头与标题是**表头文本**（i18n 树遍历不处理 QTableWidget）⇒ 显式重设。"""
        self.lbl_title.setText(T("码表"))
        self.btn_add.setText(T("添加…"))
        self.btn_del.setText(T("删除"))
        self.btn_locate.setText(T("定位文件"))
        self.btn_refresh.setText(T("刷新"))
        self.btn_ops.setText(T("更多操作…"))
        self.lbl_desc.setText(T(
            '管理已导入的 Cue 包。编辑请使用 Easy Reality Cue。'))
        self.tbl.setHorizontalHeaderLabels([T(c) for c in self.COLS])
        self.refresh()


# ==========================================================================
# 主题取色（容错：theme 取不到值时给中性色，绝不因样式抛异常）
# ==========================================================================
def _v(key, fallback):
    try:
        import theme
        return str(theme.V(key) or fallback)
    except Exception:                                            # noqa: BLE001
        return fallback


def _fit_columns(tbl, pad=14):
    """按内容定列宽 + 一点右边距。

    ⚠ 直接 `resizeColumnsToContents()` 在**未显示的对话框**上会按"尚未布局"的字体量宽，
      中文列会差几个像素被切掉（实测「夏夜星律」显示成「夏夜星律」缺一笔）。统一补 pad。
    """
    try:
        tbl.resizeColumnsToContents()
        for c in range(tbl.columnCount()):
            tbl.setColumnWidth(c, tbl.columnWidth(c) + pad)
    except Exception:                                            # noqa: BLE001
        pass


def _text_color():
    return _v("text", "#dddddd")


def _muted_color():
    return _v("muted", "#999999")
