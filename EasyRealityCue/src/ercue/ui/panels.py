# -*- coding: utf-8 -*-
"""区块面板：① 码表包 ② 曲目 ③ 素材（+ 可复用的拖拽素材列表）。

本模块只负责"长什么样"与"用户点了啥"，**不直接改数据模型** —— 一切以信号发给
主窗口（`window.py`）去落模型。这样数据流是单向的，最不容易自激。

═══ 纪律（架构方案 §4-B）═══
  B1 任何"重填列表/下拉框"前 `blockSignals(True)`，填完恢复并还原选中项 —— 防信号风暴。
  B2 数据→控件回填走 `_loading` / `_tloading` 守卫，**守卫置位必须在动控件之前**，
     且**≥2 处独立复位**（`try/finally` + 结尾再置一次）—— 防面板自激。
  B3 禁止裸 except 静默吞异常，至少 `log.exception`。
  B4 `@staticmethod` 里绝不用 `self`。
  B5 `ClipList.startDrag()` 里**自己造 QDrag**（PySide6 里视图重写的 `mimeData()`
     不保证被调用），同时保留 `mimeData()` 双保险。
  B6 列表项 `UserRole` 存 **clip_id**，路径另存 `UserRole+1`（绝不把路径当 id）。
"""

from __future__ import annotations

import logging
import os
import threading

from PySide6.QtCore import QSize, Qt, QMimeData, QThread, Signal
from PySide6.QtGui import QColor, QDrag, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
    QPushButton, QToolButton, QSizePolicy, QVBoxLayout, QWidget,
)

from . import theme
from .dialogs import red_dot_icon
from .timeline_widget import CLIP_MIME, mmss

log = logging.getLogger("ercue.ui.panels")

_HOW = "color:%s;font-size:11px;" % theme.c("fg_dim")

# BPM 输入框的基础 tooltip（`set_bpm_hint()` 会把"这个 BPM 从哪来的"追加在后面）
# ★★ 2026-10-18 事实纠正：**留 0 不会让画面对不上** ——
#   编排端导出 `at_beats = at_sec × bpm/60`，演出端选片段 `(pos_beats − at_beats) × beat_len`，
#   同一个系数互相抵消 ⇒ 比较回**秒差**；位置来自原曲播放秒数，不靠拍钟累加。
#   BPM 只影响「按小节查看/对齐」，所以措辞必须是**可选**，不能吓唬用户。
_BPM_TIP = (
    "BPM 用于按小节查看和对齐。留 0 也能导出和演出。\n"
    "点「自动识别」，或填写 Easy Reality AutoVJ 音乐曲库中显示的 BPM。")


# ==========================================================================
# 可拖拽的素材列表（B5/B6）
# ==========================================================================
class ClipList(QListWidget):
    """素材列表：拖出去时把 **clip_id** 放进私有 mime（时间轴靠它认素材）。

    ⚠ 规格书 §6.2：PySide6 里 QListWidget 真正参与拖拽的是它**内部模型**的 mimeData，
    视图上重写的 `mimeData()` 不保证被调用 ⇒ 时间轴 `hasFormat(CLIP_MIME)` 为假、
    整条拖放被拒。`startDrag()` 是视图自己的方法，**一定被调用**，在这里自己造 QDrag
    最可靠；同时保留 `mimeData()` 做双保险。
    """

    def startDrag(self, actions):
        it = self.currentItem()
        if it is None:
            return
        cid = str(it.data(Qt.UserRole) or "")
        if not cid:
            return
        md = QMimeData()
        md.setData(CLIP_MIME, cid.encode("utf-8"))
        md.setText(cid)
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.exec(Qt.CopyAction)

    def mimeData(self, items):
        md = QMimeData()
        cid = str(items[0].data(Qt.UserRole) or "") if items else ""
        md.setData(CLIP_MIME, cid.encode("utf-8"))
        md.setText(cid)
        return md


