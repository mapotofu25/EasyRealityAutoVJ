# -*- coding: utf-8 -*-
"""配色与尺寸常量（`ui/` 层唯一"长什么样"的地方）。

为什么要单独一个模块：旧实现把颜色散落在各处，主题切换时要满文件找。
新项目**只保留深色一套**（编排工具，单窗口），颜色集中在 `PALETTE` 字典里，
尺寸集中在下方常量里。UI 各处一律引用本模块，**不写裸色值**（时间长了自己都不知道哪个是哪个）。

纪律：本模块**不 import 任何 Qt**（纯常量），任何 UI 模块都可以安全引用。
"""

from __future__ import annotations

# ==========================================================================
# 深色配色（仿 PR 的中性灰）
# ==========================================================================
PALETTE = {
    "bg":          "#11141b",     # 窗口底色
    "panel":       "#191e28",     # 面板 / 标尺底色
    "panel2":      "#222936",     # 次级面板（列表行微高亮）
    "border":      "#333c4d",     # 分隔线 / 网格
    "grid":        "#242c39",     # 时间轴网格线
    "fg":          "#e6ebf4",     # 主文字
    "fg_dim":      "#a5b3c8",     # 次要文字 / 说明
    "accent":      "#467cf0",     # 强调（选中边框、活动项）
    "accent2":     "#54e0ce",     # 次级强调（音频轨）
    "playhead":    "#ff4d4d",     # 播放头（红竖线）
    "missing":     "#e06666",     # 缺失素材（红）
    "select_bg":   "#244375",     # 列表选中底色
    "mark_phrase": "#c08a2a",     # 乐句标记 ◆（橙）
    "mark_bar":    "#9a9a9a",     # 小节标记 ●（灰）
    "audio":       "#153438",     # 音频轨带底色
}

# 片段色（按层序循环；与主题无关，纯区分用）—— 照旧实现 8 色
TRACK_COLORS = ["#467cf0", "#1D9E75", "#D85A30", "#7F77DD",
                "#EF9F27", "#D4537E", "#54e0ce", "#888780"]

# ==========================================================================
# 尺寸常量
# ==========================================================================
GUTTER = 74          # 时间轴左侧「层名列」宽度
RULER_H = 27         # 顶部时间标尺高度
ROW_H = 56           # 每条轨道默认行高（Alt+滚轮可调）
                     # ★ 2026-10-11：34→56（用户反馈「波形在时间轴的占比加大一点」）
                     #   音频轨取这条行高 ⇒ 它直接决定波形能画多高。

ROW_H_MIN = 18.0
ROW_H_MAX = 160.0    # ★ 2026-10-11：90→160（配合上面，让想更大的人能自己调）

# 标尺自适应阈值（架构方案 §4-C5：集中在一处，写成常量便于自测核对）
RULER_LABEL_MIN_PX = 34.0     # 数字标签（`mm:ss`）至少这么宽才画
RULER_LINE_MIN_PX = 2.0       # 长竖线间距至少 2px，否则整屏条纹
RULER_BAR_MIN_PX = 7.0        # ● 小节标记
RULER_PHRASE_MIN_PX = 7.0     # ◆ 乐句标记（8 拍）
RULER_BEAT_MIN_PX = 6.0       # 普通拍短刻度

# 拖拽命中片段边缘的容差（像素）—— 拉边改时长用
EDGE_TOL = 5

# 缩放上下限（秒跨度）
VIEW_SPAN_MIN = 2.0
VIEW_SPAN_MAX = 20000.0


def c(name: str) -> str:
    """按名字取色（拿不到回落 `fg`，绝不抛）。"""
    return PALETTE.get(str(name), PALETTE["fg"])


