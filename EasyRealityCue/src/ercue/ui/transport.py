"""播放头、音频时钟和预览传输控制。"""
import logging
import os
import time
from ercue.audio.player import BLOCK_SEC as AUDIO_BLOCK_SEC
from .timeline_widget import mmss

log = logging.getLogger(__name__)


class TransportMixin:
    def _on_slider(self, val):
        self._set_pos(float(val) / 1000, from_slider=True)

    def _set_pos(self, sec, from_slider=False, from_audio=False, defer_audio=False):
        """★ 位置变化的**唯一入口**：滑杆 / 播放头 / 自动播放 三处都走这里。

        `from_audio=True` 表示这次位置是**音频走带**报上来的（A5b：位置=已交声卡帧号），
        此时**不要**回头再去 seek 音频（否则自激）。用户主动改位置（滑杆 / ⏮）时
        `from_audio=False`，若正在音频驱动播放，则把音频也 seek 过去（拖动=重定位）。
        `defer_audio=True`（★ 第五轮⑥ 标尺拖动）：视觉立即跟随，但**音频走防抖**（不每帧重启）。
        """
        sec = max(0.0, float(sec))
        self._pos = sec
        if not from_audio:
            self._reset_pos_anchor()          # ★ 用户跳转（滑杆/⏮/点标尺）⇒ 平滑锚点作废、重锚
        if not from_slider:
            self.sld.blockSignals(True)
            self.sld.setValue(int(round(sec * 1000)))
            self.sld.blockSignals(False)
        whole, millis = divmod(round(sec * 1000), 1000)
        self.lbl_pos.setText("%s.%03d" % (mmss(whole), millis))
        self.timeline.set_playhead(sec)
        self.preview.set_pos(sec)
        self._update_status()
        # 音频驱动播放时，用户改了位置 → 音频也跟过去。★ 滑杆拖动走**防抖**：
        # 拖动过程中不每帧重启音频（否则 stop/join/重开一连串，拖动会卡、音频会断续）。
        if self._playing and self._audio_backed and not from_audio:
            self._audio_seek(sec, immediate=not (from_slider or defer_audio))

    def _audio_seek(self, sec, immediate):
        """把音频重定位到 `sec`。`immediate=False`（滑杆拖动）走 100ms 防抖。"""
        if immediate:
            self._pending_seek_sec = None
            self._seek_timer.stop()
            self._do_audio_play(sec)
        else:
            self._pending_seek_sec = float(sec)
            self._seek_timer.start()          # 重置式防抖：每次事件都重置计时

    def _flush_audio_seek(self):
        """防抖计时到 / 滑杆松手 / 拖动结束：把待处理的 seek 落地（只起播一次）。"""
        self._seek_timer.stop()
        sec = self._pending_seek_sec
        self._pending_seek_sec = None
        if sec is None:
            return
        if self._playing and self._audio_backed:
            self._do_audio_play(sec)

    def _do_audio_play(self, sec):
        try:
            self.audio.play(float(sec))
        except Exception:                              # noqa: BLE001
            log.exception("音频重定位失败")

    def _transport_advance(self, dt_sec) -> float:
        """**挂钟**走带推进（无音频时的退化路径）。

        ★ 有音频时**绝不走这里** —— 位置以音频"已交声卡帧号/采样率"为准（A5b）。
        """
        return self._pos + max(0.0, float(dt_sec))

    def _reset_pos_anchor(self):
        """清掉音频位置的**平滑锚点**（起播 / 停播 / 用户跳转时调，见 `_smooth_audio_pos`）。"""
        self._pos_anchor = None
        self._pos_smooth = 0.0
        self._pos_anchor_moved = False

    def _smooth_audio_pos(self) -> float:
        """把"音频主时钟"的**块状阶梯位置**平滑成连续位置（**只**用于预览 / 播放头显示）。

        ★ 为什么必须平滑（用户报的"跳帧 / 不连续"的根因）：
          `AudioPlayer.position_sec()` 的语义是 A5b 的"已交声卡帧号 / 采样率"，而音频是
          **按 `BLOCK_SEC = 0.25 s` 的块**交给声卡的（`audio/player.py`）⇒ 该位置是 **0.25 s 的
          阶梯**。UI 以 30 Hz 采样它 ⇒ "同一帧停 7~8 拍 → 跳 0.25 s"。实测（真实声卡）：
          2.6 s 内位置**只变 10 次 ≈ 3.8 次/秒** —— 画面 30fps 在重绘、内容却只 3.8 次/秒地跳，
          肉眼就是**跳帧 / 不连续**（不是性能问题）。
        ⚠ **绝不改 `position_sec()` 本身**：`tests/test_audio.py` 明确要求它"逐帧精确、
          **绝不用挂钟推算**"，本函数只做**消费侧**平滑，不动音频模块的对外契约。
        平滑规则（保守、单调、不放飞）：
          · 锚点 = 本次读到的 `position_sec()`（**数值仍以音频为准**，绝不改写）；
          · ★ **音频没交过帧就绝不外推**（`_pos_anchor_moved=False` 时直接返回音频原值）——
            这正是 A5b 的底线："音频未交帧时位置不该动"，否则就是"挂钟驱动"（旧实现的病，
            `tests/test_ui_smoke.py::test_playback_driven_by_audio` 专门守这条）；
          · 音频**交过帧之后**，两次音频块之间按**墙钟**外推，但**最多外推一个音频块**
            （`BLOCK_SEC`）—— 块若迟到就冻住等下个锚点，**绝不让画面跑到音频前面超过一个块**；
          · 结果**单调不减**（绝不回跳）；位置**回退**（用户 seek / 循环）时立即重锚并放低基准。
        """
        raw = float(self.audio.position_sec() or 0.0)
        now = time.monotonic()
        a = self._pos_anchor
        if a is None or raw > a[0] + 1e-9:
            if a is not None:
                self._pos_anchor_moved = True      # ★ 音频**真的交过帧**（从此才允许插值）
            a = (raw, now)                        # 首次 / 音频块前进 ⇒ 换锚点
            self._pos_anchor = a
        elif raw < a[0] - 1e-6:
            a = (raw, now)                        # 位置回退（seek / 循环）⇒ 重锚并放低单调基准
            self._pos_anchor = a
            self._pos_smooth = raw
        if not self._pos_anchor_moved:
            return raw                             # ★ A5b 底线：未交帧 ⇒ 位置就是音频原值（不动）
        pos = min(a[0] + max(0.0, now - a[1]), a[0] + AUDIO_BLOCK_SEC)
        if pos > self._pos_smooth:
            self._pos_smooth = pos
        return self._pos_smooth

    def _start_audio_poll(self):
        """解码中就轮询状态，用于恢复 ▶ 按钮 / 记录日志（不阻塞）。"""
        if not self._audio_poll.isActive():
            self._audio_poll.start()

    def _poll_audio_ready(self):
        if self.audio.loading:
            return
        self._audio_poll.stop()
        if self.audio.loaded:
            self._log("音频已就绪：%s（%.1f 秒）"
                      % (os.path.basename(self.audio.loaded_path or ""), self.audio.duration_sec))
        elif self.audio.loaded_path or self.audio.error:
            self._log("音频解码失败，将用挂钟驱动：%s" % (self.audio.error or "未知原因"))
        self._refresh_play_button()

    def _refresh_play_button(self):
        """▶ 按钮状态：播放中=⏸；解码中=准备中(置灰)；否则=▶。"""
        if self._playing:
            self.btn_play.setText("⏸")
            self.btn_play.setEnabled(True)
        elif self.audio.loading:
            self.btn_play.setText("准备中…")
            self.btn_play.setEnabled(False)
        else:
            self.btn_play.setText("▶")
            self.btn_play.setEnabled(True)

    def _start_audio_at(self, sec) -> bool:
        """从 `sec` 起播音频。**返回是否成功**（失败即退回挂钟，绝不抛到 UI）。"""
        path = self._audio_path()
        if not path or not os.path.isfile(path):
            return False
        # ★ 2026-11-18：必须同时看 loaded_path。只判断 `.loaded` 时，
        #   切轨/删轨后会把**上一首**的音频当成当前轨道播放（位置/时长全错）。
        if (not self.audio.loaded
                or os.path.abspath(self.audio.loaded_path or "") != os.path.abspath(path)):
            self.audio.load(path)                      # 异步发起（本次不播，就绪后再按 ▶）
            if self.audio.loading:
                self._start_audio_poll()
                self._refresh_play_button()
            return False
        if not self.audio.available:
            return False
        try:
            return bool(self.audio.play(sec))
        except Exception:                              # noqa: BLE001
            log.exception("音频起播失败")
            return False

    def toggle_play(self):
        if self._playing:
            self._stop_play()
        else:
            self._start_play()

    def _start_play(self):
        # ★ 音频还没就绪（后台解码中）：置灰 ▶、显示"准备中"，**本次不播、绝不阻塞 GUI**
        path = self._audio_path()
        if path and os.path.isfile(path) and (not self.audio.loaded or self.audio.loaded_path != path):
            self._start_audio_at(self._pos)            # 发起异步加载
            if self.audio.loading:
                self._refresh_play_button()
                self._log("音频正在后台解码，就绪后再按 ▶")
                return
        self._playing = True
        self._play_last = time.monotonic()
        self._reset_pos_anchor()                   # ★ 起播 ⇒ 平滑锚点从头开始
        self.preview.set_playing(True)
        self.preview.set_active(True)
        # ★ 优先音频驱动；没有声卡 / 没导入音频 / 打开失败 → 自动退回挂钟（A5b 退化路径）
        self._audio_backed = self._start_audio_at(self._pos)
        self._play_timer.start()
        self._refresh_play_button()
        if self._audio_backed:
            self._log("开始播放（音频驱动：位置=已交声卡帧号/采样率）")
        else:
            self._log("开始播放（挂钟驱动：该曲目没导入音频或本机无可用音频输出）")

    def _stop_play(self):
        self._playing = False
        self._play_timer.stop()
        self._seek_timer.stop()                        # 丢掉未落地的滑杆 seek
        self._pending_seek_sec = None
        self._reset_pos_anchor()                       # ★ 停播 ⇒ 清平滑锚点
        self.preview.set_playing(False)
        try:
            self.audio.pause()                         # 暂停（保留位置），stop() 内部 ≤0.8s 返回
        except Exception:                              # noqa: BLE001
            log.exception("暂停音频失败")
        self._refresh_play_button()

    def _on_loop_toggled(self, on):
        self._loop = bool(on)

    def _play_tick(self):
        if not self._playing:
            return
        total = self.timeline_total_sec()
        if self._audio_backed:
            if self.audio.is_playing():
                # ★ 位置=已交声卡帧号/采样率（A5b）；但它以 0.25s 音频块为步长 ⇒ 走
                #   `_smooth_audio_pos()` 做**消费侧**平滑，否则预览会"跳帧"（见该函数注释）。
                pos = self._smooth_audio_pos()
            else:
                # 音频放完 / 被停 → **画面停在音频实际结束处**，绝不用挂钟继续往前跑
                pos = self.audio.position_sec()
                if self._loop:
                    self._set_pos(0.0)                 # 循环：把音频也重起来（规格书 §6.18）
                    return
                self._stop_play()
                self._set_pos(pos, from_audio=True)
                return
        else:
            now = time.monotonic()
            dt = now - self._play_last
            self._play_last = now
            pos = self._transport_advance(dt)
        if pos >= total:
            if self._loop:
                self._set_pos(0.0)                     # 循环：重定位（音频也会重起）
                return
            self._stop_play()
            self._set_pos(total)
            return
        self._set_pos(pos, from_audio=self._audio_backed)
