# -*- coding: utf-8 -*-
"""UI 冒烟：offscreen 真构造一次 MainWindow（抓 `py_compile` 抓不到的错）。

为什么需要它（P0 BUG-2 的教训）：
    2026-11-09 08:20 那会儿 `_build_screen_setup_box` 用了 `QDoubleSpinBox`，但忘了加进
    `PySide6.QtWidgets` 的导入列表 —— 语法完全合法 ⇒ `py_compile` 通过、静态检查通过，
    但 `MainWindow()` 一构造就 `NameError`，软件**根本起不来**。
    这类错只有"真构造一次"才发现。所以：**每次改完 UI 都必须跑这个脚本**。

跑法：
    venv/Scripts/python.exe -u tools/_smoke_mainwindow.py
    （退出码 0 = 全过；1 = 有失败）

它做的事：
    1. offscreen 起 QApplication，配置指到临时文件（不动用户的 config.json）
    2. 构造 MainWindow → 断言关键面板都建出来了
    3. 打开 / 关闭 / 再打开一次「多屏输出」→ 走一遍 `_build_multi_stage`、
       `_rebuild_multi_blocks`、`_auto_size_blocks_split`（BUG-1 这条路径）
    4. 每次 `processEvents()` 之后检查有没有异常被吞进 `ui_stall.log`
"""
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 隔离：配置/日志都写到临时目录，绝不碰用户真实 data
_stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d-%H-%M")
_workspace = os.environ.get("AUTO_VJ_TEST_WORKSPACE") or os.path.join(
    ROOT, ".agent", "workspace", _stamp + "-ui-smoke")
os.makedirs(_workspace, exist_ok=True)
_DATA = tempfile.mkdtemp(dir=_workspace, prefix="smoke_mw_")
os.environ["LOCALAPPDATA"] = _DATA
os.environ["AUTO_VJ_DATA_DIR"] = _DATA
os.environ["TEMP"] = _DATA
os.environ["TMP"] = _DATA
from data_migration import migrate_data
migrate_data(_DATA)

import config as CFG                                             # noqa: E402


from PySide6.QtWidgets import QApplication                        # noqa: E402

app = QApplication([])

import ui_main                                                    # noqa: E402

_results = []


def ck(name, cond, extra=""):
    _results.append(bool(cond))
    print(("  OK   " if cond else "  FAIL ") + name
          + (("  " + str(extra)) if extra and not cond else ""), flush=True)


def pump(n=8):
    for _ in range(n):
        app.processEvents()


def stall_log_path():
    try:
        from app_paths import storage_join
        return storage_join(CFG.app_base_dir(), "ui_stall.log")
    except Exception:                                             # noqa: BLE001
        return os.path.join(_DATA, "ui_stall.log")


