"""Update library rows without destroying QListWidgetItems during filtering."""
from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QListWidgetItem, QStyledItemDelegate, QStyleOptionViewItem


PATH_ROLE = int(Qt.UserRole) + 1


class LibraryItemDelegate(QStyledItemDelegate):
    """Keep captions below a fixed thumbnail slot, including empty icons."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        # Qt otherwise removes the decoration area for missing or still-pending thumbnails.
        option.features |= QStyleOptionViewItem.HasDecoration
        option.decorationSize = self.parent().iconSize()


class ThumbnailUpdates(QObject):
    """Coalesce lightweight worker notifications; touch QIcons only on the GUI thread."""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.paths = set()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.flush)

    @Slot(str)
    def add(self, path):
        if getattr(self.window, "_closing", False):
            return
        self.paths.add(path)
        if not self.timer.isActive():
            self.timer.start()

    @Slot()
    def flush(self):
        paths, self.paths = self.paths, set()
        if not paths or getattr(self.window, "_closing", False):
            return
        for path in paths:
            item = self.window.library.get(path)
            if item is not None:
                item.drop_icon_cache()
        self.window.refresh_grid(icons_only=True, updated_paths=paths)


def connect_thumbnail_updates(worker, window):
    updates = getattr(window, "_thumbnail_updates", None)
    if updates is None:
        updates = window._thumbnail_updates = ThumbnailUpdates(window)
    worker.ready.connect(updates.add)


def synchronize(grid, media, visible, update, *, updated_paths=None):
    """Keep live paths stable; reuse retired rows so repeated imports stay bounded."""
    media = {item.path: item for item in media}
    existing, retired = {}, []
    for index in range(grid.count()):
        row = grid.item(index)
        item = row.data(Qt.UserRole)
        path = getattr(item, "path", None) or row.data(PATH_ROLE)
        if path in media and path not in existing:
            existing[path] = row
        else:
            row.setSelected(False)
            row.setHidden(True)
            row.setData(Qt.UserRole, None)
            row.setData(PATH_ROLE, None)
            row.setIcon(QIcon())
            retired.append(row)
    count = 0
    for path, item in media.items():
        row = existing.get(path)
        changed = row is None or row.data(Qt.UserRole) is not item
        if row is None:
            row = retired.pop() if retired else QListWidgetItem(grid)
        if changed:
            row.setData(Qt.UserRole, item)
            row.setData(PATH_ROLE, path)
        if changed or updated_paths is None or path in updated_paths:
            update(row, item)
        show = bool(visible(item))
        if not show:
            row.setSelected(False)
        row.setHidden(not show)
        count += show
    return count
