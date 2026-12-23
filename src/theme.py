# -*- coding: utf-8 -*-
"""主题管理：亮/暗双主题，QPalette + 全局 QSS。

用 palette 覆盖大部分控件配色（Fusion 风格遵守 palette），全局 QSS 处理
palette 覆盖不到的细节（菜单、滚动条、tooltip、进度条等）。
个别控件有 widget 级 setStyleSheet（优先级高于全局 QSS），这些样式里引用
V() 变量，并通过 register() 注册刷新回调——切换主题时逐个重设样式。
"""
_current = "dark"
_refreshers = []          # [(owner, callable)] 切换主题时调用重设 widget 级样式

# 颜色变量（两套：冷炭深色舞台感 + 柔和浅色日间感）
VARS = {
    "dark": {
        "bg":            "#0f0f0f",   # 主窗口底色（纯中性炭黑，不偏蓝）
        "panel":         "#161616",   # 面板表面
        "panel2":        "#1d1d1d",   # 次级列表 / 网格容器
        "row":           "#111111",   # 输入槽 / 图层行深底
        "head":          "#222222",   # 分区头部 / 表头
        "btn":           "#1b1b1b",   # 普通按钮底色
        "btn_hov":       "#252525",
        "border":        "#2b2b2b",
        "text":          "#ededed",
        "muted":         "#9a9a9a",
        "sel":           "#2a2d2d",   # 选中/高亮底（中性，不抢主色）
        "sel_bg":        "#2f7d52",
        "sel_text":      "#f7f7f7",
        "accent":        "#c2c9c9",   # 唯一产品强调色：中性银灰
        "surface_bar":   "#131313",   # 顶部主控条容器
        "card":          "#141414",   # 主界面模块化卡片底色
        "card_border":   "#242424",   # 主卡片柔和描边
        "pill_bg":       "#191919",   # 状态胶囊 / 计数芯片
        "accent_soft":   "#125b87",   # 激活标签 / 选中开关底色
        "accent_text":   "#ffffff",   # 激活标签文字色
        "accent_border": "#67cfff",   # 激活标签描边色
        "live":          "#2f7d52",   # 演出进行中主绿（仅用于开始/运行态）
        "live_top":      "#34875a",
        "live_bot":      "#296b46",
        "live_border":   "#4a9a6e",
        "warn":          "#b08a4a",   # 语义色统一降饱和
        "danger":        "#b05a5a",
    },
    "light": {
        "bg":            "#f2f2f2",
        "panel":         "#ffffff",
        "panel2":        "#e9e9e9",
        "row":           "#fafafa",
        "head":          "#e2e2e2",
        "btn":           "#ebebeb",
        "btn_hov":       "#dedede",
        "border":        "#cccccc",
        "text":          "#1d1d1d",
        "muted":         "#646464",
        "sel":           "#e2e6e6",
        "sel_bg":        "#2e7d32",
        "sel_text":      "#111111",
        "accent":        "#5f6b6b",
        "surface_bar":   "#e8e8e8",
        "card":          "#fafafa",
        "card_border":   "#dcdcdc",
        "pill_bg":       "#e6e6e6",
        "accent_soft":   "#c8e8ff",
        "accent_text":   "#00385e",
        "accent_border": "#0873b6",
        "live":          "#2e7d32",
        "live_top":      "#38963d",
        "live_bot":      "#236327",
        "live_border":   "#256628",
        "warn":          "#8a6518",
        "danger":        "#b23b3b",
    },
}


def current():
    return _current


def V(name):
    """当前主题的颜色变量（供 widget 级样式 f-string 引用）"""
    return VARS[_current][name]


def register(owner, fn):
    """注册 widget 级样式刷新回调（切换主题时调用）。owner 存弱引用防泄漏。"""
    import weakref
    _refreshers.append((weakref.ref(owner), fn))


