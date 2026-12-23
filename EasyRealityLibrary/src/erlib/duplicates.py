"""ERLIB work-library adapter for AutoVJ src/dups.py (title_sim, fp_overlap).
The standalone edition has no dependency on an AutoVJ checkout or data root.
"""
import os
import re
from bisect import bisect_left, bisect_right
from functools import lru_cache

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QHeaderView,
    QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from erlib.format import LibReader, LibWriter
from erlib.theme import fit_screen

TITLE_SIM = 0.75
# 时长容差（秒）。flac/mp3 的容器开销会差几十毫秒，2 秒足够
DUR_TOL = 2.0
# 名字不像但时长几乎一样时，才值得去算指纹（这几秒内）
DUR_TIGHT = 0.5
# 指纹重合度门槛（containment = |A∩B| / min(|A|,|B|)）
FP_OVERLAP = 0.45
# 单首歌最多取多少行指纹参与比对（够判定了；25k 全取也无所谓，这里保守一点）
FP_CAP = 20000
_SPLIT = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
# 常见"同一首歌"的无关后缀：只在**去掉后仍有剩余**时才去（避免把标题删空）
_NOISE = {"feat", "ft", "featuring", "official", "mv", "lyric", "lyrics",
          "audio", "hd", "hq", "1080p", "720p", "4k", "remaster", "remastered"}
# 「版本标记」：出现即说明是**另一个版本**，哪怕是同一首歌
VARIANT_MARKERS = {"vip", "remix", "extended", "instrumental", "bootleg",
                   "edit", "mix", "dub", "acoustic", "live", "cover",
                   "nightcore", "sped", "slowed", "rework", "flip"}


def norm_title(s):
    """归一化标题：小写 → 去噪音词 → 非字母数字/汉字处切词。

    ⚠ 故意**不**去掉 `remix` / `extended` / `vip` / `instrumental` ——
      那些是**不同的曲目**（时长也不同），去掉会让它们互相判重。
    """
    if not s:
        return []
    s = str(s).lower()
    toks = [t for t in _SPLIT.split(s) if t]
    keep = [t for t in toks if t not in _NOISE]
    return keep or toks


def title_sim(a, b):
    """两段标题的相似度（0~1）。空标题一律 0。

    用 **containment**（|A∩B| / min(|A|,|B|)）而不是 Jaccard：
      · `Song (feat. X)` 与 `Song` ⇒ Jaccard 只有 0.5（被那个 feat 词拖低），
        但 containment = 1.0 —— 这才是"同一段录音，只是标题多写了个合作歌手"。
      · Jaccard 下这两种情况**分数一样**，区分不开：
          `Song (feat. X)` vs `Song`      —— 同一录音，该判重
          `Hardstyle VIP`  vs `Hardstyle` —— 不同版本，不该判重
    所以额外用 `VARIANT_MARKERS`：**对称差里出现"版本标记"就压到 0.5**。
    """
    ta, tb = norm_title(a), norm_title(b)
    if not ta or not tb:
        return 0.0
    sa, sb = set(ta), set(tb)
    inter = len(sa & sb)
    if not inter:
        return 0.0
    contain = inter / float(min(len(sa), len(sb)))
    extra = (sa - sb) | (sb - sa)
    if extra & VARIANT_MARKERS:
        # 多出来的是 remix / vip / extended 这类 —— 它们是**不同的曲目**
        # （时长通常也不同，但标题相同的情况下这里必须挡住）
        return min(contain, 0.5)
    return contain


def fp_overlap(set_a, set_b):
    """containment：`|A∩B| / min(|A|,|B|)`。

    用 containment 而不是 Jaccard：两份同一录音但指纹行数不同（重编码会少一些）时，
    Jaccard 会被"多出来的那些行"压低，containment 才反映"短的那份几乎都在长的那份里"。
    """
    if not set_a or not set_b:
        return 0.0
    inter = len(set_a & set_b)
    return inter / float(min(len(set_a), len(set_b)))



def candidates(conn, focus=None, stopped=lambda: False):
    """Compare only nearby durations. Never compare a track with itself."""
    rows = conn.execute("""SELECT song_id, file_name, src_path, title, duration,
        file_size, file_md5, manual, sections_auto, build_up, scanned_at FROM songs
        WHERE duration > 0 ORDER BY duration,song_id""").fetchall()
    durations = [row[4] for row in rows]
    index = {row[0]:i for i,row in enumerate(rows)}

    @lru_cache(maxsize=16)
    def hashes(sid):
        return {r[0] for r in conn.execute(
            "SELECT hash FROM fingerprints WHERE song_id=? ORDER BY rowid LIMIT ?",(sid,FP_CAP))}

    def name(row):
        return row[3] or os.path.splitext(row[1] or "")[0]

    # Bound UI memory in large libraries with thousands of near-equal clips.
    result = []
    scope = sorted(index if focus is None else focus)
    for sid in scope:
        if sid not in index:
            continue
        a = rows[index[sid]]
        for j in range(bisect_left(durations,a[4]-DUR_TOL),bisect_right(durations,a[4]+DUR_TOL)):
            if stopped():
                return []
            b = rows[j]
            if b[0] == sid or (b[0] < sid and (focus is None or b[0] in focus)):
                continue
            if a[6] and a[6] == b[6] and a[5] == b[5]:
                reason = "文件内容相同"
            else:
                sim = title_sim(name(a), name(b))
                if sim >= TITLE_SIM:
                    reason = "标题 %.0f%%" % (sim*100)
                elif abs(a[4]-b[4]) <= DUR_TIGHT:
                    score = fp_overlap(hashes(sid), hashes(b[0]))
                    if score < FP_OVERLAP:
                        continue
                    reason = "指纹 %.0f%%" % (score*100)
                else:
                    continue
            result.append((a,b,reason))
            if len(result) >= 300:
                return result
    return result


