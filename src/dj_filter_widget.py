"""DJ Filter settings for the active source screen."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QGroupBox, QLabel, QPushButton, QWidget,
)

from arrow_combo import ArrowComboBox
from dj_filter import effect_count, filter_pool
from i18n import T
import output_model


def filter_target(main):
    """The Filter belongs to the selected source, even on one combined output."""
    data = getattr(main.cfg, "data", main.cfg)
    if not (data.get("output") or {}).get("multi_enabled"):
        return None
    plan = output_model.active_config(data)
    selected = getattr(getattr(main, "output_studio", None), "selected_id", None)
    return output_model.screen_by_id(plan, selected) if selected else None


class DjFilterWidget(QGroupBox):
    def __init__(self, main, effects, descriptions=None):
        super().__init__()
        self.setObjectName("djFilterSection")
        self._main = main
        self._effects = effects
        self._descriptions = descriptions or effects
        self._pool = []
        grid = QGridLayout(self)
        grid.setContentsMargins(10, 10, 10, 10)
        grid.setColumnStretch(1, 1)
        self.setProperty("_i18nDynamic", True)
        self.mode_label = QLabel("联动模式")
        grid.addWidget(self.mode_label, 0, 0)
        self.mode = ArrowComboBox()
        self.mode.setObjectName("djFilterMode")
        self.mode.addItem("关闭", "off")
        self.mode.addItem("固定效果", "fixed")
        self.mode.addItem("随机效果", "random")
        self.mode.setToolTip("旋钮直接控制效果强度，不受全局强度影响。回中恢复原设置。")
        self.mode_label.setToolTip(self.mode.toolTip())
        grid.addWidget(self.mode, 0, 1)
        self.count_label = QLabel("每次抽取")
        self.count = ArrowComboBox()
        self.count.setObjectName("djFilterCount")
        for n in range(1, len(effects) + 1):
            self.count.addItem(str(n), n)
        self.count.setToolTip("每次同时抽取几个不同的效果。可用效果不足时全部使用。数量越多，渲染负担越大。")
        self.count_label.setToolTip(self.count.toolTip())
        grid.addWidget(self.count_label, 1, 0)
        grid.addWidget(self.count, 1, 1)
        self.count.currentIndexChanged.connect(
            lambda: self._store("dj_filter_count", self.count.currentData()))
        self.fixed = QWidget()
        fields = QGridLayout(self.fixed)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setColumnStretch(1, 1)
        fields.setColumnMinimumWidth(0, self.mode_label.sizeHint().width())
        self.sides = {}
        for row, (key, title) in enumerate((("dj_filter_left", "左旋"), ("dj_filter_right", "右旋"))):
            box = ArrowComboBox()
            box.setObjectName(key)
            box.addItem("关闭", "")
            for name, label in effects.items():
                box.addItem(label, name)
            side = QLabel(title)
            box.setToolTip("旋钮从中间向左拧时使用的效果。" if row == 0 else "旋钮从中间向右拧时使用的效果。")
            side.setToolTip(box.toolTip())
            fields.addWidget(side, row, 0)
            fields.addWidget(box, row, 1)
            box.currentIndexChanged.connect(lambda _, k=key, b=box: self._store(k, b.currentData()))
            self.sides[key] = box
        grid.addWidget(self.fixed, 2, 0, 1, 2)
        self.pool_button = QPushButton("选择随机效果")
        self.pool_button.setObjectName("djFilterPool")
        self.pool_button.setToolTip("只从勾选的效果中抽取。回到中间停稳后再拧，会重新抽取。取消全选可停止随机效果。")
        self.pool_button.clicked.connect(self._edit_pool)
        grid.addWidget(self.pool_button, 3, 0, 1, 2)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.reload_target()

    def reload_target(self):
        screen = filter_target(self._main)
        mirrored = (screen or {}).get("type") in ("copy", "split")
        if mirrored:
            screen = output_model.source_screen(output_model.active_config(self._main.cfg), screen)
        self.setEnabled(not mirrored)
        if (screen or {}).get("type") == "independent":
            post = output_model.effective_params(self._main.cfg, screen)["postfx"]
            label = "DJ Filter · 本屏"
        else:
            post = self._main.cfg["postfx"]
            label = "DJ Filter · 全局"
        self.setTitle(T("DJ Filter · 跟随源屏" if mirrored else label))
        self.setToolTip(T("旋钮直接控制效果强度，不受全局强度影响。回中恢复原设置。"))
        for i, tip in enumerate(("不使用 DJ 旋钮控制画面。", "左右旋转分别使用指定的效果。",
                                 "从勾选的效果中随机抽取，转动时只改变强度。")):
            self.mode.setItemData(i, T(tip), Qt.ToolTipRole)
        for box in self.sides.values():
            box.setItemData(0, T("不使用 DJ 旋钮控制画面。"), Qt.ToolTipRole)
            for i, name in enumerate(self._effects, 1):
                box.setItemData(i, T(self._descriptions[name]), Qt.ToolTipRole)
        self.load(post)

    def load(self, post):
        pool = post.get("dj_filter_pool", [])
        self._pool = list(filter_pool(pool, self._effects))
        with QSignalBlocker(self.count):
            self.count.setCurrentIndex(effect_count(post.get("dj_filter_count"), self.count.count()) - 1)
        for key, box in (("dj_filter_mode", self.mode), *self.sides.items()):
            with QSignalBlocker(box):
                box.setCurrentIndex(max(0, box.findData(post.get(key, ""))))
        self._sync_visibility()

    def _sync_visibility(self):
        self.fixed.setVisible(self.mode.currentData() == "fixed")
        for widget in (self.count_label, self.count, self.pool_button):
            widget.setVisible(self.mode.currentData() == "random")

    def _store(self, key, value):
        if not self._main.store_screen_param("postfx", key, value):
            self._main.cfg["postfx"][key] = value
            self._main.cfg.save()

    def _mode_changed(self):
        self._sync_visibility()
        self._store("dj_filter_mode", self.mode.currentData())

    def _edit_pool(self):
        dlg = QDialog(self)
        dlg.setWindowTitle(T("选择随机效果"))
        grid = QGridLayout(dlg)
        checks = {}
        for i, (name, label) in enumerate(self._effects.items()):
            check = QCheckBox(T(label))
            check.setObjectName(name)
            check.setToolTip(T(self._descriptions[name]))
            check.setChecked(name in self._pool)
            grid.addWidget(check, i // 2, i % 2)
            checks[name] = check
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        grid.addWidget(buttons, grid.rowCount(), 0, 1, 2)
        if dlg.exec() == QDialog.Accepted:
            self._pool = [name for name, check in checks.items() if check.isChecked()]
            self._store("dj_filter_pool", self._pool)
        dlg.deleteLater()
