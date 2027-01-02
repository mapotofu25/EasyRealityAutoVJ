# -*- coding: utf-8 -*-
"""多屏输出工作区、屏幕图层块管理与预览叠加切换控制器。

从 `ui_main.MainWindow` 拆出的组合控制器：通过 `self._mw` 读写主窗口状态与控件，
并由 `MainWindow` 保留全部同名转发存根，保证 UI 信号、快捷键与冒烟测试完全兼容。
"""
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import theme
from arrow_combo import ArrowComboBox
from i18n import T, Tf
from panels import LayerStackPanel
from ui_widgets import _BorderFrame


def _msgbox():
    """动态解析当前 ui_main.QMessageBox，确保 selftest 的 monkeypatch 仍可生效。"""
    mod = sys.modules.get("ui_main")
    return getattr(mod, "QMessageBox", QMessageBox) if mod is not None else QMessageBox


def _set_right_frame_style(rf, color_or_css):
    """更新右侧外框边框色：优先走 `_BorderFrame.set_border_style()` 零 re-polish 自绘。

    `QFrame#stageRightFrame` 调 `setStyleSheet()` 会同步 re-polish 整个右侧设置列；
    使用 `_BorderFrame` 后只在边框色/宽度变化时调用 `update()` 重绘外框。
    """
    if rf is None:
        return
    try:
        raw = str(color_or_css or "").strip()
        if hasattr(rf, "set_border_style"):
            if not raw:
                rf.set_border_style(None, width=0, radius=5, bg=None)
                return
            col = raw
            if "{" in raw and "solid " in raw:
                col = raw.split("solid ", 1)[1].split(";", 1)[0].strip()
            rf.set_border_style(col, width=2, radius=5, bg=theme.V("card"))
            return
        css = (raw if (not raw or "{" in raw)
               else ("QFrame#stageRightFrame{border:2px solid %s;border-radius:5px;}" % raw))
        if getattr(rf, "_border_css_cache", None) == css:
            return
        rf._border_css_cache = css
        rf.setStyleSheet(css)
    except Exception:                                      # noqa: BLE001
        pass


