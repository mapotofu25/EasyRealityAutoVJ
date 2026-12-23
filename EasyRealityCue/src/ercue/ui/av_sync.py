"""单片段音画同步。检测、试听和应用分开，试听不写入工作区。"""
import copy
import os
import threading
from concurrent.futures import CancelledError

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QMessageBox

from ercue.media import av_sync, probe
from ercue.model.timeline import CueRuntime

TITLE = "一键音画同步"


def _key(path):
    if probe.kind_of(path) != "video" or probe.is_gif(path):
        return None
    try:
        st = os.stat(path)
        return path, st.st_size, st.st_mtime_ns
    except OSError:
        return None


class _Probe(QRunnable):
    def __init__(self, key, owner):
        super().__init__()
        self.key = key
        self.owner = owner
        self.cancel = threading.Event()

    def run(self):
        try:
            yes = av_sync.audible_video(self.key[0], self.cancel.is_set)
        except Exception:
            yes = False
        if not self.cancel.is_set():
            try:
                self.owner.ready.emit(self, yes)
            except RuntimeError:
                pass  # 窗口已销毁


class SoundCheck(QObject):
    ready = Signal(object, bool)
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.cache = {}
        self.job = None
        self.ready.connect(self._done, Qt.QueuedConnection)

    def stop(self):
        if self.job:
            self.job.cancel.set()
            self.job = None

    def check(self, key):
        if self.job and self.job.key != key:
            self.stop()
        if key and key not in self.cache and not self.job:
            self.job = _Probe(key, self)
            QThreadPool.globalInstance().start(self.job)
        return self.cache.get(key, False)

    @Slot(object, bool)
    def _done(self, job, yes):
        if job is self.job:
            self.job = None
            self.cache[job.key] = yes
            self.changed.emit()


class SyncMixin:
    def _init_sync(self):
        self._sound = SoundCheck(self)
        self._sound.changed.connect(self._refresh_sync)
        self._sync_menu_action = None
        self.props_panel.sync_button.clicked.connect(self._match_audio)
        self.props_panel.categories.currentChanged.connect(self._refresh_sync)

    def _sync_target(self):
        ly, it = self.timeline.selected_item()
        if self.session and it and self.timeline.multi_selection_count() <= 1:
            path = self.session.media_paths.get(it.clip_id) or ""
            return ly, it, _key(path)
        return None, None, None

    def _refresh_sync(self, *_):
        if not hasattr(self, "_sound") or self._shutting_down:
            return
        ly, it, key = self._sync_target()
        show = self._sound.check(key)
        panel = self.props_panel
        panel.sync_button.setVisible(show and panel.categories.currentIndex() == 0)
        if self._sync_menu_action:
            action, target = self._sync_menu_action
            action.setVisible(show and it is target)

    def _sync_menu(self, menu, it):
        ly, selected, key = self._sync_target()
        if it is not selected or not key:
            return
        action = menu.addAction(TITLE)
        action.setVisible(self._sound.check(key))
        action.triggered.connect(self._match_audio)
        self._sync_menu_action = (action, it)
        menu.aboutToHide.connect(self._forget_sync_menu)

    def _forget_sync_menu(self):
        self._sync_menu_action = None

    def _match_audio(self):
        self.preview.flush_wheel()
        ly, it, key = self._sync_target()
        if not key or not self._sound.check(key):
            self._refresh_sync()
            return
        song = self._audio_path()
        if not os.path.isfile(song):
            QMessageBox.information(self, TITLE, "请先为当前曲目导入歌曲音频。")
            return
        self._stop_play()
        original = copy.deepcopy(it)
        try:
            result = self._run_bg_with_progress(
                lambda cb: av_sync.match(song, key[0], original, cb), TITLE, cancel=True)
        except CancelledError:
            return
        except ValueError as exc:
            QMessageBox.information(self, TITLE, str(exc))
            return
        except Exception:
            QMessageBox.warning(self, TITLE, "未能读取音频，请检查歌曲和视频素材。")
            return
        def current():
            _, selected, now = self._sync_target()
            return selected is it and now == key and self._audio_path() == song
        if current() and self._confirm_sync(ly, it, result) and current():
            self._on_timeline_trimmed(ly.lyr_id, it.item_id, result.at, result.end,
                                      result.source, it.src_out_sec)
            self._sync_view()
            tl = self.timeline
            if not tl.view0 <= result.at < tl.view0 + tl.view_span:
                tl.set_view(max(0., result.at - tl.view_span * .15), tl.view_span)
            self._set_pos(result.at)
            self._log("音画同步已应用，片段起点 %.3f 秒" % result.at)

    def _confirm_sync(self, ly, it, result):
        box = QDialog(self)
        box.setWindowTitle(TITLE)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        text = ("片段起点    %.3f 秒  →  %.3f 秒\n匹配分数    %.1f / 100"
                % (it.at_sec, result.at, result.score * 100))
        if result.source > (it.src_in_sec or 0.):
            text += "\n片头超出歌曲开头，视频入点将调至 %.3f 秒。" % result.source
        if abs(it.speed - 1) > 1e-6:
            text += "\n保留 %.2f 倍速，只同步起点，后续可能偏移。" % it.speed
        if result.end is not None and any(
                x is not it and x.at_sec < result.end and
                (x.end_sec is None or x.end_sec > result.at) for x in ly.items):
            text += "\n新位置与同层其他片段重叠，请先试听。"
        layout.addWidget(QLabel(text))
        row = QHBoxLayout()
        play, cancel, apply = [QPushButton(s) for s in ("试听", "取消", "应用")]
        row.addWidget(play)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(apply)
        apply.setObjectName("audioImport")
        layout.addLayout(row)
        cancel.clicked.connect(box.reject)
        apply.clicked.connect(box.accept)
        old_pos = self._pos
        restore_panel = self.inspector.isVisible() and self.inspector.isChecked()
        if restore_panel:
            self.inspector.setChecked(False)
            self.toprow.refresh()
        timer = QTimer(box)
        timer.setInterval(50)
        used = False

        def stop():
            timer.stop()
            self._stop_play()
            play.setText("试听")

        def listen():
            nonlocal used
            if timer.isActive():
                stop()
                return
            # 临时运行时只包含目标片段，避免其他图层遮住对齐结果。
            track = copy.deepcopy(self._track())
            layer = next(l for l in track.layers if l.lyr_id == ly.lyr_id)
            clip = copy.deepcopy(it)
            clip.at_sec, clip.end_sec, clip.src_in_sec = result.at, result.end, result.source
            layer.items[:] = [clip]
            track.composition.layers[:] = [layer]
            used = True
            self.preview.set_runtime(CueRuntime(self._sheet(), track, media_paths=self.session.media_paths), self._bpm())
            self._set_pos(result.at)
            self._start_play()
            if self._playing:
                play.setText("停止")
                timer.start()

        def tick():
            if not self._playing or self._pos >= min(result.at + 8, result.end or float("inf")):
                stop()

        timer.timeout.connect(tick)
        play.clicked.connect(listen)
        box.adjustSize()
        anchor = self.preview_area.mapToGlobal(self.preview_area.rect().bottomRight())
        area = self.screen().availableGeometry()
        box.move(max(area.left(), min(area.right()-box.width()-10, anchor.x()-box.width())),
                 max(area.top()+32, min(area.bottom()-box.height()-20, anchor.y()-20)))
        try:
            return box.exec() == QDialog.Accepted
        finally:
            if used:
                stop()
                self._rebuild_runtime()
                self._set_pos(old_pos)
            if restore_panel and self.inspector.isVisible():
                self.inspector.setChecked(True)
            box.deleteLater()