# ==========================================================================
# 全局深色样式（QSS）
# ==========================================================================
def stylesheet() -> str:
    """返回整套深色 QSS（在主窗口 `setStyleSheet` 一次即可）。

    字体优先用「微软雅黑」（Windows 中文界面/无头渲染都更稳），拿不到系统自会回落。
    """
    p = PALETTE
    return """
    QWidget { background: %(bg)s; color: %(fg)s;
              font-family: "Microsoft YaHei", "PingFang SC", sans-serif; font-size: 13px; }
    QWidget#emptyGuide { background: %(bg)s; border: 1px solid %(border)s; }
    QLabel#guideTitle { font-size: 21px; font-weight: bold; color: %(fg)s; }
    QLabel#guideTip { color: %(fg_dim)s; font-size: 13px; }
    QPushButton#guideAction { padding: 8px 24px; background: %(accent)s; color: white; font-weight: bold; }
    QPushButton#audioImport { color: %(accent2)s; background: %(audio)s; border-color: %(accent2)s; }
    QPushButton#guideAction:hover, QPushButton#audioImport:hover { background: %(select_bg)s; }
    QMainWindow::separator { background: %(border)s; }
    QPushButton { background: %(panel2)s; border: 1px solid %(border)s;
                  padding: 5px 10px; border-radius: 5px; }
    QPushButton:hover { background: %(accent)s; color: #ffffff; }
    QPushButton:disabled { color: %(fg_dim)s; background: %(panel)s; }
    QComboBox, QLineEdit, QDoubleSpinBox, QSpinBox {
        background: %(panel2)s; border: 1px solid %(border)s; border-radius: 3px; padding: 4px 6px; }
    QComboBox QAbstractItemView { background: %(panel)s; selection-background-color: %(select_bg)s; }
    QListWidget { background: %(panel)s; border: 1px solid %(border)s; }
    QListWidget::item { padding: 2px; }
    QListWidget::item:selected { background: %(select_bg)s; color: #ffffff; }
    QTabWidget::pane { border: 1px solid %(border)s; }
    QTabBar::tab { background: %(panel)s; padding: 4px 12px; border: 1px solid %(border)s;
                   border-bottom: none; }
    QTabBar::tab:selected { background: %(panel2)s; color: #ffffff; }
    QPlainTextEdit { background: %(panel)s; border: 1px solid %(border)s; }
    QGroupBox { border: 1px solid %(border)s; border-radius: 3px; margin-top: 9px; padding-top: 4px; }
    QGroupBox::title { subcontrol-origin: margin; left: 8px; color: %(fg_dim)s; }
    QSlider::groove:horizontal { height: 4px; background: %(border)s; border-radius: 2px; }
    QSlider::handle:horizontal { background: %(accent)s; width: 10px; margin: -4px 0; border-radius: 5px; }
    QSplitter::handle { background: %(border)s; }
    QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
    QMenu { background: %(panel)s; border: 1px solid %(border)s; padding: 4px; }
    QMenu::item { padding: 6px 22px; border-radius: 4px; }
    QMenu::item:selected, QListWidget::item:hover { background: %(select_bg)s; }
    QMenu::separator { height: 1px; background: %(border)s; margin: 4px; }
    QTabBar::tab:selected { border-top: 2px solid %(accent2)s; }
    QSplitter::handle:hover { background: %(accent)s; }
    QPushButton:pressed { background: %(select_bg)s; }
    QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
        border: 1px solid %(accent)s; }
    QProgressBar { background: %(panel)s; text-align: center; border: 1px solid %(border)s; }
    QProgressBar::chunk { background: %(accent)s; }
    QCheckBox { spacing: 5px; }
    QToolTip { background: %(panel2)s; color: %(fg)s; border: 1px solid %(border)s; }
    QPushButton#sheetMenu { padding-right: 20px; background: %(panel)s; border-color: %(border)s; font-weight: bold; }
    QPushButton#sheetMenu:hover, QPushButton#sheetMenu:pressed { background: %(select_bg)s; }
    QPushButton#sheetMenu::menu-indicator { subcontrol-position: center right; right: 5px; }
    QLabel#clock { color: %(accent2)s; font: bold 16px "Consolas"; }
    QTableWidget#pairs { background: %(panel)s; border: 1px solid %(border)s; selection-background-color: %(select_bg)s; }
    QTableWidget#pairs QHeaderView::section { background: %(panel2)s; color: %(fg)s; padding: 6px; border: none; }
    QLabel#section { color: %(fg)s; font-size: 14px; font-weight: bold; padding: 5px; }
    QLabel#format { color: %(fg_dim)s; padding: 4px 8px; }
    QPushButton#play { background: %(accent)s; color: white; font-weight: bold; }
    QPushButton#play:hover { background: %(select_bg)s; }
    QPushButton#play:disabled { background: %(panel2)s; color: %(fg_dim)s; }
    QListWidget { border: none; border-radius: 6px; padding: 3px; outline: none; }
    QListWidget::item { padding: 5px; border-radius: 4px; }
    QListWidget#songs::item { padding: 7px; }
    QSplitter::handle { background: %(bg)s; }
    QSplitter::handle:hover { background: %(accent)s; }
    QTabBar#fields::tab { background: %(panel)s; border: none; padding: 8px 5px; color: %(fg_dim)s; }
    QTabBar#fields::tab:selected { background: %(panel2)s; border-bottom: 2px solid %(accent2)s; color: %(accent2)s; }
    QScrollBar:vertical { background: %(bg)s; width: 9px; }
    QScrollBar::handle:vertical { background: %(border)s; min-height: 22px; border-radius: 4px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
    """ % p
