# -*- coding: utf-8 -*-
"""能量段落编辑对话框（用户 2026-10-28 要求）。

为什么单独一个文件：`music_detail.py` 已经很长了，而且这个对话框将来 ERCUE 端
可能要复用同一套交互（但**现在只做 ERAVJ**，见用户 2026-10-28 的边界要求）。

交互设计（与"手填一张表"相比，三个按钮解决绝大多数场景）：
  · **＋ 在播放头加段**：先把播放头拖到"进 drop 的那一刻"，点一下就切一刀 ——
    比让用户自己读数填秒快得多；
  · **吸附到八拍**：把所有边界拉到最近的八拍头（与波形图那套 anchor + 8n×beat_len 同源）；
  · **恢复默认四段模板**：intro/build/drop/outro 骨架，改两个数字就能用。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QRadioButton,
                               QAbstractItemView, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

import sections as S

TIER_LABEL = {"low": "低 (low)", "mid": "中 (mid)", "high": "高 (high)"}
# ★ 2026-11-13：「档位覆盖」列。空字符串 = 自动（由能量算），其余 = 锁定为该档。
TIER_CHOICES = ("", "low", "mid", "high")
TIER_CHOICE_LABEL = {"": "自动", "low": "低 (low)", "mid": "中 (mid)",
                     "high": "高 (high)"}
TIER_ORDER = ("low", "mid", "high")


def _type_for_t0(rows, t0, tol=0.12):
    """取与 ``t0`` 最接近的原始行的 ``type``；超出 ``tol`` 或该行无 type 时返回 None。"""
    try:
        t = float(t0)
    except (TypeError, ValueError):
        return None
    best_d = None
    best_type = None
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        try:
            rt = float(r.get("t0"))
        except (TypeError, ValueError):
            continue
        d = abs(rt - t)
        if d > tol:
            continue
        if best_d is None or d < best_d:
            best_d = d
            typ = str(r.get("type") or "").strip().lower()
            best_type = typ if typ in S.PHRASE_TYPES else None
    return best_type


def editable_rows(raw, dur):
    # Do not quantize an existing, contiguous analysis just to display it.
    import math
    try:
        if raw and raw[0]['t0'] == 0 and all(
            0 <= r['t0'] < r['t1'] and math.isfinite(r['t1']) and
            0 <= r['energy'] <= 1 and r['tier'] in S.TIERS
            for r in raw) and all(
            abs(a['t1']-b['t0']) < .003 for a,b in zip(raw,raw[1:])):
            return [dict(r) for r in raw]
    except (KeyError, TypeError, ValueError):
        pass
    return S.normalize(raw, dur, None)


class EnergySectionDialog(QDialog):
    """编辑一首歌的能量段落表。

    `sections`：已有数据（未必要 normalize，构造时会先整理一遍）；
    `dur`     ：曲长（秒），末段 `t1` 用它；
    `grid`    ：`{"anchor": 秒, "beat_len": 秒}`，给了才能"吸附到八拍"；
    `cur_sec` ：打开时的播放头位置，"在播放头加段"用它。
    """

    def __init__(self, parent=None, sections=None, dur=0.0,
                 grid=None, cur_sec=0.0):
        super().__init__(parent)
        self.setWindowTitle("能量段落 — 让段落切换踩在八拍上")

        self._dur = float(dur or 0.0)
        self._grid = dict(grid or {})
        self._cur = float(cur_sec or 0.0)
        # ★★ 保留**未吸附**的原始边界：切换"八拍/小节"时必须从它重算。
        #   ⚠ 八拍线是小节线的子集（8 拍 = 2 个小节），一旦把边界吸到八拍，
        #
        #     用户会以为选项没生效。只有从原始值重算才能双向切换。
        self._orig = [dict(x) for x in (sections or []) if isinstance(x, dict)]
        self._rows = editable_rows(self._orig, self._dur)
        if not self._rows:
            self._rows = S.make_default(self._dur, grid=self._grid or None)
        self._result = []

        root = QVBoxLayout(self)

        head = QLabel("修改起点和能量后，边界按所选节拍吸附。确定后回到详情页保存。")
        head.setWordWrap(True)
        head.setStyleSheet("color:#466077;")
        root.addWidget(head)

        self.tbl = QTableWidget(0, 6, self)
        # ★ 2026-10-30 用户要求：「能量 改成该段平均能量」「依据输入的能量数值自动确定挡位」
        #   ⇒ 表头直接写清楚：能量是**该段平均**，档位是**自动**算的（不再手动选）。
        self.tbl.setHorizontalHeaderLabels(
            ["起点 (秒)", "终点 (秒)", "档位（自动）", "该段平均能量", "名称",
             "档位覆盖"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(40)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        self.tbl.setColumnWidth(0, 110)
        self.tbl.setColumnWidth(1, 110)
        self.tbl.setColumnWidth(2, 120)
        self.tbl.setColumnWidth(3, 110)
        self.tbl.setColumnWidth(5, 130)
        root.addWidget(self.tbl, 1)

        self.lbl_grid = QLabel()
        self.lbl_grid.setWordWrap(True)
        self.lbl_grid.setStyleSheet("color:#466077;")
        root.addWidget(self.lbl_grid)

        # ★ 2026-10-29 用户要求：「吸附到八拍」和「吸附到小节」**二选一**。
        #   用 QRadioButton 而不是两个按钮：按钮是"点一次执行一次"，
        #   而这里要的是一个**持续生效的粒度设置** —— 之后每次改边界、加段、
        #   恢复模板都按它吸附。QButtonGroup 保证互斥（同组只能选一个）。
        snap_row = QHBoxLayout()
        snap_row.addWidget(QLabel("新增或移动边界时吸附："))
        self.rb_phrase = QRadioButton("八拍（乐句）")
        self.rb_bar = QRadioButton("小节（4 拍）")
        self.rb_phrase.setChecked(True)
        self.snap_group = QButtonGroup(self)
        self.snap_group.addButton(self.rb_phrase, 8)
        self.snap_group.addButton(self.rb_bar, 4)
        snap_row.addWidget(self.rb_phrase)
        snap_row.addWidget(self.rb_bar)
        snap_row.addStretch(1)
        root.addLayout(snap_row)

        bar = QHBoxLayout()
        self.btn_add = QPushButton("＋ 在播放头加段")
        self.btn_del = QPushButton("删除选中段")
        self.btn_tpl = QPushButton("恢复默认四段模板")
        for b in (self.btn_add, self.btn_del, self.btn_tpl):
            bar.addWidget(b)
        bar.addStretch(1)
        root.addLayout(bar)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        root.addWidget(bb)

        self.btn_add.clicked.connect(self._on_add)
        self.btn_del.clicked.connect(self._on_del)
        self.snap_group.buttonClicked.connect(self._on_snap_mode)
        self.btn_tpl.clicked.connect(self._on_template)
        bb.accepted.connect(self._on_ok)
        bb.rejected.connect(self.reject)

        self._rebuild()
        from erlib.theme import fit_screen
        fit_screen(self, 800, 470)

    # ---------------- 表格 <-> 数据 ----------------
    def _rebuild(self):
        """把 `self._rows` 铺到表格里。"""
        self.tbl.setRowCount(0)
        for r in self._rows:
            self._append_row(r)
        self._update_grid_hint()
        self.btn_del.setEnabled(len(self._rows) >= 2)
        _has_grid = bool(self._grid.get("beat_len"))
        self.rb_phrase.setEnabled(_has_grid)
        self.rb_bar.setEnabled(_has_grid)

    def _append_row(self, r):
        i = self.tbl.rowCount()
        self.tbl.insertRow(i)
        it0 = QTableWidgetItem("%.3f" % float(r.get("t0") or 0.0))
        it0.setData(Qt.ItemDataRole.UserRole, dict(r))
        self.tbl.setItem(i, 0, it0)
        it1 = QTableWidgetItem("%.2f" % float(r.get("t1") or 0.0))
        it1.setFlags(it1.flags() & ~Qt.ItemFlag.ItemIsEditable)   # 终点由下一段起点决定
        it1.setForeground(Qt.GlobalColor.gray)
        self.tbl.setItem(i, 1, it1)
        # ★★ 2026-10-30 用户要求「依据输入的能量数值自动确定挡位」「去掉手动改挡位」
        #   ⇒ 档位列改成**只读显示**，值由能量列算出（同 `sections.tier_from_energy`）。
        #   为什么：档位本来就是能量的函数，两处各写一份会打架（用户把能量改成 0.9
        #   而档位还挂着手选的 low ⇒ 演出时按 low 换池，与看到的数字对不上）。
        _e0 = float(r.get("energy") or 0.0)
        _auto = S.tier_from_energy(_e0)
        _cur = str(r.get("tier") or "").strip().lower()
        _locked = (_cur in S.TIERS) and (_cur != _auto or r.get("tier_locked"))
        it_tier = QTableWidgetItem(TIER_LABEL.get(_cur if _locked else _auto, ""))
        it_tier.setFlags(it_tier.flags() & ~Qt.ItemFlag.ItemIsEditable)
        it_tier.setForeground(Qt.GlobalColor.gray)
        self.tbl.setItem(i, 2, it_tier)
        sp = QDoubleSpinBox()
        sp.setRange(0.0, 1.0)
        sp.setSingleStep(0.05)
        sp.setDecimals(4)
        sp.setValue(float(r.get("energy") or 0.0))
        sp.valueChanged.connect(self._on_cell_changed)
        self.tbl.setCellWidget(i, 3, sp)
        self.tbl.setItem(i, 4, QTableWidgetItem(str(r.get("name") or "")))
        # ★ 2026-11-13：档位覆盖（默认“自动”= 仍由能量算）。只在用户明确改过时才锁档位。
        cb = QComboBox()
        for _t in TIER_CHOICES:
            cb.addItem(TIER_CHOICE_LABEL[_t], _t)
        cb.setCurrentIndex(TIER_CHOICES.index(_cur) if _locked else 0)
        cb.currentIndexChanged.connect(self._on_cell_changed)
        self.tbl.setCellWidget(i, 5, cb)

    def _read_table(self):
        """从表格收集成 raw（不做校验，交给 `sections.normalize`）。"""
        out = []
        for i in range(self.tbl.rowCount()):
            it0 = self.tbl.item(i, 0)
            try:
                t0 = float(it0.text()) if it0 is not None else 0.0
            except (TypeError, ValueError):
                t0 = -1
            import math
            if not math.isfinite(t0) or t0 < 0 or (self._dur and t0 >= self._dur):
                self.tbl.setCurrentCell(i, 0)
                QMessageBox.warning(self, "起点无效", "第 %d 行起点必须在歌曲范围内" % (i+1))
                return None
            sp = self.tbl.cellWidget(i, 3)
            energy = sp.value() if isinstance(sp, QDoubleSpinBox) else 0.5
            # ★ 2026-10-30：默认档位由能量算；2026-11-13 起允许「档位覆盖」手动锁档。
            cb = self.tbl.cellWidget(i, 5)
            ovr = str(cb.currentData() or "") if isinstance(cb, QComboBox) else ""
            tier = ovr if ovr in S.TIERS else S.tier_from_energy(float(energy))
            it4 = self.tbl.item(i, 4)
            rec = {"t0": t0, "energy": float(energy),
                   "tier": str(tier or "mid"),
                   "name": (it4.text() if it4 is not None else "")}
            original = it0.data(Qt.ItemDataRole.UserRole) or {}
            if it0.text() == "%.3f" % original["t0"]:
                rec["t0"] = original["t0"]
            else:
                rec["t0"] = self._snap(t0)
            if abs(energy-original["energy"]) < .000050001:
                rec["energy"] = original["energy"]
            if ovr in S.TIERS:
                if original.get("tier_locked") or original.get("tier") != ovr:
                    rec["tier_locked"] = True
            elif "tier_locked" in original:
                rec["tier_locked"] = False
            for key in ("type", "trans_ms", "dip_beats", "energy_dips", "model_conf"):
                if key in original:
                    rec[key] = original[key]
            rec["t1"] = original["t1"]
            out.append(dict(original, **rec))
        return out

    def _snap(self, t):
        bl = float(self._grid.get("beat_len") or 0)
        if bl <= 0 or t <= 0:
            return t
        return max(0., S.phrase_snap(t, float(self._grid.get("anchor") or 0), bl, self.snap_beats()))

    def _boundaries(self, raw):
        rows = [dict(r) for r in raw]
        if not rows:
            return []
        rows[0]["t0"] = 0.
        for i, row in enumerate(rows):
            end = rows[i+1]["t0"] if i+1 < len(rows) else (self._dur or row.get("t1",0))
            if i+1 == len(rows) and abs(end-row.get("t1",0)) < .003:
                end = row["t1"]
            if end-row["t0"] < .01:
                return []
            row["t1"] = end
        return rows

    def _commit(self, deleting=None):
        raw = self._read_table()
        if raw is None:
            return None
        # A row owns its fields until removed. Normalize only after deleting.
        if deleting is not None:
            raw.pop(deleting)
        if raw == self._rows:
            return raw
        rows = self._boundaries(raw)
        if len(rows) != len(raw):
            QMessageBox.warning(self, "边界冲突", "段落起点过近或吸附后重叠，请调整后重试。")
            return None
        if any(a["tier"] != b["tier"] for a,b in zip(self._rows, rows)):
            S._renumber_names(rows)
        self._rows = rows
        return rows

    def _on_cell_changed(self, *_a):
        self._refresh_tier_col()

    def _refresh_tier_col(self):
        """按能量列重算"档位"列（只读显示，见 `_append_row` 的说明）。"""
        for i in range(self.tbl.rowCount()):
            sp = self.tbl.cellWidget(i, 3)
            try:
                e = float(sp.value()) if isinstance(sp, QDoubleSpinBox) else 0.5
            except (TypeError, ValueError):
                e = 0.5
            it = self.tbl.item(i, 2)
            if it is None:
                it = QTableWidgetItem()
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it.setForeground(Qt.GlobalColor.gray)
                self.tbl.setItem(i, 2, it)
            cb = self.tbl.cellWidget(i, 5)
            ovr = str(cb.currentData() or "") if isinstance(cb, QComboBox) else ""
            want = TIER_LABEL.get(ovr if ovr in S.TIERS else S.tier_from_energy(e), "")
            if it.text() != want:
                it.setText(want)

    def _update_grid_hint(self):
        try:
            bl = float(self._grid.get("beat_len") or 0.0)
            a = float(self._grid.get("anchor") or 0.0)
        except (TypeError, ValueError):
            bl, a = 0.0, 0.0
        if bl > 1e-6:
            nb = self.snap_beats()
            step = bl * nb
            self.lbl_grid.setText(
                "%s：一发 %.2f 秒 = %d 拍 × %.4f 秒，锚点 %.2f 秒；"
                "波形上的网格线就在这些位置上。曲长 %.1f 秒。"
                % ("八拍" if nb == 8 else "小节", step, nb, bl, a, self._dur))
        else:
            self.lbl_grid.setText(
                "这首歌还没有网格（BPM 未知）⇒ 无法吸附，边界按填的秒数原样使用。"
                "曲长 %.1f 秒。" % self._dur)

    # ---------------- 按钮 ----------------
    def _on_add(self):
        rows = self._commit()
        if rows is None:
            return
        t = float(self._cur)
        if not (0.0 < t < (self._dur or 1e9)):
            QMessageBox.information(self, "加段",
                                    "播放头位置不可用（%.2f 秒）。先把播放头拖到要切的地方。" % t)
            return
        proposed = rows + [{"t0": t, "energy": 0.6, "tier": "mid", "name": ""}]
        proposed[-1]["t0"] = self._snap(t)
        normalized = self._boundaries(sorted(proposed, key=lambda r: r["t0"]))
        if len(normalized) != len(proposed):
            QMessageBox.information(self, "加段", "吸附后与已有段落过近，请移动播放头。")
            return
        self._rows = normalized
        self._rebuild()

    def _on_del(self):
        i = self.tbl.currentRow()
        if i >= 0 and self.tbl.rowCount() >= 2 and self._commit(deleting=i) is not None:
            self._rebuild()

    def snap_beats(self):
        """当前吸附粒度（4=小节 / 8=八拍）。"""
        return int(self.snap_group.checkedId()) if self.snap_group.checkedId() in (4, 8) else 8

    def _on_snap_mode(self, _btn=None):
        if self._commit() is not None:
            self._rebuild()

    def _on_template(self):
        if self._rows:
            r = QMessageBox.question(
                self, "恢复默认模板",
                "用「intro / build / drop / outro」四段骨架覆盖当前段落表？（能量和边界都可再改）")
            if r != QMessageBox.StandardButton.Yes:
                return
        tpl = S.make_default(self._dur, grid=self._grid or None)
        if not tpl:
            QMessageBox.information(self, "恢复默认模板", "曲长未知，无法生成模板。")
            return
        self._rows = tpl
        self._rebuild()

    def _on_ok(self):
        rows = self._commit()
        if rows is None:
            return
        if rows and len(rows) == 1 and self._dur > 0 and rows[0]["t1"] < self._dur * 0.5:
            QMessageBox.information(self, "能量段落",
                                    "只填了一段且只覆盖到 %.1f 秒，后面 %.0f 秒没有段落 ——"
                                    "那段会回到「按实测能量」的旧行为。确定要这样吗？"
                                    % (rows[0]["t1"], self._dur - rows[0]["t1"]))
        self._result = rows
        self.accept()

    def sections(self):
        """确定后的段落表（`normalize` 过）。取消时为空列表。"""
        return [dict(r) for r in (self._result or [])]