def _run_refreshers():
    dead = []
    for ref, fn in _refreshers:
        w = ref()
        if w is None:
            dead.append((ref, fn))
            continue
        try:
            fn()
        except RuntimeError:
            dead.append((ref, fn))   # C++ 对象已删
        except Exception:            # ⚠ 2026-10-10（审计 P3）：其它异常不许中断整轮刷新
            # 旧实现只 catch RuntimeError：某个控件刷新抛别的异常会一路冒泡穿过
            # theme.apply()，导致「palette/QSS 已换、后续控件样式没换」的半应用状态，
            # 并使 ui_main.toggle_theme 的 cfg 写盘与按钮同步被跳过。这里兜底并留痕。
            try:
                import traceback
                traceback.print_exc()
            except Exception:                                      # noqa: BLE001
                pass
    for d in dead:
        try:
            _refreshers.remove(d)
        except ValueError:
            pass


def _palette(name):
    from PySide6.QtGui import QPalette, QColor
    v = VARS[name]
    p = QPalette()
    def c(x):
        return QColor(v[x])
    p.setColor(QPalette.Window, c("bg"))
    p.setColor(QPalette.WindowText, c("text"))
    p.setColor(QPalette.Base, c("row"))
    p.setColor(QPalette.AlternateBase, c("panel2"))
    p.setColor(QPalette.Text, c("text"))
    p.setColor(QPalette.Button, c("btn"))
    p.setColor(QPalette.ButtonText, c("text"))
    p.setColor(QPalette.ToolTipBase, c("head"))
    p.setColor(QPalette.ToolTipText, c("text"))
    p.setColor(QPalette.Highlight, c("sel"))
    p.setColor(QPalette.HighlightedText, c("sel_text"))
    p.setColor(QPalette.PlaceholderText, c("muted"))
    for grp in (QPalette.Disabled,):
        p.setColor(grp, QPalette.WindowText, c("muted"))
        p.setColor(grp, QPalette.Text, c("muted"))
        p.setColor(grp, QPalette.ButtonText, c("muted"))
    return p


def danger_icon(size=11):
    """危险动作的小红点图标（删除类菜单项用，2026-09-27）。

    Qt 的 QAction **没法直接设文字颜色**，所以用一个「红点」前缀把删除类操作标出来，
    免得它和相邻的普通操作混在一起被看错（图层菜单里"删除图层"就挨着"重置本层设置"）。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#e24b4a" if _current == "dark" else "#c62828"))
        p.drawEllipse(1, 1, size - 2, size - 2)
    finally:
        p.end()
    return QIcon(pm)


def _qss(name):
    """全局 QSS。

    ★ 2026-09-27 视觉统一（用户："看起来乱乱的"）：原来只覆盖了最基本的几类控件，
      于是「控件高度不一、圆角/内边距各不相同、勾选框和滑杆是系统默认样、菜单项挤在一起」
      这些不一致全都露在脸上。这里统一给出：
        · **统一控件高度**（表单类 24px；设置里的按钮 26px；工具条上的大按钮由代码
          `setMinimumHeight(32)` 覆盖 ⇒ 现场按钮仍更大好点，配置区更紧凑）；
        · 统一圆角 5px / 内边距 / hover 态；
        · 补齐原来没样式的：勾选框指示器、水平滑杆、菜单项、下拉箭头、微调按钮、
          分组框（标题压线问题）、滚动条 hover、工具提示内边距。
      ⚠ 各控件的 **widget 级 setStyleSheet 优先级更高**（色板、图层头等），不会被这里覆盖。
      ⚠ 写 QSS 时 f-string 里的花括号必须双写 `{{ }}`。
    """
    v = VARS[name]
    return f"""
QMainWindow, QDialog {{ background: {v['bg']}; }}
QWidget {{ color: {v['text']}; }}
QWidget[stageCard="true"], QFrame#stageRightFrame {{
    background: {v['card']};
    border: 1px solid {v['card_border']};
    border-radius: 10px;
}}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QMenuBar {{ background: {v['panel']}; color: {v['text']}; }}
QMenuBar::item {{ padding: 3px 10px; }}
QMenuBar::item:selected {{ background: {v['sel']}; }}
QMenu {{ background: {v['panel']}; color: {v['text']};
         border: 1px solid {v['border']}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 6px 28px 6px 24px; border-radius: 5px; }}
QMenu::item:selected {{ background: {v['sel']}; color: {v['sel_text']}; }}
QMenu::item:disabled {{ color: {v['muted']}; }}
QMenu::separator {{ height: 1px; background: {v['border']}; margin: 4px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; }}

