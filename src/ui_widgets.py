# -*- coding: utf-8 -*-
"""主窗口独立子面板、弹窗、叠加层与窗口事件过滤器。

从 `ui_main.py` 拆出以降低主窗口文件体积；所有对外符号均在 `ui_main.py`
保留重导出，保证既有测试与调用方兼容。
"""
import ctypes
import os
import re
import weakref

from PySide6.QtCore import Qt, QTimer, QPoint, QRectF, QObject, QEvent, QAbstractNativeEventFilter, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout,
    QComboBox, QPushButton, QSlider, QCheckBox, QGroupBox, QDialog,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView, QApplication,
    QProgressBar, QScrollArea, QFrame, QSizePolicy, QTabWidget,
)

import i18n
from i18n import tr, T, Tf
from config import exe_dir, DEFAULT_SPOUT_NAME
from app_paths import data_root
from arrow_combo import ArrowComboBox
import theme
from panels import CollapsibleSection, I18nDialog
from settings_tabs import SettingsTabs


# 素材库「动态」「分类」两个下拉的悬浮说明。
# 「已扫描 / 排除扫描 / 未扫描 / 文件丢失」是「分类」下拉里的独立选项，不再属于动态档。
_FILTER_TIP = (
    "按动态档位筛选：低动态 / 中动态 / 高动态 / 频闪。\n"
    "「全部」= 不限动态档位；未扫描的素材没有动态标签，不会出现在 1~4 档里。")

_LIB_CATEGORY_TIP = (
    "按素材分类筛选：\n"
    "「全部」= 库里所有素材；\n"
    "「已扫描」= 已完成扫描分析的素材（不含排除扫描、未扫描、文件丢失）；\n"
    "「排除扫描」= 右键设过「排除自动匹配」的素材；\n"
    "「未扫描」= 还没有任何标签（没跑过「扫描素材」）的视频素材（图片/GIF 不扫描）；\n"
    "「文件丢失」= 磁盘上找不到文件的素材。\n"
    "分类按「文件丢失 → 排除扫描 → 已扫描 → 未扫描」互斥归类。")

class _BorderFrame(QFrame):
    """轻量自绘边框容器：通过 paintEvent 绘制圆角底色与边框，彻底避免 setStyleSheet() 触发子树 re-polish。"""

    def __init__(self, parent=None, *, bg_token=None):
        super().__init__(parent)
        self._border_color: QColor | None = None
        self._border_width: int = 0
        self._border_radius: int = 6
        self._bg_color: QColor | None = None
        self._bg_token: str | None = bg_token
        self._style_sig = None
        _self_ref = weakref.ref(self)

        def _theme_cb(_r=_self_ref):
            obj = _r()
            if obj is not None:
                obj._on_theme_change()

        theme.register(self, _theme_cb)

    def _on_theme_change(self):
        if self._bg_token is not None and (
                self._border_color is not None or self._bg_color is not None):
            try:
                bgcol = QColor(theme.V(self._bg_token))
                if bgcol.isValid():
                    self._bg_color = bgcol
                    self._style_sig = (
                        self._border_color.rgba() if self._border_color is not None else None,
                        self._border_width,
                        self._border_radius,
                        bgcol.rgba(),
                    )
            except Exception:                                  # noqa: BLE001
                pass
        try:
            self.update()
        except RuntimeError:
            pass

    def set_border_style(self, color, width=1, radius=6, bg=None):
        if color is None or color == "" or int(width or 0) <= 0:
            bcol = None
            bw = 0
        else:
            bcol = color if isinstance(color, QColor) else QColor(str(color))
            if not bcol.isValid():
                bcol = None
                bw = 0
            else:
                bw = max(1, int(width))
        br = max(0, int(radius or 0))
        if bg is None:
            if bcol is not None and self._bg_token:
                try:
                    bgcol = QColor(theme.V(self._bg_token))
                    if not bgcol.isValid():
                        bgcol = None
                except Exception:                              # noqa: BLE001
                    bgcol = None
            else:
                bgcol = None
        else:
            bgcol = bg if isinstance(bg, QColor) else QColor(str(bg))
            if not bgcol.isValid():
                bgcol = None
        sig = (
            bcol.rgba() if bcol is not None else None,
            bw,
            br,
            bgcol.rgba() if bgcol is not None else None,
        )
        if sig == self._style_sig:
            return
        self._style_sig = sig
        self._border_color = bcol
        self._border_width = bw
        self._border_radius = br
        self._bg_color = bgcol
        self.update()

    def paintEvent(self, ev):
        if self._border_color is None and self._bg_color is None:
            super().paintEvent(ev)
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            bw = self._border_width
            half = bw * 0.5 if bw > 0 else 0.0
            rect = QRectF(self.rect()).adjusted(half, half, -half, -half)
            r = float(self._border_radius)
            if self._bg_color is not None:
                p.setBrush(self._bg_color)
            else:
                p.setBrush(Qt.NoBrush)
            if self._border_color is not None and bw > 0:
                pen = QPen(self._border_color, bw)
                pen.setJoinStyle(Qt.RoundJoin)
                p.setPen(pen)
            else:
                p.setPen(Qt.NoPen)
            if r > 0:
                p.drawRoundedRect(rect, r, r)
            else:
                p.drawRect(rect)
        finally:
            p.end()


# 「清除分析数据」的确认文案 —— **提成模块级常量**，因为它是 i18n 的 key：
#   中文原文即 key，与 `i18n_map.ZH2EN` 必须**逐字一致**，否则英文界面直接显示中文。
#   以前这条文案内联在 `ask_clear_analysis` 里，改文案时忘了同步 i18n（实测发生过）。
#   `tools/_test_clear_keep_external.py` 的 (f) 就是拿这个常量去查 ZH2EN。
CLEAR_ANALYSIS_TIP = (
    "将清除本机曲库的自动分析结果：指纹、BPM、节拍网格、自动段落\n"
    "（同时清理已移出曲库的历史指纹缓存）。\n"
    "以下内容一律保留：\n"
    "  · 音乐文件与曲库列表\n"
    "  · 手工标注（手改的 BPM / 拍锚点 / 段落）\n"
    "  · 码表：码表本身与它内嵌曲目的指纹（照常认歌）\n"
    "  · 导入的曲库分析包：节拍网格、封面、指纹"
)

# ★★★ 2026-11-06：「后处理 · 手动」每行右边那个齿轮按钮的样式（**必须自带**）。
#   全局 QSS 的 `QPushButton{padding:4px 10px; min-height:26px}` 会把 30×20 的按钮
#   内容区挤成 10×36 ⇒ 齿轮被压成一条竖缝（用户：「logo 图标没法正常显示」）。
#   ⚠ 抽成模块常量是为了让 `tools/_test_pp_gear_btn.py` 用**同一份**样式去验证，
#     而不是测试里再抄一遍（抄一遍的测试等于没测）。
#   ⚠ min/max-height 是**内容高**：20 的话连边框一共 22，会把表格行顶高 2px；
#     设 18 ⇒ 成品正好 30×20，和同一行的复选框齐平。
PP_GEAR_STYLE = ("QPushButton{padding:0;min-height:18px;max-height:18px;"
                 "font-size:13px;border-radius:3px;}")

# 后处理效果的配置键 → 界面中文名（配置里存的是英文 key，状态行要显示中文）
POSTFX_CN = {
    "chromatic": "色差", "bloom": "辉光", "glitch": "故障位移", "exposure": "曝光脉冲",
    "saturation": "饱和度脉冲", "softfocus": "柔焦", "trails": "拖影", "grain": "颗粒",
    "pixelate": "像素化", "mirror": "左右镜像", "deform": "音频反应变形",
    "zoom_blur": "径向模糊", "lens_distortion": "镜头扭曲", "monochrome": "黑白渐变",
}


def postfx_status_text(pi):
    """把引擎的 `_postfx_info` 变成状态行文案（纯函数，便于自测）。

    设计目的：用户报"后处理看不出效果"时，界面必须能直接回答
    ——是关着？被码表/Kv 接管？还是强度只有 3%？
    """
    pi = pi or {}
    st_txt = pi.get("state") or ""
    fx = pi.get("fx") or {}
    if st_txt:
        return Tf("后处理：{}", T(st_txt))
    if not fx:
        return T('后处理：无生效效果')
    names = sorted(fx.items(), key=lambda kv: -kv[1])
    body = " · ".join("%s %d%%" % (T(POSTFX_CN.get(k, k)), round(v * 100))
                      for k, v in names if v > 0.004)
    if not body:
        body = T("强度为 0（能量过低或全局强度为 0）")
    mode_txt = T("自动") if pi.get("mode") == "auto" else T("手动")
    return Tf("后处理（{}）：{}", mode_txt, body)


def cpu_percent():
    """轻量 CPU 占用率（GetSystemTimes）"""
    import ctypes.wintypes as wt

    class FT(wt.FILETIME):
        pass

    kern_idle = FT()
    kern_user = FT()
    kern_sys = FT()
    if not ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(kern_idle), ctypes.byref(kern_user), ctypes.byref(kern_sys)):
        return 0.0
    now = (kern_idle.dwLowDateTime | kern_idle.dwHighDateTime << 32,
           (kern_user.dwLowDateTime | kern_user.dwHighDateTime << 32) +
           (kern_sys.dwLowDateTime | kern_sys.dwHighDateTime << 32))
    if not hasattr(cpu_percent, "_prev"):
        cpu_percent._prev = now
        return 0.0
    pi, pt = cpu_percent._prev
    di = now[0] - pi
    dt = now[1] - pt
    cpu_percent._prev = now
    if dt <= 0:
        return 0.0
    return max(0.0, min(100.0, (1 - di / dt) * 100))


def _build_up_scope(main):
    from build_up_fx import screen_scope
    data = getattr(getattr(main, "cfg", None), "data", {})
    selected = getattr(getattr(main, "output_studio", None), "selected_id", "")
    return screen_scope(main.engine.layers, data, selected)