# ==========================================================================
# 缩略图后台线程（A1/A2：缩略图绝不在 GUI 线程做）
# ==========================================================================
class ThumbWorker(QThread):
    """后台批量生成缩略图。生成好一个就发一次 `done(clip_id, png_bytes)`。

    ⚠ `media.thumbs.make_thumb` 会开容器 + 采样解码 + 压 PNG（单素材 20~120ms），
    放主线程生成几十个就"未响应"。这里全部丢本线程。
    """

    done = Signal(str, str, bytes)      # clip_id, path, png

    def __init__(self, cache_dir, parent=None):
        super().__init__(parent)
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._queue = []
        self._stop = False

    def request(self, clip_id, path):
        with self._lock:
            self._queue.append((str(clip_id), str(path)))

    def stop(self):
        self._stop = True
        with self._lock:
            self._queue.clear()

    def run(self):                                          # noqa: D401
        from ercue.media.thumbs import make_thumb, resolve_thumb, thumb_path
        while not self._stop:
            with self._lock:
                job = self._queue.pop(0) if self._queue else None
            if job is None:
                self.msleep(40)
                continue
            cid, path = job
            try:
                cached = resolve_thumb(path, self.cache_dir)
                if cached:
                    with open(cached, "rb") as f:
                        self.done.emit(cid, path, f.read())
                    continue
                png = make_thumb(path)
                if png:
                    try:
                        os.makedirs(self.cache_dir, exist_ok=True)
                        with open(thumb_path(self.cache_dir, path), "wb") as f:
                            f.write(png)
                    except OSError:
                        log.exception("写缩略图缓存失败: %s", path)
                    self.done.emit(cid, path, png)
            except Exception:                               # noqa: BLE001
                log.exception("生成缩略图失败: %s", path)


# ==========================================================================
# ① 码表包
# ==========================================================================
class PkgPanel(QWidget):
    """码表包列表 + 新建 / 导入 / 导出 / 删除 / 指定素材目录。

    ★ T02（③ 导出合并）：**去掉"另存为"** —— 导出即唯一的落盘入口（顶栏「导出当前码表」
      与「① 码表包 → 导出…」同一个动作）；"另存"改为：导出对话框里改个文件名即可。
    """

    newSheet = Signal()
    importSheet = Signal()
    exportSheet = Signal()
    deleteSheet = Signal()
    pickMediaDir = Signal()
    pickSheet = Signal(str)              # 列表点选某张码表 → key

    def __init__(self, parent=None):
        super().__init__(parent)
        lv = QVBoxLayout(self)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.setSpacing(5)
        how = QLabel(
            "先新建或导入码表，再导入歌曲、添加素材，最后把素材拖到时间轴。"
            "每张码表可包含多首歌曲。")
        how.setWordWrap(True)
        how.setStyleSheet(_HOW)
        self.lbl_how = how          # ★ 2026-11-03：四段竖排后由主窗口把它收进标题条 tooltip
        lv.addWidget(how)


        self.lst = QListWidget()
        self.lst.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lst.setTextElideMode(Qt.ElideMiddle)
        self.lst.currentItemChanged.connect(self._on_pick)
        lv.addWidget(self.lst, 1)

        row = QHBoxLayout()
        for text, sig in (("新建…", self.newSheet), ("导入…", self.importSheet),
                          ("导出…", self.exportSheet)):
            b = QPushButton(text)
            b.clicked.connect(sig.emit)
            row.addWidget(b)
        lv.addLayout(row)
        b_del = QPushButton("删除这张码表包")
        b_del.setToolTip("从列表里移除（<b>不会删磁盘上的 .ercue 文件</b>）")
        b_del.clicked.connect(self.deleteSheet.emit)
        b_del.setText("移除")
        row.addWidget(b_del)

    def _on_pick(self, *_):
        it = self.lst.currentItem()
        if it is not None:
            self.pickSheet.emit(str(it.data(Qt.UserRole) or ""))

    def refresh(self, rows, current_key, tips=None):
        """`rows` = `[(key, label, unsaved)]`；**B1：blockSignals + 还原选中项**。

        `tips`（可选）= `{key: tooltip}`：包内标题与文件名不一致时在这里看得到
        （★ 2026-11-02 名字统一成文件名之后，`title` 信息不能丢）。
        """
        tips = tips or {}
        self.lst.blockSignals(True)
        try:
            self.lst.clear()
            for key, label, _unsaved in rows:
                it = QListWidgetItem(label)
                it.setData(Qt.UserRole, key)
                _tip = str(tips.get(key) or "")
                if _tip:
                    it.setToolTip(_tip)
                self.lst.addItem(it)
            for i in range(self.lst.count()):               # findData 还原选中项
                if self.lst.item(i).data(Qt.UserRole) == current_key:
                    self.lst.setCurrentRow(i)
                    break
        finally:
            self.lst.blockSignals(False)