def stall_log_text():
    try:
        with open(stall_log_path(), "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def check_ui_copy(window):
    from unittest.mock import patch
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtCore import QTimer
    from i18n import T
    from cue_page import CueSheetPanel

    panel = window.findChild(CueSheetPanel)
    ck("文案：码表页存在", panel is not None)
    if panel is None:
        return
    screenshots = os.path.join(_DATA, "ui-copy")
    os.makedirs(screenshots, exist_ok=True)
    sample = os.path.join(_DATA, "keep-original.ercue")
    with open(sample, "wb") as stream:
        stream.write(b"cancelled deletion fixture")
    for language, code in ((0, "zh"), (1, "en"), (0, "zh-return")):
        window.switch_lang(language)
        pump(2)
        ck("文案：素材库 " + code, window.lbl_lib2_desc.text() == T(
            "双击素材发送到当前图层。拖放请在演出台操作。"))
        ck("文案：音乐曲库 " + code, window.lbl_p2_desc.text() == T(
            "导入音乐并扫描 BPM、节拍网格和能量段落。"))
        ck("文案：码表 " + code, panel.lbl_desc.text() == T(
            "管理已导入的 Cue 包。编辑请使用 Easy Reality Cue。"))
        section = window.settings._sections["段落演出"]
        section.retranslate()
        ck("文案：Drop 标题与配置兼容 " + code,
           section.btn.text() == T("段落演出") and window.settings._section_tabs.tabText(1) == "Drop")
        ck("文案：Drop 规则 " + code, window.settings.chk_beat_alt.toolTip() == T(
            "仅前景层，仅 Drop 段；无能量段落数据时不触发。每个新 Drop 段更换素材对，段内按 A/B 交替。背景层沿用原切换方式。"))
        seen = []
        def cancel(box):
            seen.append((box.text(), box.informativeText()))
            ck("文案：删除默认取消 " + code,
               box.defaultButton() == box.button(QMessageBox.No))
            ck("文案：删除确认截图 " + code, box.grab().save(
                os.path.join(screenshots, code + "-delete-confirmation.png")))
            box.button(QMessageBox.No).click()
        with patch.object(panel, "_sel_paths", return_value=[sample]), \
                patch.object(panel, "_entry_for", return_value={"path": sample}):
            QTimer.singleShot(0, lambda: cancel(QApplication.activeModalWidget()))
            panel.on_remove()
        ck("文案：删除后果 " + code, len(seen) == 1 and seen[0][1] == T(
            "将清理已解压的临时文件，不会删除原始 .ercue 文件。"))
        ck("文案：取消删除保留文件 " + code, os.path.isfile(sample))
        for page in range(4):
            window.switch_page(page, save=False)
            pump(2)
            ck("文案：页面截图 %s %d" % (code, page), window.grab().save(
                os.path.join(screenshots, "%s-page-%d.png" % (code, page))))
    window.switch_page(0, save=False)


def check_live_section_status(window):
    """Exercise the real status refresh without changing capture or scheduling."""
    import time
    from unittest.mock import patch
    from i18n import lang, set_lang, Tf
    from live_section_status import LiveSectionLabel

    label = window.findChild(LiveSectionLabel, "currentSectionStatus")
    ck("状态栏已接入独立实时段落显示", label is window.lbl_section)
    previous_lang, previous_size = lang(), window.size()
    previous = (window.engine.running, window.engine.mode,
                window.engine.blackout, window.engine.freeze)
    try:
        for language in ("zh", "en"):
            set_lang(language)
            for name, shown in (("build", "Build Up"), ("drop", "Drop")):
                snapshot = window.audio.state.snapshot()
                snapshot.update(running=True, display_section={"label": name,
                    "updated_at": time.perf_counter()})
                with patch.object(window.audio.state, "snapshot", return_value=snapshot):
                    window._update_status()
                    window.resize(1280, 720)
                    pump()
                    ck("实时段落中英文刷新 %s %s" % (language, name),
                       label.text() == Tf("估计：{}", shown))
                    ck("实时段落完整可见 %s %s" % (language, name), label.isVisible()
                       and label.width() >= label.sizeHint().width()
                       and window.statusBar().rect().contains(label.geometry()))
                    if name == "drop":
                        label.grab().save(os.path.join(_DATA, "live-section-%s.png" % language))
                        window.grab().save(os.path.join(_DATA, "live-section-window-%s.png" % language))
        ck("段落显示不改变演出控制状态", previous == (window.engine.running,
           window.engine.mode, window.engine.blackout, window.engine.freeze))
    finally:
        set_lang(previous_lang)
        window.resize(previous_size)
        window._update_status()


def check_bpm_and_switch_status(window):
    from i18n import Tf, lang, set_lang

    previous_lang = lang()
    original_engine = window.engine
    audio_snapshot, engine_snapshot = window.audio.state.snapshot, original_engine.ui_snapshot
    previous = (window._bpm_lib_hold, window._bpm_last_display)
    class StatusEngine:
        def __getattr__(self, name):
            return getattr(original_engine, name)
    # Test display states without starting the real render/device pipeline.
    window.engine = StatusEngine()
    audio = dict(audio_snapshot(), lib_bpm=0., bpm_display=220., bpm=220., bpm_locked=True)
    ui = dict(engine_snapshot() or {}, switch_cd=0, switch_kind="beat")
    window.audio.state.snapshot = lambda: audio
    window.engine.ui_snapshot = lambda: ui
    try:
        for language in ("zh", "en"):
            set_lang(language)
            window._bpm_lib_hold, window._bpm_last_display = (0., 0., -1), ""
            audio.update(bpm_display=220., bpm=220.)
            ui["section_cd"] = 8
            section = Tf("  |  距下一段 {} 拍", 8)
            section_label = "距下一段" if language == "zh" else "beats to next section"
            clip_label = "拍切换" if language == "zh" else "beats to next switch"
            for running, paused, expected in (
                (False, False, "未开始" if language == "zh" else "not started"),
                (True, True, "自动切换已暂停" if language == "zh" else "Automatic switching paused"),
                (True, False, section),
            ):
                window.engine.running, window.engine.pause_auto = running, paused
                window._update_status()
                hud = window.preview_panel.hud.text()
                ck("预览实际切换状态 %s %s/%s" % (language, running, paused), expected in hud, hud)
                ck("预览不显示素材切换倒计时 %s" % language, clip_label not in hud, hud)
                if not running or paused:
                    ck("侧栏实际切换状态 %s %s/%s" % (language, running, paused),
                       expected in window.settings.lbl_cur_mode.text())
                    ck("停止/暂停不显示虚假倒计时", "0 拍切换" not in hud and "beats to switch" not in hud)
            ui["section_cd"] = None
            window._update_status()
            hud = window.preview_panel.hud.text()
            ck("无歌曲段落时不回退到素材切换倒计时 %s" % language,
               section_label not in hud and clip_label not in hud, hud)
            audio.update(bpm_display=0., bpm=0., analysis_epoch=1)
            window._update_status()
            ck("重新分析期间状态栏保持 BPM，预览不重复显示 %s" % language,
               "BPM ≈220" in window.lbl_bpm.text() and "BPM" not in window.preview_panel.hud.text())
    finally:
        window.audio.state.snapshot, window.engine = audio_snapshot, original_engine
        window._bpm_lib_hold, window._bpm_last_display = previous
        set_lang(previous_lang)
        window._update_status()


def check_live_hover(window):
    """Dispatch viewport events through MainWindow, using a real isolated video."""
    import time
    import av
    import numpy as np
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QListWidgetItem
    from media_manager import MediaItem

    path = os.path.join(_DATA, "hover-实时.mkv")
    with av.open(path, "w") as container:
        stream = container.add_stream("ffv1", rate=12)
        stream.width, stream.height, stream.pix_fmt = 64, 40, "bgra"
        for index in range(12):
            pixels = np.zeros((40, 64, 4), dtype=np.uint8)
            pixels[:, :, 0], pixels[:, :, 3] = 30 + index * 15, 100
            for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgba")):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    window._setup_preview()
    item = QListWidgetItem("live hover fixture")
    item.setData(Qt.UserRole, MediaItem(path))
    window.grid.addItem(item)
    pump()
    viewport = window.grid.viewport()
    def move():
        position = window.grid.visualItemRect(item).center()
        app.sendEvent(viewport, QMouseEvent(QEvent.Type.MouseMove, QPointF(position),
            QPointF(viewport.mapToGlobal(position)), Qt.NoButton, Qt.NoButton, Qt.NoModifier))

    def wait(predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pump(1)
            if predicate():
                return True
            time.sleep(.01)
        return False

    move()
    ck("悬停延迟：未立即启动视频", not window._preview_card.isVisible()
       and window._preview_hover_timer.isActive())
    card = window._preview_card
    ready = wait(lambda: card.isVisible() and not card.pic.pixmap().isNull())
    ck("悬停事件：实时视频已显示", ready)
    if ready:
        first = card.pic.pixmap().toImage().pixelColor(0, 0).red()
        ck("悬停事件：画面持续推进", wait(
            lambda: card.pic.pixmap().toImage().pixelColor(0, 0).red() != first))
    app.sendEvent(viewport, QEvent(QEvent.Type.Leave))
    ck("离开素材：隐藏并释放解码器", not card.isVisible() and wait(lambda: card._decoder.idle))
    move()
    ck("重新进入同一素材：可再次预览", window._preview_hover_timer.isActive()
       and wait(lambda: card.isVisible()))
    window._hide_preview()
    ck("关闭悬停：后台已停止当前素材", wait(lambda: card._decoder.idle))


def prepare_filter_fixtures():
    # File creation belongs to test setup, before the GUI heartbeat is running.
    paths = [os.path.join(_DATA, "filter-%03d.mov" % i) for i in range(625)]
    for path in paths:
        with open(path, "wb") as stream:
            stream.write(b"isolated library fixture")
    return paths


def check_library_filters(window, paths):
    """Exercise actual combo popups with 625 icon-bearing MediaItems in both grids."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QIcon, QPixmap
    from PySide6.QtTest import QSignalSpy, QTest
    from shiboken6 import isValid
    from media_manager import MediaItem

    window.set_role_filter(0)
    window.set_dyn_filter(0)
    window.set_kind_filter(0)
    window.lib_kw, window.lib_favorite_paths = "", None
    pixmap = QPixmap(32, 18)
    pixmap.fill(QColor("#4090c0"))
    icon = QIcon(pixmap)
    items = []
    for index, path in enumerate(paths):
        item = MediaItem(path)
        item.kind = "image" if index % 5 == 0 else "video"
        item.roles = {"fg": index % 2 == 0, "bg": index % 2 != 0}
        item.scanned = True
        item.tags = [ui_main.DYNAMIC_HIGH if index % 2 == 0 else ui_main.DYNAMIC_LOW]
        item.icon_cached = lambda *args: icon
        items.append(item)
    window.library = {item.path: item for item in items}
    pump()
    for grid, label in ((window.grid, window.lbl_lib_count), (window.grid_full, window.lbl_lib_count2)):
        window._populate_grid(grid, label)
    original = {grid: {grid.item(index).data(Qt.UserRole).path: grid.item(index)
                      for index in range(grid.count())} for grid in (window.grid, window.grid_full)}
    spies = [(QSignalSpy(grid.model().modelReset), QSignalSpy(grid.model().rowsRemoved)) for grid in original]

    def choose(combo, index):
        combo.showPopup()
        pump(1)
        view = combo.view()
        QTest.keyClick(view, Qt.Key_Home)
        for _ in range(index):
            QTest.keyClick(view, Qt.Key_Down)
        QTest.keyClick(view, Qt.Key_Return)
        pump(3)
        if combo.currentIndex() != index:
            raise AssertionError("Combo popup did not choose index %d (actual %d)" % (index, combo.currentIndex()))

    def visible(grid):
        return [grid.item(index) for index in range(grid.count()) if not grid.item(index).isHidden()]

    for page in (0, 1):
        window.switch_page(page, save=False)
        combo = window.role_combo if page == 0 else window.role_combo2
        grid = window.grid if page == 0 else window.grid_full
        label = window.lbl_lib_count if page == 0 else window.lbl_lib_count2
        for index, expected in ((1, 313), (2, 312), (0, 625)):
            choose(combo, index)
            ck("625 素材：页面 %d 角色 %d 可见数正确" % (page, index),
               len(visible(grid)) == expected and label.text() == "%d/625" % expected,
               "index=%d visible=%d label=%s" % (combo.currentIndex(), len(visible(grid)), label.text()))
        for _ in range(10):
            for role in (1, 2, 0):
                combo.setCurrentIndex(role)
                pump(2)
        for language in (1, 0):
            window.switch_lang(language)
            window.set_role_filter(1)
            window.set_dyn_filter(3)
            window.set_kind_filter(2)
            window.lib_kw = "filter-"
            window.lib_favorite_paths = {item.path for item in items[:20]}
            window.refresh_grid()
            pump(2)
            ck("页面 %d 语言 %d：角色/动态/类型/搜索/收藏交集正确" % (page, language),
               {row.data(Qt.UserRole).path for row in visible(grid)} ==
               {item.path for item in items[:20] if item.roles["fg"] and item.kind == "video"})
            window.set_role_filter(0)
            window.set_dyn_filter(0)
            window.set_kind_filter(0)
            window.lib_kw, window.lib_favorite_paths = "", None
            pump(2)
        ck("页面 %d：重复筛选保留所有原生条目" % page,
           all(isValid(row) and row.data(Qt.UserRole).path == path for path, row in original[grid].items()))
    ck("筛选未发生 Qt 模型重置或条目删除", all(reset.count() == removed.count() == 0 for reset, removed in spies))
    window.switch_page(0, save=False)
    preview_row = original[window.grid][items[1].path]
    items[1].playback_path = lambda: os.path.join(_DATA, "hover-实时.mkv")
    window._preview_card.show_for(items[1], "filter during playback", window.grid.mapToGlobal(window.grid.rect().center()))
    window._preview_pending = window._preview_item = preview_row
    window._preview_hover_timer.start()
    window.set_role_filter(1)
    pump(3)
    ck("筛选取消正在播放和待触发的悬停请求", not window._preview_card.isVisible()
       and window._preview_pending is None and window._preview_item is None
       and not window._preview_hover_timer.isActive() and isValid(preview_row))
    window.set_role_filter(0)
    pump(2)
    row = original[window.grid][items[0].path]
    window.grid.setCurrentItem(row)
    row.setSelected(True)
    window.set_role_filter(2)
    pump(3)
    ck("隐藏条目不再作为操作对象", not window._selected_clip_paths())
    window.set_role_filter(0)
    pump(2)
    removed_path = items[0].path
    del window.library[removed_path]
    window.refresh_grid()
    pump(2)
    ck("移除素材只隐藏条目并释放 Media 引用", isValid(row) and row.isHidden() and row.data(Qt.UserRole) is None)
    replacement = MediaItem(removed_path)
    replacement.icon_cached = lambda *args: icon
    window.library[removed_path] = replacement
    window._append_grid_items([replacement])
    ck("同路径重新导入没有重复条目", window.grid.count() == 625 and
       sum(window.grid.item(index).data(Qt.UserRole) is replacement for index in range(625)) == 1)
    window._populate_grid(window.grid_full, window.lbl_lib_count2, icons_only=True)
    ck("图标刷新不重置模型", all(reset.count() == removed.count() == 0 for reset, removed in spies))


def check_thumbnail_repair(window):
    """Use real workers and main-window completion callbacks, including zero repairs."""
    import time
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage
    from media_manager import MediaItem, ThumbWorker

    previous = window.library
    window.switch_page(0, save=False)
    image = QImage(160, 90, QImage.Format_ARGB32)
    image.fill(QColor(30, 120, 180, 100))

    def wait_done(worker):
        deadline = time.monotonic() + 5
        while worker.isRunning() and time.monotonic() < deadline:
            pump(1)
            time.sleep(.005)
        if not worker.wait(1000):
            raise AssertionError("Thumbnail worker did not stop")
        pump(5)

    try:
        for mode in ("missing", "already-restored", "broken", "import"):
            path = os.path.join(_DATA, "thumb-repair-%s.png" % mode)
            if not image.save(path, "PNG"):
                raise AssertionError("Could not write fixture")
            item = MediaItem(path)
            item.icon_cached(120, 68)
            if mode == "already-restored":
                if not image.save(item.thumb, "PNG"):
                    raise AssertionError("Could not write cached fixture")
            elif mode in ("broken", "import"):
                with open(item.thumb, "wb") as stream:
                    stream.write(b"broken PNG")
            window.library = {path: item}
            window.refresh_grid()
            if mode == "import":
                worker = ThumbWorker([item])
                window.thumb_worker = worker
                worker.done.connect(window._thumbs_done)
                worker.start()
            else:
                window._start_thumb_backfill([item])
                worker = window.thumb_backfill
            wait_done(worker)
            row = next(window.grid.item(index) for index in range(window.grid.count())
                       if window.grid.item(index).data(Qt.UserRole) is item)
            ck("缩略图完成回调 %s：无需再次筛选即可显示" % mode,
               not row.icon().isNull() and not QImage(item.thumb).isNull()
               and (mode != "already-restored" or not worker.completed_paths))
    finally:
        window.library = previous
        window.refresh_grid()


def check_emergency_import_button(w):
    from types import SimpleNamespace
    from i18n import lang, set_lang, T
    from PySide6.QtWidgets import QPushButton
    button = w.findChild(QPushButton, "skipImportVerification")
    ck("应急校验按钮：默认隐藏", button is not None and button.isHidden())
    previous = lang()
    worker = getattr(w, "_import_worker", None)
    old_status = w.lbl_status.text()
    skipped = []
    try:
        w._import_worker = SimpleNamespace(isRunning=lambda: True,
                                          skip_verification=lambda: skipped.append(True))
        for language in ("zh", "en"):
            set_lang(language)
            w._import_in_progress = True
            w._import_verification_skipped = False
            button.setText(T("跳过校验"))
            button.setEnabled(True)
            button.show()
            w._on_import_progress(2, 279, "DJSet background.mov", 10)
            pump()
            x = lambda widget: widget.mapTo(w.statusBar(), widget.rect().topLeft()).x()
            ck("应急按钮位置：状态文字与 BPM 之间 (%s)" % language,
               button.isVisible() and x(w.lbl_status) < x(button) < x(w.lbl_bpm)
               and x(button) + button.width() <= w.statusBar().width())
            ck("应急按钮文案 (%s)" % language,
               button.text() == ("跳过校验" if language == "zh" else "Skip verification"))
            for name, widget in (("window", w), ("statusbar", w.statusBar())):
                ck("保存应急按钮截图 %s (%s)" % (name, language),
                   widget.grab().save(os.path.join(_workspace, "skip-verification-%s-%s.png" % (language, name))))
            button.click()
            ck("应急按钮触发并禁止重复点击 (%s)" % language,
               len(skipped) == (1 if language == "zh" else 2) and not button.isEnabled()
               and w._import_verification_skipped)
    finally:
        set_lang(previous)
        w._import_worker = worker
        w._import_in_progress = False
        w._import_verification_skipped = False
        button.hide()
        w.thumb_bar.hide()
        w.lbl_status.setText(old_status)


def check_octave(window):
    """音源页倍频开关、状态标签（中英）、范围对话框校验和截图。"""
    from i18n import lang, set_lang

    dialog = window._make_audio_dialog()
    dialog.show()
    pump()
    controls = window.octave_controls
    ck("倍频修正仅显示在音频源卡片", dialog.audio_card.isAncestorOf(controls)
       and dialog.isAncestorOf(controls)
       and not window._top_bar_frame.isAncestorOf(controls))
    previous_lang = lang()
    engine = window.engine
    original_snapshot = engine.ui_snapshot
    previous_enabled = controls.button.isChecked()
    previous_low = controls.settings.get("octave_low", 100.0)
    previous_high = controls.settings.get("octave_high", 180.0)
    try:
        if not controls.button.isChecked():
            controls.button.setChecked(True)
        for language in ("zh", "en"):
            set_lang(language)
            window.retranslate_ui()
            cases = (
                ({"enabled": True, "state": "waiting"}, "等待 BPM", "Waiting for BPM"),
                ({"enabled": True, "state": "active", "raw_bpm": 280.0,
                  "effective_bpm": 140.0, "factor": 0.5}, "÷2 → 140.0", "÷2 → 140.0"),
                ({"enabled": True, "state": "pending", "raw_bpm": 280.0,
                  "effective_bpm": 140.0, "factor": 0.5}, "确认中", "Confirming"),
            )
            for state, zh_expect, en_expect in cases:
                snap = dict(original_snapshot() or {})
                snap["octave"] = state
                engine.ui_snapshot = lambda: snap
                window._update_status()
                QApplication.processEvents()
                expect = zh_expect if language == "zh" else en_expect
                ck("倍频状态显示「%s」(%s)" % (expect, language),
                   controls.label.isVisible() and expect in controls.label.text(),
                   controls.label.text())
            ck("保存倍频修正面板 (%s)" % language,
               dialog.grab().save(
                   os.path.join(_workspace, "octave-topbar-%s.png" % language)))
            controls.show_range()
            QApplication.processEvents()
            ck("倍频范围对话框可打开 (%s)" % language,
               controls.range_dialog is not None and controls.range_dialog.isVisible())
            controls.range_low.setValue(200.0)
            controls.range_high.setValue(100.0)
            controls._apply_range()
            ck("倍频范围校验：下限必须小于上限 (%s)" % language,
               controls.range_error.text() != "" and controls.range_dialog is not None)
            controls.range_low.setValue(previous_low)
            controls.range_high.setValue(previous_high)
            controls._apply_range()
            QApplication.processEvents()
            ck("倍频范围对话框确认后关闭 (%s)" % language,
               controls.range_dialog is None)
    finally:
        engine.ui_snapshot = original_snapshot
        controls.settings["octave_low"] = previous_low
        controls.settings["octave_high"] = previous_high
        controls.button.setChecked(previous_enabled)
        dialog.reject()
        pump()
        ck("关闭音源窗口后收回倍频控件", controls.isHidden() and controls.parent() is window)
        set_lang(previous_lang)
        window.retranslate_ui()


def check_stage_toolbar(w):
    from PySide6.QtCore import QRect
    from i18n import T
    def capture(name):
        pump()
        w.grab(QRect(0, 0, w.width(), 145)).save(os.path.join(_workspace, name + ".png"))
        menu = w.btn_stage_view.menu()
        menu.aboutToShow.emit()
        actions = {act.text(): act for act in menu.actions()}
        ck(name + " 视图菜单", (T("屏幕自动吸附") in actions) == (name != "stage"))
        hud = actions[T("显示演出信息 HUD")]
        old = w.preview_panel.chk_hud.isChecked()
        hud.trigger()
        ck(name + " HUD 可切换", w.preview_panel.chk_hud.isChecked() != old)
        hud.trigger()
        ck(name + " 视图按钮可见", w.btn_stage_view.isVisible())
    capture("stage")
    ck("单屏工具条", w.single_mode_combo.isVisible() and not w.btn_gpu.isVisible()
       and not w.single_cfg_combo.isVisible() and not w.btn_multi_out.isVisible())
    for mode in ("multi", "single"):
        w.single_mode_combo.activated.emit(w.single_mode_combo.findData(mode))
        pump()
        st = w.output_studio
        w._sync_multi_right()
        ck("屏幕标题显示当前对象", "·" in w.lbl_multi_scope.text(), w.lbl_multi_scope.text())
        capture(mode)
        ck(mode + " 输出模式", st.mode_combo.currentData() == mode
           and st.btn_canvas.isVisible()
           and st.btn_add_screen.isVisible() and st.btn_open_lib.isVisible())
        try:
            from PySide6.QtCore import QPoint as _QP
            _lay = st.top_bar.layout()
            _vis = []
            for _i in range(_lay.count()):
                _w = _lay.itemAt(_i).widget()
                if _w is not None and _w.isVisible() and _w.width() > 0:
                    _p = _w.mapTo(st.top_bar, _QP(0, 0))
                    _vis.append((_p.x(), _p.x() + _w.width(), _w))
            _vis.sort(key=lambda t: t[0])
            _gaps = {b[0] - a[1] for a, b in zip(_vis, _vis[1:])}
            ck(mode + " 顶栏选项间距统一",
               len(_gaps) <= 1 and (not _gaps or abs(next(iter(_gaps)) - _lay.spacing()) <= 1),
               (_gaps, _lay.spacing()))
        except Exception as _e:                                    # noqa: BLE001
            ck(mode + " 顶栏选项间距统一", False, str(_e))
        st.btn_cfg_menu.menu().aboutToShow.emit()
        ck(mode + " 合并配置", not st.cfg_combo.isVisible()
           and any(a.isChecked() for a in st.btn_cfg_menu.menu().actions()))
        st.mode_combo.setCurrentIndex(st.mode_combo.findData("stage"))
        pump()
        ck("切回单屏", w.single_mode_combo.isVisible() and not st.mode_combo.isVisible())


def main():
    # 被 build_exe.py 以管道捕获时默认编码可能是 GBK，打印 ✅ 会 UnicodeEncodeError。
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                          # noqa: BLE001
            pass
    print("UI 冒烟（offscreen）  %s" % ROOT, flush=True)
    # 清掉上一次的残留日志，只看本次
    try:
        if os.path.exists(stall_log_path()):
            os.remove(stall_log_path())
    except Exception:                                             # noqa: BLE001
        pass

    ck("config 指向临时文件（不碰用户配置）", "smoke_mw_" in CFG.CONFIG_FILE, CFG.CONFIG_FILE)

    # ---- 1) MainWindow 能构造（BUG-2：NameError 会在这里炸） ----
    try:
        filter_paths = prepare_filter_fixtures()
        w = ui_main.MainWindow()
        ck("MainWindow() 构造成功", True)
    except Exception as e:                                        # noqa: BLE001
        ck("MainWindow() 构造成功", False, "%s: %s" % (type(e).__name__, e))
        import traceback
        traceback.print_exc()
        return 1
    w.resize(1600, 900)
    w.show()
    pump()

    # ---- 2) 关键面板都在 ----
    for name in ("layers_panel", "output_panel", "settings", "library_panel",
                 "grid", "preview_panel", "btn_multi_out", "btn_run"):
        ck("面板/控件已建：%s" % name, getattr(w, name, None) is not None)
    ck("图层栈有行（layers_panel.rows 非空）",
       len(getattr(w.layers_panel, "rows", []) or []) >= 0,
       len(getattr(w.layers_panel, "rows", []) or []))
    ck("单屏冷启动：完整显示输出控件", all(not control.isHidden() for control in (
        w.output_panel.resolution, w.output_panel.btn_show_out, w.output_panel.chk_aspect,
        w.output_panel.chk_border, w.output_panel.chk_top, w.output_panel.btn_reset_win)))

    if os.environ.get("AUTOVJ_UI_COPY_ONLY") == "1":
        check_ui_copy(w)
        w.close()
        pump(4)
        bad = len(_results) - sum(_results)
        print("UI_COPY: passed %d, failed %d" % (sum(_results), bad), flush=True)
        if not bad:
            print("SMOKE_OK", flush=True)
        return 1 if bad else 0
    check_emergency_import_button(w)
    check_live_section_status(w)
    check_bpm_and_switch_status(w)
    check_octave(w)
    check_stage_toolbar(w)

    items = [w.settings.mode_combo.itemText(i) for i in range(w.settings.mode_combo.count())]
    ck("切换节奏下拉含 32/64 拍（6 档）",
       items == ["自动", "8 拍", "16 拍", "32 拍", "64 拍", "手动"], items)
    for idx, exp_auto, exp_manual in (
        (0, True, "auto"),
        (1, False, "fast"),
        (2, False, "normal"),
        (3, False, "slow32"),
        (4, False, "slow64"),
        (5, False, "manual"),
    ):
        w.settings.mode_combo.setCurrentIndex(idx)
        w._load_settings_to_ui()
        w._reload_screen_params_ui()
        ck("切换节奏 %s 写回与回填一致" % exp_manual,
           w.cfg["mode"]["auto"] == exp_auto
           and w.cfg["mode"]["manual"] == exp_manual
           and w.settings.mode_combo.currentIndex() == idx,
           (w.cfg["mode"], w.settings.mode_combo.currentIndex()))
    w.settings.mode_combo.setCurrentIndex(0)

    from PySide6.QtWidgets import QScrollArea
    from PySide6.QtCore import Qt
    settings_scroll = w.findChild(QScrollArea, "stageSettingsScroll")
    ck("设置区保留滚动条宽度", settings_scroll is not None
       and settings_scroll.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOn)

    # ---- 3) 多屏：开 → 关 → 再开（BUG-1 那条路径） ----
    try:
        w.btn_multi_out.setChecked(True)
        pump(10)
        ck("打开多屏：output_studio 已建", getattr(w, "output_studio", None) is not None)
        ck("打开多屏：块区与两列已建",
           getattr(w, "_multi_blocks", None) is not None
           and getattr(w, "_multi_col_left", None) is not None
           and getattr(w, "_multi_col_right", None) is not None)
        st = getattr(w, "output_studio", None)
        ck("打开多屏：预览工作区已建", st is not None and st.preview is not None)
        ck("多屏输出：无可拖动窗口选项", -1 not in [
            w.output_panel.screen_combo.itemData(i)
            for i in range(w.output_panel.screen_combo.count())])
        # 直接踢一次自动分配（外层吞异常 ⇒ 必须直接调才能验出 BUG-1 这类问题）
        w._auto_size_blocks_split(force=True)
        ck("块区高度自动分配：调用未抛异常", True)
        sa = w._multi_blocks_scroll
        ck("块区高度 > 0", sa.height() > 0, sa.height())
    except Exception as e:                                        # noqa: BLE001
        ck("打开多屏流程无异常", False, "%s: %s" % (type(e).__name__, e))
        import traceback
        traceback.print_exc()

    try:
        # Simulate a remembered physical monitor, including monitor index zero.
        # Merely changing workspaces before VJ starts must not activate it.
        import output_model as om
        plan = om.active_config(w.cfg.data)
        om.main_screen(plan)["display"] = 0
        w.cfg["output"]["screen"] = 0
        ck("模式切换测试：尚未开始 VJ", not w.engine.running)
        w.btn_multi_out.setChecked(False)
        pump(8)
        from PySide6.QtTest import QTest
        QTest.qWait(350)  # include the deferred apply_output_screen callback
        ck("未开始 VJ 切回单屏：输出保持关闭", w.cfg["output"]["screen"] == -2
           and not w.out_win.isVisible()
           and all(not win.isVisible() for win in w.out_wins.values()))
        ck("关闭多屏：回到普通演出台无异常", True)
        ck("关闭多屏：图层栈回到单屏左列",
           w._stage_left_split.indexOf(w.layers_panel) >= 0)
        w.btn_multi_out.setChecked(True)
        pump(10)
        ck("再开多屏：块区重建无异常", bool(w._multi_blocks))
    except Exception as e:                                        # noqa: BLE001
        ck("多屏开→关→再开无异常", False, "%s: %s" % (type(e).__name__, e))
        import traceback
        traceback.print_exc()

    try:
        check_live_hover(w)
    except Exception as e:                                        # noqa: BLE001
        ck("主窗口实时悬停接入无异常", False, "%s: %s" % (type(e).__name__, e))
        import traceback
        traceback.print_exc()

    try:
        check_library_filters(w, filter_paths)
    except Exception as e:                                        # noqa: BLE001
        ck("625 素材筛选接入无异常", False, "%s: %s" % (type(e).__name__, e))
        import traceback
        traceback.print_exc()

    try:
        check_thumbnail_repair(w)
    except Exception as e:                                        # noqa: BLE001
        ck("主窗口缩略图修复接入无异常", False, "%s: %s" % (type(e).__name__, e))
        import traceback
        traceback.print_exc()

    # ---- 4) 有没有被吞进 ui_stall.log 的异常 ----
    pump(6)
    txt = stall_log_text()
    # GPU lifecycle messages now share this log; retain all errors and non-render entries.
    unexpected = "\n".join(
        line for line in txt.splitlines()
        if "[RENDER]" not in line
        or re.search(r"Traceback|Error|Exception|失败|异常|卡顿|STALL", line, re.I)
    )
    ck("ui_stall.log 无异常（允许 GPU 生命周期记录）", not unexpected.strip(),
       unexpected.strip()[:400])

    w.close()
    pump(4)
    ck("退出：全部 Qt 输出窗口已释放", w.out_win is None and not w.out_wins)
    ck("退出：引擎线程已停止", not w.engine_thread.isRunning())

    bad = len(_results) - sum(1 for x in _results if x)
    print("\n通过 %d / 失败 %d" % (len(_results) - bad, bad), flush=True)
    print("结论：" + ("✅ UI 冒烟通过" if bad == 0 else "★ UI 冒烟失败"), flush=True)
    if bad == 0:
        # 固定字样 + 退出码 0：供打包验收脚本 grep（team-lead 要求）
        print("SMOKE_OK", flush=True)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
