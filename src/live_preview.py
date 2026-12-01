"""One silent video decoder and one replaceable frame, independent of widgets."""
from __future__ import annotations

import logging
import threading
import time
import traceback

import av
import numpy as np
from PySide6.QtGui import QImage

LOG = logging.getLogger(__name__)

#: 单次请求多久没有产出任何帧，就认为解码线程被原生调用卡住（原生 FFmpeg 调用无法从
#: Python 侧中止）。超过时限后换一个新线程接管最新请求，避免一次卡死就要重启程序。
FIRST_FRAME_TIMEOUT = 4.0
#: 被判定卡住而放弃的旧线程最多保留几个引用（旧线程可能仍卡在原生调用里，无法回收）。
MAX_RETIRED_THREADS = 2
#: 打开/读取超时（秒）：对网络或慢速协议源生效；本地文件协议会忽略。
IO_TIMEOUT = 5.0
#: 悬停预览只显示缩略图尺寸，按这个上限缩放，避免 4K/DXV 每帧搬大图。
MAX_FRAME_WIDTH = 640
MAX_FRAME_HEIGHT = 360


def image_from_rgba(pixels):
    """把 rgba 像素转成独立的 QImage。

    ⚠ 必须容忍**行宽补齐**：FFmpeg 会把 linesize 对齐到 32 字节，例如 450×360 的
    rgba 帧是 1800 字节/行，但 `to_ndarray()` 给出 strides=(1808, 4, 1)、
    `flags["C_CONTIGUOUS"] == False`。此时 `QImage(pixels.data, ...)` 会抛
    `BufferError: memoryview: underlying buffer is not C-contiguous`。这个异常不在
    `LivePreview._run` 的捕获列表里时曾把解码线程打死，导致整个进程后续悬停预览
    再也不刷新（用户报「要重启软件才有」——DXV 素材 720×576→450×360 就会触发）。
    """
    if not pixels.flags["C_CONTIGUOUS"]:
        pixels = np.ascontiguousarray(pixels)
    return QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.strides[0],
                  QImage.Format_RGBA8888).copy()