# ==========================================================================
# ② 曲目
# ==========================================================================
class TrackPanel(QWidget):
    """曲目列表 + 曲目信息（曲名 / 艺术家 / 时长 / BPM / 指纹 id）。"""

    addTrack = Signal()
    importAudio = Signal()
    delTrack = Signal()
    trackPicked = Signal(int)            # 选第几首（立刻重建时间轴/运行时）
    edited = Signal()                    # 任一字段改完 → 主窗口落模型
    rescanBpm = Signal()                 # ★ 「自动识别」按钮：**明确要求重算 BPM**（允许覆盖）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tloading = False
        lv = QVBoxLayout(self)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.setSpacing(5)
        how = QLabel(
            "一张码表按<b>曲目</b>组织（每首歌一份编排）。\n"
            "「导入音频…」用 mutagen 读标签与时长（没有标签时曲名取文件名）；<b>BPM 可自动识别</b>（也可手填）——\n"
            "它只影响按小节对齐，不填也能正常导出和演出。\n"
            "选中哪一首，下面编辑的就是哪一首的编排。")
        how.setTextFormat(Qt.TextFormat.RichText)   # ★ 原写 `**曲目**`（Markdown）⇒ QLabel 只认 HTML，会显示字面星号
        how.setWordWrap(True)
        how.setStyleSheet(_HOW)
        self.lbl_how = how                  # 留引用：截图/自检要能读到这段说明的实际文本
        lv.addWidget(how)

        row = QHBoxLayout()
        # ★ 2026-11-03 02:10（用户「去掉曲目里面那个加曲目那个选项，直接合并到那个
        #   导入音频里面」）：**「＋ 曲目」按钮已去掉** —— 曲目一律由「导入音频…」产生
        #   （选中音频文件即新建一条曲目）。`addTrack` 信号保留：别处（拖入音频等）仍可复用。
        self.btn_import = b_imp = QPushButton("导入音频…")
        b_imp.setObjectName("audioImport")
        b_imp.setToolTip("选一个音频文件 ⇒ 自动新建一条曲目（读标签/时长；"
                         "没有标签时曲名用文件名；BPM 可再点自动识别）")
        b_imp.clicked.connect(self.importAudio.emit)
        row.addWidget(b_imp)
        self.btn_remove = b_del = QPushButton("删除曲目")
        b_del.clicked.connect(self.delTrack.emit)
        row.addWidget(b_del)
        row.setStretch(0, 1)
        lv.addLayout(row)

        self.lst = QListWidget()
        self.lst.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lst.setTextElideMode(Qt.ElideMiddle)
        self.lst.setMinimumHeight(40)
        self.lst.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.lst.currentRowChanged.connect(self._on_pick)
        lv.addWidget(self.lst, 2)

        self.info_toggle = QToolButton()
        self.info_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.info_toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.info_toggle.setText("曲目信息与指纹")
        self.info_toggle.setCheckable(True)
        self.info_toggle.setChecked(True)
        self.info_toggle.setArrowType(Qt.DownArrow)
        self.info_toggle.setToolTip("收起详情可显示更多歌曲")
        self.info_toggle.setStyleSheet(
            "QToolButton { background:%s; color:%s; padding:3px; border:0; text-align:left; }"
            "QToolButton:hover { background:%s; }" %
            (theme.c("panel"), theme.c("fg"), theme.c("select_bg")))
        lv.addWidget(self.info_toggle)
        box = QWidget()
        g = QGridLayout(box)
        g.setContentsMargins(4, 1, 4, 1)
        g.setAlignment(Qt.AlignTop)
        g.setVerticalSpacing(4)
        r = 0
        self.le_title = QLineEdit()
        self.le_title.editingFinished.connect(self._on_edit)
        g.addWidget(QLabel("曲名"), r, 0)
        g.addWidget(self.le_title, r, 1)
        r += 1
        self.le_artist = QLineEdit()
        self.le_artist.editingFinished.connect(self._on_edit)
        g.addWidget(QLabel("艺术家"), r, 0)
        g.addWidget(self.le_artist, r, 1)
        r += 1
        self.sp_dur = QDoubleSpinBox()
        self.sp_dur.setRange(0, 100000)
        self.sp_dur.setDecimals(1)
        self.sp_dur.setSuffix(" 秒")
        self.sp_dur.valueChanged.connect(self._on_edit)
        g.addWidget(QLabel("时长"), r, 0)
        g.addWidget(self.sp_dur, r, 1)
        r += 1
        self.sp_bpm = QDoubleSpinBox()
        self.sp_bpm.setRange(0, 300)
        self.sp_bpm.setDecimals(2)
        # ★★ 2026-10-17：原来写「用实时推算」——**那是假的**，演出端没有"实时推算 BPM"这回事。
        # ★★ 2026-10-18 再次纠正（上一轮我把后果说重了）：留 0 走 `units` 的退化约定
        #   「1 拍 = 1 秒」，但**画面并不会因此对不上** —— 编排端 `at_beats = at_sec × bpm/60`
        #   与演出端 `(pos_beats − at_beats) × beat_len` 里的同一个系数互相抵消，比较回秒差；
        #   真正会坏的只有「算位置用的 beat_len ≠ 选片段用的 beat_len」（演出端自己的 bug）。
        #   ⇒ 文案只说"没法按小节查看/对齐"，**不能**再说"画面不会对拍"（用户为此白折腾过）。
        self.sp_bpm.setSpecialValueText("未设 BPM（可选）")
        self.sp_bpm.setToolTip(_BPM_TIP)
        self.sp_bpm.valueChanged.connect(self._on_edit)
        g.addWidget(QLabel("BPM"), r, 0)
        bpm_row = QHBoxLayout()
        bpm_row.setContentsMargins(0, 0, 0, 0)
        bpm_row.setSpacing(4)
        bpm_row.addWidget(self.sp_bpm, 1)
        # ★ 新增：「自动识别」—— 手动点 = **明确要求重算**，允许覆盖已有值（见 window._rescan_bpm）。
        self.btn_bpm = QPushButton("自动识别")
        self.btn_bpm.setToolTip("听一遍这首歌，自动算出 BPM（后台进行，不卡界面）。\n"
                                "手填过 BPM 也可以点：会重算并覆盖，日志里会记下原值 → 新值。")
        self.btn_bpm.clicked.connect(self.rescanBpm.emit)
        bpm_row.addWidget(self.btn_bpm, 0)
        g.addLayout(bpm_row, r, 1)
        r += 1
        self.le_fp = QLineEdit()
        self.le_fp.setReadOnly(True)
        g.addWidget(QLabel("指纹 id"), r, 0)
        g.addWidget(self.le_fp, r, 1)
        r += 1
        # ★ 文件 md5（认歌最高优先级：同一文件是确定判据）
        self.le_md5 = QLineEdit()
        self.le_md5.setReadOnly(True)
        g.addWidget(QLabel("文件 md5"), r, 0)
        g.addWidget(self.le_md5, r, 1)
        r += 1
        # ★ 身份扫描状态（进度 / 失败**可见** —— 绝不静默）
        self.lbl_id = QLabel("")
        self.lbl_id.setWordWrap(True)
        self.id_caption = QLabel("识别状态")
        g.addWidget(self.id_caption, r, 0, Qt.AlignTop)
        g.addWidget(self.lbl_id, r, 1)
        from .section_stack import wrap_scroll
        self.details = wrap_scroll(box)
        lv.addWidget(self.details, 3)
        self.info_toggle.toggled.connect(self._show_details)
        self.empty_tip = QLabel("导入一首歌，即可开始编排。")
        self.empty_tip.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.empty_tip.setWordWrap(True)
        self.empty_tip.setStyleSheet(_HOW)
        lv.addWidget(self.empty_tip)
        self.lst.setTextElideMode(Qt.ElideMiddle)

    def _show_details(self, opened):
        self.info_toggle.setArrowType(Qt.DownArrow if opened else Qt.RightArrow)
        self.details.setVisible(bool(opened and self.lst.count()))

    def _fit_details(self):
        # 详情最多占用表单实际高度。列表接收余量，短窗口可滚动表单。
        form = self.details.widget()
        layout = form.layout()
        layout.activate()
        height = max(layout.sizeHint().height(), layout.totalHeightForWidth(max(1, self.details.width())))
        self.details.setMaximumHeight(height + 2 * self.details.frameWidth())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "details"):
            self._fit_details()

    def _on_pick(self, row):
        if self._tloading:
            return
        if row is not None and row >= 0:
            self.trackPicked.emit(int(row))

    def _on_edit(self, *_):
        if self._tloading:                                   # B2：回填期间不写回
            return
        self.edited.emit()

    def refresh_tracks(self, labels, current_index):
        """B1：blockSignals 重填,填完还原选中行。"""
        self.lst.blockSignals(True)
        try:
            self.lst.clear()
            self.btn_remove.setEnabled(bool(labels))
            self.info_toggle.setVisible(bool(labels))
            self.details.setVisible(bool(labels) and self.info_toggle.isChecked())
            self.lst.setVisible(bool(labels))
            self.empty_tip.setVisible(not labels)
            for nm in labels:
                item = QListWidgetItem(nm)
                item.setToolTip(nm)
                self.lst.addItem(item)
            if self.lst.count():
                i = max(0, min(int(current_index or 0), self.lst.count() - 1))
                self.lst.setCurrentRow(i)
        finally:
            self.lst.blockSignals(False)

    def fill_identity(self, identity, fp_display="（无）", md5_display="（无）", id_status=""):
        """数据 → 控件（B2：守卫置位**在动控件之前**，且 2 处独立复位）。"""
        self._tloading = True                                # ① 置位在动控件之前
        try:
            if identity is None:
                self.le_title.setText("")
                self.le_artist.setText("")
                self.le_fp.setText(fp_display)
                self.le_md5.setText(md5_display)
                self.sp_dur.setValue(0.0)
                self.sp_bpm.setValue(0.0)
            else:
                self.le_title.setText(identity.title or "")
                self.le_artist.setText(identity.artist or "")
                self.le_fp.setText(identity.fp_id or fp_display)
                md5 = str(getattr(identity, "file_md5", "") or "")
                self.le_md5.setText((md5[:16] + "…") if len(md5) > 16 else (md5 or md5_display))
                self.le_md5.setToolTip(md5 or "（还没算；导入音频后会自动后台计算）")
                self.sp_dur.setValue(float(identity.duration_sec or 0.0))
                self.sp_bpm.setValue(float(identity.bpm or 0.0))
            status = str(id_status or "").strip()
            self.lbl_id.setText(status)
            self.lbl_id.setToolTip(status)
            self.id_caption.setVisible(bool(status))
            self.lbl_id.setVisible(bool(status))
            self._fit_details()
        finally:
            self._tloading = False                           # ② 复位之一
        self._tloading = False                               # ③ 独立复位之二（防御）

    def set_bpm_hint(self, line: str = "") -> None:
        """把 BPM 的**来源说明**（以及备选候选）写进 BPM 输入框的 tooltip。

        `line` 为空 ⇒ 恢复基础文案。示例：
          · `BPM 150.00（来自 VirtualDJ）`
          · `BPM 145.00（音频分析，建议核对）\\n备选：160.00 / 80.75`
        """
        text = str(line or "").strip()
        self.sp_bpm.setToolTip(_BPM_TIP + (("\n\n" + text) if text else ""))
        self.sp_bpm.setStatusTip(text)

    def set_bpm_detecting(self, on: bool) -> None:
        """「自动识别」按钮的忙碌态：禁用 + 文案变「识别中…」；完成/失败后恢复。

        只动控件外观，**不动模型**（B2：这里不涉及回填，只改按钮本身）。
        """
        busy = bool(on)
        self.btn_bpm.setEnabled(not busy)
        self.btn_bpm.setText("识别中…" if busy else "自动识别")

    def values(self) -> dict:
        return {"title": self.le_title.text().strip(),
                "artist": self.le_artist.text().strip(),
                "duration_sec": float(self.sp_dur.value()),
                "bpm": float(self.sp_bpm.value())}


