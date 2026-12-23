"""按 Qt 的逻辑像素布局。显示器 DPI 已由 Qt 处理，避免二次缩放。"""
from PySide6.QtCore import QRect, QSize, QTimer, Qt
from PySide6.QtWidgets import QApplication


def initial_size(area):
    # 标题栏、窗口边框及桌面边距。availableGeometry 已排除任务栏。
    width = min(1760, max(1240, round(area.width() * .86)))
    height = min(1100, max(800, round(area.height() * .9)))
    return QSize(min(width, max(1, area.width()-24)),
                 min(height, max(1, area.height()-54)))


def bounded_frame(frame, area):
    size = frame.size().boundedTo(area.size())
    x = max(area.left(), min(frame.x(), area.right() - size.width() + 1))
    y = max(area.top(), min(frame.y(), area.bottom() - size.height() + 1))
    return QRect(x, y, size.width(), size.height())


class DisplayMixin:
    def _init_display(self):
        self._display = None
        self._compact = None
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._fit_available)
        area = self.screen().availableGeometry()
        if QApplication.platformName() == "offscreen":
            # 无头平台的默认虚拟屏没有用户的显示器信息。
            area = QRect(0, 0, 1440, 880)
        size = initial_size(area)
        self._adapt_controls(size)
        self.resize(size)

    def showEvent(self, event):
        super().showEvent(event)
        handle = self.windowHandle()
        if handle and self._display is None and QApplication.platformName() != "offscreen":
            handle.screenChanged.connect(self._watch_screen)
            self._watch_screen(handle.screen())

    def _watch_screen(self, screen):
        if self._display is not None:
            try:
                self._display.availableGeometryChanged.disconnect(self._schedule_fit)
                self._display.logicalDotsPerInchChanged.disconnect(self._schedule_fit)
                self._display.geometryChanged.disconnect(self._schedule_fit)
            except (RuntimeError, TypeError):
                pass
        self._display = screen
        if screen:
            screen.availableGeometryChanged.connect(self._schedule_fit)
            screen.logicalDotsPerInchChanged.connect(self._schedule_fit)
            screen.geometryChanged.connect(self._schedule_fit)
            self._schedule_fit()

    def _schedule_fit(self, *_):
        self._resize_timer.start(100)

    def _fit_available(self):
        if not self.isVisible() or self.isMaximized() or self.isFullScreen() or self.isMinimized():
            return
        area = self.screen().availableGeometry()
        if not area.isValid():
            return
        frame = self.frameGeometry()
        target = bounded_frame(frame, area)
        if target.size() != frame.size():
            size = target.size() - (frame.size() - self.size())
            self._adapt_controls(size)
            self.resize(size)
        if target.topLeft() != frame.topLeft():
            self.move(target.topLeft())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact"):
            self._adapt_controls(event.size())

    def _toggle_inspector(self, checked):
        if self._compact and self._compact[0]:
            self.props_stack.setVisible(checked)
            self.preview_area.setVisible(not checked)
            self.inspector.setText("返回预览" if checked else "片段属性")
            if checked:
                self.props_stack.expand_all()

    def _adapt_controls(self, size):
        narrow = size.width() < 1120
        short = size.height() < 670
        tiny = size.width() < 900
        mode = (narrow, short, tiny)
        if self._compact == mode:
            return
        maintain = narrow and self.inspector.isChecked()
        self._compact = mode
        self.inspector.setVisible(narrow)
        self.inspector.setChecked(maintain)
        self.inspector.setText("返回预览" if maintain else "片段属性")
        self.preview_area.setVisible(not maintain)
        self.props_stack.setVisible(not narrow or maintain)
        self.btn_pair.setVisible(not tiny)
        self.btn_sec_expand.hide()
        self.btn_sec_collapse.hide()
        self.cb_sheet.setMinimumWidth(115 if tiny else 175 if narrow else 288)
        self.cb_sheet.setMaximumWidth(155 if tiny else 230 if narrow else 360)
        self.btn_export.setText("导出…" if tiny else "导出当前码表")
        self.timeline_help.setVisible(not narrow)
        self.lbl_state.setVisible(not short)
        self.txt.hide()
        self.media_panel.btn_dir.setVisible(not short)
        self.preview.setMinimumHeight(94 if short else 165)
        self.timeline.setMinimumHeight(82 if short else 132)
        self.lbl_pos.setMinimumWidth(76 if narrow else 100)
        self.lbl_total.setVisible(not tiny)
        self.tabs.setMinimumWidth(234 if tiny else 255)
        self.tabs.setMaximumWidth(315 if narrow else 16777215)
        self.guide_tip.setVisible(not short)
        self.media_panel.lbl_stat.setVisible(not short)
        self.centralWidget().layout().setContentsMargins(*([5 if short else 9]*4))
        # 先刷新嵌套布局，避免跨屏缩小时沿用上一档的最小高度。
        self.preview_area.layout().activate()
        self.timeline.parentWidget().layout().activate()
        for splitter in (self.toprow, self.vsplit, self.hsplit):
            splitter.refresh()
        self.centralWidget().layout().invalidate()
        self.centralWidget().layout().activate()
        # QMainWindow 还有外层布局，跨屏缩小时必须先释放之前的最小尺寸。
        self.layout().invalidate()
        self.layout().activate()