class CheckThread(QThread):
    found = Signal(list)
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.path = parent.work

    def run(self):
        try:
            with LibReader(self.path) as reader:
                reader.conn.execute("BEGIN")
                self.found.emit(candidates(reader.conn, stopped=self.isInterruptionRequested))
        except Exception as exc:
            self.failed.emit(str(exc))


def describe(row):
    marker = " · 含手动标记" if row[7] or row[8] == 0 or row[9] else ""
    return "%s%s\n%.2f 秒 · %.1f MB" % (row[1],marker,row[4],(row[5] or 0)/1048576)


class Review(QDialog):
    def __init__(self, parent, pairs):
        super().__init__(parent)
        self.setWindowTitle("曲库查重")
        self.pairs = pairs
        self.choices = []
        self.removed = 0
        root = QVBoxLayout(self)
        note = QLabel("发现 %d 组疑似重复。默认全部保留。移除仅影响工作库，音频文件不会删除。" % len(pairs))
        if len(pairs) >= 300:
            note.setText("本次显示前 300 组。处理后可再次查重。默认保留全部音频和条目。")
        note.setWordWrap(True)
        root.addWidget(note)
        table = QTableWidget(len(pairs),4)
        table.setHorizontalHeaderLabels(["判断依据", "曲目 A", "曲目 B", "处理方式"])
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(64)
        table.horizontalHeader().setMinimumSectionSize(115)
        table.setColumnWidth(3,142)
        for col in (1,2):
            table.horizontalHeader().setSectionResizeMode(col,QHeaderView.Stretch)
        for i,(a,b,reason) in enumerate(pairs):
            table.setItem(i,0,QTableWidgetItem(reason))
            for col,row in enumerate((a,b),1):
                item = QTableWidgetItem(describe(row))
                item.setToolTip(row[2] or row[1])
                table.setItem(i,col,item)
            combo = QComboBox()
            combo.addItems(["全部保留","只保留 A","只保留 B"])
            combo.setAccessibleName("第 %d 组处理方式" % (i+1))
            self.choices.append(combo)
            table.setCellWidget(i,3,combo)
        root.addWidget(table)
        self.paths = QLabel()
        self.paths.setWordWrap(True)
        self.paths.setMaximumHeight(86)
        self.paths.setTextFormat(Qt.PlainText)
        self.paths.setTextInteractionFlags(Qt.TextSelectableByMouse)
        def show_paths(i,*_):
            if i >= 0:
                a,b,_ = pairs[i]
                self.paths.setText("A   %s\nB   %s" % (a[2] or a[1],b[2] or b[1]))
        table.currentCellChanged.connect(show_paths)
        show_paths(0)
        root.addWidget(self.paths)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("关闭")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        apply = QPushButton("应用选择")
        apply.setObjectName("primary")
        apply.clicked.connect(self.apply_choices)
        buttons.addWidget(apply)
        root.addLayout(buttons)
        fit_screen(self, 960, 510)

    def apply_choices(self):
        remove, keep = {}, set()
        for combo,(a,b,_) in zip(self.choices,self.pairs):
            choice = combo.currentIndex()
            if choice:
                drop, stay = (b,a) if choice == 1 else (a,b)
                remove[drop[0]] = drop
                keep.add(stay[0])
        if keep.intersection(remove):
            QMessageBox.warning(self,"选择冲突","同一曲目同时被选为保留和移除，请重新核对。")
            return
        if not remove:
            self.accept()
            return
        marked = sum(bool(r[7] or r[8]==0 or r[9]) for r in remove.values())
        if QMessageBox.question(self, "确认移除",
                "从工作库移除 %d 首（含手工标记 %d 首）？标记将一起移除。\n%s" %
                (len(remove), marked, "、".join(r[1] for r in remove.values())[:180]),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            parent = self.parent()
            with LibWriter(parent.work, root=parent.root,app_ver="1.6") as writer:
                writer.conn.execute("BEGIN IMMEDIATE")
                for sid, original in remove.items():
                    current = writer.conn.execute("SELECT manual, sections_auto, build_up, scanned_at FROM songs WHERE song_id=?", (sid,)).fetchone()
                    if current != original[7:]:
                        raise ValueError("曲库已变化，请重新查重")
                if any(not writer.conn.execute("SELECT 1 FROM songs WHERE song_id=?", (sid,)).fetchone() for sid in keep):
                    raise ValueError("保留项已变化，请重新查重")
                self.removed = writer.delete_songs(remove)
        except Exception as exc:
            QMessageBox.warning(self,"未能移除",str(exc))
            return
        self.accept()
