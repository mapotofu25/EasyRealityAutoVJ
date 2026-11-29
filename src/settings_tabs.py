"""Settings tabs use the visible page's height instead of the tallest hidden page."""
from PySide6.QtCore import QEvent, QSize
from PySide6.QtWidgets import QStyle, QStyleOptionTabWidgetFrame, QTabWidget, QSizePolicy


class SettingsTabs(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.currentChanged.connect(self._page_changed)

    def tabInserted(self, index):
        super().tabInserted(index)
        self.widget(index).installEventFilter(self)
        self._page_changed(self.currentIndex())

    def _page_changed(self, index):
        # QStackedLayout also measures hidden pages when computing its minimum size.
        for number in range(self.count()):
            policy = QSizePolicy.Preferred if number == index else QSizePolicy.Ignored
            self.widget(number).setSizePolicy(policy, policy)
        self.updateGeometry()

    def _frame_size(self, content):
        option = QStyleOptionTabWidgetFrame()
        self.initStyleOption(option)
        return self.style().sizeFromContents(QStyle.CT_TabWidget, option, content, self)

    def _page_size(self, minimum=False):
        page = self.currentWidget()
        if page is None:
            return QSize(0, 0)
        content = page.minimumSizeHint() if minimum else page.sizeHint()
        bar = self.tabBar().minimumSizeHint() if minimum else self.tabBar().sizeHint()
        return self._frame_size(QSize(max(content.width(), bar.width()), content.height() + bar.height()))

    def sizeHint(self):
        return self._page_size()

    def minimumSizeHint(self):
        return self._page_size(minimum=True)

    def hasHeightForWidth(self):
        page = self.currentWidget()
        return bool(page is not None and page.hasHeightForWidth())

    def heightForWidth(self, width):
        page = self.currentWidget()
        if page is None:
            return self.sizeHint().height()
        inner_width = max(0, width - self._frame_size(QSize(0, 0)).width())
        height = page.heightForWidth(inner_width) if page.hasHeightForWidth() else page.sizeHint().height()
        return self._frame_size(QSize(inner_width, height + self.tabBar().sizeHint().height())).height()

    def eventFilter(self, watched, event):
        if watched is self.currentWidget() and event.type() == QEvent.LayoutRequest:
            self.updateGeometry()  # Includes the color page's nested advanced-settings toggle.
        return super().eventFilter(watched, event)
