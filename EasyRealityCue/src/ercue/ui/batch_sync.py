"""一键配对视频：只在整批分析成功后写入当前码表。"""
from concurrent.futures import CancelledError
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QTableWidget,
                               QTableWidgetItem, QHeaderView, QPushButton, QMessageBox)
from ercue.media import batch_sync, probe
from ercue.model.cuesheet import CompLayer, CueItem

TITLE = "一键配对视频"


def _empty(track):
    return not any(layer.items for layer in track.layers)


def _inputs(session):
    songs, videos, skipped = {}, {}, {}
    for i, tr in enumerate(session.sheet.tracks):
        path = session.track_audio.get(i)
        if not _empty(tr):
            skipped[i] = "保留已有编排"
        elif not path or not os.path.isfile(path):
            skipped[i] = "缺少歌曲音频"
        else:
            songs[i] = (path, tr.identity.duration_sec or 0.)
    for media in session.sheet.media:
        path = session.media_paths.get(media.clip_id) or ""
        if probe.kind_of(path) == "video" and not probe.is_gif(path):
            videos[media.clip_id] = path
    return songs, videos, skipped


def _result_box(win, paired, skipped, rejected):
    sheet = win._sheet()
    dlg = QDialog(win)
    dlg.setWindowTitle(TITLE)
    dlg.resize(min(820, win.width()-40), min(420, win.height()-60, 164 + len(sheet.tracks)*34))
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(16, 16, 16, 16)
    heading = QLabel("已配对 %d 首    ·    跳过 %d 首" % (len(paired), len(skipped)))
    heading.setObjectName("section")
    layout.addWidget(heading)
    table = QTableWidget(len(sheet.tracks), 3)
    table.setObjectName("pairs")
    table.verticalHeader().hide()
    table.setShowGrid(False)
    table.setHorizontalHeaderLabels(["曲目", "视频 / 跳过原因", "歌曲起点 / 视频入点"])
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
    table.setTextElideMode(Qt.ElideMiddle)
    for i, track in enumerate(sheet.tracks):
        p = paired.get(i)
        title = track.identity.title or track.identity.file_name or "曲目 %d" % (i+1)
        if p:
            values = [title, sheet.media_by_id(p.cid).name, "%.3f 秒 / %.3f 秒" % (p.at, p.source)]
        else:
            values = [title, skipped[i], "—"]
        for col, value in enumerate(values):
            cell = QTableWidgetItem(value)
            cell.setToolTip(value)
            table.setItem(i, col, cell)
    layout.addWidget(table)
    if rejected:
        layout.addWidget(QLabel("%d 个视频无法用于配对，详情见运行日志。" % len(rejected)))
    if paired:
        layout.addWidget(QLabel("已放入对应曲目的时间轴。点击顶栏「撤销」可还原本次全部配对。"))
    button = QPushButton("完成")
    button.clicked.connect(dlg.accept)
    layout.addWidget(button, 0, Qt.AlignRight)
    dlg.exec()
    dlg.deleteLater()


class BatchMixin:
    def _batch_pair(self):
        session = self.session
        if not session:
            return
        self.preview.flush_wheel()
        songs, videos, skipped = _inputs(session)
        if not session.sheet.tracks or not videos:
            if self._interactive:
                QMessageBox.information(self, TITLE, "请先在曲目区导入歌曲，在素材区添加有原声的视频。")
            return
        paired, rejected = {}, {}
        if songs:
            self._stop_play()
            try:
                paired, reasons, rejected = self._run_bg_with_progress(
                    lambda cb: batch_sync.candidates(songs, videos, cb), TITLE, cancel=True)
            except CancelledError:
                self._log("已取消配对，时间轴未改动。")
                return
            except Exception:
                self._log("配对失败，时间轴未改动。请检查媒体和临时目录空间。")
                if self._interactive:
                    QMessageBox.warning(self, TITLE, "配对失败，未改动时间轴。请检查媒体和临时目录空间。")
                return
            if self._shutting_down or self.session is not session or _inputs(session) != (songs, videos, skipped):
                self._log("曲目或素材已变化，已放弃本次配对。")
                return
            skipped.update(reasons)
        if paired:
            self._place_pairs(paired)
        for cid, reason in rejected.items():
            self._log("跳过视频 %s · %s" % (session.sheet.media_by_id(cid).name, reason))
        self._log("视频配对完成，已放置 %d 首，跳过 %d 首。" % (len(paired), len(skipped)))
        if self._interactive:
            _result_box(self, paired, skipped, rejected)
        return paired, skipped, rejected

    def _place_pairs(self, paired):
        from .window import _next_num, _all_item_ids
        sheet = self.session.sheet
        iid = _next_num("i", _all_item_ids(sheet))
        lid = _next_num("L", [ly.lyr_id for tr in sheet.tracks for ly in tr.layers])
        edits = []
        for i, pair in paired.items():
            tr = sheet.tracks[i]
            if not _empty(tr):
                raise ValueError("该曲目已有编排")
            layer = min(tr.layers, key=lambda ly: ly.z) if tr.layers else CompLayer(
                lyr_id="L%d" % lid, name="层 1", z=0)
            item = CueItem(item_id="i%d" % iid, clip_id=pair.cid, at_sec=pair.at,
                           end_sec=pair.at+pair.duration, src_in_sec=pair.source,
                           trans_in="cut", trans_out="cut", trans_in_sec=0., trans_out_sec=0.).normalized()
            edits.append((tr, layer, item))
            iid += 1
            lid += 1
        self._push_undo()
        for tr, layer, item in edits:
            if not tr.layers:
                tr.layers.append(layer)
            layer.items.append(item)
        self._mark_dirty()
        self._refresh_all()
        if self._ti in paired:
            pair = paired[self._ti]
            self._set_pos(pair.at)
            tl = self.timeline
            if not tl.view0 <= pair.at < tl.view0 + tl.view_span:
                tl.set_view(max(0., pair.at - tl.view_span * .15), tl.view_span)