class MultiStageController:
    """封装多屏工作区切换、按屏分块布局调整、输出配置切换与屏幕参数编辑栏。"""

    def __init__(self, mw):
        self._mw = mw

    def _build_multi_stage(self):
        """惰性构建“多屏输出”演出台布局。

        正常演出台 = 图层 + (预览+素材库) + 右侧设置，原样不动。
        多屏输出   = 【左】输出工作区 + 下方每屏一块图层配置块
                     【右】和单屏**同一份**设置分组（图层属性/画面效果/性能 + 输出设置）
                           —— 用户第 8 条：多屏下不再显示"名称/类型/源屏幕/分辨率/边框
                           颜色/使用的图层"那张屏幕参数表。
        图层栈是**同一个对象**，只是在两个布局之间 reparent，所以编辑行为完全一致。
        """
        _mw = self._mw
        if getattr(_mw, "_multi_page", None) is not None:
            return
        import output_studio as _os
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        _mw.output_studio = _os.OutputStudio(_mw, compact=True)
        # 多屏模式：右侧设置的作用域跟着"选中哪块屏"走（用户第 8/11 条），
        # 下方图层块也跟着选中屏走（用户第 10 条）
        try:
            _mw.output_studio.selection_changed.connect(_mw._on_studio_selection)
        except Exception:                                         # noqa: BLE001
            pass
        # 多屏里增删改配置后，单屏那条下拉必须同步（否则删掉的配置还留在列表里）。
        try:
            _mw.output_studio.configs_changed.connect(_mw._refresh_single_cfg_combo)
        except Exception:                                         # noqa: BLE001
            pass
        # ★ 用户第 5 条：多屏模式下**不再内嵌素材库**，
        #   素材库改成独立窗口（同一个 `library_panel` 实例 reparent 过去）。
        try:
            _mw.output_studio.open_library.connect(_mw.toggle_library_float)
        except Exception:                                         # noqa: BLE001
            pass
        # ★ 用户第 10 条：下方不再是"一份共享图层栈"，改成**按屏幕数量生成 N 份
        #   图层配置块**（含主屏），每块用该屏边框色描边。
        # ★★ 2026-11-09（team-lead 定案）：改成**纵向堆叠**。
        #   横排不成立：每块要「图层头（默认 456）+ 素材格」，横排 3 块在 1760 窗口里
        #   每块只剩 ~580 ⇒ 块内还要横滚，变成三层滚动条套娃，现场没法用。
        #   纵向：每块**占满容器宽度**、高度按该块图层栈的自然高度，整区纵向滚动。
        holder = QWidget()
        # ★ S5 #10（用户第 10 条）：**左列 = 主屏（独占）**，**右列 = 各独立屏纵向排列**；
        #   复制屏/切分屏跟着**源屏**所在的列（源屏是主屏 → 左列，源屏是独立屏 → 右列）。
        # ★ T2 #4（用户第 4 条）：左右两列之间要能拖 ⇒ 用 QSplitter(Horizontal) 装两列
        #   （原来是 QHBoxLayout + 固定等宽）。默认 1:1；拖过之后按用户比例，
        #   切配置 / 进出多屏时复位（`_blocks_cols_user_set`）。
        _mw._multi_blocks_lay = QVBoxLayout(holder)
        _mw._multi_blocks_lay.setContentsMargins(2, 2, 2, 2)
        _mw._multi_blocks_lay.setSpacing(0)
        _mw._blocks_cols_split = QSplitter(Qt.Horizontal)
        _mw._blocks_cols_split.setObjectName("multiBlocksCols")
        _mw._blocks_cols_split.setChildrenCollapsible(False)
        _mw._blocks_cols_split.setHandleWidth(6)
        _mw._blocks_cols_user_set = False
        try:
            _mw._blocks_cols_split.splitterMoved.connect(_mw._on_blocks_cols_moved)
        except Exception:                                         # noqa: BLE001
            pass
        _mw._multi_blocks_lay.addWidget(_mw._blocks_cols_split, 1)   # 吃掉整块区域高度
        # ★ 第六批 #10：列内各块之间也要能**拖** ⇒ 每列用一个 QSplitter(Vertical)。
        #   默认（用户没拖过）仍由 `_fit_block_height` 给每块定高（保持"3 块全可见"），
        #   一旦用户拖过分隔条就释放固定高度、改由 splitter 记住尺寸。
        _mw._multi_col_left = QVBoxLayout()
        _mw._multi_col_left.setContentsMargins(0, 0, 0, 0)
        _mw._multi_col_left.setSpacing(0)
        _mw._multi_col_right = QVBoxLayout()
        _mw._multi_col_right.setContentsMargins(0, 0, 0, 0)
        _mw._multi_col_right.setSpacing(0)
        _mw._blocks_vsplit_left = QSplitter(Qt.Vertical)
        _mw._blocks_vsplit_right = QSplitter(Qt.Vertical)
        for _vs in (_mw._blocks_vsplit_left, _mw._blocks_vsplit_right):
            _vs.setChildrenCollapsible(False)
            _vs.setHandleWidth(6)
            # ★ 必须**纵向可扩展**：否则 splitter 的高度只等于子块自然高之和，
            #   用户把块区拉大后 splitter 不跟着长 ⇒ setSizes 没有富余空间可分配
            #   （实测：块区 628、splitter 仍 386，setSizes([240,170]) 直接被夹成 150/150）。
            _vs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            try:
                _vs.splitterMoved.connect(_mw._on_block_vsplit_moved)
            except Exception:                                     # noqa: BLE001
                pass
        # stretch=1：让 splitter 吃掉列里剩余高度（否则它只占"子块自然高之和"，
        # 用户把块区拉大后 splitter 不长 ⇒ setSizes 没有富余可分配，块高永远被夹到下限）
        _mw._multi_col_left.addWidget(_mw._blocks_vsplit_left, 1)
        _mw._multi_col_right.addWidget(_mw._blocks_vsplit_right, 1)
        # 两个列各包一层容器控件：QHBoxLayout 里等拉伸 ⇒ 左右各占一半
        _mw._multi_col_left_w = QWidget()
        _mw._multi_col_left_w.setLayout(_mw._multi_col_left)
        _mw._multi_col_left_w.setSizePolicy(QSizePolicy.Policy.Expanding,
                                             QSizePolicy.Policy.Expanding)
        _mw._multi_col_right_w = QWidget()
        _mw._multi_col_right_w.setLayout(_mw._multi_col_right)
        _mw._multi_col_right_w.setSizePolicy(QSizePolicy.Policy.Expanding,
                                              QSizePolicy.Policy.Expanding)
        # ⚠ 两列必须**等宽**（用户对照图是左右各一半）：用 Ignored 宽度策略让 QHBoxLayout
        #   只按 stretch 分配，而不是按各自内容的 sizeHint（否则图层多的那一列会更宽）。
        for _cw in (_mw._multi_col_left_w, _mw._multi_col_right_w):
            # 每列最小 320：拖到底也不能把块压没（用户第 4 条）
            _cw.setMinimumWidth(320)
            _cw.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        _mw._blocks_cols_split.addWidget(_mw._multi_col_left_w)
        _mw._blocks_cols_split.addWidget(_mw._multi_col_right_w)
        _mw._blocks_cols_split.setSizes([1, 1])       # 默认等宽 1:1
        _mw._multi_blocks_scroll = QScrollArea()
        _mw._multi_blocks_scroll.setWidgetResizable(True)
        # 块是满宽的 ⇒ 正常窗口宽度下不该出现横向滚动条（只有在窗口被拖得极窄时才需要）
        _mw._multi_blocks_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        _mw._multi_blocks_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        _mw._multi_blocks_scroll.setMinimumHeight(220)
        _mw._multi_blocks_scroll.setWidget(holder)
        _mw._multi_blocks = []          # [(sid, frame, body_layout)]
        _mw._multi_block_sig = ()
        # ★ 预览工作区 ↔ 图层块区：**可拖的纵向 QSplitter**（和原来 `_multi_bottom` 一样
        #   的语义，块区最小高 220 不变）。默认给块区 320px，3 块时上下拖一拖就能全看到；
        #   总高度不够时块区内部纵向滚动。
        _mw._multi_bottom_split = QSplitter(Qt.Vertical)
        _mw._multi_bottom_split.setObjectName("multiStageSplit")
        _mw._multi_bottom_split.setChildrenCollapsible(False)
        _mw._multi_bottom_split.addWidget(_mw.output_studio)
        _mw._multi_bottom_split.addWidget(_mw._multi_blocks_scroll)
        _mw._multi_bottom_split.setSizes([520, 320])
        _mw._multi_bottom_split.setStretchFactor(0, 3)
        _mw._multi_bottom_split.setStretchFactor(1, 2)
        # ★ 用户手拖过分隔条 ⇒ 之后不再自动改高度（屏幕数变化时才强制重新分配）
        _mw._blocks_split_user_set = False
        try:
            _mw._multi_bottom_split.splitterMoved.connect(_mw._on_blocks_split_moved)
        except Exception:                                         # noqa: BLE001
            pass
        # 切配置 ⇒ 手拖标记复位（尺寸保持用户拖的那个，不立刻改）
        try:
            _mw.output_studio.cfg_combo.currentIndexChanged.connect(
                _mw._on_blocks_split_config_switch)
        except Exception:                                         # noqa: BLE001
            pass
        lay.addWidget(_mw._multi_bottom_split, 1)
        # 右侧：单屏那份设置分组的落脚点（`_move_panels_to_multi` 把控件搬进来）
        _mw._multi_right_lay = QVBoxLayout()
        _mw._multi_right_lay.setContentsMargins(0, 0, 0, 0)
        _mw._multi_right_lay.setSpacing(0)
        lay.addLayout(_mw._multi_right_lay, 0)
        _mw._multi_page = page
        _mw.perf_stack.addWidget(page)
        # ★ S1 #1：多屏页刚建好时，按当前运行状态决定开关能不能点
        try:
            _mw._sync_multi_controls()
        except Exception:                                         # noqa: BLE001
            pass

    def _on_studio_selection(self, sid=""):
        """选中屏幕变了：同步只做视觉反馈，重活合并延后。

        ★ 2026-11-10（QA 实测）：同步跑 `_rebuild_multi_blocks` + `_sync_multi_right`
          会阻塞主线程 300~500ms。改成 0ms 单次定时器排队，连续点选只跑最后一次；
          `_pending_sel` 做幂等（只重建"最后点的那块"）。
        """
        _mw = self._mw
        _mw._pending_sel = str(sid or "")
        t = getattr(_mw, "_sel_timer", None)
        if t is None:
            t = QTimer(_mw)
            t.setSingleShot(True)
            t.setInterval(0)
            t.timeout.connect(_mw._flush_studio_selection)
            _mw._sel_timer = t
        t.stop()
        t.start()

    def _flush_studio_selection(self):
        """执行延后的选中重活（幂等：已被更晚的点选取代就跳过）。"""
        _mw = self._mw
        if not _mw._multi_ui_active():
            return
        sid = str(getattr(_mw, "_pending_sel", "") or "")
        st = getattr(_mw, "output_studio", None)
        if st is not None and sid and str(getattr(st, "selected_id", "")) != sid:
            return
        try:
            _mw._rebuild_multi_blocks()
        except Exception as e:                                    # noqa: BLE001
            # ★ 这里以前是裸 pass：块区自动分配挂掉时完全静默（P0 BUG-1 就是这么漏的）
            _mw._log_ui_error("_on_studio_selection._rebuild_multi_blocks", e)
        try:
            _mw._sync_multi_right(sid)
        except Exception as e:                                    # noqa: BLE001
            _mw._log_ui_error("_on_studio_selection._sync_multi_right", e)

    def _panel_for_screen(self, s, cfg):
        """取/建这块屏幕**自己的**图层栈（主屏复用 `self.layers_panel`）。

        ★ 用户第 10 条原意：「有几个独立屏幕，下面就会有几个单独的图层配置」⇒
          每块屏一个**真实**的 `LayerStackPanel`，用 `layer_ids` 过滤出该屏使用的图层。
          它们绑的是同一份 `engine.layers`：在任意一块里改可见性/透明度/混合/拖素材，
          改的都是同一个图层对象，所以各块天然一致（见 `_layers_call` 的广播刷新）。
        """
        _mw = self._mw
        import output_model as _om
        sid = str(s.get("id") or "")
        all_ids = [str(l.lid) for l in _mw.engine.layers]
        used = [str(x) for x in _om.effective_layers(cfg, s, all_ids)]
        # 仅当顺序与全量完全一致时跳过过滤，否则保留每屏独立图层顺序
        filt = None if used == all_ids else used
        main = _om.main_screen(cfg)
        if main is not None and sid == str(main.get("id")):
            p = _mw.layers_panel
            p.screen_id = sid               # ★ 先绑定 screen_id 再建行，避免眼/Solo 读成单屏态
            p.set_layer_ids(filt)          # 内部会按需 rebuild
            _mw._ensure_panel_rows(p)     # 兜底：引擎图层数/索引变了但没人重建过
            return p
        p = _mw._screen_panels.get(sid)
        if p is None:
            p = LayerStackPanel(_mw, layer_ids=filt)
            p.screen_id = sid               # ★ 先绑定 screen_id 再建行，确保按屏显示眼/Solo
            _mw._screen_panels[sid] = p
            p.rebuild()                     # ★ 新栈必须建一次行（否则是空面板）
            try:
                p.row_height_changed.connect(_mw._on_panel_row_height)
            except Exception:                                     # noqa: BLE001
                pass
            # 行高/列宽跟主屏那份对齐（`__init__` 已从 cfg 读过一次，这里兜住"本次会话改过"
            # 但还没落盘的极端情况）
            try:
                p.apply_row_height(_mw.layers_panel.cell_h, save=False)
            except Exception:                                     # noqa: BLE001
                pass
            try:
                p.set_header_width(_mw.layers_panel.header_w)
            except Exception:                                     # noqa: BLE001
                pass
        else:
            p.screen_id = sid
            p.set_layer_ids(filt)
            _mw._ensure_panel_rows(p)
        return p

    @staticmethod
    def _ensure_panel_rows(p):
        """兜底：面板的行必须与"该显示的图层"在索引、lid 和结构上完全一致，否则重建。

        为什么需要：`set_layer_ids` 在过滤列表相同但 `engine.layers` 索引发生偏移时
        可能不会触发；只比 `len(rows)` 无法发现同长度下的索引错位。
        """
        try:
            chk = getattr(p, "rows_match_visible", None)
            if callable(chk):
                if not chk():
                    p.rebuild()
                return
            if len(p.rows) != len(p._visible_layers()):
                p.rebuild()
        except Exception:                                         # noqa: BLE001
            pass

    def _fit_block_height(self, blk, panel):
        """纵向堆叠：每块高度 = 该块图层栈的**自然高度**（随行高/行数变化）。

        算法：顶部工具条（标题 + 行高按钮 + ＋图层，约 34px）+ 上下边距 + 每行
        `行高 + 2`（行间 spacing）⇒ 夹在 190~320。
        ⚠ 用**固定高度**（不是 stretch）：这样三块各占自己需要的高度、整区纵向滚动，
          不会像横排那样每块都被压扁。
        """
        _mw = self._mw
        try:
            rows = len(getattr(panel, "rows", []) or []) if panel is not None else 0
            cell = int(getattr(panel, "cell_h", 58) or 58) if panel is not None else 58
        except Exception:                                          # noqa: BLE001
            rows, cell = 0, 58
        h = 36 + 8 + rows * (cell + 2)
        h = max(190, min(320, h))
        # ★ 方案 B（team-lead 定案）：**任何情况下都不再 setFixedHeight**。
        #   QSplitter 会从子项约束反推自身 maximumHeight ⇒ 一旦钉死子块，
        #   splitter 的可用总高就恒等于 Σ子块高，`setSizes` 永远没有富余可分配。
        #   块高统一交给 `splitter.setSizes([natural_i…])`。
        try:
            blk.setMinimumHeight(150)
            blk.setMaximumHeight(16777215)
        except Exception:                                          # noqa: BLE001
            pass

    def _block_column(self, screen, cfg):
        """S5 #10：这块屏该放左列还是右列。

        左列 = 主屏那一列；右列 = 独立屏那一列。复制屏/切分屏跟着**源屏**走
        （源屏是主屏 ⇒ 左列；源屏是独立屏 ⇒ 右列；源屏本身也是 copy/split 时递归）。
        """
        _mw = self._mw
        import output_model as _om
        # #10：返回的是**列内的 QSplitter**（块的真正容器），不再是 QVBoxLayout
        left = getattr(_mw, "_blocks_vsplit_left", None) or getattr(
            _mw, "_multi_col_left", None)
        right = getattr(_mw, "_blocks_vsplit_right", None) or getattr(
            _mw, "_multi_col_right", None)
        if left is None or right is None:
            return left or right
        s = screen or {}
        main = _om.main_screen(cfg)
        main_id = str((main or {}).get("id") or "")
        seen = set()
        cur = s
        for _ in range(8):
            t = str(cur.get("type") or "")
            cid = str(cur.get("id") or "")
            if cid in seen:
                break
            seen.add(cid)
            if t == "main":
                return left
            if t == "independent":
                return right
            src = _om.source_screen(cfg, cur)
            if not src or str(src.get("id")) == cid:
                # 没有源屏（脏数据）⇒ 主屏的跟随者归左列，其余归右列
                return left if cid == main_id else right
            cur = src
        return right

    def _screen_block_info(self, cfg, screen):
        """块头那一行：`名字 · 类型 · 分辨率`（S5 #9：挪到图层栈标题行上）。"""
        _mw = self._mw
        try:
            import output_model as _om
            w, h = _om.effective_size(cfg, screen)
            nm = str(screen.get("name") or screen.get("id") or "")
            t = _om.TYPE_LABELS.get(screen.get("type"), "")
            return "%s · %s · %dx%d" % (nm, t, w, h)
        except Exception:                                          # noqa: BLE001
            return str((screen or {}).get("name") or "")

    def _snapshot_layer_panel_style(self, panel):
        """进入多屏块前保存普通演出台图层栈的样式，退出时原样还原。"""
        _mw = self._mw
        try:
            if panel is None or getattr(panel, "_stage_style_snapshot", None) is not None:
                return
            lay = panel.layout()
            hdr = lay.itemAt(0).layout() if lay is not None else None
            kids = []
            if hdr is not None:
                for i in range(hdr.count()):
                    w = hdr.itemAt(i).widget()
                    if w is not None:
                        kids.append((w, w.minimumHeight(), w.maximumHeight(),
                                     w.minimumWidth(), w.maximumWidth()))
            m = lay.contentsMargins() if lay is not None else None
            hm = hdr.contentsMargins() if hdr is not None else None
            panel._stage_style_snapshot = {
                "title": panel.title.text(),
                "tip": panel.title.toolTip(),
                "margins": (m.left(), m.top(), m.right(), m.bottom()) if m is not None else None,
                "spacing": lay.spacing() if lay is not None else None,
                "hdr_margins": (hm.left(), hm.top(), hm.right(), hm.bottom()) if hm is not None else None,
                "hdr_spacing": hdr.spacing() if hdr is not None else None,
                "kids": kids,
            }
        except Exception:                                      # noqa: BLE001
            pass

    def _restore_layer_panel_style(self, panel):
        """还原 `_snapshot_layer_panel_style()` 保存的普通演出台样式。"""
        _mw = self._mw
        snap = getattr(panel, "_stage_style_snapshot", None) if panel is not None else None
        if not snap:
            return
        try:
            panel.title.setText(snap.get("title") or "")
            panel.title.setToolTip(snap.get("tip") or "")
            lay = panel.layout()
            if lay is not None and snap.get("margins"):
                lay.setContentsMargins(*snap["margins"])
                if snap.get("spacing") is not None:
                    lay.setSpacing(int(snap["spacing"]))
            hdr = lay.itemAt(0).layout() if lay is not None else None
            if hdr is not None:
                if snap.get("hdr_margins"):
                    hdr.setContentsMargins(*snap["hdr_margins"])
                if snap.get("hdr_spacing") is not None:
                    hdr.setSpacing(int(snap["hdr_spacing"]))
            for w, min_h, max_h, min_w, max_w in snap.get("kids") or []:
                try:
                    w.setMinimumHeight(min_h); w.setMaximumHeight(max_h)
                    w.setMinimumWidth(min_w); w.setMaximumWidth(max_w)
                except Exception:                              # noqa: BLE001
                    pass
            try:
                panel.title.removeEventFilter(_mw)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                delattr(panel.title, "_multi_screen_id")
            except Exception:                                  # noqa: BLE001
                pass
            panel.screen_id = None
            if getattr(panel, "btn_reuse", None) is not None:
                panel.btn_reuse.setVisible(False)
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            try:
                panel._stage_style_snapshot = None
            except Exception:                                  # noqa: BLE001
                pass

    def _make_screen_block(self, s, cfg, all_ids, panel):
        """一块 = 外框(该屏边框色) + 该屏自己的图层栈（S5 #8/#9：不再有独立块头行）。

        ★ #8：块头原来的「图层…」「选中此屏」都删了 —— 「使用的图层」挪进「⋯」打开的
          屏幕设置对话框；选中改为**点块体/标题**触发。
        ★ #9：`名字·类型·分辨率` 这一行挪到图层栈标题那一行（替换掉原来那句
          "图层（越靠上显示越靠上）" 的提示）。
        """
        _mw = self._mw
        import output_model as _om
        sid = str(s.get("id") or "")
        is_copy = str(s.get("type")) == "copy"
        if panel is not None:
            _mw._snapshot_layer_panel_style(panel)
        blk = _BorderFrame(bg_token="panel")
        blk.setObjectName("multiScreenBlock")
        blk.setFrameShape(QFrame.NoFrame)
        blk._panel_ref = panel
        # ★ 纵向必须是 Expanding：`Fixed` 会让 sizeHint 焊死块高，父 splitter 拉不大
        #   （实测块永远停在 min 150、且在 splitter 里被居中）。
        blk.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        blk._screen_id = sid
        blk._multi_screen_id = sid          # eventFilter：点块体 ⇒ 选中该屏
        v = QVBoxLayout(blk)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(2)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        if panel is not None:
            # ① 标题行改成"屏幕信息"（并删掉"越靠上显示越靠上"的提示）
            try:
                panel.title.setText(_mw._screen_block_info(cfg, s))
                panel.title.setToolTip(T("点这里选中这块屏幕"))
                panel.title._multi_screen_id = sid
                panel.title.installEventFilter(_mw)
                panel.title.setCursor(Qt.PointingHandCursor)
            except Exception:                                     # noqa: BLE001
                pass
            # ② ★ #9（team-lead 定案）：块头右侧的「⋯」**删除**。
            #    唯一入口改为**预览右键 →「屏幕设置…」**（`OutputPreview._show_menu`
            #    里已有该项，且对复制/切分屏置灰，行为一致）。
            try:
                bar = panel.layout().itemAt(0).layout()
                old_btn = getattr(panel, "_btn_edit", None)
                if old_btn is not None:
                    bar.removeWidget(old_btn)
                    old_btn.deleteLater()
                    panel._btn_edit = None
            except Exception:                                     # noqa: BLE001
                pass
            # ③ 块头压矮：工具条行高从 ~36 降到 ~26（≤ 原来的 0.8），边距/间距同步收紧
            try:
                hdr = panel.layout().itemAt(0).layout()
                hdr.setContentsMargins(2, 0, 2, 0)
                hdr.setSpacing(2)
                for _i in range(hdr.count()):
                    _w = hdr.itemAt(_i).widget()
                    if _w is not None:
                        _w.setFixedHeight(24)
                        # 全局 QSS 的 QPushButton min-height:26+padding 会把 24px
                        # 的块头按钮撑出分配区，按钮底部/文字被裁；块头按钮改用紧凑
                        # 内边距并取消额外 min-height，与 24px 行高一致。
                        if isinstance(_w, QPushButton):
                            _w.setStyleSheet(
                                "QPushButton{min-height:0;max-height:22px;padding:0 8px;}")
                panel.layout().setContentsMargins(2, 1, 2, 1)
                panel.layout().setSpacing(1)
                blk.layout().setContentsMargins(2, 1, 2, 1)
            except Exception:                                     # noqa: BLE001
                pass
            # ★ BUG-B（QA 抓到）：`_panel_for_screen()` **永远**返回一个 panel（哪怕 0 行），
            #   所以下面 `else:` 里那句占位提示**永远走不到** ⇒ 新建独立屏是一块纯空框，
            #   只有标题、一个字都不解释。这里在图层栈**上方**加一条灰字提示，
            #   由 `_refresh_block_styles()` 按 rows 数决定显隐。
            _hint = QLabel(T("该屏还没有图层 —— 点「+ 图层」新建，或点「复用」引用已有图层"))
            _hint.setWordWrap(True)
            _hint.setStyleSheet("color:#8a8a8a;font-size:11px;padding:2px 4px;")
            _hint.setVisible(len(getattr(panel, "rows", []) or []) == 0)
            blk._empty_hint = _hint
            # 这块栈属于哪块屏（「+ 图层」与「复用」据此操作这一屏）
            try:
                panel.screen_id = sid
                if getattr(panel, "btn_reuse", None) is not None:
                    _editable_n = sum(
                        1 for _sc in ((cfg or {}).get("screens") or [])
                        if str(_sc.get("type") or "") in ("main", "independent"))
                    panel.btn_reuse.setVisible(
                        str(s.get("type") or "") in ("main", "independent") and _editable_n >= 2)
            except Exception:                                     # noqa: BLE001
                pass
            body.addWidget(_hint)
            body.addWidget(panel, 1)
        else:
            ph = QLabel(T("该屏没有可显示的图层（在「⋯ → 使用的图层」里勾选）"))
            ph.setWordWrap(True)
            ph.setStyleSheet("color:#888;font-size:11px;")
            body.addWidget(ph)
        blk._placeholder = None
        v.addLayout(body, 1)
        return blk, body

    def _toggle_screen_layer(self, screen, lid, on):
        """独立屏的"使用的图层"勾选（用户第 10 条：块内就能改，不是只读列表）。"""
        _mw = self._mw
        try:
            import output_model as _om
            cfg = _mw.output_studio.active_config()
            all_ids = [l.lid for l in _mw.engine.layers]
            cur = set(_om.effective_layers(cfg, screen, all_ids))
            if on:
                cur.add(lid)
            else:
                cur.discard(lid)
            _new_layers = [x for x in all_ids if x in cur]
            screen["layers"] = _new_layers
            _prune = getattr(_mw, "_prune_screen_layer_state", None)
            if callable(_prune):
                _prune(screen, _new_layers)
            _mw.output_studio.apply()
        except Exception:                                         # noqa: BLE001
            pass

    def _on_block_vsplit_moved(self, *_a):
        """#10：用户拖过**块之间**的分隔条 ⇒ 记住尺寸，之后不再自动改块高。

        实现要点：自动分配是靠 `setFixedHeight` 把每块钉死；固定高度会**锁死**
        QSplitter 的拖拽（min==max）。所以一旦用户拖了，就把所有块的固定高度释放
        （min 120 / max 无限），改由 splitter 的 sizes 记住比例。
        """
        _mw = self._mw
        # ⚠ 必须**幂等**：每次拖都要重新记比例（否则第二次拖不改比例）；
        #   "释放固定高度"重复执行无害。
        _mw._blocks_split_user_set = True
        _mw._record_block_ratios()
        # ★ 关键：块被 `setFixedHeight` 钉死后，QSplitter 的 maximumHeight 会跟着变成
        #   "子块高之和"（实测 386）⇒ 之后无论块区多大，splitter 都不再长、`setSizes`
        #   永远被夹回下限。所以拖拽一开始就要**把 splitter 自己也解锁**。
        for vs in (getattr(_mw, "_blocks_vsplit_left", None),
                   getattr(_mw, "_blocks_vsplit_right", None)):
            if vs is None:
                continue
            try:
                vs.setMinimumHeight(0)
                vs.setMaximumHeight(16777215)
            except Exception:                                      # noqa: BLE001
                pass
        # 只**放开上限**（固定高会锁死拖拽），下限 150（team-lead 定的硬底）：
        #   · 默认没拖过时仍由 `_fit_block_height` 钉死 ⇒ "三块全可见"不变
        #   · 拖过之后不再被自动改；splitter 记住 sizes
        # ⚠ 已知未达标：拖过之后再改行高，块会被压到最小 120（见报告）。
        for _sid, blk, _body in getattr(_mw, "_multi_blocks", []):
            try:
                blk.setMinimumHeight(150)
                blk.setMaximumHeight(16777215)
            except Exception:                                      # noqa: BLE001
                pass
        # 布局会在本轮事件处理里回落（splitter 高度被重算）⇒ 下一轮再施加一次 sizes
        try:
            _snap = {id(vs): list(vs.sizes()) for vs in (
                getattr(_mw, "_blocks_vsplit_left", None),
                getattr(_mw, "_blocks_vsplit_right", None)) if vs is not None}

            def _reapply():
                for _vs in (getattr(_mw, "_blocks_vsplit_left", None),
                            getattr(_mw, "_blocks_vsplit_right", None)):
                    if _vs is None:
                        continue
                    sz = _snap.get(id(_vs))
                    if sz:
                        try:
                            _vs.setSizes(sz)
                        except Exception:                          # noqa: BLE001
                            pass
            from PySide6.QtCore import QTimer as _QT
            _QT.singleShot(0, _reapply)
        except Exception:                                          # noqa: BLE001
            pass

    def _block_sid(self, wdg):
        _mw = self._mw
        for sid, blk, _body in getattr(_mw, "_multi_blocks", []):
            if blk is wdg:
                return sid
        return ""

    def _record_block_ratios(self):
        """记下用户拖出来的**比例**（不是绝对高度）。⑥(B) 的第一步。"""
        _mw = self._mw
        ratios = {}
        for vs in (getattr(_mw, "_blocks_vsplit_left", None),
                   getattr(_mw, "_blocks_vsplit_right", None)):
            if vs is None:
                continue
            sz = [max(0, int(x)) for x in vs.sizes()]
            tot = sum(sz)
            if tot <= 0:
                continue
            for i, cur in enumerate(sz):
                w = vs.widget(i)
                sid = _mw._block_sid(w) if w is not None else ""
                if sid:
                    ratios[sid] = cur / float(tot)
        _mw._blocks_split_ratio = ratios

    @staticmethod
    def _distribute_by_ratio(weights, target, lo=150, hi=320, rounds=3):
        """按权重把 `target` 分给 n 个槽，每槽夹在 [lo, hi]，余量/超量二次分配。

        做法（team-lead 定的口径）：每一轮按当前"未夹住"的权重分一次；只要有槽越界，
        就先把**越界最多**的那个夹到边界、从预算里扣掉，再重分一轮（最多 rounds 轮）。
        ⚠ 必须"夹一个、重算一次"：若在同一轮里先扣掉一块再用旧权重继续算，
          剩下的槽会算偏、余量发不出去（实测 [320,150,150] 就是那个 bug）。
        """
        n = len(weights)
        if n <= 0:
            return []
        w = [max(0.0, float(x)) for x in weights]
        if sum(w) <= 0:
            w = [1.0] * n
        sizes = [None] * n
        free = list(range(n))
        remaining = float(target)
        for _ in range(int(rounds) * n + 2):
            if not free:
                break
            fw = sum(w[i] for i in free) or 1.0
            alloc = {i: remaining * w[i] / fw for i in free}
            viol = [i for i in free if alloc[i] < lo or alloc[i] > hi]
            if not viol:
                for i in free:
                    sizes[i] = alloc[i]
                free = []
                break
            worst = max(viol, key=lambda k: abs(alloc[k] - (lo if alloc[k] < lo else hi)))
            if alloc[worst] < lo:
                sizes[worst] = lo
                remaining -= lo
            else:
                sizes[worst] = hi
                remaining -= hi
            free.remove(worst)
        if free:                       # 兜底（理论上到不了）
            share = max(lo, min(hi, remaining / max(1, len(free))))
            for i in free:
                sizes[i] = share
        return [int(round(max(lo, min(hi, x)))) for x in sizes]

    def _natural_block_h(self, blk):
        """该块的**自然高度**（与 `_fit_block_height` 同一口径）。"""
        _mw = self._mw
        try:
            ps = blk.findChildren(LayerStackPanel)
            panel = ps[0] if ps else None
            rows = len(getattr(panel, "rows", []) or []) if panel is not None else 0
            cell = int(getattr(panel, "cell_h", 58) or 58) if panel is not None else 58
        except Exception:                                          # noqa: BLE001
            rows, cell = 0, 58
        return max(150, min(320, 36 + 8 + rows * (cell + 2)))

    def _apply_block_ratios(self):
        """⑥(B)：行高等变化后，按**用户拖出的比例**把块高落到新的目标总额。

        target_total = min(Σ自然高, 块区可用高 × 0.62)；每块 clamp 到 [150, 320]，
        被夹住产生的余量按未夹块的比例再分配（最多 3 轮）。
        """
        _mw = self._mw
        if not getattr(_mw, "_blocks_split_user_set", False):
            return
        ratios = getattr(_mw, "_blocks_split_ratio", None) or {}
        if not ratios:
            return
        sa = getattr(_mw, "_multi_blocks_scroll", None)
        try:
            view_h = int(sa.viewport().height()) if sa is not None else 0
        except Exception:                                          # noqa: BLE001
            view_h = 0
        for vs in (getattr(_mw, "_blocks_vsplit_left", None),
                   getattr(_mw, "_blocks_vsplit_right", None)):
            if vs is None or vs.count() <= 0:
                continue
            blocks = [vs.widget(i) for i in range(vs.count())]
            sids = [_mw._block_sid(b) for b in blocks]
            wts = [float(ratios.get(sid, 0.0)) for sid in sids]
            if sum(wts) <= 0:                       # 没有比例（新块）⇒ 等分
                wts = [1.0] * len(blocks)
            nat = [_mw._natural_block_h(b) for b in blocks]
            cap = int(view_h * 0.62) if view_h > 0 else sum(nat)
            target = max(150 * len(blocks), min(sum(nat), cap))
            sizes = _mw._distribute_by_ratio(wts, target)
            try:
                vs.setSizes(sizes)
            except Exception:                                      # noqa: BLE001
                pass

    def _on_blocks_split_moved(self, *_a):
        """用户手拖过分隔条 ⇒ 记住"别再自动改"（屏幕数变化时才会强制重排）。

        ★ U1（用户第 1 条）：拖完**必须重算主屏块高度**，否则"铺满左列"只在重建时生效一次，
          拖一下分隔条主屏块就只占左列上半、下面空着。
        """
        _mw = self._mw
        _mw._blocks_split_user_set = True
        _mw._fill_main_block()

    def _fill_main_block(self):
        """左列只有 1 块（主屏）时，把它撑到左列可视高度（U1）。

        独立于 `_auto_size_blocks_split()`，因为它要在**任何高度变化**后都跑：
        拖末尾分隔条 / 改行高 / 窗口 resize / 进出多屏。
        """
        _mw = self._mw
        try:
            left = [b[1] for b in getattr(_mw, "_multi_blocks", [])
                    if getattr(b[1], "_multi_col", "right") == "left"]
            if len(left) != 1:
                return
            # ⚠ 这里必须用**块区可视高度**（scroll viewport），不能用列控件自身高度：
            #   列的高度是由块高度撑出来的（循环依赖），窗口变大时它不会跟着变 ⇒
            #   "铺满"永远停在第一次的值（实测窗口 720/900/1080 都是 624）。
            sa = getattr(_mw, "_multi_blocks_scroll", None)
            col_h = int(sa.viewport().height()) if sa is not None else 0
            if col_h <= 0:
                col_h = int(_mw._multi_col_left_w.height())
            if col_h <= 0:
                return
            h = max(190, col_h - 4)          # 4px 给列内边距/分栏手柄取整
            vs = getattr(_mw, "_blocks_vsplit_left", None)
            if vs is not None and vs.count() == 1:
                if abs(int(vs.sizes()[0]) - h) > 2:
                    vs.setSizes([h])         # ★ 方案 B：用 sizes，不再 setFixedHeight
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("_fill_main_block", e)

    def _on_blocks_cols_moved(self, *_a):
        """用户拖动过左右分栏 ⇒ 之后不再自动等宽（切配置/进出多屏时复位）。"""
        _mw = self._mw
        _mw._blocks_cols_user_set = True

    def _on_blocks_split_config_switch(self, *_a):
        """切输出配置：复位"用户手拖过"的标记，但**不**动当前尺寸（用户拖的就保留）。"""
        _mw = self._mw
        _mw._blocks_split_user_set = False
        _mw._blocks_split_ratio = None         # ⑥：比例也清空（回到自动）
        _mw._blocks_cols_user_set = False      # 左右分栏同理（下次重建会等比复位）
        # #10：复位后重新按自然高度钉一遍（用户拖过的块之前被释放成 min120/无上限）
        try:
            for _sid, blk, _body in getattr(_mw, "_multi_blocks", []):
                ps = blk.findChildren(LayerStackPanel)
                _mw._fit_block_height(blk, ps[0] if ps else None)
            _mw._auto_size_blocks_split()
        except Exception:                                          # noqa: BLE001
            pass

    def _auto_size_blocks_split(self, force=False):
        """按块数自动分配「图层块区 : 预览工作区」的高度。

        ★ 用户诉求：「有几个屏下面就有几份配置」—— 打开就得看得见，不能默认只露一块半。
        规则（team-lead 定案 + 实测校准，页面高 902 / 分隔条 4px 时）：
          need = Σ块高 + 间距×(n-1) + 块区边框 + 上下边距
          · need ≤ 预算（= 页面 − 预览下限 35%）⇒ 块区 = need，**全部块完整可见、不用滚**
          · need 略超预算且块数少 ⇒ **轻微压缩块高**（≥170）让它放得下（1~2px 级，看不出来）
          · 再不行 ⇒ 块区 = 页面 62% 封顶，剩下的靠块区纵向滚动
        ⚠ 用户手拖过（`_blocks_split_user_set`）就不自动改，除非 `force=True`
          （进入多屏、屏幕数变化）。
        """
        _mw = self._mw
        sp = getattr(_mw, "_multi_bottom_split", None)
        if sp is None or not getattr(_mw, "_multi_blocks", None):
            return
        if getattr(_mw, "_blocks_split_user_set", False) and not force:
            return
        total = int(sp.height() or 0)
        if total <= 40:
            total = int(getattr(_mw, "_multi_page", sp).height() or 0)
        if total <= 40:
            total = 800                       # 还没布局（首次构建）时的兜底
        page_h = int(getattr(_mw, "_multi_page", sp).height() or total) or total
        # QSplitter 会按「总高 − 分隔条厚度」归一化 sizes ⇒ 必须先用 avail 算
        try:
            avail = max(160, total - int(sp.handleWidth()))
        except Exception:                                         # noqa: BLE001
            avail = max(160, total - 6)
        sa = _mw._multi_blocks_scroll
        try:
            extra = max(0, int(sa.height()) - int(sa.viewport().height())) or 2
        except Exception:                                         # noqa: BLE001
            extra = 2
        gap = 6
        # 块现在是**两列** ⇒ need = max(左列总高, 右列总高) + 间距 + 边框 + 边距
        def _col_need(lst):
            if not lst:
                return 0
            hs = [max(1, int(b.height())) for b in lst]
            return sum(hs) + gap * (len(hs) - 1)
        left_lst = [b[1] for b in _mw._multi_blocks
                    if getattr(b[1], "_multi_col", "right") == "left"]
        right_lst = [b[1] for b in _mw._multi_blocks
                     if getattr(b[1], "_multi_col", "right") == "right"]
        gap_total = extra + 4
        need = max(_col_need(left_lst), _col_need(right_lst)) + gap_total
        # 预览至少留 35% 页面高（team-lead 验收口径）
        budget = avail - int(page_h * 0.35)
        cap_hard = int(avail * 0.62)
        if need > budget:
            # ★ P0 BUG-1 修复（原代码是单列时代的：`per = ...// max(1, n)` 里 n 从未定义，
            #   且 `need = sum(hh)` 是单列求和口径）。现在按列把块压到 per，并真正
            #   通过列内 QSplitter.setSizes 落地（以前只改 min/max，等于没压）。
            def _compress(vs, lst):
                cnt = len(lst)
                if not cnt or vs is None:
                    return
                per = (budget - gap_total - gap * (cnt - 1)) // cnt
                if per < 170:                 # 压太狠就不压，交给纵向滚动
                    return
                try:
                    vs.setSizes([max(150, int(per))] * cnt)
                except Exception:                          # noqa: BLE001
                    pass
            _compress(getattr(_mw, "_blocks_vsplit_left", None), left_lst)
            _compress(getattr(_mw, "_blocks_vsplit_right", None), right_lst)
            # 压缩后不再按旧的自然高度估算，否则块区仍会拿回原高度
            need = min(need, budget)
        area = need if need <= budget else cap_hard
        # ★ T1 #3（用户第 3 条）：左列只有主屏一块时，让它**占满左列**（与右列最高的块齐平或撑满），
        #   不要只占一半、下面留空。切分/复制屏不再建块之后左列通常就只剩主屏这一块。
        # 左列单块的"铺满"改由 `_fill_main_block()` 用 setSizes 完成（见该函数）
        # U1：块区高度定完后再按"左列实际可视高"兜一次（等比/拖分隔条两种来源都覆盖）
        _mw._fill_main_block()
        # 块区最小高：1 块时就是它自己的自然高度（不硬撑 220），多块才用 220 兜底
        try:
            sa.setMinimumHeight(min(220, max(120, area)))
        except Exception:                                         # noqa: BLE001
            pass
        # ★ #10 前置（team-lead 定）：删掉单块时代的 `min(need, 220)` 夹取。
        #   它把"最多给 220"套到了**多块**场景 ⇒ 3 块 need≈570 也只拿到 220 量级，
        #   块区永远偏小、用户拖大也受牵制。原设计意图就是：**装得下就全给，装不下才封顶**。
        #   1 块时 need = 该块自然高度（~190）⇒ area=190，不硬撑，与旧行为一致。
        area = min(need, max(160, budget))
        try:
            sp.setSizes([max(1, avail - area), area])
        except Exception:                                         # noqa: BLE001
            pass

    def _on_panel_row_height(self, h):
        """某块（用户手动）改了行高 ⇒ 广播给其它块 + 重算每块的固定高度。

        ⚠ 用 `_rh_guard` 防环：同步时用 `save=False`，那条路径不会再 emit。
        """
        _mw = self._mw
        if getattr(_mw, "_rh_guard", False):
            return
        _mw._rh_guard = True
        try:
            h = int(h)
            for p in _mw._layer_panels():
                try:
                    if int(getattr(p, "cell_h", h)) != h:
                        p.apply_row_height(h, save=False)
                except Exception:                                 # noqa: BLE001
                    continue
            for _sid, blk, _body in getattr(_mw, "_multi_blocks", []):
                try:
                    ps = blk.findChildren(LayerStackPanel)
                    _mw._fit_block_height(blk, ps[0] if ps else None)
                except Exception:                                 # noqa: BLE001
                    continue
            # 行高变了 ⇒ 块高变了 ⇒ 块区高度重算（用户没手拖过时）
            _mw._auto_size_blocks_split()
            # ⑥(B)：用户手拖过 ⇒ 按他拖出的**比例**把块高落到新的目标总额
            _mw._apply_block_ratios()
        finally:
            _mw._rh_guard = False

    def _flush_pending(self):
        """落地所有延后合并的 UI 重活（幂等：没 pending 就什么都不做）。"""
        _mw = self._mw
        try:
            t = getattr(_mw, "_sel_timer", None)
            if t is not None and t.isActive():
                t.stop()
                _mw._flush_studio_selection()
        except Exception:                                          # noqa: BLE001
            pass
        try:
            st = getattr(_mw, "output_studio", None)
            fn = getattr(st, "_flush_geometry_apply", None)
            if callable(fn):
                fn()
        except Exception:                                          # noqa: BLE001
            pass

    def _rebuild_multi_blocks(self, force=False):
        """按当前配置的屏幕列表生成/刷新 N 块（屏幕数量/过滤集变了才重建控件）。"""
        _mw = self._mw
        if not _mw._multi_ui_active():
            return
        st = getattr(_mw, "output_studio", None)
        lay = getattr(_mw, "_multi_blocks_lay", None)
        if st is None or lay is None:
            return
        cfg = st.active_config()
        screens = list((cfg or {}).get("screens") or [])
        sig = tuple(str(s.get("id")) for s in screens)
        # 过滤集也进签名：某屏"使用的图层"勾选变了 ⇒ 必须重建它那块
        # ★ 复制屏/切分屏**跟随源屏** ⇒ 类型和源屏变了也要重建（否则过滤集是旧的：
        #   把复制屏的源从主屏改成独立屏，块里的行数不会变）。
        filt_sig = tuple(
            (str(s.get("id")), str(s.get("type")), str(s.get("source_id") or ""),
             tuple(str(x) for x in (s.get("layers") or []))
             if s.get("layers") is not None else None)
            for s in screens)
        sig_all = (sig, filt_sig)
        # 屏幕**数量**变了 ⇒ 必须重新自动分配块区高度（哪怕用户之前手动拖过）
        _prev = _mw._multi_block_sig
        _prev_n = len(_prev[0]) if (isinstance(_prev, tuple) and len(_prev) == 2) else 0
        count_changed = (_prev_n != len(sig))
        if not force and sig_all == _mw._multi_block_sig and _mw._multi_blocks:
            # 只是选中屏变了 / 数据刷新：样式刷一下，别重建控件（避免闪烁）
            _mw._refresh_block_styles(cfg)
            return
        _mw._multi_block_sig = sig_all
        # 不是"数量变了"（切配置 / 改某屏过滤集）⇒ **保留**用户手拖的块区高度；
        # 只有屏幕数量变化才重新自动分配。
        if count_changed:
            _mw._blocks_split_user_set = False
        # ★ T1 #2（用户第 2 条）：**切分屏 / 复制屏不建块** —— 它们的内容跟随源屏，
        #   本来就没有自己的图层。只在右键「屏幕设置…」里改名/改源/UV。
        block_screens = [sc for sc in screens
                         if str(sc.get("type")) in ("main", "independent")]
        block_ids = set(str(sc.get("id")) for sc in block_screens)
        # 不再给块/已删掉的屏：它的图层栈要销毁（别让 N 个栈无限堆积）
        for sid in list(_mw._screen_panels.keys()):
            if sid not in block_ids:
                p = _mw._screen_panels.pop(sid, None)
                if p is not None:
                    try:
                        p.setParent(None)
                        p.deleteLater()
                    except Exception:                             # noqa: BLE001
                        pass
        try:
            _mw.layers_panel.setParent(None)      # 先摘出来，别被下面的删除带走
        except Exception:                                         # noqa: BLE001
            pass
        _mw._multi_blocks = []
        for col in (getattr(_mw, "_blocks_vsplit_left", None),
                    getattr(_mw, "_blocks_vsplit_right", None)):
            if col is None:
                continue
            # ★ 必须"先 setParent(None) 立即脱离 splitter，再 deleteLater 回收"：
            #   只 deleteLater 是**延迟销毁** ⇒ 下一次重建时旧块还挂在 splitter 里
            #   ⇒ 块数 4 ≠ 屏数 3，`setSizes` 长度对不上，块高全乱（用户看到"多一块空壳"）。
            #   反过来只 setParent(None) 不 deleteLater 会漏内存。
            while col.count():
                w = col.widget(0)
                if w is None:
                    break
                w.setParent(None)      # 立即从 splitter 移除 —— 这一步是关键
                w.deleteLater()        # 内存回收交给事件循环
        all_ids = [l.lid for l in _mw.engine.layers]
        # ★ 主屏一次性绑定：老配置里主屏没有 `layers` ⇒ 把"当时全部图层"固化下来
        #   （否则在独立屏新建的层会同时冒到主屏 —— 正是用户否掉的行为）
        try:
            import output_model as _om_b
            if _om_b.bind_main_layers(cfg, all_ids):
                _mw.cfg.save()
        except Exception as e:                                    # noqa: BLE001
            _mw._log_ui_error("_rebuild_multi_blocks.bind_main_layers", e)
        for s in block_screens:
            panel = _mw._panel_for_screen(s, cfg)
            blk, body = _mw._make_screen_block(s, cfg, all_ids, panel)
            _mw._multi_blocks.append((str(s.get("id")), blk, body))
            _mw._fit_block_height(blk, panel)      # ★ 高度=该块自然高度
            col = _mw._block_column(s, cfg)
            blk._multi_col = "left" if col is getattr(
                _mw, "_blocks_vsplit_left", None) else "right"
            col.addWidget(blk)                      # QSplitter.addWidget（高度由固定高/sizes 决定）
        # ★ 方案 B：没拖过 ⇒ sizes = 各块 natural（三块全可见就靠这个，不再依赖 fixed 高度）
        if not getattr(_mw, "_blocks_split_user_set", False):
            for vs in (getattr(_mw, "_blocks_vsplit_left", None),
                       getattr(_mw, "_blocks_vsplit_right", None)):
                if vs is None or vs.count() <= 0:
                    continue
                nat = [_mw._natural_block_h(vs.widget(i)) for i in range(vs.count())]
                try:
                    # ★ 差异补到最后一列：QSplitter 在 Σsizes < 高度时会把子项**居中**，
                    #   补满后没有富余，块就自然贴顶排（实测 y=165 居中就是这个原因）。
                    try:
                        _h = int(vs.height() or 0)
                        _n = len(nat)
                        if _h > 0 and _n > 0:
                            _gap = vs.handleWidth() * max(0, _n - 1)
                            _diff = _h - sum(nat) - _gap
                            if _diff > 0:
                                # 差额只补给**最后一块**：前面的块保持自己的 natural
                                # （改行高才看得出变化）；若按比例摊到所有块，块高会变成
                                # "列高/块数"，行高再怎么改都不动（实测 [309,309] 卡死）。
                                nat[-1] += _diff
                    except Exception:                          # noqa: BLE001
                        pass
                    # splitter 自身撑满列高（**只管 splitter，不碰子块**）：
                    # 否则它的高度只等于子块 sizeHint 之和，setSizes 没有富余可分配。
                    colh = int(vs.parentWidget().height()) if vs.parentWidget() else 0
                    if colh > 0:
                        vs.setMinimumHeight(max(sum(nat), colh - 4))
                    vs.setSizes(nat)
                except Exception:                              # noqa: BLE001
                    pass
        # 没被用户拖过 ⇒ 两列等比（用户拖过就保留他的比例）
        try:
            if not getattr(_mw, "_blocks_cols_user_set", False):
                _mw._blocks_cols_split.setSizes([1, 1])
        except Exception as e:                                    # noqa: BLE001
            _mw._log_ui_error("_rebuild_multi_blocks.cols_equal", e)
        _mw._refresh_block_styles(cfg)
        # 新建/复用后的栈马上刷新行头（名称/独立眼/Solo/🔗N屏徽章）与播放高亮
        _mw._layers_call("refresh_header")
        _mw._layers_call("refresh_playing")
        # ★ 块区高度按块数重新分配（数量变了强制；手拖过则按比例还原）
        if _mw._blocks_split_user_set and not count_changed:
            _mw._apply_block_ratios()
        else:
            _mw._auto_size_blocks_split(force=count_changed)

    def _refresh_block_styles(self, cfg):
        """每块描自己的边框色；选中的那块加粗 + 名字前打勾。"""
        _mw = self._mw
        import output_model as _om
        st = getattr(_mw, "output_studio", None)
        sid = str(getattr(st, "selected_id", "") or "") if st is not None else ""
        for bid, blk, _body in getattr(_mw, "_multi_blocks", []):
            s = _om.screen_by_id(cfg, bid) or {}
            col = _om.effective_color(cfg, s)
            sel = (bid == sid)
            # 自绘圆角底色与 1px/3px 边框：彻底避免切屏时两棵图层块子树触发 Qt 全量 re-polish。
            try:
                if hasattr(blk, "set_border_style"):
                    blk.set_border_style(col, width=(3 if sel else 1), radius=5,
                                         bg=theme.V("panel"))
                else:
                    _css = ("QFrame#multiScreenBlock{border:%dpx solid %s;border-radius:5px;"
                            "background:%s;}" % (3 if sel else 1, col, theme.V("panel")))
                    if getattr(blk, "_css_cache", None) != _css:
                        blk._css_cache = _css
                        blk.setStyleSheet(_css)
            except Exception:                                     # noqa: BLE001
                pass
            try:
                info = _mw._screen_block_info(cfg, s)
                _panel = getattr(blk, "_panel_ref", None)
                if _panel is None:
                    ps = blk.findChildren(LayerStackPanel)
                    _panel = ps[0] if ps else None
                if _panel is not None:
                    _t = ("✔ " if sel else "") + info
                    if _panel.title.text() != _t:      # ★ 文本没变就别 setText（触发重排）
                        _panel.title.setText(_t)
                # ★ BUG-B：0 行时显示"还没有图层"的灰字提示，有行就藏起来
                _h = getattr(blk, "_empty_hint", None)
                if _h is not None:
                    _want_hint = (_panel is None or len(getattr(_panel, "rows", []) or []) == 0)
                    if _h.isVisible() != _want_hint:
                        _h.setVisible(_want_hint)
            except Exception:                                     # noqa: BLE001
                pass

    def _restore_stage_panels(self):
        """把图层栈/素材库/右侧设置放回正常演出台的原始位置。"""
        _mw = self._mw
        # ★ 2026-11-21（用户：浮动素材库偶尔自己关掉）：
        #   退出多屏时 `_detach_library_from_float()` 会顺手 hide 浮窗。
        #   浮窗此刻若是开着的，退出多屏后必须原样留着，不能替用户关。
        _keep_float = False
        try:
            _lf = getattr(_mw, "_lib_float", None)
            _keep_float = bool(_lf is not None and _lf.isVisible())
        except Exception:                                          # noqa: BLE001
            _keep_float = False
        # ★ 用户第 5 条：素材库可能正躺在浮动窗口里 ⇒ 先从那个布局里摘出来，
        #   否则它会被"加到第二个布局"而残留在浮动窗口（关窗后素材库就没了）。
        _mw._detach_library_from_float()
        # ★ 用户第 10 条：多屏模式下每块屏各有一个图层栈 ⇒ 退出时把**额外**的栈销毁，
        #   并把主屏那份的过滤清掉（单屏演出台必须显示**全部**图层）。
        for sid, p in list(getattr(_mw, "_screen_panels", {}).items()):
            try:
                p.setParent(None)
                p.deleteLater()
            except Exception:                                     # noqa: BLE001
                pass
        _mw._screen_panels = {}
        _mw._multi_block_sig = ()
        _mw._blocks_split_user_set = False     # 退出多屏：手拖标记复位
        _mw._blocks_cols_user_set = False      # 左右分栏比例也复位（下次进多屏回到 1:1）
        # ★ 2026-11-11（用户：独立屏幕的图层会加到单屏这边，不应该）：
        #   先清 screen_id 再按主屏 `layers` 收紧过滤，避免复用徽章/按屏眼状态残留到单屏。
        try:
            _mw.layers_panel.screen_id = None
        except Exception:                                      # noqa: BLE001
            pass
        _mw._apply_single_stage_layer_filter()
        try:
            # 图层栈可能正躺在某块图层配置块的布局里 ⇒ 先从所有块里摘掉再搬走
            for _bid, _blk, body in getattr(_mw, "_multi_blocks", []):
                try:
                    body.removeWidget(_mw.layers_panel)
                except Exception:                                 # noqa: BLE001
                    pass
            _mw.layers_panel.setParent(None)
        except Exception:
            pass
        try:
            _mw._stage_left_split.insertWidget(0, _mw.layers_panel)
            _mw._stage_left_split.setSizes([430, 380])
        except Exception:
            pass
        # ★ 多屏块曾把主屏复用的图层栈标题/边距/控件高度压过；退出必须原样还原
        try:
            _mw._restore_layer_panel_style(_mw.layers_panel)
            _mw.layers_panel.screen_id = None
            _mw.layers_panel.refresh_header()
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.library_panel.setParent(None)
            if _keep_float:
                _lf = getattr(_mw, "_lib_float", None)
                if _lf is not None and _lf.layout() is not None:
                    _lf.layout().addWidget(_mw.library_panel, 1)
                    _mw.library_panel.setMinimumSize(380, 240)
                    try:
                        _mw.grid.setMinimumHeight(240)
                    except Exception:                              # noqa: BLE001
                        pass
                    _lf.layout().activate()
                    _lf.show()
                    _lf.raise_()
                else:
                    _mw._stage_bottom.addWidget(_mw.library_panel)
                    _mw._stage_bottom.setSizes([560, 520])
            else:
                _mw._stage_bottom.addWidget(_mw.library_panel)
                _mw._stage_bottom.setSizes([560, 520])
        except Exception:
            pass
        # ★ 用户第 8 条：右侧设置搬回单屏那一列（同一个对象），并清掉描边/置灰
        try:
            rf = _mw._stage_right_frame
            rf.setParent(None)
            _mw._stage_main_split.insertWidget(1, rf)
            _mw._stage_main_split.setSizes([1150, 360])
            _set_right_frame_style(rf, "")
            _mw._stage_right.setEnabled(True)
            _mw.lbl_multi_scope.hide()
            _mw.btn_follow_global.hide()
            _mw.settings._sections["演出行为"].show()
            _mw.settings.mode_combo.setEnabled(True)
            _mw.settings.chk_beat_grid.setEnabled(True)
            _mw.settings.chk_beat_grid.show()
            _mw.settings.bpm_sync.show()
            try:
                _mw.screen_setup_box.setVisible(False)
            except Exception:                                  # noqa: BLE001
                pass
        except Exception:                                         # noqa: BLE001
            pass
        # 多屏专属的屏幕参数面板重新打开（它是 OutputStudio 内部的）
        try:
            _mw.output_studio.settings.show()
        except Exception as e:                                    # noqa: BLE001
            _mw._log_ui_error("_restore_stage_panels.settings.show", e)
        # ★ 2026-11-11：退出多屏后把「配置 / 画面设置 / 预览 / HUD」重新贴回
        #   单屏预览右上角（同一个实例，不能留在已隐藏的输出工作条里）。
        try:
            _mw._place_preview_toggles(False)
            _mw._position_preview_overlay()
        except Exception:                                         # noqa: BLE001
            pass

    def _detach_library_from_float(self):
        """把素材库面板从浮动窗口的布局里摘掉（不销毁、不隐藏）。"""
        _mw = self._mw
        win = getattr(_mw, "_lib_float", None)
        if win is None:
            return
        try:
            lay = win.layout()
            if lay is not None:
                lay.removeWidget(_mw.library_panel)
        except Exception:                                         # noqa: BLE001
            pass
        try:
            _mw.library_panel.setMinimumSize(0, 0)
            _mw.library_panel.setParent(None)
        except Exception:                                         # noqa: BLE001
            pass
        try:
            win.hide()
        except Exception:                                         # noqa: BLE001
            pass

    def _move_panels_to_multi(self):
        """切到多屏布局：图层栈 + 右侧设置分组搬进多屏页（素材库走独立窗口）。

        ⚠ 素材库**留在原处**（普通演出台那个 QSplitter 里，那块页面此刻是隐藏的），
          点「打开素材库」时才 reparent 到浮动窗口 ⇒ 这里绝不能把它 setParent(None)，
          否则它会变成一个没有父控件的顶层窗口，关窗后就"丢了"。
        """
        _mw = self._mw
        try:
            _mw.layers_panel.setParent(None)
            _mw._rebuild_multi_blocks(force=True)
        except Exception as e:                                    # noqa: BLE001
            _mw._log_ui_error("_move_panels_to_multi", e)
        # ★ 用户第 8 条：右侧改成"和单屏一样的设置分组" ⇒ 把单屏那列搬过来，
        #   同时藏掉多屏自己的屏幕参数表（名称/类型/源屏幕/分辨率/边框颜色/使用的图层）。
        try:
            _mw.output_studio.settings.hide()
        except Exception:                                         # noqa: BLE001
            pass
        try:
            rf = _mw._stage_right_frame
            rf.setParent(None)
            _mw._multi_right_lay.addWidget(rf)
        except Exception:                                         # noqa: BLE001
            pass
        try:
            _mw._sync_multi_right(getattr(_mw.output_studio, "selected_id", ""))
        except Exception:                                         # noqa: BLE001
            pass

    def _debounce_commit(self, spin, slot):
        """数字框"输入停顿 400ms"兜底提交（无头环境里失焦事件可能不派发）。

        · 只做 `interpretText()` + 调 slot，**不回填控件** ⇒ 不会覆盖用户正在敲的字；
        · 连打多次只提交最后一次（timer 每次 restart）。
        """
        _mw = self._mw
        try:
            from PySide6.QtCore import QTimer
            t = QTimer(spin)
            t.setSingleShot(True)
            # ★ 2026-11-10（QA 10 连跑实测 1/10 落在 "0.1" 中间态）：400ms→700ms，
            #   每次输入都重置计时，并在提交前拦掉"还在输入"的文本形态。
            t.setInterval(700)

            def _commit():
                _txt = (spin.lineEdit().text() or "").strip()
                if (not _txt) or _txt in ("-", "+", ".", "-.", "+.") or _txt.endswith("."):
                    return                      # 中间态：等下一次停顿或 editingFinished
                try:
                    spin.interpretText()
                except Exception:                                  # noqa: BLE001
                    pass
                try:
                    _k = getattr(spin, "_ss_kind", None)
                    if _k:
                        _mw._ss_last_edit = _k
                except Exception:                                  # noqa: BLE001
                    pass
                slot()

            t.timeout.connect(_commit)

            def _on_edit(*_a):
                t.stop()                        # 从**最后一次**输入重新计时
                t.start()

            spin.lineEdit().textEdited.connect(_on_edit)
            spin._debounce_timer = t
        except Exception:                                          # noqa: BLE001
            pass

    def _build_screen_setup_box(self):
        """★ S3 #5：选中「切分屏幕」时右侧出现的「屏幕设置」栏（UV / 源屏 / 分辨率）。"""
        _mw = self._mw
        g = QGroupBox(T("屏幕设置"))
        f = QGridLayout(g)
        f.setContentsMargins(8, 6, 8, 6)
        f.setVerticalSpacing(4)
        _mw.lbl_ss_source = QLabel(T("源屏幕"))
        f.addWidget(_mw.lbl_ss_source, 0, 0)
        _mw.ss_source = QComboBox()
        _mw.ss_source.setMinimumWidth(150)
        _mw.ss_source.currentIndexChanged.connect(
            lambda *_: (setattr(_mw, "_ss_last_edit", "source"),
                        _mw._on_screen_setup_changed()))
        f.addWidget(_mw.ss_source, 0, 1)
        f.addWidget(QLabel(T("分辨率")), 1, 0)
        _row = QHBoxLayout()
        _row.setContentsMargins(0, 0, 0, 0)
        _mw.ss_w = QSpinBox(); _mw.ss_w.setRange(16, 16384); _mw.ss_w.setMinimumWidth(70)
        _mw.ss_h = QSpinBox(); _mw.ss_h.setRange(16, 16384); _mw.ss_h.setMinimumWidth(70)
        # ★ BUG-C：用户截图里那个 1280×120 就是这两个框 —— 只回车/失焦提交
        _mw.ss_w.setKeyboardTracking(False); _mw.ss_h.setKeyboardTracking(False)
        # ★ A（2026-11-10）：不回车也要提交。
        #   · `editingFinished` 负责"回车/失焦"；
        #   · 另加 **400ms 输入停顿去抖**（`textEdited` → QTimer）：无头/远程环境里焦点事件
        #     不一定派发（实测 `clearFocus()` 不触发 editingFinished），这条兜底保证"打完字
        #     停一下就生效"。只提交、不回填，所以不会把用户正在敲的字改掉。
        for _sp in (_mw.ss_w, _mw.ss_h):
            _sp._ss_kind = "size"
            _sp.valueChanged.connect(
                lambda *_, k="size": (setattr(_mw, "_ss_last_edit", k),
                                      _mw._on_screen_setup_changed()))
            _sp.editingFinished.connect(
                lambda *_, k="size": (setattr(_mw, "_ss_last_edit", k),
                                      _mw._on_screen_setup_changed()))
            _mw._debounce_commit(_sp, _mw._on_screen_setup_changed)
        _row.addWidget(_mw.ss_w)
        _row.addWidget(QLabel("×"))
        _row.addWidget(_mw.ss_h)
        _row.addStretch(1)
        f.addLayout(_row, 1, 1)
        _mw.ss_uv = []
        for i, lab in enumerate(("左 U0", "上 V0", "右 U1", "下 V1")):
            sp = QDoubleSpinBox()
            sp.setRange(0.0, 1.0)
            sp.setDecimals(4)
            sp.setSingleStep(0.001)
            sp.setMinimumWidth(80)
            sp.setKeyboardTracking(False)      # ★ BUG-C：UV 同理
            sp._ss_kind = "uv"
            sp.editingFinished.connect(
                lambda *_, k="uv": (setattr(_mw, "_ss_last_edit", k),
                                    _mw._on_screen_setup_changed()))
            _mw._debounce_commit(sp, _mw._on_screen_setup_changed)
            sp.valueChanged.connect(
                lambda *_, k="uv": (setattr(_mw, "_ss_last_edit", k),
                                    _mw._on_screen_setup_changed()))
            _mw.ss_uv.append(sp)
            f.addWidget(QLabel(T(lab)), 2 + i // 2, (i % 2) * 2)
            f.addWidget(sp, 2 + i // 2, (i % 2) * 2 + 1)
        # ★ U3（用户第 3 条）：真·裁切入口 —— 打开独立窗口拖框，自动写回 UV + 分辨率
        # ★ 第六批 #7：入口从"底部一大条"挪到**屏幕设置区右上角**（小按钮，右对齐）
        _mw.btn_crop = QPushButton(T("裁切…"))
        _mw.btn_crop.setToolTip(T("打开裁切窗口：在源屏画面上拖框选区域，"
                                  "自动换算 UV 与分辨率（双向同步）"))
        _mw.btn_crop.clicked.connect(_mw._open_crop_dialog)
        # ★ BUG-D 波2：切分屏「演出行为」置灰时的一行说明（非 split ⇒ 隐藏）
        _mw.lbl_split_switch_hint = QLabel(T("切分屏的画面来自源屏，切换节奏请在源屏上调"))
        _mw.lbl_split_switch_hint.setWordWrap(True)
        _mw.lbl_split_switch_hint.setStyleSheet("color:#8a8a8a;font-size:11px;")
        _mw.lbl_split_switch_hint.setVisible(False)
        f.addWidget(_mw.lbl_split_switch_hint, 5, 0, 1, 4)
        # ★ 用户：小图标看不懂 ⇒ 改成「文字 + 图标」；不再 setFixedSize（让 sizeHint 生效）
        _mw.btn_crop.setText("✂ 裁切…")
        _mw.btn_crop.setVisible(False)             # 只在切分屏时出现（见 _fill_screen_setup）
        _mw.btn_crop.setStyleSheet("QPushButton{padding:1px 6px;}")
        # ★ 位置：放到**「分辨率」那一行（行 1）的最右边**，垂直居中、右对齐。
        #   行 1 的列占用：col0=「分辨率」label、col1=宽/×/高 的 HBox；
        #   所以按钮放 col2（占 1 列），并把 col2 的 stretch 吃掉剩余宽度，
        #   col1 的 stretch 归零 —— 否则那个 HBox 里带 addStretch(1) 会向右顶、把按钮挤到框外。
        #   ⚠ 必须放**最后一列（col3）**：col2 被下面 UV 行的控件占着，放 col2 时按钮右边
        #     还会剩一列宽（实测右间距 93px）；col3 在只占行 1，右对齐后正好贴框内右边。
        f.addWidget(_mw.btn_crop, 1, 3, 1, 1, Qt.AlignRight | Qt.AlignVCenter)
        f.setColumnStretch(1, 0)
        f.setColumnStretch(2, 0)
        f.setColumnStretch(3, 1)
        _mw.lbl_ss_hint = QLabel(T("切分屏幕取源屏的一块：点「裁切…」拖框，或直接改 UV。"))
        _mw.lbl_ss_hint.setWordWrap(True)
        _mw.lbl_ss_hint.setStyleSheet("color:" + theme.V("muted") + ";font-size:11px;")
        f.addWidget(_mw.lbl_ss_hint, 6, 0, 1, 4)   # ★ 与 row5 的 lbl_split_switch_hint 错开
        _mw._ss_loading = False
        _mw._ss_last_edit = "size"
        g.setVisible(False)
        return g

    def _fill_screen_setup(self, cfg, screen):
        """把选中切分屏的数据回填到「屏幕设置」栏（不触发写回）。"""
        _mw = self._mw
        if not hasattr(_mw, "ss_source"):
            return
        import output_model as _om
        _mw._ss_loading = True
        # #7：裁切入口只在**切分屏**上有意义（复制屏是整块跟随、主屏/独立屏没有源屏可裁）
        try:
            _mw.btn_crop.setVisible(str((screen or {}).get("type") or "") == "split")
        except Exception:                                          # noqa: BLE001
            pass
        try:
            _mw.ss_source.blockSignals(True)
            _mw.ss_source.clear()
            for sc in (cfg or {}).get("screens") or []:
                if sc.get("type") in ("main", "independent"):
                    _mw.ss_source.addItem(sc.get("name") or sc.get("id"), sc.get("id"))
            idx = _mw.ss_source.findData((screen or {}).get("source_id"))
            _mw.ss_source.setCurrentIndex(max(0, idx))
            _mw.ss_source.blockSignals(False)
            w, h = _om.effective_size(cfg, screen)
            # ⚠ 2026-11-10 真机回归：这里一度"以 s['width'/'height'] 为权威显示值"，
            #   老配置里被写脏的 47/720 就会盖掉 UV 反算出来的 1280×120，用户看到的是
            #   一个根本不成立的数字。**显示值永远来自 `effective_size()`（UV 反算）**；
            #   用户改分辨率时 `_on_screen_setup_changed()` 会把 UV 反算回去，
            #   所以"输入 585 → 显示 585"照样成立，且不会和 UV 打架。
            # ⚠ 不要把 setRange 收紧到源屏尺寸：QSpinBox 的校验器会**逐字符**拒绝，
            #   用户输 99999 只会停在 999（QA 量到的那个 9999 就是这个机制）。
            #   上限 clamp 放到提交处（`_on_screen_setup_changed`），提交后回写控件。
            # ★ BUG-C：用户正在这两个框里打字就不要回填（否则值被改成 config 里的旧值）
            _mw.ss_w.blockSignals(True); _mw.ss_h.blockSignals(True)
            if not _mw.ss_w.lineEdit().hasFocus():
                _mw.ss_w.setValue(int(w))
            if not _mw.ss_h.lineEdit().hasFocus():
                _mw.ss_h.setValue(int(h))
            _mw.ss_w.blockSignals(False); _mw.ss_h.blockSignals(False)
            uv = (screen or {}).get("uv") or [0, 0, 1, 1]
            for i, sp in enumerate(_mw.ss_uv):
                # ★ BUG-C：UV 同理，正在输入就不回填
                if sp.lineEdit().hasFocus():
                    continue
                sp.blockSignals(True)
                sp.setValue(float(uv[i]))
                sp.blockSignals(False)
        finally:
            _mw._ss_loading = False

    def _open_crop_dialog(self):
        """打开「裁切…」窗口（只对切分屏有意义）。"""
        _mw = self._mw
        st = getattr(_mw, "output_studio", None)
        if st is None:
            return
        try:
            import output_model as _om
            cfg = st.active_config()
            sc = _om.screen_by_id(cfg, getattr(st, "selected_id", ""))
            if not sc or str(sc.get("type")) != "split":
                _msgbox().information(
                    _mw, T("裁切"),
                    T("只有「切分屏幕」需要裁切。先在预览里选中一块切分屏，或新建一块切分屏。"))
                return
            from output_studio import CropDialog
            dlg = CropDialog(st, sc, _mw)
            _mw._crop_dlg = dlg
            dlg.finished.connect(lambda _r=0: setattr(_mw, "_crop_dlg", None))
            dlg.show()
            dlg.raise_()
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("_open_crop_dialog", e)

    def _on_screen_setup_changed(self, *_a):
        """「屏幕设置」栏被改动 ⇒ 写回当前切分屏并重建输出（S3 #5）。"""
        _mw = self._mw
        if getattr(_mw, "_ss_loading", False):
            return
        st = getattr(_mw, "output_studio", None)
        if st is None:
            return
        try:
            import output_model as _om
            cfg = st.active_config()
            s = _om.screen_by_id(cfg, getattr(st, "selected_id", ""))
            if not s or s.get("type") != "split":
                return
            s["source_id"] = _mw.ss_source.currentData() or s.get("source_id")
            # ★ 切分屏「分辨率 = 裁切尺寸」与 UV 双向自洽：
            #   · 用户改的是 U1/V1（UV 控件与当前配置不同）⇒ 以 UV 为准，不再拿旧宽高覆盖它；
            #   · 用户改的是宽/高 ⇒ 以宽高为准反算 U1/V1。
            #   以前一律用“旧宽高”反算，导致 U1/V1 输入瞬间被改回原值。
            u0 = float(_mw.ss_uv[0].value())
            v0 = float(_mw.ss_uv[1].value())
            src_w = src_h = 0
            try:
                _src = _om.source_screen(cfg, s)
                if _src is None or str(_src.get("id") or "") == str(s.get("id") or ""):
                    _src = _om.main_screen(cfg)
                if _src is not None:
                    src_w, src_h = _om.effective_size(cfg, _src)
            except Exception:                                  # noqa: BLE001
                src_w = src_h = 0
            if not src_w or not src_h:
                # 兜底：拿主屏尺寸（切分屏的源通常就是主屏；绝不因为解析失败而放弃反算 UV）
                try:
                    src_w, src_h = _om.effective_size(cfg, _om.main_screen(cfg))
                except Exception:                              # noqa: BLE001
                    src_w = src_h = 0
            try:
                # 用“最后一次编辑的控件类别”决定口径，而不是比较控件值：
                # 宽/高变化后回填 UV 控件时，旧写法会误判成“用户在改 UV”，把刚输入的高覆盖掉。
                _uv_changed = str(getattr(_mw, "_ss_last_edit", "size")) == "uv"
            except Exception:                                  # noqa: BLE001
                _uv_changed = False
            if _uv_changed:
                u1 = max(u0 + 0.002, min(1.0, float(_mw.ss_uv[2].value())))
                v1 = max(v0 + 0.002, min(1.0, float(_mw.ss_uv[3].value())))
                s["uv"] = [u0, v0, u1, v1]
                try:
                    _ew, _eh = _om.effective_size(cfg, s)
                    s["width"], s["height"] = int(_ew), int(_eh)
                except Exception:                              # noqa: BLE001
                    pass
            else:
                _w = int(_mw.ss_w.value())
                _h = int(_mw.ss_h.value())
                if src_w > 0:
                    _w = max(16, min(int(src_w), _w))
                if src_h > 0:
                    _h = max(16, min(int(src_h), _h))
                s["width"] = _w
                s["height"] = _h
                if src_w > 0:
                    u1 = max(u0 + 0.002, min(1.0, u0 + _w / float(src_w)))
                else:
                    u1 = max(u0 + 0.002, float(_mw.ss_uv[2].value()))
                if src_h > 0:
                    v1 = max(v0 + 0.002, min(1.0, v0 + _h / float(src_h)))
                else:
                    v1 = max(v0 + 0.002, float(_mw.ss_uv[3].value()))
                s["uv"] = [u0, v0, u1, v1]
            # ★★ 2026-11-10（QA ④i 确定性 11/11）：**必须在 UV 更新之后**再用
            #   `effective_size()` 回写控件 —— 顺序反了就会用旧 UV 算出错误尺寸
            #   （我上一次就是这么写坏的：585 被算成别的值，一次红 7 条）。
            #   超限输入（99999）被 clamp 到 1600、UV 反算实际 1440 ⇒ 控件显示 1440。
            try:
                _ew, _eh = _om.effective_size(cfg, s)
                for _sp, _val in ((_mw.ss_w, int(_ew)), (_mw.ss_h, int(_eh))):
                    if int(_sp.value()) != int(_val):
                        _sp.blockSignals(True); _sp.setValue(int(_val))
                        _sp.blockSignals(False)
                for _sp, _val in zip(_mw.ss_uv, s.get("uv") or [0, 0, 1, 1]):
                    if abs(float(_sp.value()) - float(_val)) > 1e-6:
                        _sp.blockSignals(True); _sp.setValue(float(_val))
                        _sp.blockSignals(False)
            except Exception:                                  # noqa: BLE001
                pass
            st.apply()
            # ★ U3 双向同步：右侧改 UV ⇒ 裁切窗口里的框跟着动
            _dlg = getattr(_mw, "_crop_dlg", None)
            if _dlg is not None:
                try:
                    _dlg.set_uv(s["uv"])
                except Exception:                                  # noqa: BLE001
                    pass
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("_on_screen_setup_changed", e)

    def _place_perf_section(self, to_bottom):
        """V3：把「性能」分区在「设置面板里」与「右下角独立块」之间搬运。

        user 第 3 条：性能+视频输出合并到右下角单独一块；其余（Kv/演出行为/画面效果）
        用屏幕色描框。多路模式保持原样（性能留在设置面板）。
        """
        _mw = self._mw
        st = getattr(_mw, "settings", None)
        sec = getattr(st, "perf_section", None) if st is not None else None
        brl = getattr(_mw, "_bottom_right_layout", None)
        sbox = getattr(st, "_box", None)
        if sec is None or brl is None or sbox is None:
            return
        try:
            cur = sec.parentWidget()
            if to_bottom:
                if cur is not getattr(_mw, "bottom_right_box", None):
                    if cur is not None and cur.layout() is not None:
                        cur.layout().removeWidget(sec)
                    sec.setParent(None)
                    brl.insertWidget(0, sec)      # 放在输出设置上面
                sec.setVisible(True)
            else:
                if cur is not getattr(st, "_box", None):
                    if cur is not None and cur.layout() is not None:
                        cur.layout().removeWidget(sec)
                    sec.setParent(None)
                    sbox.addWidget(sec)
                sec.setVisible(True)
        except Exception as e:                                     # noqa: BLE001
            try:
                _mw._log_ui_error("_place_perf_section", e)
            except Exception:                                      # noqa: BLE001
                pass

    def _refresh_output_name_labels(self):
        """V6：改屏名后**立刻**刷新输出设置里的两个名字标签（不用重开窗口）。"""
        _mw = self._mw
        try:
            import output_model as _om
            st = getattr(_mw, "output_studio", None)
            op = getattr(_mw, "output_panel", None)
            if st is None or op is None:
                return
            cfg = st.active_config()
            if str((cfg or {}).get("mode") or "multi") == "single":
                op.refresh_output_names(None)          # 单路：用主屏的名字（全局一块）
            else:
                sid = str(getattr(st, "selected_id", "") or "")
                op.refresh_output_names(_om.screen_by_id(cfg, sid) if sid else None)
        except Exception:                                          # noqa: BLE001
            pass

    def _build_preview_toggles(self):
        """#11：把「画面设置 / 预览 / HUD」收成一个**由 MainWindow 持有**的独立 widget。

        单屏与多屏共用**同一个实例**（不复制控件）：
          · 单屏：和「配置」选择器一起浮在预览画面**右上角**；
          · 多屏：插到输出工作条「打开素材库」后面（沿用原布局）。
        """
        _mw = self._mw
        from PySide6.QtWidgets import QWidget as _QW, QHBoxLayout as _QH
        pv = getattr(_mw, "preview_panel", None)
        if pv is None:
            return
        try:
            if getattr(_mw, "preview_toggles", None) is not None:
                return
            box = _QW()
            box.setObjectName("previewToggles")
            lay = _QH(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            for name in ("btn_pic", "chk_preview", "chk_hud"):
                wdg = getattr(pv, name, None)
                if wdg is None:
                    continue
                wdg.setParent(box)
                wdg.hide()
            from stage_toolbar import view_button
            _mw.btn_stage_view = view_button(_mw, box)
            lay.addWidget(_mw.btn_stage_view)
            _mw.preview_toggles = box
            _mw._build_preview_overlay()
        except Exception as e:                                 # noqa: BLE001
            try:
                _mw._log_ui_error("_build_preview_toggles", e)
            except Exception:                                  # noqa: BLE001
                pass

    def _build_preview_overlay(self):
        """页签行「码表」后面的单屏控制条：输出配置 + 画面设置/预览/HUD。

        用户 2026-11-11 要求：把原来浮在预览画面右上角的那组选项，挪到
        演出台/素材库/音乐曲库/码表 这一行页签的**码表后面**。
        控件仍是 PreviewPanel 原来那三个（同一实例，不复制）；多屏时这组隐藏，
        由 OutputStudio 顶栏接管（也是同一个 `preview_toggles` 实例）。
        """
        _mw = self._mw
        host = getattr(_mw, "_preview_toolbar_host", None)
        if getattr(_mw, "preview_toolbar", None) is not None:
            return
        try:
            from PySide6.QtWidgets import QHBoxLayout as _QH
            bar = QWidget()
            bar.setObjectName("previewToolbar")
            lay = _QH(bar)
            lay.setContentsMargins(0, 0, 0, 2)
            lay.setSpacing(6)
            # ---- 输出配置（与多屏顶栏同一份数据） ----
            _mw.single_cfg_combo = ArrowComboBox()
            _mw.single_cfg_combo.setMinimumWidth(130)
            _mw.single_cfg_combo.setMaximumWidth(200)
            _mw.single_cfg_combo.setToolTip('管理屏幕与 Mapping 配置')
            _mw.single_cfg_combo.currentIndexChanged.connect(
                _mw._on_single_config_combo)
            lay.addWidget(_mw.single_cfg_combo)
            _mw.single_cfg_menu = QToolButton()
            _mw.single_cfg_menu.setText(T("配置 ▾"))
            _mw.single_cfg_menu.setToolTip("配置管理：新建 / 复制当前 / 重命名 / 删除当前")
            _mw.single_cfg_menu.setPopupMode(QToolButton.InstantPopup)
            _mw.single_cfg_menu.setMinimumWidth(58)

            def _apply_preview_bar_theme():
                v = theme.V
                bar.setStyleSheet(
                    "QWidget#previewToolbar QComboBox{background:%s;color:%s;"
                    "border:1px solid %s;border-radius:6px;padding:2px 22px 2px 8px;}"
                    "QWidget#previewToolbar QToolButton,"
                    "QWidget#previewToolbar QPushButton{background:%s;color:%s;"
                    "border:1px solid %s;border-radius:6px;padding:4px 10px;}"
                    "QWidget#previewToolbar QPushButton:hover,"
                    "QWidget#previewToolbar QToolButton:hover{background:%s;border-color:%s;}"
                    "QWidget#previewToolbar QCheckBox{color:%s;background:transparent;}"
                    "QWidget#previewToolbar QLabel{color:%s;background:transparent;}"
                    % (v("btn"), v("text"), v("border"),
                       v("btn"), v("text"), v("border"),
                       v("btn_hov"), v("muted"),
                       v("text"), v("text")))
                _mw.single_cfg_menu.setStyleSheet(
                    "QToolButton{background:%s;color:%s;border:1px solid %s;"
                    "border-radius:6px;padding:3px 10px;min-height:18px;}"
                    "QToolButton::menu-indicator{image:none;width:0px;}"
                    "QToolButton:hover{background:%s;border-color:%s;}" % (
                        v("btn"), v("text"), v("border"), v("btn_hov"), v("muted")))

            _apply_preview_bar_theme()
            theme.register(_mw, _apply_preview_bar_theme)
            menu = QMenu(_mw.single_cfg_menu)
            act = menu.addAction("新建配置…")
            act.triggered.connect(lambda _c=False: _mw._single_cfg_new())
            act = menu.addAction("复制当前配置")
            act.triggered.connect(lambda _c=False: _mw._single_cfg_duplicate())
            act = menu.addAction("重命名…")
            act.triggered.connect(lambda _c=False: _mw._single_cfg_rename())
            menu.addSeparator()
            act = menu.addAction("删除当前配置")
            act.triggered.connect(lambda _c=False: _mw._single_cfg_delete())
            _mw.single_cfg_menu.setMenu(menu)
            lay.addWidget(_mw.single_cfg_menu)
            from stage_toolbar import config_picker, enter_multi
            config_picker(_mw.single_cfg_menu, _mw.single_cfg_combo, _mw)
            selector = _mw.single_mode_combo = ArrowComboBox()
            selector.addItem("单屏输出", "stage")
            selector.addItem("多屏多路输出", "multi")
            selector.addItem("多屏单路输出", "single")
            selector.activated.connect(lambda i: enter_multi(_mw, selector, i))
            lay.addWidget(selector)
            _mw.preview_toolbar = bar
            _mw._single_cfg_loading = False
            _mw._refresh_single_cfg_combo()
            if host is not None and host.layout() is not None:
                host.layout().addWidget(bar)
            bar.hide()
        except Exception as e:                                 # noqa: BLE001
            try:
                _mw._log_ui_error("_build_preview_overlay", e)
            except Exception:                                  # noqa: BLE001
                pass

    def _refresh_single_cfg_combo(self):
        _mw = self._mw
        combo = getattr(_mw, "single_cfg_combo", None)
        if combo is None:
            return
        try:
            import output_model as _om
            out = _mw.cfg.data.get("output") or {}
            if not (out.get("configs") or []):
                _om.ensure_output_configs(_mw.cfg.data)
                out = _mw.cfg.data.get("output") or {}
            configs = out.get("configs") or []
            active = str(out.get("active_config") or "")
            _mw._single_cfg_loading = True
            try:
                combo.blockSignals(True)
                combo.clear()
                for c in configs:
                    combo.addItem(c.get("name") or c.get("id"), c.get("id"))
                idx = combo.findData(active)
                combo.setCurrentIndex(max(0, idx))
                from stage_toolbar import config_title
                config_title(_mw.single_cfg_menu, combo)
                combo.blockSignals(False)
            finally:
                combo.blockSignals(False)
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            _mw._single_cfg_loading = False

    def _on_single_config_combo(self, idx):
        _mw = self._mw
        if getattr(_mw, "_single_cfg_loading", False):
            return
        combo = getattr(_mw, "single_cfg_combo", None)
        if combo is None:
            return
        try:
            cid = combo.itemData(int(idx))
        except (TypeError, ValueError):
            cid = None
        if cid:
            _mw._apply_output_config_selection(str(cid))

    def _apply_output_config_selection(self, cid):
        """单屏/多屏共用：切活动输出配置，并把结果真正作用到当前输出。"""
        _mw = self._mw
        try:
            out = _mw.cfg.data.setdefault("output", {})
            out["active_config"] = str(cid)
            import output_model as _om
            _om.ensure_output_configs(_mw.cfg.data)
            # ★ 2026-11-26：新活动配置的主屏 params 搬进全局（主屏=全局）
            try:
                _mw._migrate_main_screen_params_to_global()
            except Exception:                                  # noqa: BLE001
                pass
            _om.sync_legacy_output(_mw.cfg.data)
            _mw.cfg.save()
        except Exception as e:                                 # noqa: BLE001
            try:
                _mw._log_ui_error("_apply_output_config_selection.save", e)
            except Exception:                                  # noqa: BLE001
                pass
        # 让 OutputStudio 的下拉/预览保持同一份数据（若已创建）
        try:
            st = getattr(_mw, "output_studio", None)
            if st is not None:
                st.reload()
        except Exception as e:                                 # noqa: BLE001
            try:
                _mw._log_ui_error("_apply_output_config_selection.studio", e)
            except Exception:                                  # noqa: BLE001
                pass
        _mw._refresh_single_cfg_combo()
        if not _mw._multi_ui_active():
            _mw._apply_active_output_config_single()

    def _apply_active_output_config_single(self):
        """多屏关闭时：把活动配置里主屏的旧字段应用到单路输出。"""
        _mw = self._mw
        try:
            import output_model as _om
            _om.sync_legacy_output(_mw.cfg.data)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            out = _mw.cfg["output"]
            w = max(160, min(7680, int(out.get("width", 1280) or 1280)))
            h = max(120, min(4320, int(out.get("height", 720) or 720)))
        except Exception:                                      # noqa: BLE001
            return
        try:
            # 单路：引擎不能再拿旧的“多屏计划”合成
            _mw.engine.set_output_config(None)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.engine.set_canvas_size(w, h)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.engine.set_alpha_output(bool(_mw.cfg["output"].get("alpha_enabled", False)))
        except Exception:                                      # noqa: BLE001
            pass
        try:
            # 输出设置面板回填新的主屏值（分辨率/显示器/Spout/NDI）
            _mw.output_panel.set_screen(None)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.apply_output_screen()
        except Exception:                                      # noqa: BLE001
            pass
        try:
            if int(_mw.cfg["output"].get("screen", -2)) < 0 and _mw.out_win.isVisible():
                _mw.out_win.apply_window_size()
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw._sync_frame_consumers()
        except Exception:                                      # noqa: BLE001
            pass
        # 单屏下拉跟真配置对齐（多屏里删/改过配置后，这里要立即反映）
        try:
            _mw._refresh_single_cfg_combo()
        except Exception:                                      # noqa: BLE001
            pass
        # ★ 2026-11-21（用户：切到另一套配置，单屏图层没变化）：
        #   活动配置变了 ⇒ 单屏图层栈必须按新主屏的 layers 重建。
        try:
            _mw.refresh_all_layer_blocks()
        except Exception:                                      # noqa: BLE001
            pass

    def _after_output_configs_changed(self):
        """配置列表增删改后：落盘、刷新两个下拉、应用当前配置。"""
        _mw = self._mw
        try:
            _mw.cfg.save()
        except Exception:                                      # noqa: BLE001
            pass
        _mw._refresh_single_cfg_combo()
        try:
            st = getattr(_mw, "output_studio", None)
            if st is not None:
                st.reload()
        except Exception:                                      # noqa: BLE001
            pass
        if not _mw._multi_ui_active():
            _mw._apply_active_output_config_single()

    def _single_cfg_new(self):
        _mw = self._mw
        name, ok = QInputDialog.getText(_mw, "新建配置", "配置名称：", text="配置")
        if not ok or not name.strip():
            return
        try:
            import output_model as _om
            cfg = _om.new_config(name.strip())
            out = _mw.cfg.data.setdefault("output", {})
            out.setdefault("configs", []).append(cfg)
            out["active_config"] = cfg["id"]
            _mw._after_output_configs_changed()
        except Exception as e:                                 # noqa: BLE001
            try:
                _mw._log_ui_error("_single_cfg_new", e)
            except Exception:                                  # noqa: BLE001
                pass

    def _single_cfg_duplicate(self):
        _mw = self._mw
        try:
            import copy as _copy
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            if not cfg:
                return
            nc = _copy.deepcopy(cfg)
            nc["id"] = _om.new_id("cfg")
            nc["name"] = (cfg.get("name") or "配置") + " 副本"
            out = _mw.cfg.data.setdefault("output", {})
            out.setdefault("configs", []).append(nc)
            out["active_config"] = nc["id"]
            _mw._after_output_configs_changed()
        except Exception as e:                                 # noqa: BLE001
            try:
                _mw._log_ui_error("_single_cfg_duplicate", e)
            except Exception:                                  # noqa: BLE001
                pass

    def _single_cfg_rename(self):
        _mw = self._mw
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            if not cfg:
                return
            name, ok = QInputDialog.getText(_mw, "重命名配置", "配置名称：",
                                            text=cfg.get("name") or "")
            if ok and name.strip():
                cfg["name"] = name.strip()
                _mw._after_output_configs_changed()
        except Exception:                                      # noqa: BLE001
            pass

    def _single_cfg_delete(self):
        _mw = self._mw
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            if not cfg:
                return
            out = _mw.cfg.data.setdefault("output", {})
            configs = out.get("configs") or []
            if len(configs) <= 1:
                _msgbox().information(_mw, "不能删除", "至少保留一套配置。")
                return
            if _msgbox().question(
                    _mw, "删除配置",
                    "确定删除「%s」？" % cfg.get("name")) != _msgbox().Yes:
                return
            out["configs"] = [c for c in configs if c.get("id") != cfg.get("id")]
            out["active_config"] = out["configs"][0]["id"]
            _mw._after_output_configs_changed()
        except Exception:                                      # noqa: BLE001
            pass

    def _position_preview_overlay(self, *_a):
        """兼容旧调用：控制条现在固定在页签行「码表」后面，不再贴预览右上角。"""
        _mw = self._mw
        _mw._sync_preview_overlay_visibility()

    def _sync_preview_overlay_visibility(self, *_a):
        """单屏：显示页签行「码表」后面的配置/画面设置/预览/HUD；多屏：隐藏。"""
        _mw = self._mw
        bar = getattr(_mw, "preview_toolbar", None)
        host = getattr(_mw, "_preview_toolbar_host", None)
        if bar is None:
            return
        try:
            multi = _mw._multi_ui_active()
            if multi:
                bar.hide()
                if host is not None:
                    host.hide()
            else:
                if host is not None:
                    host.show()
                bar.show()
        except Exception:                                      # noqa: BLE001
            pass

    def _place_preview_toggles(self, multi):
        """把「画面设置 / 预览 / HUD」放到当前模式该在的位置（同一实例只换父）。

        单屏 2026-11-11 用户要求：和「配置」选择器一起放在**页签行码表后面**；
        多屏：仍插到输出工作条（OutputStudio 顶栏）。
        """
        _mw = self._mw
        box = getattr(_mw, "preview_toggles", None)
        bar = getattr(_mw, "preview_toolbar", None)
        if box is None:
            return
        try:
            # 先从未知旧布局摘掉，避免残留 layout item 指向已换父的控件
            old = box.parentWidget()
            if old is not None and old.layout() is not None:
                old.layout().removeWidget(box)
            if multi:
                st = getattr(_mw, "output_studio", None)
                lay = getattr(st, "top_row2", None)
                if lay is None:
                    btn = getattr(st, "btn_open_lib", None)
                    lay = (btn.parentWidget().layout()
                           if btn is not None and btn.parentWidget() else None)
                if lay is not None:
                    lay.addWidget(box)
                box.show()
                if bar is not None:
                    bar.hide()
                host = getattr(_mw, "_preview_toolbar_host", None)
                if host is not None:
                    host.hide()
            else:
                if bar is not None:
                    lay = bar.layout()
                    if lay is not None:
                        lay.addWidget(box)
                    box.show()
                    _mw._refresh_single_cfg_combo()
                    _mw._sync_preview_overlay_visibility()
                else:
                    tb = getattr(_mw, "_stage_toolbar", None)
                    if tb is not None:
                        tb.addWidget(box)
                    box.show()
        except Exception:                                      # noqa: BLE001
            pass

    def _sync_multi_right(self, *_a):
        """用户第 8/11 条：多屏模式右侧设置的作用域 = 当前选中的屏幕。

        · 主屏 / 独立屏 ⇒ 可编辑，外框描**该屏的边框色**
        · 复制屏       ⇒ 整组置灰，并提示"选择原屏幕 xxx 后再修改"
        · 没选中屏幕   ⇒ 不描色、整组置灰
        """
        _mw = self._mw
        rc = getattr(_mw, "_stage_right", None)
        rf = getattr(_mw, "_stage_right_frame", None)
        lbl = getattr(_mw, "lbl_multi_scope", None)
        st = getattr(_mw, "output_studio", None)
        if rc is None or rf is None or lbl is None or st is None:
            return
        try:
            import output_model as _om
        except Exception:                                         # noqa: BLE001
            return
        cfg = st.active_config()
        _mw._refresh_output_name_labels()      # V6：名字标签跟着屏名走
        current = _om.screen_by_id(cfg, st.selected_id) or _om.main_screen(cfg) or {}
        kind = current.get("type", "main")
        _mw.btn_follow_global.setVisible(kind == "independent" and bool(current.get("params")))
        _mw.settings._sections["演出行为"].setVisible(kind not in ("split", "copy"))
        # Beat clock is shared; video speed sync can be set per main/independent screen.
        _mw.settings.chk_beat_grid.setVisible(kind == "main")
        _mw.settings.bpm_sync.setVisible(kind in ("main", "independent"))
        _mw.settings.bpm_sync.setEnabled(kind in ("main", "independent"))
        _mw.settings.mode_combo.setEnabled(kind not in ("split", "copy"))
        _mw.settings.chk_beat_grid.setEnabled(kind == "main")
        # ★ BUG-D：选中屏变了 ⇒ 把右侧面板回填成该屏的**生效值**
        #   （以前只有单路切屏会调，多路下面板永远显示上一次全局值）
        try:
            _mw._reload_screen_params_ui()
        except Exception:                                          # noqa: BLE001
            pass
        # ★ T4 #7（用户第 7 条）：**单路**模式下输出设置是**全局一份** ——
        #   不跟"当前选中屏幕"走、也不该因为"没选中屏幕"被置灰
        #   （用户原话：「都单路了干嘛还每个屏幕弄一个设置」）。
        if str((cfg or {}).get("mode") or "multi") == "single":
            try:
                rc.setEnabled(True)
                try:
                    _mw.output_panel.set_screen(None)     # 单路 ⇒ 解绑，全局一份
                except Exception:                              # noqa: BLE001
                    pass
                # ★ V3：单路也用**当前屏的颜色**给"屏内设置"这一整块描框
                _cur = _om.screen_by_id(cfg, str(getattr(st, "selected_id", "") or "")) \
                    or _om.main_screen(cfg)
                try:
                    _col = _om.effective_color(cfg, _cur)
                except Exception:                              # noqa: BLE001
                    _col = ""
                _set_right_frame_style(rf, _col)
                # ★ BUG-D 波2：**切分屏没有自己的素材流** ⇒「演出行为」置灰
                #   （节奏/节拍网格），并给一行说明；「画面效果」保持可用。
                #   ⚠ 选回 main/independent 必须恢复可用 —— 这里用 else 无条件恢复。
                try:
                    _is_split = str((_cur or {}).get("type") or "") == "split"
                    _tip = ("切分屏的画面来自源屏，切换节奏请在源屏上调" if _is_split else "")
                    _hint = getattr(_mw, "lbl_split_switch_hint", None)
                    if _hint is not None:
                        _hint.setText(_tip)
                        _hint.setVisible(bool(_tip))
                except Exception:                              # noqa: BLE001
                    pass
                # #7：裁切入口只在**切分屏**出现（复制屏/主屏/独立屏没有可裁的源屏）
                try:
                    _mw.btn_crop.setVisible(
                        str((_cur or {}).get("type") or "") == "split")
                except Exception:                              # noqa: BLE001
                    pass
                _mw._place_perf_section(True)
                # ★ U7 性能提示（team-lead 要求：不加限制，但要告诉用户代价）
                _n_ov = 0
                try:
                    for _sc in (cfg or {}).get("screens") or []:
                        _pp = _sc.get("params") or {}
                        if _pp.get("postfx") or _pp.get("color") or _pp.get("auto"):
                            _n_ov += 1
                except Exception:                                  # noqa: BLE001
                    _n_ov = 0
                _sname = "-"
                try:
                    _om2 = _om
                    _sid = str(getattr(st, "selected_id", "") or "")
                    _sc = _om2.screen_by_id(cfg, _sid) if _sid else None
                    if _sc is None:
                        _sc = _om2.main_screen(cfg)
                    _sname = str((_sc or {}).get("name") or "-")
                except Exception:                                  # noqa: BLE001
                    _sname = "-"
                # ★ Kv / 演出行为 / 画面效果现在**引擎侧也按屏生效**（每屏一份实例）⇒
                #   文案可以直接写清"这三组只作用于本屏"，不用再留"哪些是全局"的模糊说法。
                # ★ 2026-11-26：主屏幕 = 全局设置（单屏/多屏共用），文案要说清楚。
                _is_main_cur = str((_cur or {}).get("type") or "") == "main"
                if _is_main_cur:
                    _base = Tf("单路 · 主屏幕：{}（Kv / 演出行为 / 画面效果 = 全局设置，"
                               "与普通演出台共用；性能与输出设置也是全局的）", _sname)
                else:
                    _base = Tf("单路 · 当前屏幕：{}（Kv / 演出行为 / 画面效果只作用于这块屏；"
                               "性能与输出设置是全局的）", _sname)
                if _n_ov > 0:
                    _base += Tf("　·　当前 {} 块屏使用独立画面参数", _n_ov)
                from stage_toolbar import screen_title
                screen_title(lbl, _cur, _base)
                # 上方 L2079 已同步完成 `_reload_screen_params_ui()`，不再重复延后二次回填。
                lbl.show()
                # ★ 单路下切屏也要回填「屏幕设置」（否则分辨率显示 16×16、UV 全 0）
                try:
                    _sel = _om2.screen_by_id(cfg, str(getattr(st, "selected_id", "") or ""))
                    _mw._fill_screen_setup(cfg, _sel)
                except Exception:                              # noqa: BLE001
                    pass
                # ★ V3：屏幕设置（源屏/分辨率/UV）在单路下也要显示 —— 切分屏没有
                #   "单独的一套设置"，它沿用的就是这套 + 上面那三组。
                box_s = getattr(_mw, "screen_setup_box", None)
                if box_s is not None:
                    # 单路：只有切分屏需要这块“源屏/UV/裁切”设置；
                    # 主屏/独立屏显示它会让分辨率/UV 看起来可编辑但实际不生效。
                    box_s.setVisible(str((_cur or {}).get("type") or "") == "split")
            except Exception:                                     # noqa: BLE001
                pass
            return
        sid = str(getattr(st, "selected_id", "") or "")
        s = _om.screen_by_id(cfg, sid) if (cfg and sid) else None
        # ★ 2026-11-26：没点选屏幕时默认就是主屏幕（主屏幕设置 = 单屏设置），
        #   不再整组置灰；否则面板显示"未选中"而引擎仍在用主屏参数。
        if s is None:
            s = _om.main_screen(cfg)
        if s is None:
            _set_right_frame_style(rf, "")
            rc.setEnabled(False)
            lbl.setText("未选中屏幕：设置不可修改（先在预览里点一块屏）")
            lbl.show()
            box0 = getattr(_mw, "screen_setup_box", None)
            if box0 is not None:
                box0.setVisible(False)
            return
        # ★ U2：选中屏变了 ⇒ 「输出设置」跟着换绑到这块屏（读它自己的分辨率/Spout/NDI/Alpha）；
        #   _sync_main_output_route 不再回写旧主屏态，且 set_screen 内部已做增量去重，无需再排 3 次。
        try:
            _mw.output_panel.set_screen(s, mode="multi")
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("_sync_multi_right.bind_output_panel", e)
        _mw._place_perf_section(False)     # 多路：性能留在设置面板里
        t = s.get("type")
        col = _om.effective_color(cfg, s)
        _set_right_frame_style(rf, col)
        lbl.show()
        box = getattr(_mw, "screen_setup_box", None)
        if t == "copy":
            src = _om.source_screen(cfg, s) or _om.main_screen(cfg) or {}
            rc.setEnabled(False)
            lbl.setText("「%s」是复制屏幕：请选择原屏幕「%s」后再修改"
                        % (s.get("name") or "复制屏幕", src.get("name") or "主屏幕"))
            if box is not None:
                box.setVisible(False)
        elif t == "split":
            src = _om.source_screen(cfg, s) or _om.main_screen(cfg) or {}
            rc.setEnabled(False)
            lbl.setText("「%s」是切分屏幕：下面「屏幕设置」里填源屏 / UV / 分辨率"
                        % (s.get("name") or "切分屏幕"))
            if box is not None:
                # 切分屏的"这块屏设置"就在这个栏里 ⇒ 上面那组演出设置置灰，它自己要能改
                _mw._fill_screen_setup(cfg, s)
                box.setVisible(True)
        else:
            rc.setEnabled(True)
            if t == "main":
                lbl.setText("以下设置作用于主屏幕（= 全局设置，单屏 / 多屏共用）")
            else:
                lbl.setText("以下设置作用于当前屏幕「%s」" % (s.get("name") or "主屏幕"))
            if box is not None:
                box.setVisible(False)

        from stage_toolbar import screen_title
        screen_title(lbl, s, lbl.text())

    def _host_top_bar(self, on):
        """把多屏控制条搬进页签行 / 搬回输出页（用户第 1 条）。

        页签行是**常显**的 ⇒ 普通演出台模式下这个容器必须是空的（不能冒出多屏控件）。
        """
        _mw = self._mw
        studio = getattr(_mw, "output_studio", None)
        host = getattr(_mw, "_top_bar_host", None)
        if studio is None or host is None:
            return
        try:
            if on:
                studio.attach_top_bar(host.layout())
                host.show()
            else:
                studio.detach_top_bar()
                host.hide()
        except Exception:                                         # noqa: BLE001
            pass

    def toggle_multi_output(self, on, startup=False):
        """打开/关闭多屏输出：整个演出台切换布局，输出引擎也切换单路/多路。"""
        _mw = self._mw
        on = bool(on)
        # ★ H1：多屏模式 HUD 挪到预览区右上角；单屏演出台保持左上不变
        try:
            _mw.preview_panel.set_hud_align(on)
        except Exception:                                          # noqa: BLE001
            pass
        # ★ V3：进出多屏页时「性能」分区先归位到设置面板；
        #   单路（mode=single）时由 `_sync_multi_right` 再搬到右下角独立块。
        try:
            _mw._place_perf_section(False)
        except Exception:                                          # noqa: BLE001
            pass
        try:
            if on:
                if not _mw.engine.running:
                    _mw._force_all_displays_closed()
                # ★ 先置状态：output_studio.reload/sync_engine 里会读 multi_enabled，
                #   顺序反了会被“多屏未启用”的守卫误拦。
                _mw.cfg.data.setdefault("output", {})["multi_enabled"] = True
                # 首次从普通演出台进入：把旧输出设置同步到主屏幕，避免主屏输出开关/分辨率被旧值覆盖
                try:
                    import output_model as _om
                    _cfg = _om.active_config(_mw.cfg.data)
                    _main = _om.main_screen(_cfg) if _cfg else None
                    if _main is not None:
                        _o = _mw.cfg.data.setdefault("output", {})
                        _main["spout"] = bool(_o.get("spout_enabled", False))
                        _main["ndi"] = bool(_o.get("ndi_enabled", False))
                        _main["width"] = max(16, int(_o.get("width", _main.get("width", 1280)) or 1280))
                        _main["height"] = max(16, int(_o.get("height", _main.get("height", 720)) or 720))
                        _om.sync_legacy_output(_mw.cfg.data)
                except Exception:
                    pass
                _mw._build_multi_stage()
                _mw._move_panels_to_multi()
                # ★ #11：output_studio 建好之后再把三开关容器挪进它的工作条
                _mw._build_preview_toggles()
                _mw._place_preview_toggles(True)
                _mw.perf_stack.setCurrentWidget(_mw._multi_page)
                _mw._host_top_bar(True)      # ★ 控制条搬进页签行（用户第 1 条）
                # ★ 进入多屏：块区高度按块数自动分配（此时才拿得到真实页面高度，
                #   所以延到事件循环下一轮再做）
                from PySide6.QtCore import QTimer as _QT
                _QT.singleShot(0, lambda: _mw._auto_size_blocks_split(force=True))
                try:
                    _mw.output_studio.reload()
                    _mw.output_studio.sync_engine()
                except Exception:
                    pass
                _mw.cfg.data.setdefault("output", {})["multi_enabled"] = True
                try:
                    _mw.engine.set_frame_consumers(True)
                except Exception:                                 # noqa: BLE001
                    pass
                # 多屏开启后重新按“自动”口径决定内部倍率（多屏 CPU 回退 2/3）
                try:
                    _mw.engine.set_render_scale(0)
                except Exception:                                 # noqa: BLE001
                    pass
                _mw.lbl_status.setText(T("多屏输出已开启"))
            else:
                # ★ 先落地/取消所有延后任务：拖动预览后的 250ms 几何应用如果晚于
                #   `set_output_config(None)` 执行，会把多屏输出计划重新打开。
                try:
                    _mw._flush_pending()
                except Exception:                                  # noqa: BLE001
                    pass
                try:
                    st_off = getattr(_mw, "output_studio", None)
                    if st_off is not None:
                        t_geo = getattr(st_off, "_geo_apply_timer", None)
                        if t_geo is not None:
                            t_geo.stop()
                        st_off._geo_pending = False
                        st_off.selected_id = ""
                except Exception:                                  # noqa: BLE001
                    pass
                _mw._pending_sel = ""
                # ★ 先关状态：随后的面板搬回/信号不能让多屏块重建逻辑再压缩普通图层栈
                _mw.cfg.data.setdefault("output", {})["multi_enabled"] = False
                if not _mw.engine.running:
                    _mw._force_all_displays_closed()
                _mw._host_top_bar(False)      # ★ 控制条搬回输出页（普通演出台不显示多屏控件）
                _mw._restore_stage_panels()
                try:
                    _mw.output_panel.set_screen(None, mode="stage")
                    # 普通演出台恢复完整输出设置（多屏/单路曾隐藏过分辨率等）
                    for _w in (_mw.output_panel.lbl_resolution, _mw.output_panel.resolution,
                               _mw.output_panel.btn_show_out, _mw.output_panel.chk_aspect,
                               _mw.output_panel.chk_border, _mw.output_panel.chk_top,
                               _mw.output_panel.btn_reset_win,
                               _mw.output_panel.lbl_output_screen,
                               _mw.output_panel.screen_combo, _mw.output_panel.chk_spout,
                               _mw.output_panel.chk_ndi):
                        try:
                            _w.setVisible(True)
                        except Exception:                      # noqa: BLE001
                            pass
                except Exception:                                  # noqa: BLE001
                    pass
                try:
                    _mw.perf_stack.setCurrentIndex(0)
                except Exception:
                    pass
                # 关闭多屏 → 回到原来的单画布/单路输出逻辑
                try:
                    _mw.engine.set_output_config(None)
                except Exception:                                 # noqa: BLE001
                    pass
                # 引擎要等下一 tick 才关闭 GPU 渲染进程；等它关掉后再按单屏
                # 配置重开输出窗，避免刚切回单屏时被 native 透传守卫挡住。
                try:
                    _mw.engine.set_render_scale(0)
                except Exception:                                 # noqa: BLE001
                    pass
                try:
                    from PySide6.QtCore import QTimer as _QT
                    _QT.singleShot(250, _mw.apply_output_screen)
                except Exception:                                 # noqa: BLE001
                    pass
                try:
                    import output_model as _om
                    _om.sync_legacy_output(_mw.cfg.data)
                except Exception:                                 # noqa: BLE001
                    pass
                # ★ 2026-11-26：普通演出台必须把右侧面板回填成**全局值**。
                #   以前只切布局不回填 ⇒ 面板留着多屏主屏幕的旧值，和引擎实际读的
                #   全局值不一致（用户看到"面板关、演出却开"或反过来）。
                try:
                    _mw._reload_screen_params_ui()
                except Exception:                                 # noqa: BLE001
                    pass
                try:
                    _mw.settings.sync_beat_section()
                except Exception:                                 # noqa: BLE001
                    pass
                try:
                    _mw._sync_frame_consumers()
                except Exception:                                 # noqa: BLE001
                    pass
                _mw.lbl_status.setText(T("已切换到普通演出台"))
            # ★ 2026-11-12：必须在 multi_enabled/界面切换**之后**再放 HUD；
            #   开头那次调用时 `_multi_ui_active()` 还是旧值，会被强制拉到右上角。
            try:
                _mw.preview_panel.set_hud_align(on)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                _mw.cfg.save()
            except Exception:                                     # noqa: BLE001
                pass
            # 同步按钮勾选状态（startup/程序化切换时避免递归）
            try:
                if _mw.btn_multi_out.isChecked() != on:
                    _mw.btn_multi_out.blockSignals(True)
                    _mw.btn_multi_out.setChecked(on)
                    _mw.btn_multi_out.blockSignals(False)
                _mw.btn_multi_out.setText("多屏输出")
                _mw.btn_multi_out.setToolTip(
                    '切换单屏 / 多屏输出工作区')
            except Exception:
                pass
        except Exception as e:                                    # noqa: BLE001
            import traceback
            traceback.print_exc()
            try:
                _msgbox().warning(_mw, "多屏输出", "切换失败：%s" % e)
            except Exception:
                pass