# ==========================================================================
# ③ 素材
# ==========================================================================
class MediaPanel(QWidget):
    """素材列表（缩略图 + 文件名）+ 加 / 去 / 定位 + 指定素材目录。"""

    addMedia = Signal()
    pickMediaDir = Signal()
    addToTimeline = Signal(str)          # 双击 → 在播放头给当前层加片段（clip_id）
    replaceRequested = Signal(str)
    revealRequested = Signal(str)        # 右键「定位」（clip_id）
    removeRequested = Signal(str)        # 右键「从这张码表里去掉」（clip_id）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        # ★★ 2026-10-22 修「导入素材后缩略图错、重启才正确」：
        #   clip_id 是**每张码表从 c1 重新编号**的，用它当键必然跨码表撞车
        #   ⇒ 旧图盖新图（重启后内存缓存清空才恢复）。
        #   现在键 = 素材**路径**（thumbs.cache_key，含 mtime），换文件/换码表都不会串。
        self._thumbs_ready = {}          # 路径键 -> QIcon
        lv = QVBoxLayout(self)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.setSpacing(5)
        how = QLabel(
            "这里放的是这张码表用到的素材（时间轴上能挑的就是它们）。\n"
            "只记路径、不拷贝文件；素材换过位置就用「指定素材目录…」按同名文件重挂。\n"
            "双击后在播放头位置添加片段；也可拖到时间轴某一层。")
        how.setWordWrap(True)
        how.setStyleSheet(_HOW)
        self.lbl_how = how          # ★ 2026-11-03：同上，收起后挂标题条 tooltip
        lv.addWidget(how)

        b_add = QPushButton("＋ 素材…")
        b_add.setToolTip("把视频 / 图片加进当前码表（多选）")
        b_add.clicked.connect(self.addMedia.emit)
        bar = QHBoxLayout()
        bar.addWidget(b_add)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索素材")
        self.search.textChanged.connect(self._filter_media)
        bar.addWidget(self.search, 1)
        lv.addLayout(bar)

        self.lst = ClipList()
        # ★★ 2026-11-03（用户：「改成图标形式……就改成那种网格的」）：
        #   原来是**一条一行**的列表（只有 96x54 的小图标 + 一行文件名）。
        #   改成 IconMode 网格：缩略图在上、文件名在下、自动换行、随宽度重排。
        #   ⚠ 仍然用 QListWidget（不是 QListView + model）：拖出 `CLIP_MIME` 的
        #     `startDrag()` 是视图方法，换 model 要重写整条拖放链路。
        self.lst.setViewMode(QListView.IconMode)
        self.lst.setFlow(QListView.LeftToRight)
        self.lst.setWrapping(True)
        self.lst.setResizeMode(QListView.Adjust)      # 窗口变宽 ⇒ 自动多排一列
        self.lst.setMovement(QListView.Static)        # 不许拖图标乱挪位置
        self.lst.setUniformItemSizes(False)
        self.lst.setWordWrap(False)
        self.lst.setSpacing(2)
        self.lst.setTextElideMode(Qt.ElideMiddle)
        self._icon_size = 2                            # 1=小 2=中 3=大（右键可切）
        self._apply_icon_size()
        self.lst.setToolTip("双击 = 在播放头位置给当前层加片段；可拖到时间轴；"
                            "右键 = 定位 / 去掉 / 缩略图大小")
        self.lst.itemDoubleClicked.connect(self._on_double)
        self.lst.setDragEnabled(True)
        self.lst.setDragDropMode(QAbstractItemView.DragOnly)
        self.lst.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lst.customContextMenuRequested.connect(self._on_menu)
        lv.addWidget(self.lst, 1)

        self.btn_dir = b_dir = QPushButton("指定素材目录…")
        b_dir.clicked.connect(self.pickMediaDir.emit)
        lv.addWidget(b_dir)
        self.lbl_stat = QLabel("")
        self.lbl_stat.setStyleSheet(_HOW)
        lv.addWidget(self.lbl_stat)

    # ------------------------------------------------------------------
    def _ensure_worker(self, cache_dir):
        if self._worker is None:
            self._worker = ThumbWorker(cache_dir, self)
            self._worker.done.connect(self._on_thumb)
            self._worker.start()

    @staticmethod
    def _icon_key(path):
        """缩略图内存键：按**素材路径**（含 mtime），不是 clip_id。"""
        try:
            from ercue.media.thumbs import cache_key
            return cache_key(str(path))
        except Exception:                                    # noqa: BLE001
            return os.path.normcase(os.path.abspath(str(path)))

    def _on_thumb(self, clip_id, path, png):
        img = QImage()
        if not img.loadFromData(png):
            return
        icon = QIcon(QPixmap.fromImage(img))
        key = self._icon_key(path)
        self._thumbs_ready[key] = icon
        want_path = os.path.normcase(os.path.abspath(str(path))) if path else ""
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            if str(it.data(Qt.UserRole) or "") != str(clip_id):
                continue
            # 同一 clip_id 可能对应不同路径（跨码表），必须再比路径
            it_path = str(it.data(Qt.UserRole + 1) or "")
            if want_path and os.path.normcase(os.path.abspath(it_path)) != want_path:
                continue
            it.setIcon(icon)
            break

    def _on_double(self, item):
        cid = str(item.data(Qt.UserRole) or "") if item is not None else ""
        if cid:
            self.addToTimeline.emit(cid)

    # ---- 缩略图尺寸（右键三档，网格立刻重排）------------------------------
    # ★ 2026-11-03 02:09（用户：「素材这个图标间隔太大了，图标也太大，
    #   最小的这一档还能再小一点」）：三档整体调小 —— 96/144/208 → 68/96/144。
    _ICON_SIZES = {1: 68, 2: 96, 3: 144}       # 只给宽度；高度固定 16:9

    def _apply_icon_size(self):
        w = self._ICON_SIZES.get(int(getattr(self, "_icon_size", 2)), 96)
        h = int(round(w * 9 / 16.0))
        self.lst.setIconSize(QSize(w, h))
        # 格子 = 缩略图 + **一行**文件名。
        # ⚠ 别开 wordWrap：文件名很长时文字要 3~4 行，Qt 会把图标垂直压扁
        #
        #   而且格子里塞不下就干脆不画文字。改用单行 + 中间省略号。
        # ★ 2026-11-03：**两处留白只能算一处**。
        #   原来 `gridSize = w+16` **又** `spacing = w//12`（144 档 = 12px），
        #   Qt 在 IconMode 下两者**叠加** ⇒ 视觉空隙接近 28px，看着稀稀拉拉。
        #   现在：格子只留 8px 横向、20px 给文件名那一行；spacing 归 2。
        self.lst.setGridSize(QSize(w + 8, h + self.lst.fontMetrics().height() + 18))
        for row in range(self.lst.count()):
            self.lst.item(row).setSizeHint(self.lst.gridSize())
        self.lst.setSpacing(2)

    def _set_icon_size(self, level):
        self._icon_size = int(level)
        self._apply_icon_size()

    def build_menu(self, item=None):
        """构造右键菜单（**纯构造、不 exec**，方便测试"哪些能点哪些不能点"）。

        `item is None` ⇒ 右键点在**空白处**：
          · 项相关的两条（定位 / 去掉）**禁用**（不是隐藏 —— 隐藏了就看不出"这里不能点"）；
          · 面板级的（加素材 / 指定素材目录 / 缩略图大小）仍可用。
        """
        on_item = item is not None
        cid = str(item.data(Qt.UserRole) or "") if on_item else ""
        m = QMenu(self)
        a_add = m.addAction("加素材…")
        a_add.triggered.connect(lambda _c=False: self.addMedia.emit())
        a_dir = m.addAction("指定素材目录…")
        a_dir.triggered.connect(lambda _c=False: self.pickMediaDir.emit())
        m.addSeparator()
        a_reveal = m.addAction("在文件管理器里定位")
        a_reveal.setEnabled(on_item)
        if on_item:
            a_reveal.triggered.connect(
                lambda _c=False, x=cid: self.revealRequested.emit(x))
        change = m.addAction("替换素材并保留编排…")
        change.setEnabled(on_item)
        change.triggered.connect(lambda checked=False: self.replaceRequested.emit(cid))
        a_del = m.addAction("从这张码表里去掉")
        a_del.setEnabled(on_item)
        if on_item:
            a_del.triggered.connect(
                lambda _c=False, x=cid: self.removeRequested.emit(x))
        m.addSeparator()
        sub = m.addMenu("缩略图大小")
        for lvl, name in ((1, "小"), (2, "中"), (3, "大")):
            a = sub.addAction(name)
            a.setCheckable(True)
            a.setChecked(int(self._icon_size) == lvl)
            a.triggered.connect(lambda _c=False, v=lvl: self._set_icon_size(v))
        return m

    def _on_menu(self, pos):
        it = self.lst.itemAt(pos)
        # 右键空白处也要能弹（用户要点"加素材/缩略图大小"），项相关动作在里面禁用
        self.build_menu(it).exec(self.lst.mapToGlobal(pos))

    # ------------------------------------------------------------------
    @staticmethod
    def _media_tooltip(m, path, ok):
        """单个素材项的**悬停提示**：完整名字（永不省略）+ 丢失原因 / 时长 / 素材编号。

        ★ 2026-11-03（用户：「鼠标悬停在素材的那个窗口上面时……显示素材的完整名字」）：
          网格里文件名只有一行且走 `Qt.ElideMiddle`（见 `_apply_icon_size` 的注释 ——
          多行会把缩略图压扁），长名字必然只剩"开头…结尾"，**完整名字只能靠 tooltip 给**。
        ⚠ 必须是**纯文本**：Qt tooltip 认富文本，名字里一旦出现 `<` / `&` 会被当标签吞掉，
          而长名字用富文本自动换行也很难看（一段文字被折成三四行）。
        """
        name = str(getattr(m, "name", "") or "") or str(getattr(m, "clip_id", "") or "")
        if not name:
            # 极端兜底：name / clip_id 都空时 tooltip 不能是空串（Qt 不弹空 tooltip ⇒ 像没反应）
            name = "（未命名素材）"
        lines = [name]
        if not ok:
            # 丢失项要让用户看出"为什么找不到"：起码交代它尝试挂载的路径
            lines.append("⚠ 文件丢失：本机找不到这个文件")
            lines.append("尝试的路径：%s" % (str(path or "") or "未指定路径"))
        else:
            try:
                dur = float(getattr(m, "duration_sec", 0.0) or 0.0)
            except (TypeError, ValueError):
                dur = 0.0
            if dur > 0.0:
                lines.append("时长 %.2f 秒" % dur)
        cid = str(getattr(m, "clip_id", "") or "")
        if cid:
            lines.append("素材编号：%s" % cid)
        return "\n".join(lines)

    def _filter_media(self, text):
        query = text.strip().casefold()
        for row in range(self.lst.count()):
            item = self.lst.item(row)
            item.setHidden(query not in item.text().casefold())

    def fill(self, sheet, media_paths, cache_dir=None):
        """重填素材列表（B1：blockSignals）。缺失素材**标红**并加「（缺失）」。"""
        self.lst.blockSignals(True)
        try:
            previous = self.lst.currentItem()
            selected = previous.data(Qt.UserRole) if previous else None
            scroll = self.lst.verticalScrollBar().value()
            if sheet is None:
                self.lst.clear()
                self.lbl_stat.setText("")
                return
            missing = 0
            for row, m in enumerate(sheet.media):
                path = media_paths.get(m.clip_id) or ""
                ok = bool(path) and os.path.isfile(path)
                missing += int(not ok)
                key = (m.clip_id, path, m.name, ok, m.duration_sec, m.has_alpha,
                       self._icon_key(path) if ok else "")
                old = self.lst.item(row)
                if old is not None and old.data(Qt.UserRole + 2) == key:
                    continue
                if old is not None:
                    self.lst.takeItem(row)
                it = QListWidgetItem((m.name or m.clip_id) + ("" if ok else "（丢失）"))
                it.setData(Qt.UserRole, m.clip_id)
                it.setData(Qt.UserRole + 1, path)
                it.setData(Qt.UserRole + 2, key)
                it.setToolTip(self._media_tooltip(m, path, ok))
                if not ok:
                    it.setIcon(red_dot_icon())
                    it.setForeground(QColor(theme.c("fg_dim")))
                else:
                    icon = self._thumbs_ready.get(self._icon_key(path))
                    if icon is not None:
                        it.setIcon(icon)
                it.setSizeHint(self.lst.gridSize())
                self.lst.insertItem(row, it)
            while self.lst.count() > len(sheet.media):
                self.lst.takeItem(self.lst.count()-1)
            if selected:
                self.lst.setCurrentRow(next((i for i,m in enumerate(sheet.media) if m.clip_id == selected), -1))
            self._filter_media(self.search.text())
            self.lst.verticalScrollBar().setValue(scroll)
            self.lbl_stat.setText("共 %d 个素材，缺失 %d 个" % (len(sheet.media), missing))
        finally:
            self.lst.blockSignals(False)

        # 后台补缩略图（A1/A2：绝不在 GUI 线程做）
        if cache_dir:
            self._ensure_worker(cache_dir)
            for m in sheet.media:
                path = media_paths.get(m.clip_id) or ""
                if (path and os.path.isfile(path)
                        and self._icon_key(path) not in self._thumbs_ready):
                    self._worker.request(m.clip_id, path)

    def stop_worker(self):
        if self._worker is not None:
            self._worker.stop()
            if not self._worker.wait(1500):
                from .thread_guard import orphan_thread
                orphan_thread(self._worker)
            self._worker = None
