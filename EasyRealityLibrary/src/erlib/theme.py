"""Shared native Qt styling for the library and its editors."""
def apply_theme(app):
    from PySide6.QtGui import QPalette, QColor, QFont, QFontDatabase
    from PySide6.QtCore import QLibraryInfo, QTranslator
    app.erlib_translator = QTranslator(app)
    if app.erlib_translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(app.erlib_translator)
    app.setStyle("Fusion")
    palette = app.palette()
    for role, hex_color in {
        "Window": "#f3f6fa", "WindowText": "#192b40", "Base": "#ffffff",
        "AlternateBase": "#f6f9fc", "Button": "#ffffff", "ButtonText": "#192b40",
        "Text": "#192b40", "Highlight": "#14615e", "HighlightedText": "#ffffff",
        "PlaceholderText": "#5c7084"
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(hex_color))
    app.setPalette(palette)
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "SimSun"):
        if name in QFontDatabase.families():
            app.setFont(QFont(name, 10))
            break
    app.setStyleSheet("""
    QLabel#heading {font-size:19px; font-weight:600; color:#103a45}
    QLabel#empty {border:2px dashed #b0c8cd; background:white; color:#35626b; font-size:16px; border-radius:10px}
    QPushButton,QLineEdit,QComboBox,QDoubleSpinBox {padding:5px 10px; min-height:20px;
        border:1px solid #c5d1df; border-radius:6px; background:white; color:#182f43}
    QPushButton:hover {border-color:#3e847d; background:#eaf6f3}
    QPushButton:checked, QPushButton:pressed {background:#d4eee8}
    QPushButton#danger {color:#a63739}
    QPushButton#primary {background:#08645e; border-color:#08645e; color:white; font-weight:600}
    QPushButton#primary:hover {background:#074f4b}
    QPushButton:disabled,QPushButton#primary:disabled,QPushButton#danger:disabled {color:#627385; background:#e8edf2; border-color:#dae1e8}
    QPushButton:focus,QLineEdit:focus,QDoubleSpinBox:focus,QComboBox:focus {border:1px solid #168478}
    QTableWidget {background:white; alternate-background-color:#f6f9fc; border:1px solid #d6dfe8;
        border-radius:7px; selection-background-color:#d2ebe6; selection-color:#123734}
    QTableWidget::item {padding:3px}
    QHeaderView::section {background:#e6edf3; color:#40566b; font-weight:600; padding:5px; border:none; border-right:1px solid #d6dfe8}
    QProgressBar {background:#e0e8ef; text-align:center; border:0; border-radius:5px; min-height:18px}
    QProgressBar::chunk {background:#81c9bd; border-radius:5px}
    QMenu {background:white; border:1px solid #c5d1df; padding:4px}
    QMenu::item {padding:7px 20px}
    QMenu::item:selected {background:#08645e; color:white}
    """)


def fit_screen(window, width, height):
    # Qt 6 gives logical pixels, including Windows fractional scaling.
    from PySide6.QtCore import QObject, QEvent, QTimer
    from PySide6.QtGui import QGuiApplication, QCursor

    class Monitor(QObject):
        def __init__(self):
            super().__init__(window)
            self.screen = None
            self.handle = None
            self.pending = QTimer(self)
            self.pending.setSingleShot(True)
            self.pending.timeout.connect(self.fit)
            window.installEventFilter(self)
            parent = window.parentWidget()
            screen = parent.screen() if parent else QGuiApplication.screenAt(QCursor.pos())
            self.bind(screen or window.screen())
            rect = self.area()
            window.resize(min(width, rect.width()), min(height, rect.height()))
            if not parent:
                window.move(rect.center() - window.rect().center())

        def bind(self, screen):
            if screen is None or screen == self.screen:
                return
            if self.screen:
                try:
                    self.screen.availableGeometryChanged.disconnect(self.schedule)
                    self.screen.logicalDotsPerInchChanged.disconnect(self.schedule)
                except RuntimeError:
                    pass
            self.screen = screen
            screen.availableGeometryChanged.connect(self.schedule)
            screen.logicalDotsPerInchChanged.connect(self.schedule)
            self.schedule()

        def schedule(self, *_):
            self.pending.start(60)

        def area(self):
            return self.screen.availableGeometry().adjusted(10, 10, -10, -10)

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show:
                handle = window.windowHandle()
                if handle and self.handle != handle:
                    self.handle = handle
                    handle.screenChanged.connect(self.bind)
                    self.bind(handle.screen())
                self.schedule()
            elif event.type() == QEvent.DevicePixelRatioChange:
                self.schedule()
            return False

        def fit(self):
            if not window.isVisible() or window.isMaximized() or window.isMinimized() or window.isFullScreen():
                return
            area = self.area()
            frame = window.frameGeometry()
            window.resize(min(window.width(), area.width()-frame.width()+window.width()),
                          min(window.height(), area.height()-frame.height()+window.height()))
            frame = window.frameGeometry()
            x = max(area.left(), min(frame.left(), area.right()-frame.width()+1))
            y = max(area.top(), min(frame.top(), area.bottom()-frame.height()+1))
            if (x, y) != (frame.left(), frame.top()):
                window.move(x, y)

    window._screen_monitor = Monitor()