class LivePreview:
    def __init__(self, first_frame_timeout=None, max_retired=None):
        self._condition = threading.Condition()
        self._request = None
        self._generation = 0
        self._latest = None
        self._active = False
        self._active_thread = None
        self._stopped = False
        self._thread = None
        self._progress_at = 0.0
        self._retired = []
        self._frames = 0
        self._last_error = None
        self._first_frame_timeout = float(first_frame_timeout or FIRST_FRAME_TIMEOUT)
        self._max_retired = int(max_retired if max_retired is not None else MAX_RETIRED_THREADS)

    def request(self, path=None):
        with self._condition:
            self._generation += 1
            token = self._generation
            self._request = (token, str(path)) if path and not self._stopped else None
            self._latest = None
            if self._request is not None:
                self._ensure_thread_locked()
            self._condition.notify_all()
            return token

    def take_frame(self):
        with self._condition:
            result, self._latest = self._latest, None
            return result

    @property
    def idle(self):
        with self._condition:
            return not self._active and self._request is None

    def stats(self):
        """供探针/测试取证：线程存活、卡住判定、放弃线程数、最近错误。"""
        with self._condition:
            thread = self._thread
            return {
                "thread_alive": bool(thread is not None and thread.is_alive()),
                "active": bool(self._active),
                "pending": self._request is not None,
                "retired": len(self._retired),
                "frames": int(self._frames),
                "stalled": bool(self._active and self._stalled_locked()),
                "last_error": self._last_error,
            }

    def ensure_healthy(self):
        """自检并换掉死掉/卡死的解码线程，返回是否做了更换。

        扫描、打标、转码等后台重负载结束后调用；正常情况下它是空操作，不打断正在
        播放的预览。
        """
        with self._condition:
            if self._stopped:
                return False
            changed = False
            thread = self._thread
            if thread is None:
                changed = False
            elif not thread.is_alive():
                LOG.warning("Hover decoder thread exited; restarting it on demand")
                self._thread = None
                changed = True
            elif self._stalled_locked():
                self._retire_thread_locked("stalled")
                changed = True
            if changed and self._request is not None:
                self._start_thread_locked()
            return changed

    def close(self, timeout=1.5):
        # Native open/decode calls finish before cancellation can close their container.
        with self._condition:
            self._stopped = True
            self._request = None
            self._latest = None
            thread = self._thread
            self._thread = None
            self._retired = []
            self._condition.notify_all()
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                LOG.warning("Hover decoder is still finishing a native call after %.1fs", timeout)
                return False
        return True

    # ---- 线程生命周期（调用方须持有 self._condition）----
    def _ensure_thread_locked(self):
        thread = self._thread
        if thread is not None:
            if thread.is_alive():
                if not self._stalled_locked():
                    return
                self._retire_thread_locked("no progress for %.1fs" % self._first_frame_timeout)
            else:
                # 线程因未捕获异常退出：旧代码不重建线程，于是整个进程的悬停预览永久失效。
                LOG.warning("Hover decoder thread exited; starting a new one")
                self._thread = None
        self._start_thread_locked()

    def _start_thread_locked(self):
        self._progress_at = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="hover-preview", daemon=True)
        self._thread.start()

    def _retire_thread_locked(self, reason):
        thread, self._thread = self._thread, None
        if thread is not None:
            LOG.warning("Hover decoder gave up on a stuck thread (%s); restarting", reason)
        self._retired.append(thread)
        while len(self._retired) > self._max_retired:
            # 卡在原生调用里的线程无法从 Python 侧中止，只能丢弃引用避免无限增长。
            self._retired.pop(0)

    def _stalled_locked(self):
        if not self._active or self._thread is None:
            return False
        if self._active_thread is not self._thread:
            return False
        return time.monotonic() - self._progress_at > self._first_frame_timeout

    # ---- 解码线程 ----
    def _current(self, request):
        return (not self._stopped and self._request == request
                and self._thread is threading.current_thread())

    def _wait_until(self, request, deadline):
        with self._condition:
            while self._current(request):
                delay = deadline - time.monotonic()
                if delay <= 0:
                    return True
                self._condition.wait(delay)
            return False

    def _run(self):
        me = threading.current_thread()
        try:
            while True:
                with self._condition:
                    while self._request is None and not self._stopped:
                        self._condition.wait()
                    if self._stopped:
                        return
                    if self._thread is not me:
                        # 已被判定卡住并让位给新线程，旧线程就算从原生调用里回来也要退出。
                        return
                    request = self._request
                    self._active = True
                    self._active_thread = me
                    self._progress_at = time.monotonic()
                try:
                    self._decode(request)
                except Exception:                              # noqa: BLE001
                    # 悬停预览只是锦上添花，任何单个素材的解码失败都不允许永久废掉
                    # 整个进程的预览能力（旧代码只捕获部分异常，BufferError 曾打死线程）。
                    self._last_error = traceback.format_exc(limit=8)
                    LOG.exception("Live hover preview failed: %s", request[1])
                finally:
                    with self._condition:
                        if self._active_thread is me:
                            self._active = False
                            self._active_thread = None
                        if self._request == request:
                            self._request = None
        finally:
            with self._condition:
                if self._thread is me:
                    self._thread = None

    def _decode(self, request):
        with av.open(request[1], metadata_errors="replace", timeout=IO_TIMEOUT) as container:
            if not container.streams.video:
                raise ValueError("Media has no video stream")
            stream = container.streams.video[0]
            stream.codec_context.thread_count = 1
            fps = float(stream.average_rate or 30)
            while self._current(request):
                started = time.monotonic()
                first_pts = None
                last_shown = -1.0
                last_delivery = 0.0
                count = 0
                for frame in container.decode(stream):
                    if not self._current(request):
                        return
                    with self._condition:
                        self._progress_at = time.monotonic()
                    pts = float(frame.time) if frame.time is not None else count / max(fps, 1)
                    if first_pts is None:
                        first_pts = pts
                    position = max(0, pts - first_pts)
                    count += 1
                    if not self._wait_until(request, started + position):
                        return
                    # Decode sequentially, but do not convert/queue frames faster than the UI can use.
                    now = time.monotonic()
                    if (position - last_shown < 1 / 30 - .001
                            or (now - started - position > .25 and now - last_delivery < 1 / 30)):
                        continue
                    image = image_from_rgba(frame.reformat(
                        width=self._scaled(frame.width, MAX_FRAME_WIDTH),
                        height=self._scaled(frame.height, MAX_FRAME_HEIGHT),
                        format="rgba").to_ndarray())
                    with self._condition:
                        if not self._current(request):
                            return
                        self._latest = (request[0], image)
                        self._frames += 1
                        self._progress_at = time.monotonic()
                    last_shown = position
                    last_delivery = time.monotonic()
                if not count or not self._current(request):
                    return
                # Include the last frame's duration; a one-frame video must not busy-loop.
                if not self._wait_until(request, started + position + 1 / max(fps, 1)):
                    return
                container.seek(stream.start_time or 0, stream=stream, any_frame=False, backward=True)

    @staticmethod
    def _scaled(original, limit):
        scale = min(limit / original, 1.0) if original else 1.0
        return max(1, int(original * scale))
