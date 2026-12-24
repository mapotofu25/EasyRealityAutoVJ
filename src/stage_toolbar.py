"""Compact controls that reuse the existing stage actions and state."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QPushButton
from i18n import T


def config_title(button, combo):
    name = combo.currentText() or T("配置")
    short = button.fontMetrics().elidedText(name, Qt.ElideRight, 150)
    button.setText(short.replace("&", "&&") + "  ▾")
    button.setToolTip(name + "\n" + T("切换或管理配置"))


def config_picker(button, combo, window):
    """Keep the combo as the single source of selection and persistence."""
    combo.hide()
    button.setProperty("_i18nDynamic", True)
    menu = button.menu()
    first = menu.actions()[0]
    separator = menu.insertSeparator(first)
    options = []

    def rebuild():
        for action in options:
            menu.removeAction(action)
            action.deleteLater()
        options.clear()
        for i in range(combo.count()):
            key = combo.itemData(i)
            action = menu.addAction(combo.itemText(i).replace("&", "&&"))
            menu.insertAction(separator, action)
            action.setCheckable(True)
            action.setChecked(i == combo.currentIndex())
            action.setEnabled(combo.isEnabled() and not window.engine.running)
            action.triggered.connect(lambda checked=False, k=key: choose(k))
            options.append(action)

    def choose(key):
        idx = combo.findData(key)
        if idx >= 0 and not window.engine.running:
            combo.setCurrentIndex(idx)
            config_title(button, combo)

    menu.aboutToShow.connect(rebuild)
    combo.currentTextChanged.connect(lambda _: config_title(button, combo))
    config_title(button, combo)


def view_button(window, parent):
    button = QPushButton("视图", parent)
    menu = QMenu(button)
    button.setMenu(menu)

    def toggle(label, control):
        act = menu.addAction(T(label))
        act.setCheckable(True)
        act.setChecked(control.isChecked())
        act.setEnabled(control.isEnabled())
        act.triggered.connect(lambda checked: control.setChecked(checked))

    def rebuild():
        menu.clear()
        preview = window.preview_panel
        toggle("显示画面预览", preview.chk_preview)
        toggle("显示演出信息 HUD", preview.chk_hud)
        studio = getattr(window, "output_studio", None)
        if studio is not None and window.cfg["output"].get("multi_enabled"):
            menu.addSeparator()
            toggle("屏幕自动吸附", studio.chk_snap)
            menu.addAction(T("适应窗口"), studio.btn_fit.click)
        menu.addSeparator()
        menu.addAction(T("预览画面设置"), preview.btn_pic.click)

    menu.aboutToShow.connect(rebuild)
    return button


def enter_multi(window, selector, index):
    mode = selector.itemData(index)
    selector.setCurrentIndex(0)
    if mode not in ("multi", "single") or window.engine.running:
        return
    import output_model
    output_model.ensure_output_configs(window.cfg.data)
    cfg = output_model.active_config(window.cfg.data)
    if cfg:
        cfg["mode"] = mode
        window.toggle_multi_output(True)


def screen_title(label, screen, detail):
    kind = (screen or {}).get("type", "main")
    category = {"main": "主屏幕", "independent": "独立屏幕", "split": "切分屏幕",
                "copy": "复制屏幕"}.get(kind, "独立屏幕")
    name = str((screen or {}).get("name") or T(category))
    label.setTextFormat(Qt.PlainText)
    label.setText(name + "  ·  " + T(category))
    label.setToolTip(detail)

