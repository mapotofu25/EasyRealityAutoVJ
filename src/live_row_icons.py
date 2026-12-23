"""Live pool rows read existing thumbnails off the event loop. No video decode."""
from PySide6.QtCore import QCoreApplication, QModelIndex, QObject, QPersistentModelIndex, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap


class LiveRowIcons(QObject):
    ready = Signal(object, QImage)

    def __init__(self, parent):
        super().__init__(parent)
        # Share a bounded queue across the main, independent and preview panels.
        app = QCoreApplication.instance()
        if not hasattr(app, "_row_icon_pool"):
            app._row_icon_pool = QThreadPool(app)
            app._row_icon_pool.setMaxThreadCount(2)
        self.pool = app._row_icon_pool
        self.pending = {}
        self.ready.connect(self._apply, Qt.QueuedConnection)

    def bind(self, grid, item, clip, w, h):
        key = ("cached", w, h)
        icon = clip._icons.get(key)
        if icon is not None and not icon.isNull():
            item.setIcon(icon)
            return
        item.setText(clip.name)
        request = (clip.path, clip.mtime, w, h)
        index = QPersistentModelIndex(grid.indexFromItem(item))
        if request in self.pending:
            self.pending[request].append(index)
            return
        self.pending[request] = [index]
        paths = tuple(dict.fromkeys((clip.thumb, clip._thumb_path(".png"), clip._thumb_path(".jpg"))))

        def read():
            image = QImage()
            try:
                for path in paths:
                    if path:
                        image = QImage(path)
                        if not image.isNull():
                            image = image.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                            break
            finally:
                try:
                    self.ready.emit(request, image)
                except RuntimeError:
                    pass  # panel already closed
        self.pool.start(read, -1)

    @Slot(object, QImage)
    def _apply(self, request, image):
        indexes = self.pending.pop(request, ())
        if image.isNull():
            if any(index.isValid() for index in indexes):
                panel = self.parent()
                panel.main._live_missing_thumbs = True
                if not panel.main.engine.running:
                    panel.rebuild()
            return
        path, mtime, w, h = request
        icon = None
        for index in indexes:
            if not index.isValid():  # another pool replaced this row while reading
                continue
            clip = index.data(Qt.UserRole)
            if getattr(clip, "path", None) != path or clip.mtime != mtime:
                continue
            if icon is None:
                if image.hasAlphaChannel():
                    from media_manager import checkerboard
                    pm = checkerboard(image.width(), image.height())
                    painter = QPainter(pm)
                    painter.drawImage(0, 0, image)
                    painter.end()
                else:
                    pm = QPixmap.fromImage(image)
                icon = QIcon(pm)
            if len(clip._icons) < clip._CACHE_MAX:
                clip._icons[("cached", w, h)] = icon
            model = index.model()
            model.setData(QModelIndex(index), icon, Qt.DecorationRole)
            model.setData(QModelIndex(index), "", Qt.DisplayRole)