QPushButton {{ background: {v['btn']}; color: {v['text']};
               border: 1px solid {v['border']}; border-radius: 6px; padding: 4px 12px;
               min-height: 26px; }}
QPushButton:hover {{ background: {v['btn_hov']}; border-color: {v['accent_border']}; }}
QPushButton:pressed {{ background: {v['sel']}; }}
QPushButton:checked {{ background: {v['accent_soft']}; color: {v['accent_text']};
                       border-color: {v['accent_border']}; }}
QPushButton:disabled {{ color: {v['muted']}; border-color: {v['border']}; }}
QPushButton#blackoutToggle:checked {{ background: #7d343d; color: #ffffff;
    border-color: {v['danger']}; font-weight: bold; }}
QPushButton#freezeToggle:checked {{ background: {v['accent_soft']}; color: {v['accent_text']};
    border-color: {v['accent_border']}; font-weight: bold; }}

QComboBox {{ background: {v['btn']}; color: {v['text']};
             border: 1px solid {v['border']}; border-radius: 6px;
             padding: 2px 22px 2px 8px; min-height: 26px; }}
QComboBox:hover {{ border-color: {v['accent_border']}; }}
QComboBox:focus {{ border-color: {v['accent']}; }}
QComboBox QAbstractItemView {{ background: {v['panel']}; color: {v['text']};
             border: 1px solid {v['border']}; border-radius: 6px; padding: 3px;
             selection-background-color: {v['sel']}; selection-color: {v['sel_text']}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QTimeEdit {{ background: {v['row']}; color: {v['text']};
             border: 1px solid {v['border']}; border-radius: 6px;
             padding: 2px 8px; min-height: 26px; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {v['accent']}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 15px; background: {v['btn']};
             border: none; border-left: 1px solid {v['border']}; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {v['btn_hov']}; }}

QCheckBox, QRadioButton {{ color: {v['text']}; spacing: 6px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px;
             border: 1px solid {v['border']}; border-radius: 4px; background: {v['row']}; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {v['accent']}; }}
/* ★ 用户反馈（2026-09-27）：选中态**不要整块填满** —— 要「里面的色块比外轮廓小一圈」。
   做法：用 3px 边框把填色往里缩，外轮廓仍是 border 色，中间露出 accent 方块。 */
/* ⚠⚠ 这里必须写 `width/height: 12px`（而不是沿用 16px）——Qt 的 width/height 是
   **内容盒**，边框画在外面：未勾选 = 16+2×1 = 18px，勾选若仍写 16 就变成 16+2×3 = 22px
   ⇒ **勾选后整块胀大 4px、标签跟着右移**，一列复选框看起来"间距不一样"
   （用户 2026-10-01 截图反馈）。改成 12px 后 12+6 = 18px，与未勾选**外轮廓等大**，
   里层色块依旧比外轮廓小一圈（保留 2026-09-27 的设计意图）。 */
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
             width: 12px; height: 12px;
             background: {v['accent_border']}; border: 3px solid {v['border']}; }}
QCheckBox::indicator:checked:hover, QRadioButton::indicator:checked:hover {{
             border-color: {v['accent']}; }}
QRadioButton::indicator, QRadioButton::indicator:checked {{ border-radius: 8px; }}