class BuildUpLayersDialog(QDialog):
    """Rebuild from the current layer stack each time the selector opens."""

    def __init__(self, main, parent=None):
        from build_up_fx import LOCKED_HINT, participates
        super().__init__(parent)
        self.main = main
        screen, source, layers = _build_up_scope(main)
        title = T("Build Up 应用图层")
        if screen:
            title += " · " + str(screen.get("name") or screen.get("id") or "")
        self.setWindowTitle(title)
        self.setModal(True)
        self.setAttribute(Qt.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        if source and source is not screen:
            note = QLabel(Tf("跟随「{}」，勾选会同时修改来源屏的图层。",
                             source.get("name") or source.get("id") or ""))
            note.setTextFormat(Qt.PlainText)
            note.setWordWrap(True)
            layout.addWidget(note)
        hint = QLabel(T("默认只选自动匹配的前景和背景。勾选后立即生效。"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        rows = QVBoxLayout(content)
        if not layers:
            rows.addWidget(QLabel(T("当前屏幕没有可用图层。")))
        for i, layer in enumerate(layers):
            if getattr(layer, "is_cuesheet", False):
                role = T("码表")
            elif getattr(layer, "auto_mode", False):
                role = T("前景") if layer.role == "fg" else T("背景")
            else:
                role = T("普通")
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(3, 4, 3, 4)
            name = str(layer.name).replace("&", "&&")
            check = QCheckBox(f"{i+1}   {name}  ·  {role}")
            check.setObjectName(f"buildUpLayer{i}")
            check.setChecked(participates(layer))
            line.addWidget(check)
            if getattr(layer, "lock_motion", False):
                check.setEnabled(False)
                check.setStyleSheet("QCheckBox:disabled {color:#888;}")
                check.setAttribute(Qt.WA_TransparentForMouseEvents)
                check.setToolTip(T(LOCKED_HINT))
                row.setToolTip(check.toolTip())
                label = QLabel(T("已锁定"))
                label.setEnabled(False)
                label.setAttribute(Qt.WA_TransparentForMouseEvents)
                line.addWidget(label)
            else:
                check.toggled.connect(lambda on, target=layer: self._toggle(target, on))
            rows.addWidget(row)
        rows.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll)
        done = QPushButton(T("完成"))
        done.clicked.connect(self.accept)
        layout.addWidget(done)
        self.resize(395, min(510, 185 + 42 * len(layers)))

    def _toggle(self, layer, checked):
        if not getattr(layer, "lock_motion", False) and layer in _build_up_scope(self.main)[2]:
            layer.build_up_enabled = bool(checked)
            self.main.save_layers(refresh_playing=False)


class SettingsPanel(QWidget):
    """右侧设置：折叠分区（行为模式 / 效果 / 逐拍交替 / 输出）"""

    def _sync_build_up_random(self):
        from build_up_fx import RANDOM_OPTIONS, random_pool
        pool = random_pool(self.main.cfg.data.get("build_up_random"))
        self.build_up_random.setText(Tf("选择随机效果（{}/{}）", len(pool), len(RANDOM_OPTIONS)))
        self.build_up_random.setVisible(self.build_up_effect.currentData() == "random")
        enabled = self.build_up_switch.isChecked()
        self.build_up_random.setEnabled(enabled)
        self.build_up_effect.setEnabled(enabled)
        self.build_up_strength.setEnabled(enabled)
        self.build_up_layers.setEnabled(enabled)

    def _open_build_up_random(self):
        from build_up_picker import BuildUpPicker
        dialog = BuildUpPicker(self.main.cfg, self)
        dialog.accepted.connect(self._sync_build_up_random)
        dialog.open()

    def _toggle_build_up(self, enabled):
        cfg = self.main.cfg
        choice = self.build_up_effect.currentData()
        cfg["build_up_last_effect"] = choice
        cfg["build_up_effect"] = choice if enabled else "off"
        self._sync_build_up_random()
        cfg.request_save()

    def _set_build_up_strength(self, index):
        code = self.build_up_strength.itemData(index)
        cfg = self.main.cfg
        if code and cfg.data.get("build_up_strength") != code:
            cfg["build_up_strength"] = code
            cfg.request_save()

    def _set_build_up_effect(self, index):
        code = self.build_up_effect.itemData(index)
        self._sync_build_up_random()
        if code and self.build_up_switch.isChecked() and self.main.cfg.data.get("build_up_effect") != code:
            self.main.cfg["build_up_effect"] = code
            self.main.cfg.request_save()

    def __init__(self, main):
        super().__init__()
        self.main = main
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(6)
        box = QVBoxLayout()
        box.setSpacing(6)
        outer.addLayout(box)
        self._sections = {}

        # ---- Kv 主视觉图层（置顶分区；仅当存在 Kv 图层时显示）----
        from PySide6.QtWidgets import QToolButton
        from config import DEFAULTS

        pk = QWidget()
        gk = QGridLayout(pk)
        gk.setVerticalSpacing(8)
        gk.setColumnStretch(1, 1)
        gk.addWidget(QLabel("静音多久显示 KV"), 0, 0)
        self.kv_silent = QSlider(Qt.Horizontal)
        self.kv_silent.setRange(0, 100)      # ×10 → 0.0 ~ 10.0 s
        self.kv_silent.setValue(20)
        self.kv_silent.setToolTip("声音消失后必须持续静音这么多秒，待机层才切入（防半拍停顿导致突兀闪现）")
        self.kv_silent_lbl = QLabel("2.0 s")
        self.kv_silent_lbl.setMinimumWidth(58)
        self.kv_silent_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gk.addWidget(self.kv_silent, 0, 1)
        gk.addWidget(self.kv_silent_lbl, 0, 2)
        gk.addWidget(QLabel("有声多久隐藏 KV"), 1, 0)
        self.kv_resume = QSlider(Qt.Horizontal)
        self.kv_resume.setRange(1, 50)       # ×10 → 0.1 ~ 5.0 s
        self.kv_resume.setValue(25)
        self.kv_resume.setToolTip("检测到声音恢复后，持续有声这么多秒才把待机层切出")
        self.kv_resume_lbl = QLabel("2.5 s")
        self.kv_resume_lbl.setMinimumWidth(58)
        self.kv_resume_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gk.addWidget(self.kv_resume, 1, 1)
        gk.addWidget(self.kv_resume_lbl, 1, 2)
        gk.addWidget(QLabel("素材轮换间隔"), 2, 0)
        self.kv_switch = QSlider(Qt.Horizontal)
        self.kv_switch.setRange(0, 600)
        self.kv_switch.setToolTip("Kv 显示期间每隔多少秒换下一个素材；0 = 不轮换（保持当前素材）")
        self.kv_switch_lbl = QLabel("0.0 s")
        self.kv_switch_lbl.setMinimumWidth(58)
        self.kv_switch_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gk.addWidget(self.kv_switch, 2, 1)
        gk.addWidget(self.kv_switch_lbl, 2, 2)

        # 折叠只影响可见性，切换屏幕时仍回填该屏的检测和过渡参数。
        self.btn_kv_adv = QToolButton()
        self.btn_kv_adv.setText("静音检测与过渡")
        self.btn_kv_adv.setCheckable(True)
        self.btn_kv_adv.setArrowType(Qt.RightArrow)
        self.btn_kv_adv.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_kv_adv.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        gk.addWidget(self.btn_kv_adv, 3, 0, 1, 3)
        self.kv_adv = QWidget()
        self.kv_adv.hide()
        gk.addWidget(self.kv_adv, 4, 0, 1, 3)
        self.btn_kv_adv.toggled.connect(self.kv_adv.setVisible)
        self.btn_kv_adv.toggled.connect(
            lambda on: self.btn_kv_adv.setArrowType(Qt.DownArrow if on else Qt.RightArrow))
        adv = QGridLayout(self.kv_adv)
        adv.setContentsMargins(0, 0, 0, 0)
        adv.setVerticalSpacing(8)
        adv.setColumnStretch(1, 1)
        adv.addWidget(QLabel("静音判定阈值"), 0, 0)
        self.kv_db = QSlider(Qt.Horizontal)
        self.kv_db.setRange(-600, -200)
        self.kv_db.setValue(-500)
        self.kv_db.setToolTip("低于这个音量时，开始计算静音时间。")
        self.kv_db_lbl = QLabel("-50.0 dB")
        self.kv_db_lbl.setMinimumWidth(58)
        self.kv_db_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        adv.addWidget(self.kv_db, 0, 1)
        adv.addWidget(self.kv_db_lbl, 0, 2)
        self.btn_noise_floor = QPushButton("自动检测底噪")
        self.btn_noise_floor.setToolTip('监听 3 秒，将静音阈值设为底噪以上 3 dB。')
        adv.addWidget(self.btn_noise_floor, 1, 1, 1, 2)
        adv.addWidget(QLabel("切入方式"), 2, 0)
        self.kv_in_trans = ArrowComboBox()
        self.kv_in_trans.addItems(["淡入（Fade）", "硬切（Cut）", "故障（Glitch）"])
        adv.addWidget(self.kv_in_trans, 2, 1, 1, 2)
        adv.addWidget(QLabel("切入时长"), 3, 0)
        self.kv_in_dur = QSlider(Qt.Horizontal)
        self.kv_in_dur.setRange(1, 50)       # ×10 → 0.1 ~ 5.0 s
        self.kv_in_dur.setValue(round(DEFAULTS["kv"]["in_dur"] * 10))
        self.kv_in_dur_lbl = QLabel("%.1f s" % DEFAULTS["kv"]["in_dur"])
        self.kv_in_dur_lbl.setMinimumWidth(58)
        self.kv_in_dur_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        adv.addWidget(self.kv_in_dur, 3, 1)
        adv.addWidget(self.kv_in_dur_lbl, 3, 2)
        adv.addWidget(QLabel("切出方式"), 4, 0)
        self.kv_out_trans = ArrowComboBox()
        self.kv_out_trans.addItems(["淡出（Fade）", "硬切（Cut）", "缩放（Zoom）"])
        adv.addWidget(self.kv_out_trans, 4, 1, 1, 2)
        adv.addWidget(QLabel("切出时长"), 5, 0)
        self.kv_out_dur = QSlider(Qt.Horizontal)
        self.kv_out_dur.setRange(1, 30)      # ×10 → 0.1 ~ 3.0 s
        self.kv_out_dur.setValue(round(DEFAULTS["kv"]["out_dur"] * 10))
        self.kv_out_dur_lbl = QLabel("%.1f s" % DEFAULTS["kv"]["out_dur"])
        self.kv_out_dur_lbl.setMinimumWidth(58)
        self.kv_out_dur_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        adv.addWidget(self.kv_out_dur, 5, 1)
        adv.addWidget(self.kv_out_dur_lbl, 5, 2)
        pk.setToolTip("静音时切入，有声时切出；不参与自动选片。")
        self._add_section(box, "Kv 主视觉图层", pk)
        self._kv_noise_timer = None

        # ---- 行为模式 ----
        p1 = QWidget()
        gm = QGridLayout(p1)
        gm.addWidget(QLabel("素材切换节奏"), 0, 0)
        self.mode_combo = ArrowComboBox()
        # ★ 2026-10-25：加回「手动」——选它之后**完全不做自动切换**，
        #   只有你按「下一素材」快捷键/按钮或「播放此素材」才换画面。
        #   Kv 待机层、码表、自愈看门狗都不受影响（它们本来就不走"自动换素材"）。
        self.mode_combo.addItems(['自动', "8 拍", "16 拍",
                                  "32 拍", "64 拍",
                                  '手动'])
        self.mode_combo.setToolTip(T("自动按音乐变化选择 16 拍或 32 拍。也可以指定拍数，或选手动自行切换。"))
        gm.addWidget(self.mode_combo, 0, 1)
        self.lbl_cur_mode = QLabel("当前节奏: -")
        self.lbl_cur_mode.setStyleSheet(f"color:{theme.V('accent_text')};")
        self.lbl_cur_mode.setWordWrap(True)
        gm.addWidget(self.lbl_cur_mode, 1, 0, 1, 2)
        gm.setRowStretch(6, 1)
        # 页面已建好，注册在下面统一做（见「设置面板重组」）

        # ---- 效果 ----
        p2 = QWidget()
        ga = QGridLayout(p2)
        # ★ 2026-09-27：「渲染帧率 / GPU 解码」原来混在「效果」里，其实是**性能**项 —— 单独成页。
        p_perf = QWidget()
        # ★ 2026-11-11（用户图2：性能区行距太宽）：性能项只有 3 行，不要吃掉
        #   右侧剩余高度。最大高度=sizeHint，多余空间留给输出设置。
        p_perf.setSizePolicy(QSizePolicy.Policy.Preferred,
                             QSizePolicy.Policy.Maximum)
        gp = QGridLayout(p_perf)
        ga.addWidget(QLabel("画面跟拍缩放"), 0, 0)
        self.intensity = ArrowComboBox()
        self.intensity.addItems([tr("intensity_off"), tr("intensity_low"),
                                 tr("intensity_mid"), tr("intensity_high"),
                                 tr("intensity_xhigh")])
        self.intensity.setToolTip(T("关闭：画面不随低频能量脉冲缩放（其余效果不受影响）"))
        ga.addWidget(self.intensity, 0, 1)
        ga.addWidget(QLabel("过渡方式"), 1, 0)
        self.transition = ArrowComboBox()
        self.transition.addItems(["跟随模式", "淡入淡出", "硬切", "滑动", "缩放", "故障"])
        self.transition.setToolTip(T("跟随模式：常规=淡入淡出，逐拍=硬切"))
        ga.addWidget(self.transition, 1, 1)
        self.energy_map = QCheckBox("按音乐强弱选素材")
        self.energy_map.setToolTip(T("自动选素材时，高潮优先选动感画面，舒缓时优先选平缓画面。"))
        self.bpm_sync = QCheckBox("视频速度跟随音乐")
        self.bpm_sync.setToolTip(T("音乐节奏越快，视频播放越快。不会改变音乐速度。"))
        ga.addWidget(self.energy_map, 2, 0, 1, 2)
        ga.addWidget(self.bpm_sync, 3, 0, 1, 2)
        self.chk_beat_grid = QCheckBox("切换画面对齐八拍")
        self.chk_beat_grid.setToolTip(T("曲库有这首歌的节拍数据时，尽量在每组八拍的开头切换。没有数据时自动跟随实时节拍。"))
        gm.addWidget(self.chk_beat_grid, 2, 0, 1, 2)
        # ★ 2026-10-30 用户：「去掉这个选项」（截图指向「八拍相位翻转」）——
        #   手动翻转是给"离线乐句相位判反"打的补丁，用户不想再靠它；
        #   相位问题改为**在日志里量出来**（见 engine `_auto_switch_tick` 的「拍位切换」行：
        #   栅格=8 且残差≈0 ⇒ 对齐正常；栅格=4 ⇒ 根本没进网格模式）。
        #   ⚠ 已存的 `grid_flip` 仍然被引擎读取（老配置不会突然变调），只是不能再手动改。
        gp.addWidget(QLabel("渲染帧率"), 0, 0)
        self.render_fps = ArrowComboBox()
        self.render_fps.addItems(["60", "30", "20"])
        self.render_fps.setToolTip("设置画面每秒合成次数；常规 25~30fps 素材推荐 30，高帧率素材或需要更高流畅度时可选 60")
        gp.addWidget(self.render_fps, 0, 1)
        self.chk_gpu = QCheckBox("GPU 加速（DXV 解码和部分后期效果）")
        self.chk_gpu.setToolTip("用显卡解码 DXV 并加速部分后期效果。不支持时自动使用 CPU。DXV 解码在下次切换素材时生效。")
        gp.addWidget(self.chk_gpu, 1, 0, 1, 2)
        visual = QGroupBox("音频可视化")
        self.spectrum_group = visual
        visual.setProperty("_i18nDynamic", True)
        visual_row = QHBoxLayout(visual)
        self.spectrum_on = QCheckBox("径向频谱")
        self.spectrum_on.setToolTip("在画面中央显示随音乐跳动的圆环。需要音频输入，关闭后处理也能使用。")
        self.spectrum_level = QSlider(Qt.Horizontal)
        self.spectrum_level.setRange(0, 100)
        self.spectrum_level.setValue(50)
        self.spectrum_level.hide()
        self.spectrum_on.toggled.connect(self.spectrum_level.setVisible)
        self.spectrum_level.setToolTip("调整频谱的强度。设为 0 时不显示。")
        visual_row.addWidget(self.spectrum_on)
        visual_row.addWidget(self.spectrum_level, 1)
        ga.addWidget(visual, 4, 0, 1, 2)
        ga.setRowStretch(5, 1)
        # ★ 2026-11-11：不要给最后一行 stretch（会把 3 行内容撑开、行距变成一大片空白）。
        #   额外高度放到第 4 行（空行）上，内容始终贴顶。
        gp.setRowStretch(3, 0)
        gp.setRowStretch(4, 1)
        # 同上：注册统一在下面做

        # ---- 颜色渲染（一键调色：让同一批素材看起来不一样）----
        pc = QWidget()
        gc = QGridLayout(pc)
        gc.setVerticalSpacing(4)
        self.chk_color_on = QCheckBox("启用颜色渲染")
        self.chk_color_on.setToolTip('对输出画面整体调色')
        gc.addWidget(self.chk_color_on, 0, 0, 1, 3)
        self.chk_color_auto = QCheckBox("自动模式：跟随音乐能量自动变色")
        self.chk_color_auto.setToolTip("关掉后只有点色卡才染色")
        gc.addWidget(self.chk_color_auto, 1, 0, 1, 3)
        gc.addWidget(QLabel('色卡'), 2, 0, 1, 3)
        self.chk_color_auto.setToolTip("自动轮换颜色；点击色卡可临时锁色。")
        self.color_palette_box = QWidget()
        gpal = QGridLayout(self.color_palette_box)
        gpal.setContentsMargins(0, 0, 0, 0)
        gpal.setSpacing(3)
        self.color_btns = {}
        from colorfx import PALETTES as _PAL
        for i, (pname, prgb, _kind) in enumerate(_PAL):
            b = QPushButton(T(pname))
            b.setProperty("_i18nDynamic", True)   # 文本=色名、tooltip 含色名，动态重建
            b.setCheckable(True)
            b.setFixedHeight(24)
            r, g, bch = prgb
            if pname == "原色":
                b.setStyleSheet("QPushButton{border:1px solid #666;background:#2b2b2b;color:#ddd;"
                                "border-radius:4px;padding:0;}"
                                "QPushButton:checked{border:1px solid #fff;background:#3a3a3a;}")
            else:
                txt = "#111" if (r * 0.299 + g * 0.587 + bch * 0.114) > 150 else "#fff"
                b.setStyleSheet(
                    f"QPushButton{{border:1px solid #555;background:rgb({r},{g},{bch});"
                    f"color:{txt};border-radius:4px;padding:0;font-size:11px;}}"
                    f"QPushButton:checked{{border:2px solid #fff;}}")
            b.setToolTip(Tf("锁定为「{}」（10 秒后自动回到自动变色）", T(pname)))
            b.clicked.connect(lambda _=False, n=pname: self.main.set_color_palette(n))
            gpal.addWidget(b, i // 4, i % 4)
            self.color_btns[pname] = b
        gc.addWidget(self.color_palette_box, 3, 0, 1, 3)
        self.btn_color_bypass = QPushButton(T("Bypass：原片 / 调色"))
        self.btn_color_bypass.setProperty("_i18nDynamic", True)   # 文本随旁路状态变化
        self.btn_color_bypass.setCheckable(True)
        self.btn_color_bypass.setFixedHeight(30)
        self.btn_color_bypass.setToolTip(T("一键在「调色版」和「原片」之间闪切（热键也可）"))
        gc.addWidget(self.btn_color_bypass, 4, 0, 1, 3)
        gc.addWidget(QLabel("染色强度"), 5, 0)
        self.color_strength = QSlider(Qt.Horizontal)
        self.color_strength.setRange(0, 100)
        self.color_strength.setValue(60)
        self.color_strength.setToolTip("整体浓淡：防止颜色过重掩盖素材细节")
        self.color_strength_lbl = QLabel("60%")
        self.color_strength_lbl.setMinimumWidth(44)
        self.color_strength_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gc.addWidget(self.color_strength, 5, 1)
        gc.addWidget(self.color_strength_lbl, 5, 2)
        self.btn_color_adv = QPushButton("高级设置 ▸")
        self.btn_color_adv.setCheckable(True)
        self.btn_color_adv.setFixedHeight(22)
        gc.addWidget(self.btn_color_adv, 6, 0, 1, 3)
        self.color_adv = QWidget()
        gca = QGridLayout(self.color_adv)
        gca.setContentsMargins(0, 0, 0, 0)
        gca.setVerticalSpacing(4)
        gca.addWidget(QLabel("调色方式"), 0, 0)
        self.color_mode = ArrowComboBox()
        self.color_mode.addItems(['LUT 调色', '双色调'])
        self.color_mode.setToolTip('LUT：整体调色，保留素材细节。\n双色调：将明暗映射为双色渐变。')
        gca.addWidget(self.color_mode, 0, 1, 1, 2)
        gca.addWidget(QLabel("色相轮换时间"), 1, 0)
        self.color_rotate = QSlider(Qt.Horizontal)
        self.color_rotate.setRange(1, 60)
        self.color_rotate.setValue(45)
        self.color_rotate.setToolTip("高能量染色状态下，每隔多少秒平滑轮换一种颜色（1~60 秒）\n"
                                     "设得很小（1~3 秒）就是快速变色，注意别和频闪素材叠在一起")
        self.color_rotate_lbl = QLabel("45 s")
        self.color_rotate_lbl.setMinimumWidth(44)
        self.color_rotate_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gca.addWidget(self.color_rotate, 1, 1)
        gca.addWidget(self.color_rotate_lbl, 1, 2)
        self.chk_color_burst = QCheckBox("能量突变强制刷新颜色")
        gca.addWidget(self.chk_color_burst, 2, 0, 1, 3)
        gca.addWidget(QLabel("频闪素材"), 3, 0)
        self.color_flicker = ArrowComboBox()
        self.color_flicker.addItems(['暂停染色', '继续染色', '随机'])
        self.color_flicker.setToolTip(
            '频闪素材可暂停染色，避免闪烁与变色叠加。随机模式在每次换素材时决定，片段内保持不变。手动锁色优先。')
        gca.addWidget(self.color_flicker, 3, 1, 1, 2)
        self.btn_color_auto_back = QPushButton("恢复自动变色")
        self.btn_color_auto_back.setToolTip("手动锁定色卡后，点这里立刻回到自动模式")
        gca.addWidget(self.btn_color_auto_back, 4, 0, 1, 3)
        self.color_adv.setVisible(False)
        gc.addWidget(self.color_adv, 7, 0, 1, 3)
        self.lbl_color_state = QLabel("")
        self.lbl_color_state.setWordWrap(True)
        self.lbl_color_state.setStyleSheet(f"color:{theme.V('accent_text')};font-size:11px;")
        gc.addWidget(self.lbl_color_state, 8, 0, 1, 3)
        gc.setRowStretch(9, 1)
        # 同上

        # ---- 后处理 ----
        p4 = QWidget()
        pf = QGridLayout(p4)
        pf.setVerticalSpacing(3)
        self.chk_postfx_on = QCheckBox("启用后处理")
        self.chk_postfx_on.setToolTip("关闭后，自动效果、手动效果和 DJ Filter 都会停止。")
        pf.addWidget(self.chk_postfx_on, 0, 0)
        # ★ 2026-11-06（用户：「把模式那两个字挪到手动和自动开关的下拉选项旁边，
        #   不要放居中了」）：原来是 `QLabel("模式")` 单独占第 1 列、下拉占第 2 列，
        #   三列均分宽度 ⇒ 「模式」两个字落在列中间，看起来和下拉框离得很远。
        #   改成一个横向子布局紧跟在下拉框左边，并跨到最后一列。
        self.postfx_mode = ArrowComboBox()
        self.postfx_mode.addItems(['自动', "手动"])
        self.postfx_mode.setToolTip("自动：根据能量自动挑选 2~3 个合适的效果并随高潮增强\n手动：自己逐个开效果、调强度")
        _mode_row = QHBoxLayout()
        _mode_row.setContentsMargins(0, 0, 0, 0)
        _mode_row.setSpacing(6)
        mode_label = QLabel("模式")
        mode_label.setToolTip(self.postfx_mode.toolTip())
        _mode_row.addWidget(mode_label)
        _mode_row.addWidget(self.postfx_mode)
        _mode_row.addStretch(1)
        pf.addLayout(_mode_row, 0, 1, 1, 2)

        # --- 自动模式页 ---
        self.postfx_auto_page = QWidget()
        pa = QGridLayout(self.postfx_auto_page)
        pa.setContentsMargins(0, 0, 0, 0)
        strength_label = QLabel("全局强度")
        pa.addWidget(strength_label, 0, 0)
        self.postfx_global = QSlider(Qt.Horizontal)
        self.postfx_global.setRange(0, 100)
        self.postfx_global.setToolTip('自动效果强度 = 全局强度（上限 60%）× 能量；能量低于 0.15 时休眠，达到 0.70 时满额。')
        strength_label.setToolTip(self.postfx_global.toolTip())
        pa.addWidget(self.postfx_global, 0, 1)
        self.postfx_auto = QCheckBox("自动联动（随音乐触发）")
        self.postfx_auto.setToolTip("关掉则效果只随能量变化，不跟事件")
        pa.addWidget(self.postfx_auto, 1, 0, 1, 2)
        hold_label = QLabel("效果保持")
        pa.addWidget(hold_label, 2, 0)
        self.postfx_hold = ArrowComboBox()
        self.postfx_hold.addItems(["实时（跟随能量）", "8 拍", "16 拍", "32 拍", "64 拍"])
        self.postfx_hold.setToolTip(
            '每组自动效果保持的拍数；「实时」随能量立即变化，可能频繁切换。')
        hold_label.setToolTip(self.postfx_hold.toolTip())
        pa.addWidget(self.postfx_hold, 2, 1)
        pf.addWidget(self.postfx_auto_page, 1, 0, 1, 3)

        # --- 手动模式页 ---
        self.postfx_manual_page = QWidget()
        pm = QGridLayout(self.postfx_manual_page)
        pm.setContentsMargins(0, 0, 0, 0)
        pm.setVerticalSpacing(2)
        self.postfx_checks = {"spectrum": self.spectrum_on}
        self.postfx_sliders = {"spectrum": self.spectrum_level}
        self.postfx_gears = {}
        POSTFX = [
            ("chromatic", "色差", "红/蓝通道左右分离，边缘泛紫边（复古镜头感）"),
            ("bloom", "辉光", "亮部向外扩散柔光，暗场更梦幻"),
            ("glitch", "故障位移", "随机横向撕裂 + 色块跳位（数字故障感）"),
            ("exposure", "曝光脉冲", "整幅画面的亮暗随音乐跳动"),
            ("saturation", "饱和度脉冲", "颜色的浓淡随音乐跳动（高能量更艳）"),
            ("softfocus", "柔焦", "整体柔化：模糊 + 轻微发光（缓拍段更柔）"),
            ("trails", "拖影", "上一帧的残影叠上来，运动留下拖尾"),
            ("grain", "颗粒", "叠加噪点，胶片颗粒质感"),
            ("pixelate", "像素化", "马赛克方块（像素风）"),
            ("mirror", "左右镜像", "把左侧画面翻转到右侧。强度越高，左右越对称。"),
            ("deform", "音频反应变形", "画面切成 24 条横带，每条按对应频段强度左右错位（低频错得最多，撕裂/扭动感）"),
            ("zoom_blur", "径向模糊", "从画面中心向外拉伸运动轨迹"),
            ("lens_distortion", "镜头扭曲", "弯曲边缘，保持画面中心稳定"),
            ("monochrome", "黑白渐变", "逐渐去色，最大强度时为纯黑白"),
        ]
        for i, (key, label, desc) in enumerate(POSTFX):
            cb = QCheckBox(label)
            cb.setToolTip(desc)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, 100)
            sl.setToolTip(desc + "\n\n强度：0 无效果，100 最强")
            # ★★★ 2026-11-06（用户：「后处理手动里面的 logo 图标没法正常显示」）：
            #   原来是 `QPushButton("⚙")` + `setFixedSize(26,20)`。但 `theme.py` 的全局 QSS
            #   写着 `QPushButton{padding:4px 10px; min-height:26px}` —— 26 宽减掉左右各 10px
            #   只剩 **6px** 内容区（实测 contentsRect 26×36，比控件 20 还高）⇒ 齿轮被压成
            #   一条竖缝，看起来就是"图标坏了"。
            #   ⇒ 这个按钮**必须自带 padding:0 + min/max-height**（全局 min-height 会盖过
            #     setFixedSize，见铁律「QSS min-height 盖过 setFixedSize」）。
            #   只覆盖排版属性，颜色/边框仍旧走全局主题（切主题不会留在旧配色）。
            gear = QPushButton("⚙")
            gear.setObjectName("btnPpGear")
            gear.setFixedSize(30, 20)
            gear.setStyleSheet(PP_GEAR_STYLE)
            gear.setToolTip("触发方式（常驻/事件）、音频驱动等详细设置")
            pm.addWidget(cb, i, 0)
            pm.addWidget(sl, i, 1)
            pm.addWidget(gear, i, 2)
            self.postfx_checks[key] = cb
            self.postfx_sliders[key] = sl
            self.postfx_gears[key] = gear
        self.postfx_manual_page.setToolTip("手动效果使用各自强度，不受全局强度影响。")
        pf.addWidget(self.postfx_manual_page, 2, 0, 1, 3)
        # 实时强度回显：直接回答"到底有没有生效、现在是多强"
        self.lbl_postfx_state = QLabel("")
        self.lbl_postfx_state.setWordWrap(True)
        self.lbl_postfx_state.setToolTip("显示当前生效的效果和实际强度。")
        self.lbl_postfx_state.setStyleSheet("color:" + theme.V("muted") + ";font-size:11px;")
        pf.addWidget(self.lbl_postfx_state, 3, 0, 1, 3)
        from dj_filter_widget import DjFilterWidget
        self.dj_filter = DjFilterWidget(main, POSTFX_CN, {key: desc for key, _, desc in POSTFX})
        pf.addWidget(self.dj_filter, 4, 0, 1, 3)
        pf.setRowStretch(5, 1)
        build_page = QWidget()
        build_grid = QGridLayout(build_page)
        build_grid.setColumnStretch(1, 1)
        self.build_up_switch = QCheckBox(T("启用 Build Up 演出（所有屏幕）"))
        self.build_up_switch.setObjectName("buildUpSwitch")
        build_grid.addWidget(self.build_up_switch, 0, 0, 1, 2)
        from build_up_fx import DEFAULT_EFFECT, OPTIONS, STRENGTHS, strength_code
        from build_up_picker import EffectHover
        self.build_up_effect = ArrowComboBox()
        self.build_up_effect.setObjectName("buildUpEffect")
        self.build_up_hover = EffectHover(self.build_up_effect, self.build_up_effect, cfg=main.cfg)
        for code, label in OPTIONS:
            self.build_up_effect.addItem(T(label), code)
        current = main.cfg.data.get("build_up_effect", DEFAULT_EFFECT)
        self.build_up_switch.setChecked(current != "off")
        if current == "off":
            current = main.cfg.data.get("build_up_last_effect", DEFAULT_EFFECT)
        index = self.build_up_effect.findData(current)
        self.build_up_effect.setCurrentIndex(index if index >= 0 else self.build_up_effect.findData(DEFAULT_EFFECT))
        self.build_up_effect.setToolTip(T("按歌曲的 Build Up 演出标记触发。随机模式每段选一次，所有屏幕同步。"))
        build_grid.addWidget(QLabel(T("Build Up 效果")), 1, 0)
        build_grid.addWidget(self.build_up_effect, 1, 1)
        self.build_up_strength = ArrowComboBox()
        self.build_up_strength.setObjectName("buildUpStrength")
        for code, label in STRENGTHS:
            self.build_up_strength.addItem(T(label), code)
        self.build_up_strength.setCurrentIndex(
            self.build_up_strength.findData(strength_code(main.cfg.data)))
        self.build_up_strength.setToolTip(T("所有屏幕共用。只改变 Build Up 效果强度，不改变拍数和图层选择。"))
        self.build_up_strength.currentIndexChanged.connect(self._set_build_up_strength)
        build_grid.addWidget(QLabel(T("演出强度")), 2, 0)
        build_grid.addWidget(self.build_up_strength, 2, 1)
        self.build_up_layers = QPushButton("应用图层")
        self.build_up_layers.setObjectName("buildUpLayers")
        self.build_up_layers.setToolTip(T("仅列出当前屏幕的图层。所有效果都只应用于勾选且未锁定的图层。"))
        self.build_up_layers.clicked.connect(lambda: BuildUpLayersDialog(self.main, self).open())
        build_grid.addWidget(self.build_up_layers, 4, 0, 1, 2)
        self.build_up_effect.currentIndexChanged.connect(self._set_build_up_effect)
        self.build_up_random = QPushButton()
        self.build_up_random.setObjectName("buildUpRandom")
        self.build_up_random.setProperty("_i18nDynamic", True)
        self.build_up_random.clicked.connect(self._open_build_up_random)
        build_grid.addWidget(self.build_up_random, 3, 0, 1, 2)
        tip = QLabel(T("仅在有 Build Up 演出标记时触发。悬停效果名称可预览。"))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:" + theme.V("muted") + ";font-size:11px;")
        build_grid.addWidget(tip, 5, 0, 1, 2)
        self.build_up_switch.toggled.connect(self._toggle_build_up)
        self._sync_build_up_random()
        # 同上

        # ---- 段落演出 / Drop（默认关闭） ----
        p3 = QWidget()
        gb = QGridLayout(p3)
        self.chk_beat_alt = QCheckBox("启用逐拍交替")
        self.chk_beat_alt.setToolTip(
            '仅前景层，仅 Drop 段；无能量段落数据时不触发。每个新 Drop 段更换素材对，段内按 A/B 交替。背景层沿用原切换方式。')
        gb.addWidget(self.chk_beat_alt, 0, 0, 1, 2)
        self.lbl_beat_scope = QLabel("")
        self.lbl_beat_scope.setWordWrap(True)
        self.lbl_beat_scope.setStyleSheet("color:" + theme.V("muted") + ";font-size:11px;")
        gb.addWidget(self.lbl_beat_scope, 5, 0, 1, 2)
        gb.addWidget(QLabel(tr("pick_mode")), 2, 0)
        self.beat_pick = ArrowComboBox()
        self.beat_pick.addItems([tr("order_seq"), tr("order_rand")])
        gb.addWidget(self.beat_pick, 2, 1)
        gb.addWidget(QLabel("交替间隔"), 3, 0)
        self.beat_interval = ArrowComboBox()
        self.beat_interval.addItems(["1/4 拍", "1/2 拍", "1 拍", "2 拍", "4 拍", "8 拍", "16 拍"])
        self.beat_interval.setToolTip("一对素材里 A↔B 每隔多久交替一次（默认每 1 拍交替）")
        self.beat_interval.setCurrentIndex(2)
        gb.addWidget(self.beat_interval, 3, 1)
        gb.addWidget(QLabel(tr("end_action")), 4, 0)
        self.beat_end = ArrowComboBox()
        self.beat_end.addItems([tr("loop"), tr("reverse")])
        gb.addWidget(self.beat_end, 4, 1)
        gb.setRowStretch(6, 1)

        def _wrap(*pages):
            """把多个页面拼成一个折叠分区的内容。"""
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(6)
            for pg in pages:
                v.addWidget(pg)
            v.addStretch(1)
            return w
        def tabs(name, pages):
            group = SettingsTabs()
            group.setObjectName(name)
            group.setDocumentMode(True)
            group.tabBar().setDrawBase(False)
            group.setStyleSheet("QTabWidget::pane{border:none;padding:0;top:0;}")
            for page, label in pages:
                group.addTab(page, label)
            return group

        self._add_section(box, "演出行为", _wrap(p1))
        self._fx_tabs = tabs("settingsEffectTabs", [(p2, "基础"), (pc, "颜色渲染"), (p4, "后处理")])
        self._add_section(box, "画面效果", self._fx_tabs)
        self._section_tabs = tabs("settingsSectionTabs", [(build_page, "Build Up"), (p3, "Drop")])
        # Preserve the old open section on first use without touching either effect switch.
        states = main.cfg["ui"].get("sections", {}) or {}
        old_build = states.get("Build Up 演出")
        old_drop = states.get("逐拍交替（仅前景 · 仅 Drop）")
        if old_drop and not old_build and "段落演出" not in states:
            self._section_tabs.setCurrentIndex(1)
        expanded = (old_build is None and old_drop is None) or bool(old_build or old_drop)
        self._add_section(box, "段落演出", self._section_tabs, default=expanded)
        # ★ #3：性能是**全局**项（不跟屏走）⇒ 收进「屏幕设置」这个可展开分组里当子项
        self._add_section(box, "屏幕设置 · 性能（全局）", p_perf)
        # ★ V3：单路模式下「性能」要挪到右下角与输出设置合并成一块 ⇒ 记住容器与分区
        self._box = box
        self.perf_section = self._sections.get("屏幕设置 · 性能（全局）")
        # ★ 2026-11-11（用户图2）：性能分区只占自身高度，内容贴顶，不参与竖向拉伸。
        try:
            _ps = self.perf_section
            _ps.setSizePolicy(QSizePolicy.Policy.Preferred,
                              QSizePolicy.Policy.Maximum)
            _bl = _ps.body.layout() if _ps is not None else None
            if _bl is not None:
                _bl.setAlignment(Qt.AlignTop)
                _bl.addStretch(1)
        except Exception:                                      # noqa: BLE001
            pass

        # 信号
        self.kv_db.valueChanged.connect(self._on_kv_db)
        self.kv_silent.valueChanged.connect(self._on_kv_silent)
        self.kv_resume.valueChanged.connect(self._on_kv_resume)
        self.kv_in_dur.valueChanged.connect(self._on_kv_in_dur)
        self.kv_out_dur.valueChanged.connect(self._on_kv_out_dur)
        self.kv_switch.valueChanged.connect(self._on_kv_switch)
        self.kv_in_trans.currentIndexChanged.connect(
            lambda i: main.kv_cfg("in_trans", ["fade", "cut", "glitch"][i]))
        self.kv_out_trans.currentIndexChanged.connect(
            lambda i: main.kv_cfg("out_trans", ["fade", "cut", "zoom"][i]))
        self.btn_noise_floor.clicked.connect(self._on_auto_noise_floor)
        self.mode_combo.currentIndexChanged.connect(main.set_mode_selection)
        self.intensity.currentIndexChanged.connect(main.set_intensity)
        self.render_fps.currentIndexChanged.connect(main.set_render_fps)
        self.chk_gpu.stateChanged.connect(main.set_gpu_decode)
        self.transition.currentIndexChanged.connect(main.set_transition)
        self.energy_map.stateChanged.connect(lambda s: main.engine_cfg("auto", "energy_map", bool(s)))
        self.bpm_sync.stateChanged.connect(lambda s: main.engine_cfg("auto", "bpm_speed_sync", bool(s)))
        self.chk_beat_grid.stateChanged.connect(lambda s: main.engine_cfg("auto", "beat_grid", bool(s)))
        # 能量校正（gamma）已无 UI 入口，只由 config.json 的 auto.energy_scale 驱动。
        self.beat_pick.currentIndexChanged.connect(lambda i: main.beat_cfg("pick_mode", "seq" if i == 0 else "rand"))
        self.beat_interval.currentIndexChanged.connect(
            lambda i: main.beat_cfg("interval_beats", [0.25, 0.5, 1, 2, 4, 8, 16][i]))
        self.beat_end.currentIndexChanged.connect(lambda i: main.beat_cfg("end_action", ["loop", "reverse"][i]))
        self.chk_beat_alt.stateChanged.connect(
            lambda s: (main.beat_cfg("enabled", bool(s)), self.sync_beat_section()))
        self.postfx_auto.stateChanged.connect(lambda s: main.set_postfx_auto(bool(s)))
        self.chk_postfx_on.stateChanged.connect(lambda s: main.set_postfx_master(bool(s)))
        self.postfx_mode.currentIndexChanged.connect(main.set_postfx_mode)
        self.postfx_global.valueChanged.connect(lambda v: main.set_postfx_global(int(v)))
        for key in self.postfx_checks:
            self.postfx_checks[key].stateChanged.connect(
                lambda s, k=key: main.set_postfx(k, "on", bool(s)))
            self.postfx_sliders[key].valueChanged.connect(
                lambda v, k=key: main.set_postfx(k, "level", int(v)))
            if key in self.postfx_gears:
                self.postfx_gears[key].clicked.connect(lambda _c=False, k=key: main.open_postfx_detail(k))
        self.postfx_hold.currentIndexChanged.connect(main.set_postfx_hold)
        # 颜色渲染
        self.chk_color_on.stateChanged.connect(lambda s: main.color_cfg("on", bool(s)))
        self.chk_color_auto.stateChanged.connect(lambda s: main.color_cfg("auto", bool(s)))
        self.color_mode.currentIndexChanged.connect(
            lambda i: main.color_cfg("mode", "duotone" if i == 1 else "lut"))
        self.color_strength.valueChanged.connect(self._on_color_strength)
        self.color_rotate.valueChanged.connect(self._on_color_rotate)
        self.chk_color_burst.stateChanged.connect(lambda s: main.color_cfg("burst", bool(s)))
        self.color_flicker.currentIndexChanged.connect(
            lambda i: main.color_cfg("flicker_mode", ["on", "off", "random"][i]))
        self.btn_color_bypass.toggled.connect(self._on_color_bypass)
        self.btn_color_adv.toggled.connect(self._on_color_adv)
        self.btn_color_auto_back.clicked.connect(self.release_color_lock)
        for combo in self.findChildren(QComboBox):
            # Long translated choices should not widen the entire sidebar when opened.
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        box.addStretch(1)
        self.sync_beat_section()

    # 能量校正（gamma）：原「实验性」滑条已从界面移除（2026-10-18）；
    # 底层仍由 MainWindow.set_energy_scale / config 的 auto.energy_scale 生效。

    # ---- 颜色渲染回调 ----
    def _on_color_strength(self, v):
        self.color_strength_lbl.setText("%d%%" % v)
        self.main.color_cfg("strength", int(v))

    def _on_color_rotate(self, v):
        self.color_rotate_lbl.setText("%d s" % v)
        self.main.color_cfg("rotate_sec", int(v))

    def _on_color_bypass(self, on):
        self.btn_color_bypass.setText(T("已旁路（显示原片）") if on else T("Bypass：原片 / 调色"))
        self.main.color_cfg("bypass", bool(on))

    def _on_color_adv(self, on):
        self.color_adv.setVisible(bool(on))
        self.btn_color_adv.setText(T("高级设置 ▾") if on else T("高级设置 ▸"))

    def sync_color_palette(self, name):
        """色卡高亮：无锁定时全部不高亮；有锁定则高亮对应色卡"""
        for n, b in self.color_btns.items():
            b.setChecked(bool(name) and n == name)
        self.btn_color_auto_back.setEnabled(bool(name))

    def retranslate_palette(self):
        """语言切换：重建色卡按钮文本与提示（文本与 tooltip 都含色名，属动态文本）"""
        self.dj_filter.reload_target()
        for pname, b in getattr(self, "color_btns", {}).items():
            b.setText(T(pname))
            b.setToolTip(Tf("锁定为「{}」（10 秒后自动回到自动变色）", T(pname)))

    def release_color_lock(self):
        self.main.color_cfg("manual_color", "")
        self.main.color_cfg("manual_t", 0.0)
        self.sync_color_palette("")

    # ---- Kv 主视觉图层设置回调 ----
    def _on_kv_db(self, v):
        self.kv_db_lbl.setText("%.1f dB" % (v / 10.0))
        self.main.kv_cfg("db_threshold", v / 10.0)

    def _on_kv_silent(self, v):
        self.kv_silent_lbl.setText("%.1f s" % (v / 10.0))
        self.main.kv_cfg("silent_delay", v / 10.0)

    def _on_kv_resume(self, v):
        self.kv_resume_lbl.setText("%.1f s" % (v / 10.0))
        self.main.kv_cfg("resume_delay", v / 10.0)

    def _on_kv_in_dur(self, v):
        self.kv_in_dur_lbl.setText("%.1f s" % (v / 10.0))
        self.main.kv_cfg("in_dur", v / 10.0)

    def _on_kv_out_dur(self, v):
        self.kv_out_dur_lbl.setText("%.1f s" % (v / 10.0))
        self.main.kv_cfg("out_dur", v / 10.0)

    def _on_kv_switch(self, v):
        self.kv_switch_lbl.setText("%.1f s" % (v / 10.0))
        self.main.kv_cfg("switch_sec", v / 10.0)

    def _on_auto_noise_floor(self):
        """监听当前环境 3 秒，把静音阈值设为比底噪高 3dB（防场地设备噪音导致乱切）。"""
        self._nf_samples = []
        self._nf_left = 30                    # 30 × 100ms = 3s
        if self._kv_noise_timer is None:
            self._kv_noise_timer = QTimer(self)
            self._kv_noise_timer.setInterval(100)
            self._kv_noise_timer.timeout.connect(self._nf_tick)
        self.btn_noise_floor.setEnabled(False)
        self.btn_noise_floor.setText(T("检测中…"))
        self._kv_noise_timer.start()

    def _nf_tick(self):
        try:
            snap = self.main.audio.state.snapshot()
            self._nf_samples.append(float(snap.get("lv_db", -80.0)))
        except Exception:
            pass
        self._nf_left -= 1
        if self._nf_left > 0:
            return
        self._kv_noise_timer.stop()
        self.btn_noise_floor.setEnabled(True)
        self.btn_noise_floor.setText( T("自动检测底噪"))
        if self._nf_samples:
            import statistics
            base = statistics.median(self._nf_samples)
            thr = max(-60.0, min(-20.0, base + 3.0))
            self.kv_db.setValue(int(round(thr * 10)))   # valueChanged 会写回配置

    def sync_kv_section(self):
        """Kv 主视觉图层设置区仅在存在 Kv 图层时显示。"""
        sec = self._sections.get("Kv 主视觉图层")
        if sec is not None:
            sec.setVisible(self.main.engine.kv_layer() is not None)

    def sync_beat_section(self):
        """逐拍交替：独立分区，只有总开关打开时参数才可编辑。

        ★ 2026-11-21（用户）：不再跟着「素材切换节奏」显隐 —— 它是独立功能，
          面板常显；开关默认关闭，关闭时参数置灰。
        """
        try:
            on = bool(self.chk_beat_alt.isChecked())
        except Exception:                                      # noqa: BLE001
            on = False
        for w in (getattr(self, "beat_pick", None),
                  getattr(self, "beat_interval", None),
                  getattr(self, "beat_end", None)):
            if w is not None:
                w.setEnabled(on)
        target = getattr(self.main, "_params_target_screen", None)
        sc = target() if callable(target) else None
        mirror = (sc or {}).get("type") in ("copy", "split")
        self.chk_beat_alt.setEnabled(not mirror)
        if mirror:
            for control in (self.beat_pick, self.beat_interval, self.beat_end):
                control.setEnabled(False)
        lbl = self.lbl_beat_scope
        color = "#7ab"
        if sc is None:
            txt = T("作用范围：全局（普通演出台）")
        else:
            import output_model as om
            from layer_policy import layer_source, routed_layer_ids, effect_target
            plan = om.active_config(self.main.cfg.data)
            source = layer_source(plan, sc)
            name = (source or {}).get("name") or "-"
            if mirror:
                txt = Tf("跟随来源屏「{}」，请在来源屏设置 Drop 段交替。", name)
            else:
                layers = getattr(self.main.engine, "layers", ()) or ()
                ids = set(routed_layer_ids(plan, sc, [lay.lid for lay in layers]))
                count = sum(1 for lay in layers if lay.lid in ids and effect_target(lay)
                            and not getattr(lay, "is_cuesheet", False)
                            and getattr(lay, "auto_mode", False) and lay.role == "fg")
                if not count:
                    color = "#ffb74d"
                    txt = Tf("「{}」没有自动前景图层，Drop 段交替不会生效。", name)
                elif sc.get("type") == "main":
                    txt = Tf("主屏「{}」与单屏共用设置，自动前景图层 {} 个。", name, count)
                else:
                    txt = Tf("当前屏幕「{}」，自动前景图层 {} 个。", name, count)
        lbl.setText(txt)
        lbl.setStyleSheet("color:%s;font-size:11px;" % color)

    def _add_section(self, box, title, page, default=True):
        """独立折叠分区：可同时展开多个，状态记忆在配置里"""
        states = self.main.cfg["ui"].get("sections", {}) or {}
        expanded = bool(states.get(title, default))
        sec = CollapsibleSection(title, expanded=expanded)
        sec.set_content(page)
        sec.on_toggle = self._on_section_toggle
        box.addWidget(sec)
        self._sections[title] = sec

    def _on_section_toggle(self, title, opened):
        states = dict(self.main.cfg["ui"].get("sections", {}) or {})
        states[title] = bool(opened)
        self.main.cfg["ui"]["sections"] = states
        self.main.cfg.request_save()

    # ★ 2026-10-30：`_flip_grid_phrase`（八拍相位翻转）随按钮一起去掉。
    #   手动翻转治的是"离线乐句相位判反"，但用户不想再靠它；现在靠日志量（见
    #   engine `_auto_switch_tick` 的「拍位切换」行）。引擎侧 `flip_phrase_now`
    #   保留（老配置里的 `grid_flip` 仍然生效），只是 GUI 不再提供入口。

    def retranslate(self):
        pass


class OutputPanel(QWidget):
    """右下角独立输出设置区"""

    def __init__(self, main):
        super().__init__()
        self.main = main                    # ★ V6：刷新发送端名要读当前配置
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 2)
        g = QGroupBox("输出设置")
        go = QGridLayout(g)
        self.lbl_resolution = QLabel(tr("resolution"))
        go.addWidget(self.lbl_resolution, 0, 0)
        self.resolution = ArrowComboBox()
        self.resolution.setEditable(True)          # 允许直接手输分辨率，如 1600 x 900
        self.resolution.setInsertPolicy(QComboBox.NoInsert)
        self.resolution.addItems(["1280 x 720 (720p)", "1920 x 1080 (1080p)",
                                  "1080 x 1920 (竖屏)", "1080 x 1080 (方形)"])
        self.resolution.setToolTip("可直接输入，例如 1600 900（宽 高，空格分隔）")
        # ★ BUG-C：关掉 QCompleter —— 它是"敲第一位就把文本替换成匹配项"的元凶
        #   （实测敲 "1" 文本立刻变成 "1280 x 720 (720p)"）。
        try:
            self.resolution.setCompleter(None)
            self.resolution.setInsertPolicy(QComboBox.NoInsert)
            _le = self.resolution.lineEdit()
            if _le is not None:
                _le.home(False)
        except Exception:                                          # noqa: BLE001
            pass
        go.addWidget(self.resolution, 0, 1)
        self.btn_show_out = QPushButton(tr("show_output"))
        self.btn_show_out.clicked.connect(main.show_output)
        go.addWidget(self.btn_show_out, 1, 0, 1, 2)
        self.chk_aspect = QCheckBox(tr("aspect_lock"))
        self.chk_aspect.setToolTip(
            "勾选：按画面比例缩放，不够的地方留黑边（不拉伸、不变形）；不勾选：拉伸铺满输出尺寸（填满，但比例不对时会变形）。")
        self.chk_border = QCheckBox(tr("borderless"))
        self.chk_top = QCheckBox(tr("always_top"))
        go.addWidget(self.chk_aspect, 2, 0)
        go.addWidget(self.chk_border, 2, 1)
        go.addWidget(self.chk_top, 3, 0)
        self.btn_reset_win = QPushButton("重置窗口大小")
        # ⚠ 文案必须与 output_window.apply_window_size 的实际行为一致：它是**严格按输出
        #   分辨率**重置窗口大小（不再做"缩到屏幕 80%"那种改动）。
        self.btn_reset_win.setToolTip(T("退出全屏并按输出分辨率重置窗口大小"))
        self.btn_reset_win.clicked.connect(main.reset_window_size)
        go.addWidget(self.btn_reset_win, 3, 1)
        go.addWidget(QLabel("输出显示器"), 4, 0)
        self.lbl_output_screen = go.itemAtPosition(4, 0).widget()
        self.screen_combo = ArrowComboBox()
        self._screens = QGuiApplication.screens()
        # ★ S2 #14（用户第 14 条）：第 0 项 = **关闭**（默认，不弹输出窗口）。
        #   索引与配置值的换算统一为 `cfg = index - 2`
        #   （0→-2 关闭 / 1→-1 窗口模式 / 2→0 显示器1 / …）。
        items = [T("关闭（不弹出输出窗口）"), T("窗口模式（可拖动）")]
        for i, sc in enumerate(self._screens):
            tag = "（主）" if sc == QGuiApplication.primaryScreen() else ""
            items.append(f"显示器 {i + 1} 全屏{tag}  {sc.geometry().width()}x{sc.geometry().height()}")
        for i, text in enumerate(items):
            self.screen_combo.addItem(text, i - 2)
        self.screen_combo.setToolTip(
            "关闭 = 不弹出输出窗口（默认；开始 VJ 时仍会自动显示，可在这里关掉）\n"
            "窗口模式 = 可拖动的独立窗口；显示器 N = 全屏到该显示器（适合双屏演出）")
        go.addWidget(self.screen_combo, 4, 1)
        # ---- Spout / NDI 输出 ----
        # ★★ 2026-10-30（用户：「两个输出名字改成固定的 分别加本地和局域网的括号说明」）：
        #   默认名从同一个 `EasyRealityAutoVJ` 拆成「(本地)」「(局域网)」—— 本质差异就一条：
        #   Spout 只能被**同一台电脑**上的程序收，NDI 走**局域网**。
        # ★★ 2026-10-30（用户：「两个输出名字改成固定的 分别加本地和局域网的括号说明」
        #   紧接着纠正：「不是 是加到前面的选项上」）：括号说明加在**复选框标签**上。
        self.chk_spout = QCheckBox(T("Spout 输出（本地）"))
        self.chk_spout.setToolTip(T("本地输出：把画面实时共享给同一台电脑上的程序"
                                    "（OBS 装 Spout 插件后选本 Sender；局域网里别的机器看不到）"))
        go.addWidget(self.chk_spout, 5, 0)
        # ★★ 2026-10-30（用户：「看不见了 不要输入框 把名字写死」）：
        #   输入框被右边的「本机 xxxx」挤成 `oVJ`（截图可见），而且这两个名字本来
        #   就不该让用户改 ⇒ 换回**只读文字**（可选中复制）。
        self.lbl_spout_name = QLabel(DEFAULT_SPOUT_NAME)
        self.lbl_spout_name.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_spout_name.setToolTip(
            T("固定名字。OBS 用 Spout2 Capture 插件时选它。"))
        go.addWidget(self.lbl_spout_name, 5, 1)
        self.chk_ndi = QCheckBox(T("NDI 输出（局域网）"))
        self.chk_ndi.setToolTip(T("局域网输出：通过网线/WiFi 把画面+声音发给别的电脑、手机"
                                  "（本机也能收）。运行时已随软件自带，接收端需装 NDI Runtime"))
        # ★★ 2026-10-30（用户：「写死了就能写完整名字了吧」）：名字写死之后就不用担心
        #   用户改坏 ⇒ **这里直接显示完整接收名**（`本机名 (源名)`），
        #   OBS 里看到的是什么，界面就显示什么。
        #   ⚠ 但真正交给 NDI 的 `cfg["output"]["ndi_name"]` 仍然是**裸源名**：
        #     机器名由 NDI 协议层自动加，写进源名会变成 `HOST (HOST (名))`（已实测）。
        self.lbl_ndi_name = QLabel("")
        self.lbl_ndi_name.setWordWrap(True)
        # ⚠ 垂直 policy 必须是 `Maximum`：`QGridLayout` 会把多余高度平均分给各行，
        #   默认 `Preferred` 允许增长 ⇒ 名字那一格被拉到 500+ px（文本飘在中间，
        #   实测 760px 高的面板里 label 高 526px）。`Maximum` 表示"sizeHint 就是上限"，
        #   行变高时它只按自身文字高度占位。
        self.lbl_ndi_name.setSizePolicy(QSizePolicy.Policy.Preferred,
                                       QSizePolicy.Policy.Maximum)
        self.lbl_ndi_name.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_ndi_name.setToolTip(
            T("OBS 的 NDI 源列表里就是这个名字。\n"
              "前面的本机名由 NDI 自动加，源名本身不含它（否则会重复两遍）。"))
        # ★★ 2026-10-30（用户：「和 ndi 开关一起 一行放得下就放 放不下就另起一行
        #   因为全屏了的话那肯定是放得下的嘛」）：
        #   ⇒ 复选框与完整名放进**同一个 QGridLayout**（一个格子一个），
        #     再由 `_flow_ndi()` 在窗口尺寸变化时二选一：
        #       · 放得下 → 复选框 (0,0) + 名字 (0,1) 并排一行；
        #       · 放不下 → 名字整体挪到 (1,0) 跨两列，**另起一行**（不是硬挤成两行）。
        #   为什么不用 QHBoxLayout：那样名字只能"折行"，窄窗口下会变成贴在右边
        #   折成两三行的碎块（实测 360px 宽时 x=148、高 32px），既不像并排也不像另起一行。
        self._ndi_grid = QGridLayout()
        self._ndi_grid.setContentsMargins(0, 0, 0, 0)
        self._ndi_grid.setHorizontalSpacing(8)
        self._ndi_grid.setVerticalSpacing(2)
        self._ndi_grid.addWidget(self.chk_ndi, 0, 0)
        self._ndi_grid.addWidget(self.lbl_ndi_name, 0, 1)
        self._ndi_grid.setColumnStretch(1, 1)
        self._ndi_stacked = False
        self._ndi_flow_busy = False
        go.addLayout(self._ndi_grid, 6, 0, 1, 2)
        # ---- Spout/NDI Alpha ----
        # ★ 2026-11-08（用户要求）：输出设置里加 Alpha 开关，只作用于 Spout/NDI；
        #   显示器窗口仍按黑底显示（物理显示器/HDMI 没有 alpha 通道）。
        self.chk_alpha = QCheckBox(T("Spout/NDI 输出 Alpha（透明通道）"), self)
        self.chk_alpha.setChecked(True)
        self.chk_alpha.hide()          # ★ 2026-11-25：Alpha 输出固定开启，不再给开关
        self.chk_alpha.setToolTip(T(
            "【固定开启】多路下每块屏都按预乘 Alpha 发送；\n"
            "OBS 的 Spout2 源把 Composite mode 选 Premultiplied Alpha。"))
        # ★ 2026-10-30（用户：「把下面多余的那行文字去掉」）：完整名已经直接显示在
        #   NDI 那一行上了，再补一行小字是重复 ⇒ 只保留 label 的 tooltip 做解释。
        # ★ 2026-10-18 用户要求：**「NDI 传输音频」这一行从界面删除**（复选框 + 提示）。
        #   NDI 音频转发后端（audio_engine 的 ndi_audio_on / ndi_out.send_audio）**原样保留**，
        #   只是不再有 UI 入口；配置文件里 ndi_audio 仍按原逻辑生效。
        outer.addWidget(g)
        self.resolution.currentIndexChanged.connect(main.set_resolution)
        # ★ BUG-C（2026-11-10）：**不能再连 editTextChanged**。
        #   用户敲 `1920 x 10` 时就已经匹配成 (1920,10) ⇒ clamp 成 120 ⇒ 回填
        #   `1920 x 120` ⇒ 接着敲的 "80" 变成 "1920 x 12080"（"自动跳成别的数字"）。
        #   改成 回车 / 失焦 才提交一次。
        try:
            _le = self.resolution.lineEdit()
            _le.editingFinished.connect(
                lambda: main.set_resolution_text(self.resolution.currentText()))
            _le.returnPressed.connect(
                lambda: main.set_resolution_text(self.resolution.currentText()))
        except Exception:                                          # noqa: BLE001
            pass
        self.chk_aspect.stateChanged.connect(main.set_aspect_lock)
        self.chk_border.stateChanged.connect(main.set_borderless)
        self.chk_top.stateChanged.connect(main.set_always_top)
        self.screen_combo.currentIndexChanged.connect(main.set_output_screen)
        self.chk_spout.stateChanged.connect(main.set_spout_enabled)
        self.chk_ndi.stateChanged.connect(main.set_ndi_enabled)
        self.chk_alpha.stateChanged.connect(main.set_output_alpha)
        self._screen = None       # ★ U2：当前绑定的屏幕（None=单路/全局一份）
        self._update_ndi_full()   # NDI 完整接收名（机器名 + 源名）
        self.set_gate(False)   # 输出设置默认锁定，点「开始」后才可操作

    def _rebuild_screen_combo(self, screen):
        """按当前屏重建「输出显示器」下拉：已被别的屏占用的显示器写「已占用」并禁用。

        ★ 2026-11-16（用户要求）：多屏多路下每块屏的显示器必须不同。
        这里只负责展示与禁用；真正的写入拦截在 `MainWindow.set_output_screen()`。
        """
        combo = getattr(self, "screen_combo", None)
        if combo is None:
            return
        occupied = {}
        _multi_on = False
        try:
            import output_model as _om
            cfg = _om.active_config(self.main.cfg.data)
            sid = str((screen or {}).get("id") or "")
            try:
                _multi_on = bool(self.main._multi_ui_active())
            except Exception:                                  # noqa: BLE001
                _multi_on = False
            if _multi_on and str((cfg or {}).get("mode") or "multi") == "multi":
                for s in (cfg or {}).get("screens") or []:
                    if str(s.get("id") or "") == sid:
                        continue
                    try:
                        d = int(s.get("display", -2))
                    except (TypeError, ValueError):
                        d = -2
                    if d >= 0 and d not in occupied:
                        occupied[d] = str(s.get("name") or s.get("id") or "")
        except Exception:                                          # noqa: BLE001
            occupied = {}
        try:
            _old_display = combo.currentData()
        except Exception:                                          # noqa: BLE001
            _old_display = -2
        try:
            self._screens = QGuiApplication.screens()
            _prim = QGuiApplication.primaryScreen()
            _topo = tuple(
                (str(sc.name()), sc.geometry().getRect(), sc == _prim)
                for sc in self._screens
            )
            _occ_sig = tuple(sorted(occupied.items()))
            _lang = i18n.lang() if hasattr(i18n, "lang") else ""
            _combo_sig = (bool(_multi_on), _lang, _topo, _occ_sig)
            if combo.count() > 0 and getattr(self, "_screen_combo_sig", None) == _combo_sig:
                return
            self._screen_combo_sig = _combo_sig
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(T("关闭（不弹出输出窗口）"), -2)
            if not _multi_on:
                combo.addItem(T("窗口模式（可拖动）"), -1)
            for i, sc in enumerate(self._screens):
                tag = T("（主）") if sc == _prim else ""
                txt = Tf("显示器 {} 全屏{}  {}x{}",
                    i + 1, tag, sc.geometry().width(), sc.geometry().height())
                if i in occupied:
                    txt += Tf("　·　已占用（{}）", occupied[i])
                combo.addItem(txt, i)
                try:
                    item = combo.model().item(combo.findData(i))
                    if item is not None:
                        item.setEnabled(i not in occupied)
                        if i in occupied:
                            item.setToolTip(Tf(
                                "该显示器已被「{}」占用，不能重复选择", occupied[i]))
                except Exception:                                  # noqa: BLE001
                    pass
            # 重建后恢复原选择（否则启动回填会被打回「关闭」）
            try:
                if combo.count() > 0:
                    combo.setCurrentIndex(max(0, combo.findData(_old_display)))
            except Exception:                                      # noqa: BLE001
                pass
        except Exception:                                          # noqa: BLE001
            pass
        finally:
            try:
                combo.blockSignals(False)
            except Exception:                                      # noqa: BLE001
                pass

    def set_mode(self, mode):
        """★ S2 #3/#4/#14：按**输出模式**决定"输出设置"里显示哪些项。

        · 单路（多屏整合单路）：只留 4 项 —— 输出显示器 / Spout 输出 / NDI 输出 /
          Spout·NDI Alpha（用户第 4 条：分辨率、显示输出窗口、锁定比例、无边框、
          窗口置顶、重置窗口大小 这一块**不要**）。
        · 多路：保留 分辨率 + 上述 4 项；但 **不显示** 显示输出窗口 / 锁定比例 /
          无边框 / 窗口置顶 / 重置窗口大小（用户第 14 条）。
        """
        single = str(mode) == "single"
        stage = str(mode) == "stage"
        _prev_mode = getattr(self, "_last_mode", None)
        self._last_mode = str(mode)
        # (控件, 单路是否显示, 多路是否显示)
        rules = (
            (getattr(self, "lbl_resolution", None), False, True),
            (getattr(self, "resolution", None), False, True),
            (getattr(self, "btn_show_out", None), False, False),
            (getattr(self, "chk_aspect", None), False, False),
            (getattr(self, "chk_border", None), False, False),
            (getattr(self, "chk_top", None), False, False),
            (getattr(self, "btn_reset_win", None), False, False),
        )
        for w, in_single, in_multi in rules:
            if w is None:
                continue
            try:
                w.setVisible(stage or (in_single if single else in_multi))
            except Exception:                                     # noqa: BLE001
                pass
        # 下面 4 项两种模式都显示（单路时就是"独立一块"的全部内容）
        for w in (getattr(self, "lbl_output_screen", None),
                  getattr(self, "screen_combo", None),
                  getattr(self, "chk_spout", None),
                  getattr(self, "chk_ndi", None)):
            if w is not None:
                try:
                    w.setVisible(True)
                except Exception:                                 # noqa: BLE001
                    pass
        # 只有**模式真正变了**才重算下拉；`select_screen()` 会先 set_screen()
        # 再 set_mode()，同一个模式重算两遍只会白白枚举显示器。
        if _prev_mode != str(mode):
            try:
                self._rebuild_screen_combo(getattr(self, "_screen", None))
            except Exception:                                      # noqa: BLE001
                pass

    def set_screen(self, screen, mode="multi"):
        """★ U2（用户第 2 条）：把这块「输出设置」**绑定到某块屏**（多路）。

        以前这里是个单例、读写全局 `cfg["output"]` ⇒ 改一屏其它屏跟着变。
        现在：多路下 `screen` = 当前选中的屏，读它的 `width/height`（分辨率）、
        `display`（输出显示器）、`spout` / `ndi` / `alpha`（各自独立）；
        单路下 `screen=None` ⇒ 退回原来的全局一份。
        """
        self._screen = screen
        self.set_mode(mode if self.main._multi_ui_active() else "stage")
        self._rebuild_screen_combo(screen)
        # ★★ V6（用户第 8 条，真根因）：这两个标签以前**写死常量**、从不按屏更新 ⇒
        #    用户改屏名成 898 之后，标签还显示 EasyRealityAutoVJ（他看的是标签）。
        #    现在每次绑定屏幕都按该屏的发送名刷新；单路（None）用主屏/配置名。
        self.refresh_output_names(screen)
        try:
            import output_model as _om
            cfg = _om.active_config(self.main.cfg.data)
        except Exception:                                      # noqa: BLE001
            _om = None
            cfg = None
        if screen is None:
            # ★ 单路/普通演出台：回填**全局**输出设置，不能保留上一次绑定的屏值
            try:
                out = self.main.cfg["output"]
                w = int(out.get("width", 1280) or 1280)
                h = int(out.get("height", 720) or 720)
                disp = int(out.get("screen", -2))
                sp = bool(out.get("spout_enabled", False))
                nd = bool(out.get("ndi_enabled", False))
                al = bool(out.get("alpha_enabled", False))
            except Exception:                                  # noqa: BLE001
                w, h, disp, sp, nd, al = 1280, 720, -2, False, False, False
            _type = None
        else:
            _type = str(screen.get("type") or "")
            try:
                if _om is not None and _type in ("split", "copy"):
                    w, h = _om.effective_size(cfg, screen)
                else:
                    w, h = int(screen.get("width") or 1280), int(screen.get("height") or 720)
            except (TypeError, ValueError):
                w, h = 1280, 720
            disp = screen.get("display", None)
            try:
                disp = int(disp) if disp is not None else -2
            except (TypeError, ValueError):
                disp = -2
            sp = bool(screen.get("spout", False))
            nd = bool(screen.get("ndi", False))
            al = True          # Alpha 输出固定开启，不再按屏开关
        _bs = (self.resolution, self.screen_combo, self.chk_spout, self.chk_ndi,
               self.chk_alpha)
        for _w in _bs:
            try:
                _w.blockSignals(True)
            except Exception:                                      # noqa: BLE001
                pass
        try:
            # ★ BUG-C：用户正在这个框里打字就别回填（否则光标/内容被重置）
            _le = self.resolution.lineEdit()
            _res_txt = "%d x %d" % (w, h)
            if not (_le is not None and _le.hasFocus()):
                if self.resolution.currentText() != _res_txt:
                    self.resolution.setEditText(_res_txt)
            # 切分/复制屏尺寸由 UV/源屏推导，输出面板里的分辨率不可直接改
            _res_en = _type not in ("split", "copy")
            if self.resolution.isEnabled() != _res_en:
                self.resolution.setEnabled(_res_en)
            _disp_idx = max(0, self.screen_combo.findData(disp))
            if self.screen_combo.currentIndex() != _disp_idx:
                self.screen_combo.setCurrentIndex(_disp_idx)
            if self.chk_spout.isChecked() != sp:
                self.chk_spout.setChecked(sp)
            if self.chk_ndi.isChecked() != nd:
                self.chk_ndi.setChecked(nd)
            if self.chk_alpha.isChecked() != al:
                self.chk_alpha.setChecked(al)
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            for _w in _bs:
                try:
                    _w.blockSignals(False)
                except Exception:                                  # noqa: BLE001
                    pass

    def refresh_output_names(self, screen=None):
        """把「Spout 名 / NDI 完整接收名」刷成**该屏**的发送端名。

        名字来源与引擎完全一致：`output_model.screen_output_names(cfg)`（同一函数，
        所以标签显示什么、实际发送端就叫什么，不会两套口径）。
        主屏若还叫默认名（"主屏幕"/空），该函数会回落到 `EasyRealityAutoVJ`。
        """
        try:
            import output_model as _om
            cfg = _om.active_config(getattr(self.main, "cfg").data)
        except Exception:                                          # noqa: BLE001
            cfg = None
        try:
            names = _om.screen_output_names(cfg) if cfg else {}
            sc = screen
            if sc is None and cfg:
                sc = _om.main_screen(cfg)
            sid = str((sc or {}).get("id") or "")
            nm = names.get(sid) or str((sc or {}).get("name") or "") or DEFAULT_SPOUT_NAME
            try:
                if self.lbl_spout_name.text() != nm:
                    self.lbl_spout_name.setText(nm)
            except Exception:                                      # noqa: BLE001
                pass
            # NDI：`<本机名> (<源名>)`，与 `_update_ndi_full` 同格式
            try:
                comp = str(os.environ.get("COMPUTERNAME") or "").strip()
                full = ("%s (%s)" % (comp, nm)) if comp else nm
                if self.lbl_ndi_name.text() != full:
                    self.lbl_ndi_name.setText(full)
                    self._flow_ndi()
            except Exception:                                      # noqa: BLE001
                pass
        except Exception:                                          # noqa: BLE001
            pass

    def _update_ndi_full(self):
        """刷新 NDI **完整接收名**提示：`<本机名> (<源名>)`。

        机器名取 `%COMPUTERNAME%` —— NDI 用的就是它（实测 `tools/_probe_ndi_name.py`：
        源名 `EasyRealityAutoVJ` ⇒ 接收端 `6N4CZTM151UPP8Y (EasyRealityAutoVJ)`）。
        机器名取不到就只显示源名，绝不显示成 `(名)` 这种残缺串。

        ★★ V6（2026-11-09，用户第 8 条真根因）：源名**不再**是写死常量 ——
          多路下每块屏各有自己的发送端名，单路用主屏的名字。这里转调
          `refresh_output_names()`（与 `lbl_spout_name` 同一份数据 ⇒ 两个标签不会打架）。
          以前这里固定 `DEFAULT_NDI_NAME`，会在启动/换语言时把按屏刷好的名字**又改回常量**。
        """
        try:
            self.refresh_output_names(getattr(self, "_screen", None))
        except Exception:                                        # noqa: BLE001
            pass

    def _flow_ndi(self):
        """让 NDI 开关与完整名**自适应同一行或两行**（用户 2026-10-30 要求）。

        判据只看一件事：名字单行需要的宽度（`fontMetrics`）是否放得进"复选框右侧
        剩余的那点宽度"。放得下就并排；放不下就让名字整体挪到下一行（跨两列），
        此时它几乎总能一行显示完 —— 比硬挤成两三行的碎块好看，也更符合"另起一行"。

        滞回：从并排→堆叠的阈值是 `avail`，从堆叠→并排要 `avail-20`。
        没有滞回的话，窗口宽度正好卡在临界点时拖动窗口会疯狂来回跳。
        """
        if getattr(self, "_ndi_flow_busy", False):
            return
        grid = getattr(self, "_ndi_grid", None)
        if grid is None:
            return
        try:
            txt = self.lbl_ndi_name.text() or ""
            need = self.lbl_ndi_name.fontMetrics().horizontalAdvance(txt)
            chk = max(0, self.chk_ndi.sizeHint().width())
            # 面板宽 - 复选框 - 面板左右留白（实测 10 + 18）- 间距 8 - 安全余量 6
            # ⚠ 那 6px 不是多余的：`horizontalAdvance` 与实际绘制可能差 1~2px（不同
            #   字体/DPI 缩放），贴着边界时末尾字符会被裁掉。实测 380px 宽时正好卡在
            #   "需要 212 / 可用 214"，看着就是字顶到右边缘。
            avail = self.width() - chk - 42
            if getattr(self, "_ndi_stacked", False):
                want = need > (avail - 20)
            else:
                want = need > avail
            if want == getattr(self, "_ndi_stacked", False):
                return
            self._ndi_flow_busy = True
            try:
                if want:
                    # 另起一行：跨两列（第 1 行），名字自己独占一行
                    grid.addWidget(self.lbl_ndi_name, 1, 0, 1, 2)
                    room = self.width() - 28
                else:
                    grid.addWidget(self.lbl_ndi_name, 0, 1)
                    room = avail
                self._ndi_stacked = want
                # ⚠ 行高自己钉死：`QGridLayout` 对 hasHeightForWidth 的 item 会退回
                #   用 `sizeHint().height()`（实测 32px = 两行），于是并排时那一格
                #   凭空多出一行高度、文本飘在中间。按"当前实际可用宽度"算才对。
                hh = self.lbl_ndi_name.heightForWidth(max(40, int(room)))
                if hh > 0:
                    self.lbl_ndi_name.setFixedHeight(hh)
            finally:
                self._ndi_flow_busy = False
        except Exception:                                        # noqa: BLE001
            pass

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._flow_ndi()

    def set_gate(self, running):
        """输出设置门控：显示窗口/重置大小/输出显示器需在「开始自动VJ」后才能生效"""
        tip = "" if running else T("先点「▶ 开始」后再使用输出设置")
        for w in (self.btn_show_out, self.btn_reset_win, self.screen_combo):
            w.setEnabled(running)
            w.setToolTip(tip)

    def retranslate(self):
        """语言切换：重建含显示器名/分辨率的下拉项（这些项是动态拼出来的）"""
        self._screen_combo_sig = None
        self._rebuild_screen_combo(getattr(self, "_screen", None))


class HotkeyDialog(I18nDialog):
    """快捷键设置面板

    交互约定（2026-09-24 用户要求）：
    - 表格里的改动**只改表格**，点「应用」才写进配置并生效（key / 范围 / 启用 三项都是）；
    - 关闭时若还有没应用的改动 → 弹二级确认框问要不要保存；点过「应用」就不再弹。
    - 旧版只把「快捷键」列的文字改动即时保存，而「范围 / 启用」两列根本没接信号
      （改了不生效）—— 现在统一由「应用」提交，这三列才真正起作用。
    """

    def __init__(self, main):
        super().__init__(main)
        self.setWindowTitle(tr("hotkeys"))
        self.resize(750, 700)
        self.main = main
        self._dirty = False          # 有未应用的改动
        lay = QVBoxLayout(self)
        from hotkey_capture import ShortcutTable
        hint = QLabel(T("点击快捷键一栏，再按单键或组合键。Esc 取消本次录入，点击应用后生效。"))
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.table = ShortcutTable(main)
        self.table.setHorizontalHeaderLabels([T("操作"), tr("hotkeys"), tr("hotkey_scope"), tr("enabled")])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(2, 145)
        self.table.setColumnWidth(3, 80)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        lay.addWidget(self.table)
        self.help_text = QLabel(T("将鼠标移到操作名称上，可查看功能说明。"))
        self.help_text.setWordWrap(True)
        lay.addWidget(self.help_text)
        self.table.setMouseTracking(True)
        self.table.cellEntered.connect(self._explain)
        self.table.currentCellChanged.connect(self._explain)
        row = QHBoxLayout()
        b_reset = QPushButton(T("恢复默认快捷键"))
        b_reset.clicked.connect(self._reset)
        b_apply = QPushButton(T("应用"))
        b_apply.setToolTip(T("把表格里的快捷键/范围/启用写进配置并立即生效"))
        b_apply.clicked.connect(self._apply_clicked)
        self.btn_apply = b_apply
        b_close = QPushButton(T("关闭"))
        # 走 close()（→ closeEvent）：与点窗口 X 同一条路径，保证"未应用就提示保存"都能触发
        b_close.clicked.connect(self.close)
        row.addWidget(b_reset)
        self.clear_key = QPushButton(T("清除选中快捷键"))
        self.clear_key.clicked.connect(self._clear_selected)
        row.addWidget(self.clear_key)
        row.addStretch(1)
        row.addWidget(b_apply)
        row.addWidget(b_close)
        lay.addLayout(row)
        self._fill()
        self.table.itemChanged.connect(self._changed)

    def showEvent(self, ev):
        # 表头与「设置」列标签是表格项文本，不在通用控件遍历的覆盖范围内，
        # 每次打开时按当前语言重建（表格是短命窗口，成本可忽略）。
        self.table.setHorizontalHeaderLabels([T("操作"), tr("hotkeys"),
                                              tr("hotkey_scope"), tr("enabled")])
        if not self._dirty:
            self._fill()
        super().showEvent(ev)

    def _clear_selected(self):
        self.table.cancel()
        row = self.table.currentRow()
        if row >= 0:
            self.table.item(row, 1).setText("")

    def _explain(self, row, *_):
        item = self.table.item(row, 0)
        if item is not None:
            self.help_text.setText(item.toolTip())

    def _fill(self):
        from config import DEFAULT_HOTKEYS
        cfg = self.main.cfg["hotkeys"]
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        from hotkey_capture import ACTIONS
        for key, label, description in ACTIONS:
            it = cfg.get(key) or DEFAULT_HOTKEYS.get(key, {})
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(T(label)))
            self.table.item(r, 0).setToolTip(T(description))
            self.table.setItem(r, 1, QTableWidgetItem(it.get("key", "")))
            self.table.item(r, 1).setTextAlignment(Qt.AlignCenter)
            self.table.item(r, 1).setToolTip(T("点击后按下快捷键，按 Esc 取消。"))
            sc = ArrowComboBox()
            sc.addItems([T("全局"), T("仅窗口")])
            sc.setToolTip(T("全局在其他软件中也生效，可能占用 DJ 软件的按键。仅窗口只在本软件前台生效。"))
            sc.setCurrentIndex(0 if it.get("global") else 1)
            # 范围改动也要能被"应用"/脏检测看到
            sc.currentIndexChanged.connect(self._touch)
            self.table.setCellWidget(r, 2, sc)
            cb = QCheckBox()
            cb.setChecked(bool(it.get("enabled", True)))
            cb.toggled.connect(self._touch)
            self.table.setCellWidget(r, 3, cb)
            self.table.item(r, 0).setData(Qt.UserRole, key)
        self.table.blockSignals(False)

    # ---------- 改动跟踪 / 应用 / 关闭确认 ----------
    def _touch(self, *a):
        """标记有未应用的改动（不写配置、不生效）"""
        self._dirty = True

    def _changed(self, item):
        if item.column() != 1:
            return
        self._dirty = True

    def _collect(self):
        """把表格现状读成 {name: {key, global, enabled}}"""
        out = {}
        for r in range(self.table.rowCount()):
            key = self.table.item(r, 0).data(Qt.UserRole)
            if not key:
                continue
            item = self.table.item(r, 1)
            sc = self.table.cellWidget(r, 2)
            cb = self.table.cellWidget(r, 3)
            out[key] = {
                "key": (item.text().strip() if item else ""),
                "global": bool(sc.currentIndex() == 0) if sc else False,
                "enabled": bool(cb.isChecked()) if cb else True,
            }
        return out

    def _apply(self):
        """写进配置并让快捷键立即生效。

        ⚠ 2026-10-10 审计修复：把「重复键校验」提到**写盘之前** —— 本次要写入的快捷键里
          若存在「同一个键配给多个启用动作」，先弹「仍然保存？」确认框（默认按钮 = 否），
          用户可选**取消**（不写配置、不 `apply()`、不清脏标记）。旧流程是「先 save 再
          由 hotkeys.apply() 告知」，用户无法反悔。
        """
        self.table.cancel()
        table = self._collect()
        from hotkeys import canonical_hotkey
        for spec in table.values():
            if spec["key"]:
                spec["key"] = canonical_hotkey(spec["key"]) or spec["key"]

        # ---- 写盘前：检测本次 table 内的重复键 ----
        # 只比**本次要写入的 table**（cfg 里的旧值马上要被这批值覆盖，比它没有意义）。
        # 逐 key 归组，命中「同一 key ≥2 个 enabled 动作」即为冲突。
        _key_users = {}
        for _name, _spec in table.items():
            if not _spec.get("enabled", True):
                continue
            _k = (_spec.get("key") or "").strip()
            if not _k:
                continue
            _key_users.setdefault(_k, []).append(_name)
        _dups = [k for k, ns in _key_users.items() if len(ns) > 1]
        if _dups:
            labels = {self.table.item(r, 0).data(Qt.UserRole): self.table.item(r, 0).text()
                      for r in range(self.table.rowCount())}
            details = "\n".join(k + "  ·  " + " / ".join(labels[n] for n in _key_users[k])
                                for k in _dups)
            prompt = T("以下快捷键重复，只有一个操作会生效。仍然保存吗？")
            if QMessageBox.question(self, T("快捷键冲突"), prompt + "\n" + details,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False

        hk = self.main.cfg["hotkeys"]
        for name, spec in table.items():
            cur = hk.get(name)
            if not isinstance(cur, dict):
                cur = {}
                hk[name] = cur
            cur.update(spec)
        self.main.cfg.save()
        # ★ 修复 8：写盘前已弹过「可取消」的冲突窗（见上方校验），这里**不要再弹第二次**
        #   告知窗。D 组的 `hotkeys.apply()` 在 `interactive=True` 时会再弹一次冲突告知
        #   （`self.interactive` 是**实例标志**，HotkeyDialog 路径调 apply() 必然命中）
        #   ⇒ 会变成"双弹窗"。这里在调用前后**临时**切掉标志，用完必须还原（try/finally）：
        #   保留 `hotkeys.py` 给 `panic_reset` 等其它路径的告知能力（不改 hotkeys.py）。
        #   ⚠ 原有「异常不阻断后续流程」的语义保持（内层 `except Exception: pass`）。
        _hk = self.main.hotkeys
        _inter_bak = getattr(_hk, "interactive", True)
        _hk.interactive = False
        try:
            try:
                _hk.apply()
            except Exception:
                pass
        finally:
            _hk.interactive = _inter_bak
        self._dirty = False
        # 全局热键可能被别的程序占用（无修饰键的字母/方向键尤其容易被抢）→ 明确告知，
        # 否则用户会以为「按了没反应」。用表格里的中文标签报出来。
        fails = list(getattr(self.main.hotkeys, "global_failed", []) or [])
        if fails:
            labels = {self.table.item(r, 0).data(Qt.UserRole): self.table.item(r, 0).text()
                      for r in range(self.table.rowCount()) if self.table.item(r, 0)}
            names = "、".join(labels.get(f, f) for f in fails)
            QMessageBox.warning(self, tr("hotkeys"),
                                Tf("这些全局快捷键没能注册（可能被其它程序占用）：\n{0}\n\n"
                                   "可以换成带 Ctrl/Alt 的组合键，或把范围改回「仅窗口」。", names))

        return True

    def _apply_clicked(self):
        if not self._apply():
            return
        # 给个"已生效"的反馈（按钮禁用 0.6s 由 Qt 事件循环自然恢复）
        self.btn_apply.setEnabled(False)
        QTimer.singleShot(600, self._reenable_apply)

    def _reenable_apply(self):
        try:
            self.btn_apply.setEnabled(True)
        except RuntimeError:
            pass        # 面板已关闭（C++ 对象已销毁），忽略

    def _confirm_save(self):
        """二级确认：保存 / 不保存（用按钮对象判断，不看文本 —— 切英文后文本会变）"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(tr("hotkeys"))
        box.setText(T("快捷键有未应用的修改，要保存吗？"))
        b_save = box.addButton(T("保存"), QMessageBox.AcceptRole)
        b_drop = box.addButton(T("不保存"), QMessageBox.RejectRole)
        box.setDefaultButton(b_save)
        box.exec()
        return box.clickedButton() is b_save

    def reject(self):
        if self.table.recording is not None:
            self.table.cancel()
            return
        if self._dirty and self._confirm_save() and not self._apply():
            return
        self._dirty = False
        super().reject()

    def closeEvent(self, ev):
        self.table.cancel()
        super().closeEvent(ev)

    def _reset(self):
        """恢复默认：只把默认值填回表格（不立刻生效），点「应用」或关闭时确认后才写入。
        这样与其它改动一致的「先改表、后应用」语义，避免一半即时生效一半不生效。"""
        from config import DEFAULT_HOTKEYS
        self.table.cancel()
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            key = self.table.item(r, 0).data(Qt.UserRole)
            d = DEFAULT_HOTKEYS.get(key)
            if not d:
                continue
            self.table.item(r, 1).setText(d.get("key", ""))
            sc = self.table.cellWidget(r, 2)
            if sc:
                sc.setCurrentIndex(0 if d.get("global") else 1)
            cb = self.table.cellWidget(r, 3)
            if cb:
                cb.setChecked(bool(d.get("enabled", True)))
        self.table.blockSignals(False)
        self._dirty = True


class AboutDialog(I18nDialog):
    """关于：版本、本版亮点、作者与反馈、开源项目与第三方组件（含链接）、免责声明。

    内容用富文本拼装（含可点链接），所以不做静态词条翻译，
    而是每次打开时按当前语言重建整块内容（_rebuild）。
    """

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setMinimumWidth(520)
        self.setMinimumHeight(560)
        v = QVBoxLayout(self)
        v.setSpacing(10)

        self.lbl_body = QLabel()
        self.lbl_body.setWordWrap(True)
        self.lbl_body.setTextFormat(Qt.RichText)
        self.lbl_body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.lbl_body.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.lbl_body.setOpenExternalLinks(True)   # 群链接等可点击直接打开浏览器
        self.lbl_body.setProperty("_i18nDynamic", True)   # 内容由 _rebuild 生成
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self.lbl_body)
        v.addWidget(scroll, 1)

        center = getattr(main, "release_center", None)
        if center is not None:
            v.addLayout(center.about_controls(self))

        row = QHBoxLayout()
        self.btn_hk = QPushButton(tr("hotkeys"))
        self.btn_hk.clicked.connect(self._open_hotkeys)
        self.btn_manual = QPushButton(tr("user_manual"))
        self.btn_manual.clicked.connect(self._open_manual)
        self.btn_data = QPushButton(tr("open_data_dir"))
        self.btn_data.clicked.connect(self._open_data_dir)
        for b in (self.btn_hk, self.btn_manual, self.btn_data):
            row.addWidget(b)
        row.addStretch(1)
        self.btn_close = QPushButton(tr("close"))
        self.btn_close.clicked.connect(self.accept)
        row.addWidget(self.btn_close)
        v.addLayout(row)

    # ---- 内容重建 ----
    def showEvent(self, ev):
        self._rebuild()
        super().showEvent(ev)

    def _rebuild(self):
        import version
        from i18n import lang as _lang
        center = getattr(self.main, "release_center", None)
        if center is not None:
            center._translate()
        en = (_lang() == "en")

        def pick(zh, en_s):
            return en_s if en else zh

        self.setWindowTitle(pick("关于", "About"))
        self.btn_hk.setText(tr("hotkeys"))
        self.btn_manual.setText(tr("user_manual"))
        self.btn_data.setText(tr("open_data_dir"))
        self.btn_close.setText(tr("close"))

        feats = getattr(version, "ABOUT_FEATURES", []) or []
        hl = "".join(
            f"<li style='margin-bottom:5px;'><b>{pick(zh, e)}</b> — {pick(dz, de)}</li>"
            for zh, e, dz, de in feats)
        # 外部项目条目：名称 — 用途 + 可点击的项目地址（lbl_body 已开 openExternalLinks）
        def _entries(items):
            out = []
            for it in items:
                n, dz, de, url, lic = it[:5]
                out.append(
                    f"<li style='margin-bottom:3px;'><b>{n}</b> — {pick(dz, de)}<br/>"
                    f"<span style='color:#888;font-size:12px;'>"
                    f"<a href='{url}' style='color:#9fb3b3;'>{url.replace('https://', '')}</a>"
                    f" · {lic}</span></li>")
            return "".join(out)

        proj = _entries(version.PROJECTS)
        model_items = _entries(getattr(version, "MODELS", []))
        cred = _entries(getattr(version, "CREDITS", []))

        # 贡献者：与上面第三方来源区分（只有名字/贡献/主页，没有许可证字段）
        def _people(items):
            out = []
            for it in items:
                n, dz, de, url = (list(it) + ["", "", "", ""])[:4]
                link = (f"<br/><span style='color:#888;font-size:12px;'>"
                        f"<a href='{url}' style='color:#9fb3b3;'>"
                        f"{url.replace('https://', '')}</a></span>") if url else ""
                out.append(f"<li style='margin-bottom:3px;'><b>{n}</b> — {pick(dz, de)}{link}</li>")
            return "".join(out)

        people = _people(getattr(version, "CONTRIBUTORS", []) or [])
        _contrib_html = ""
        if people:
            _contrib_html = (
                f'<h3 style="margin:14px 0 4px 0;">{pick("贡献者", "Contributors")}</h3>'
                f'<ul style="margin:0 0 0 18px;padding:0;">{people}</ul>')
        # 中英标点差异：中文用全角，英文用半角（否则英文界面里全是「：（）」很怪）
        _sp = pick("：", ": ")
        _op, _cp = pick("（", "("), pick("）", ")")
        author = version.AUTHOR or pick("（待填）", "(to be filled)")
        contact = version.CONTACT or pick("（待填）", "(to be filled)")
        _qq = re.search(r"QQ\s*(\d{5,15})", str(contact), re.I)
        if _qq:
            _qurl = "https://wpa.qq.com/msgrd?v=3&uin=%s&site=qq&menu=yes" % _qq.group(1)
            contact = (f'{pick("QQ", "QQ")} <a href="{_qurl}" style="color:#9fb3b3;">'
                       f'{_qq.group(1)}</a>')
        # 测试群：群号/群名和「点击加入」都可直接点击打开加群链接。
        group_line = ""
        _gno = getattr(version, "GROUP_NO", "")
        if _gno:
            _gname = getattr(version, "GROUP_NAME", "") or ""
            _gurl = getattr(version, "GROUP_URL", "") or ""
            _gtxt = f'{_gname}{_op}{pick("群号", "Group no.")} {_gno}{_cp}'
            if _gurl:
                _glink = f'<a href="{_gurl}" style="color:#9fb3b3;">{_gtxt}</a>'
                _lnk = (f'　<a href="{_gurl}" style="color:#9fb3b3;">'
                        f'{pick("点击加入", "Join")}</a>')
            else:
                _glink, _lnk = _gtxt, ""
            group_line = f'<br/>{pick("测试群", "Test group")}{_sp}{_glink}{_lnk}'

        # 1.0 正式版：只显示「版本 1.0」，不显示构建日期/当日序号
        _ver = getattr(version, "APP_VERSION", "dev")
        if getattr(version, "APP_OFFICIAL", False):
            _vline = f"{pick('版本', 'Version')} {_ver}"
        else:
            if _ver == "dev":
                _ver = pick("开发版（源码运行）", "Dev build (from source)")
            _vline = f"{pick('版本', 'Version')} {_ver}"
            _vseq = int(getattr(version, "APP_SEQ", 0) or 0)
            if _vseq:
                _vline += " · " + pick(f"当日第 {_vseq} 次生成", f"build #{_vseq} of the day")

        # 项目地址（可点击；lbl_body 已开 openExternalLinks）
        proj_url = getattr(version, "PROJECT_URL", "") or ""
        proj_line = ""
        if proj_url:
            proj_line = (f'<p style="margin:2px 0 4px 0;">{pick("项目地址", "Project")}{_sp}'
                         f'<a href="{proj_url}" style="color:#9fb3b3;">'
                         f'{proj_url.replace("https://", "")}</a></p>')

        html = f"""
        <div style="font-family:system-ui,'Microsoft YaHei';">
          <h2 style="margin:0 0 2px 0;">{tr('app_name')}</h2>
          <div style="color:#888;">
            {_vline}
          </div>
          <p style="margin:8px 0 4px 0;"><b>{pick(version.TAGLINE[0], version.TAGLINE[1])}</b></p>
          <p style="margin:2px 0 4px 0;">
            {pick(version.INTRO[0], version.INTRO[1])}
          </p>
          {proj_line}

          <h3 style="margin:14px 0 4px 0;">{pick('它替你做的事', 'What it does for you')}</h3>
          <ul style="margin:0 0 0 18px;padding:0;">{hl}</ul>

          <h3 style="margin:14px 0 4px 0;">{pick('作者与反馈', 'Author & Feedback')}</h3>
          <div style="margin-left:2px;">
            {pick('作者', 'Author')}{_sp}{author}<br/>
            {pick('反馈', 'Feedback')}{_sp}{contact}{group_line}
          </div>
          {_contrib_html}

          <h3 style="margin:14px 0 4px 0;">{pick('开源项目与第三方组件', 'Open-source projects & third-party components')}</h3>
          <ul style="margin:0 0 0 18px;padding:0;">{proj}</ul>

          <h3 style="margin:14px 0 4px 0;">{pick('AI 模型', 'AI models')}</h3>
          <ul style="margin:0 0 0 18px;padding:0;">{model_items}</ul>

          <h3 style="margin:14px 0 4px 0;">{pick('来源与致谢', 'Credits & origins')}</h3>
          <ul style="margin:0 0 0 18px;padding:0;">{cred}</ul>

          <p style="margin:14px 0 0 0;color:#c66;">
            ⚠ {pick('本软件含快速闪烁画面，光敏性癫痫者请勿使用。',
                     'This software displays rapidly flashing visuals. '
                     'Not for people with photosensitive epilepsy.')}
          </p>
        </div>
        """
        self.lbl_body.setText(html)

    # ---- 按钮动作 ----
    def _open_hotkeys(self):
        HotkeyDialog(self.main).exec()

    def _open_manual(self):
        from config import exe_dir
        en = (i18n.lang() == "en")
        zh_name, en_name = "使用说明.txt", "使用说明_EN.txt"
        order = [en_name, zh_name] if en else [zh_name, en_name]
        cands = []
        for nm in order:
            cands.append(os.path.join(exe_dir(), nm))
            cands.append(os.path.join(os.getcwd(), nm))
        for p in cands:
            if os.path.exists(p):
                try:
                    os.startfile(p)      # noqa: S606  Windows 默认程序打开
                except Exception:
                    QMessageBox.information(self, tr("app_name"), p)
                return
        QMessageBox.information(
            self, tr("app_name"),
            T("未找到「使用说明.txt」，请确认它和程序放在同一目录。"))

    def _open_data_dir(self):
        d = str(data_root())
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)              # noqa: S606
        except Exception:
            QMessageBox.information(self, tr("app_name"), d)


class ScanOverlayWidget(QWidget):
    """素材库扫描悬浮提示卡：无边框置顶小卡片（主窗口右下角），扫描完成自动关闭。

    后台重扫是静默的，之前 160 个素材重扫几分钟期间用户完全无感知，误以为软件卡死。
    这个悬浮卡让重扫「可见」：显示进度 N/M，完成即消失。"""

    def __init__(self, main, title):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setObjectName("scanOverlay")
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 14, 12)
        v.setSpacing(6)
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet(
            "color:" + theme.V("text") + ";font-size:12px;font-weight:600;background:transparent;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(
            "QProgressBar{background:" + theme.V("panel2") + ";border:none;border-radius:4px;}"
            "QProgressBar::chunk{background:" + theme.V("accent") + ";border-radius:4px;}")
        v.addWidget(self.lbl_title)
        v.addWidget(self.bar)
        self.setStyleSheet(
            "#scanOverlay{background:" + theme.V("panel") + ";border:1px solid " +
            theme.V("border") + ";border-radius:8px;}")
        self.setFixedWidth(280)
        self.adjustSize()
        geo = main.geometry()
        self.move(geo.right() - self.width() - 28, geo.bottom() - self.height() - 56)
        self.show()

    def update_progress(self, done, total):
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        self.lbl_title.setText(T("正在扫描素材库… {}/{}").format(done, total))

    def finish(self):
        self.close()


class _ModalDialogTopFilter(QObject):
    """模态对话框打开时自动取消输出窗口置顶（避免对话框被盖住），关闭后恢复原置顶状态"""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self._depth = 0
        self._was_top = False

    def eventFilter(self, obj, ev):
        from PySide6.QtWidgets import QDialog
        if isinstance(obj, QDialog) and obj.isModal():
            if ev.type() == QEvent.Show:
                if self._depth == 0:
                    self._was_top = bool(self.main.cfg["output"].get("always_top", False))
                    if self._was_top:
                        self.main.set_always_top(False)
                self._depth += 1
            elif ev.type() == QEvent.Hide:
                self._depth = max(0, self._depth - 1)
                if self._depth == 0 and self._was_top:
                    self.main.set_always_top(True)
                    self._was_top = False
        return False


class _SmoothWindowDragFilter(QAbstractNativeEventFilter):
    """用**普通鼠标消息**移动窗口，替代 Windows 标题栏的模态移动循环。

    ★★ 2026-11-08（用户：刚开始拖动任何窗口的一秒仍掉帧）：
      实测系统标题栏拖动会进入 `DefWindowProc` 的模态移动循环，`processEvents()`
      单次可阻塞 **1063ms**；这期间 Qt 的帧/定时器事件不派发 ⇒ 预览和输出一起掉帧。
      这里拦截 `WM_NCLBUTTONDOWN(HTCAPTION)`，自己 `SetCapture` + 跟随鼠标
      `SetWindowPos`；事件循环保持运行，帧继续派发。

    范围：本进程所有顶层窗口的**标题栏拖动**（主窗口/输出窗口/对话框）。
    * 最大化窗口不拦截（保留系统还原/拖动行为）；
    * 双击标题栏不拦截（保留系统最大化）；
    * 边缘缩放仍走系统原生（本轮只修“拖动”）。
    """

    WM_NCLBUTTONDOWN = 0x00A1
    WM_NCLBUTTONUP = 0x00A2
    WM_NCLBUTTONDBLCLK = 0x00A3
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONUP = 0x0202
    WM_CAPTURECHANGED = 0x0215
    HTCAPTION = 2
    SWP_FLAGS = 0x0001 | 0x0004 | 0x0010   # NOSIZE | NOZORDER | NOACTIVATE
    _DRAG_MSGS = (WM_MOUSEMOVE, WM_LBUTTONUP, WM_NCLBUTTONUP,
                  WM_CAPTURECHANGED, WM_NCLBUTTONDBLCLK)

    def __init__(self):
        super().__init__()
        self._drag = None   # (hwnd, cursor_x, cursor_y, win_left, win_top)
        self._my_pid = os.getpid()
        self._wt = None
        self._user32 = None
        self._msg_cls = None
        if os.name == "nt":
            try:
                import ctypes.wintypes as wt
                user32 = ctypes.WinDLL("user32")
                user32.GetWindowThreadProcessId.argtypes = (
                    wt.HWND, ctypes.POINTER(ctypes.c_ulong))
                user32.GetWindowThreadProcessId.restype = wt.DWORD
                user32.IsZoomed.argtypes = (wt.HWND,)
                user32.IsZoomed.restype = wt.BOOL
                user32.IsIconic.argtypes = (wt.HWND,)
                user32.IsIconic.restype = wt.BOOL
                user32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
                user32.GetAncestor.restype = ctypes.c_void_p
                user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
                user32.GetWindowRect.restype = wt.BOOL
                user32.GetCursorPos.argtypes = (ctypes.POINTER(wt.POINT),)
                user32.GetCursorPos.restype = wt.BOOL
                user32.SetForegroundWindow.argtypes = (wt.HWND,)
                user32.SetForegroundWindow.restype = wt.BOOL
                user32.SetCapture.argtypes = (wt.HWND,)
                user32.SetCapture.restype = wt.HWND
                user32.ReleaseCapture.argtypes = ()
                user32.ReleaseCapture.restype = wt.BOOL
                user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
                user32.GetAsyncKeyState.restype = ctypes.c_short
                user32.SetWindowPos.argtypes = (
                    wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, ctypes.c_int, wt.UINT)
                user32.SetWindowPos.restype = wt.BOOL
                self._wt = wt
                self._user32 = user32
                self._msg_cls = wt.MSG
            except Exception:                                  # noqa: BLE001
                self._wt = self._user32 = self._msg_cls = None

    def _release(self):
        if self._drag is not None:
            try:
                if self._user32 is not None:
                    self._user32.ReleaseCapture()
            except Exception:                                  # noqa: BLE001
                pass
            self._drag = None

    def nativeEventFilter(self, eventType, message):
        user32 = self._user32
        if user32 is None or eventType != b"windows_generic_MSG":
            return False, 0
        try:
            msg = self._msg_cls.from_address(int(message))
            msg_id = msg.message
            # 热路径快速过滤：非拖拽态下 99.9% 的 WM_MOUSEMOVE/WM_PAINT/WM_TIMER
            # 直接放行，绝不触发任何 Win32 API 或 ctypes 动态查找。
            if self._drag is None:
                if msg_id != self.WM_NCLBUTTONDOWN or int(msg.wParam) != self.HTCAPTION:
                    return False, 0
            elif msg_id not in self._DRAG_MSGS:
                return False, 0

            wt = self._wt
            msg_hwnd = int(msg.hWnd or 0)
            # 只处理本进程窗口；拖拽中已确认同 hwnd 时免重复查 PID。
            if self._drag is None or msg_hwnd != self._drag[0]:
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(msg_hwnd, ctypes.byref(pid))
                if pid.value != self._my_pid:
                    return False, 0

            if msg_id == self.WM_NCLBUTTONDBLCLK and int(msg.wParam) == self.HTCAPTION:
                # 双击标题栏：交回系统做最大化；若上一拍已经进入自绘拖动，先释放
                self._release()
                return False, 0

            if self._drag is None:
                hwnd = msg_hwnd
                # 最大化/最小化窗口交给系统；普通窗口才接管
                if user32.IsZoomed(hwnd) or user32.IsIconic(hwnd):
                    return False, 0
                # 只接顶层窗口（防止误接子控件）
                root = user32.GetAncestor(hwnd, 2)   # GA_ROOT
                if root and int(root) != hwnd:
                    return False, 0
                rect = wt.RECT()
                point = wt.POINT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return False, 0
                user32.GetCursorPos(ctypes.byref(point))
                self._drag = (hwnd, point.x, point.y, rect.left, rect.top)
                user32.SetForegroundWindow(hwnd)
                user32.SetCapture(hwnd)
                return True, 0

            hwnd, cx, cy, wx, wy = self._drag
            if msg_id == self.WM_MOUSEMOVE:
                if user32.GetAsyncKeyState(0x01) & 0x8000:
                    point = wt.POINT()
                    user32.GetCursorPos(ctypes.byref(point))
                    user32.SetWindowPos(hwnd, 0,
                                        wx + point.x - cx, wy + point.y - cy,
                                        0, 0, self.SWP_FLAGS)
                    return True, 0
                self._release()
                return True, 0
            if msg_id in (self.WM_LBUTTONUP, self.WM_NCLBUTTONUP,
                          self.WM_CAPTURECHANGED):
                self._release()
                return True, 0
        except Exception:                                        # noqa: BLE001
            self._release()
        return False, 0


class _TaskbarCloseFilter(QAbstractNativeEventFilter):
    """任务栏「关闭窗口」在有模态对话框时也要能退出。

    ★★ 2026-11-02（用户：「开了二级窗口不关掉，主窗口就不能从任务栏关掉」）：
      `QDialog.exec()` 是**应用级模态** ⇒ Qt 禁用主窗口，Windows 发来的 `WM_CLOSE`
      被丢掉，任务栏关闭「没反应」。Qt 层的 eventFilter 拿不到这些消息（主窗口被禁用），
      只有原生事件层能接。
    做法：有模态对话框 ⇒ 先 `reject()` 再下一拍 `close()` 主窗口（走正常 closeEvent，
      线程停止/配置落盘都照旧）；没有模态 ⇒ 放行。
    ⚠ 只认主窗口自己的 hwnd；任何异常都放行（绝不因为过滤器让窗口关不掉）。
    """

    WM_CLOSE = 0x0010

    def __init__(self, win):
        super().__init__()
        self._win = win

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType != b"windows_generic_MSG":
                return False, 0
            import ctypes.wintypes as _wt
            msg = _wt.MSG.from_address(int(message))
            if msg.message != self.WM_CLOSE:
                return False, 0
            try:
                mine = int(self._win.winId())
            except Exception:                                    # noqa: BLE001
                return False, 0
            if int(msg.hWnd) != mine:
                return False, 0
            from PySide6.QtWidgets import QApplication
            md = QApplication.activeModalWidget()
            if md is None:
                return False, 0
            if md is getattr(self._win, "_exit_prompt", None):
                md.raise_()
                return True, 0
            try:
                md.reject()
            except Exception:                                    # noqa: BLE001
                pass
            QTimer.singleShot(0, self._win.close)
            return True, 0
        except Exception:                                        # noqa: BLE001
            return False, 0


_SPOUT_PROBE_CACHE = None


def _spout_probe_cached():
    """若本会话已探测 Spout 可用，返回 (True, "")，否则返回 None。"""
    return _SPOUT_PROBE_CACHE


def _probe_spout_once():
    """一次性探测 Spout 能不能用（返回 (ok, 错误信息)）。

    为什么要单独探：`engine._spout_send` 是懒加载 + 失败静默禁用，用户勾上之后
    如果建 sender 失败，界面上完全看不出来（勾还在，但一帧都没发）——
    2026-09-24 用户问「Spout 能用吗」，就是因为缺这个反馈。
    """
    global _SPOUT_PROBE_CACHE
    try:
        from SpoutGL import SpoutSender
        from SpoutGL.enums import GL_BGRA_EXT
        import numpy as _np
        sp = SpoutSender()
        sp.setSenderName("EasyRealityAutoVJ_Probe")
        sp.createOpenGL()
        buf = _np.zeros(8 * 8 * 4, dtype=_np.uint8)
        sp.sendImage(buf, 8, 8, GL_BGRA_EXT, True, 0)
        sp.releaseSender()
        _SPOUT_PROBE_CACHE = (True, "")
        return True, ""
    except Exception as e:  # noqa
        return False, str(e)[:200]


class _SpoutProbeBridge(QObject):
    """Spout 后台探测完成信号桥（顶层定义，避免 Qt 元对象表重复注册泄漏）。"""
    done = Signal(bool, str)


def _probe_spout_async(on_done, parent=None):
    """在后台线程执行 Spout 探测，完成后通过 Qt 队列信号安全回调到主线程。"""
    import threading

    bridge = _SpoutProbeBridge(parent)

    def _deliver(ok, err):
        try:
            on_done(bool(ok), str(err or ""))
        finally:
            try:
                bridge.deleteLater()
            except RuntimeError:
                pass

    bridge.done.connect(_deliver, Qt.ConnectionType.QueuedConnection)

    def _run():
        ok, err = _probe_spout_once()
        try:
            bridge.done.emit(bool(ok), str(err or ""))
        except RuntimeError:
            # 父窗口在探测完成前已销毁，安全忽略。
            pass

    threading.Thread(target=_run, daemon=True, name="autovj-spout-probe").start()
    return bridge


def _hud_grid_seg(us):
    """HUD 里「当前段 / 当前八角锚」那一段文本（T05②）。

    入参是引擎无锁快照 `ui_snapshot()`（字段 `grid_seg`，见 `engine.grid_segment_info`）。
    · 有分段 → `  |  段2 155BPM · 锚120.03`
    · 只有多锚 → `  |  多锚 140BPM · 锚28.80`
    · 无分段/多锚（老曲目）、未锁定、或字段缺失 → 返回**空串**
      ⇒ `_update_status` 拼上去等于没拼，现有 HUD 逐字不变（不影响现场既有读数）。

    为什么由 GUI 拼而不在引擎里拼：引擎不依赖 i18n（`engine.py` 不 import i18n），
    文案模板放这边才能跟着中英文切换走。
    """
    sg = (us or {}).get("grid_seg") if isinstance(us, dict) else None
    if not sg:
        return ""
    try:
        bpm = "%.0f" % float(sg.get("bpm") or 0.0)
        anc = "%.2f" % float(sg.get("anchor") or 0.0)
    except (TypeError, ValueError, AttributeError):
        return ""
    if sg.get("kind") == "seg":
        return "  |  " + Tf("段{} {}BPM · 锚{}", str(int(sg.get("n") or 1)), bpm, anc)
    return "  |  " + Tf("多锚 {}BPM · 锚{}", bpm, anc)


# ============ 演出台 BPM 显示的「变速倍率」参数（见 `MainWindow._rate_text`） ============
# `lib_bpm` 是**原曲** BPM；DJ 变速（keylock / SOLA）后现场听到的是 `lib_bpm × r`。
# 这三个常量只服务于**显示**（HUD + 底部状态栏），不要拿去算网格/码表/素材速度。
#
# ★★★ 2026-11-03 第三轮（看了竞品 KVJ 的做法后用户定稿）：**两个数分开显示**。
#   上一版把 `lib_bpm × r` 乘成 167.5 写进 BPM 位，被推翻 —— BPM 位永远是原曲 BPM
#   （和 KVJ 时间轴上的「BPM 段」一致），变速倍率另挂一个后缀：
#       `BPM 140.0 ×1.196`    （1.0× 时退化成 `BPM 140.0`，没有后缀）
#   `_bpm_text` 只负责“原曲值 + 短时保持”，倍率全交给 `_rate_text`。
#
# 死区：`recognized_rate` 每 500ms 会微微变（±0.001 量级）。1.0× 正常播放时
#   三位小数会把噪声原样抖出来（×1.001 → ×0.998 → ×1.000），现场极显眼；
#   KVJ 的口径也是「差不到 1% 不改速度、只修位置」，所以 |r-1| 小于此值一律不显示。
#   ⚠ 死区不能太大：DJ 推子 ±5% 是常见操作，1% 以内本来就落在 `r` 的噪声里。
_BPM_RATE_DEADBAND = 0.01
# 倍率可用区间（显示层的**二次兜底**）。`audio_engine` 在发布 `recognized_rate` 之前
# 已经钳过 [0.78, 1.25]（见 `state.recognized_rate` 的注释，上界必须 ≥1.22），
# 这里再挡一次是为了防止读到别的中间态 / 旧快照。越界当「没测到」⇒ 不显示倍率，
# 宁少不多（显示一个假倍率比不显示更糟）。
_BPM_RATE_MIN = 0.78
_BPM_RATE_MAX = 1.25
# 库内 BPM 的保持时长（秒）。真机实测（`energy_log` CSV，1.20× 相位 19:11–19:13）：
#   `lib_bpm` 163 行里 93 行 = 140、**70 行 = 0**（约 43% 时间为 0），而且是**穿插**跳
#   （19:12:27 掉 0 → 19:12:28 回来 → 19:12:37 又掉），不是连续成段。
# 不保持的话同一首歌唱的同一个 BPM 会在 `140.0`（库内原曲值）/ `168`（兜底锁定）/ `--`（兜底无值）
# 三种**形态**之间反复闪（位数都不一样），现场盯着看极明显 —— 数值都对，抖的是显示形态。
#
# ★ 注意：保持的是「**原曲 BPM 这个属性**」，跟有没有变速无关。第三轮改成
#   `BPM 140.0 ×1.196` 之后，掉 0 时保持住 140.0、倍率后缀照常跟着 `recognized_rate` 走
#   （`_rate_text` 自己不做保持，见其 docstring）。
#
# ★★ 为什么是 4.5 而不是 3.0、也不是随便一个大数（2026-11-03 第三轮，QA 用真机 CSV 算出来的）：
#   · **掉落是按整数秒成段的**（真机实测段长 1 / 2 / 3 / 4 秒），而 UI 刷新是 **500ms 一次**
#     ⇒ 窗口如果正好落在某个整数秒上（3.0），"3 秒的掉 0 段"就有**一半概率**提前丢保持
#     （取决于这一 tick 落在段的哪半秒）。窗口必须**跨过**整数秒边界才稳。
#   · 稳态实测**最长连续掉 0 = 4 秒**，3.0 根本盖不住。
#   · 按 500ms tick 推演 90 秒现场：3.0 秒时形态翻转 **8 次**（140.0 ↔ 168），
#     4.5 秒时降到 **2 次** —— 剩下的 2 次就是"开始播 / 停播"各一次，本来就该变。
#   ⇒ 取 4.5 = 实测最长段(4.0) + 1 个 tick(0.5) 的余量，既不盖不住也不拖太久。
#   ⚠ 不能取太大：真停播（QA 验证过 22s / 27s 两段）必须回落，不能被保持住；
#     换歌另由 `recognized_song_id` 立即失效兜住（见 `_bpm_text`），不依赖这个窗口。
# ⚠ 计时必须用**墙钟** `time.time()`，不能用 `perf_counter()`：后者是进程内单调时钟，
#   语义上不是"多少秒没更新"，本项目已为此踩过坑（见 `color.manual_t` 的注释）。
_BPM_LIB_HOLD_SEC = 4.5


class _FloatingLibraryWindow(QWidget):
    """素材库浮动窗口：可拖动、可缩放，关闭=隐藏（不销毁）。"""

    def __init__(self, main):
        super().__init__(main, Qt.Window)
        self.main = main
        self.setWindowTitle("素材库")
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setMinimumSize(420, 260)

    def closeEvent(self, ev):
        ev.ignore()
        self.hide()
        try:
            self.main._save_library_float(False)
        except Exception:
            pass
        # ★ BUG-C′：点右上角 X 走的是这条路，以前**绕过还原** ⇒ 单屏下素材库被"顺走"。
        #   与 `toggle_library_float()` 的关窗分支共用同一个还原函数（单屏才还，多屏不动）。
        try:
            self.main._restore_library_from_float()
        except Exception as e:                                     # noqa: BLE001
            try:
                self.main._log_ui_error("_FloatingLibraryWindow.closeEvent", e)
            except Exception:
                pass

    def showEvent(self, ev):
        super().showEvent(ev)
        try:
            self.main._save_library_float(True)
        except Exception:
            pass

    def hideEvent(self, ev):
        super().hideEvent(ev)
        try:
            self.main._save_library_float(False)
        except Exception:
            pass