QSlider::groove:horizontal {{ height: 4px; background: {v['panel2']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {v['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; margin: -5px 0; border-radius: 6px;
             background: {v['accent']}; }}
QSlider::handle:horizontal:hover {{ background: {v['text']}; }}

QListWidget {{ background: {v['panel2']}; color: {v['text']};
               border: 1px solid {v['border']}; border-radius: 8px; }}
QListWidget::item {{ padding: 4px 6px; border-radius: 5px; }}
QListWidget::item:selected {{ background: {v['sel']}; color: {v['sel_text']}; }}
QListWidget::item:hover {{ background: {v['btn_hov']}; }}

QGroupBox {{ color: {v['text']}; background: {v['panel']}; border: 1px solid {v['border']};
             border-radius: 10px; margin-top: 10px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {v['muted']}; font-weight: 600; }}
QGroupBox#djFilterSection::title {{ color: {v['accent_border']}; font-weight: 700; }}

QProgressBar {{ background: {v['panel2']}; border: none; border-radius: 4px; color: {v['text']}; text-align: center; }}
QProgressBar::chunk {{ background: {v['accent']}; border-radius: 4px; }}
QToolTip {{ background: {v['head']}; color: {v['text']}; border: 1px solid {v['border']};
            border-radius: 6px; padding: 5px 8px; }}

QStatusBar {{ background: {v['surface_bar']}; border-top: 1px solid {v['border']}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {v['muted']}; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 5px; margin: 4px 1px; border-radius: 2px; }}
QSplitter::handle:vertical {{ height: 5px; margin: 1px 4px; border-radius: 2px; }}
QSplitter::handle:hover {{ background: {v['accent_border']}; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {v['border']}; border-radius: 4px; min-height: 24px;
                               margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: {v['muted']}; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {v['border']}; border-radius: 4px; min-width: 24px;
                                 margin: 2px; }}
QScrollBar::handle:horizontal:hover {{ background: {v['muted']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QTabWidget::pane {{ border: 1px solid {v['border']}; border-radius: 10px;
                    background: {v['panel']}; top: -1px; padding: 6px; }}
QTabBar {{ background: transparent; padding: 0; }}
QTabBar::tab {{ background: transparent; color: {v['muted']};
                padding: 7px 14px; border: none; border-bottom: 2px solid transparent;
                margin: 0 2px; }}
QTabBar::tab:hover {{ color: {v['text']}; border-bottom-color: {v['border']}; }}
QTabBar::tab:selected {{ background: transparent; color: {v['text']};
                         border-bottom-color: {v['accent']}; font-weight: 600; }}

QTableWidget, QTreeWidget {{ background: {v['row']}; alternate-background-color: {v['panel']};
                             border: 1px solid {v['border']}; border-radius: 8px;
                             gridline-color: transparent; }}
QTableWidget::item, QTreeWidget::item {{ padding: 4px 6px; }}
QHeaderView {{ background: {v['head']}; }}
QHeaderView::section {{ background: {v['head']}; color: {v['muted']}; font-weight: 600;
                        border: none; border-bottom: 1px solid {v['border']};
                        padding: 6px 8px; }}
QTableCornerButton::section {{ background: {v['head']}; border: none; }}
QToolBox::tab {{ background: {v['head']}; color: {v['text']}; border: 1px solid {v['border']};
                 border-radius: 6px; padding: 4px 8px; }}
"""


def apply_titlebar(widget):
    """在 Windows 10/11 上同步原生窗口标题栏深浅模式，消除顶部亮色边框割裂感。"""
    import os
    if os.name != "nt" or widget is None:
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dark = ctypes.c_int(1 if _current == "dark" else 0)
        dwm = ctypes.windll.dwmapi
        # Win11 / Win10 20H1+ 用 20；更早期 Win10 兼容回退 19
        res = dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        if res != 0:
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark), ctypes.sizeof(dark))
    except Exception:                                              # noqa: BLE001
        pass


def apply_font(app):
    """统一现代无衬线字体栈；数字启用 tabular-nums（字体支持时生效）。"""
    try:
        from PySide6.QtGui import QFont
        f = QFont()
        f.setFamilies(["MiSans", "HarmonyOS Sans SC", "Noto Sans SC",
                       "Microsoft YaHei UI", "Segoe UI"])
        f.setPointSize(9)
        try:
            f.setFeature(QFont.Tag.fromString("tnum"), 1)
        except Exception:                                      # noqa: BLE001
            pass
        app.setFont(f)
    except Exception:                                          # noqa: BLE001
        pass


def apply(app, name=None):
    """应用主题（app 级 palette + QSS）并重设已注册的 widget 级样式。持久化由调用方负责。"""
    global _current
    if name not in VARS:
        name = "dark"
    _current = name
    apply_font(app)
    app.setPalette(_palette(name))
    app.setStyleSheet(_qss(name))
    _run_refreshers()


def toggle(app):
    apply(app, "light" if _current == "dark" else "dark")
    return _current
