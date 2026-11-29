"""One silent video decoder and one replaceable frame, independent of widgets."""
from __future__ import annotations

import logging
import threading
import time

import av
from PySide6.QtGui import QImage

LOG = logging.getLogger(__name__)


class LivePreview:
    def __init__(self):
        self._condition = threading.Condition()
        self._request = None
        self._generation = 0
        self._latest = None
        self._active = False
        self._stopped = False
        self._thread = None

    def request(self, path=None):
        with self._condition:
            self._generation += 1
            token = self._generation
            self._request = (token, str(path)) if path and not self._stopped else None
            self._latest = None
            if self._request and self._thread is None:
                self._thread = threading.Thread(target=self._run, name="hover-preview", daemon=True)
                self._thread.start()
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

    def close(self, timeout=1.5):
        # Native open/decode calls finish before cancellation can close their container.
        with self._condition:
            self._stopped = True
            self._request = None
            self._latest = None
            self._condition.notify_all()
        if self._thread:
            self._thread.join(timeout)
            if self._thread.is_alive():
                LOG.warning("Hover decoder is still finishing a native call after %.1fs", timeout)
                return False
        return True

    def _current(self, request):
        return not self._stopped and self._request == request

    def _wait_until(self, request, deadline):
        with self._condition:
            while self._current(request):
                delay = deadline - time.monotonic()
                if delay <= 0:
                    return True
                self._condition.wait(delay)
            return False

    def _run(self):
        while True:
            with self._condition:
                while self._request is None and not self._stopped:
                    self._condition.wait()
                if self._stopped:
                    return
                request = self._request
                self._active = True
            try:
                self._decode(request)
            except (OSError, ValueError, RuntimeError, av.FFmpegError):
                LOG.exception("Live hover preview failed: %s", request[1])
            finally:
                with self._condition:
                    self._active = False
                    if self._request == request:
                        self._request = None

    def _decode(self, request):
        with av.open(request[1], metadata_errors="replace") as container:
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
                    scale = min(640 / frame.width, 360 / frame.height, 1)
                    pixels = frame.reformat(width=max(1, int(frame.width * scale)),
                                            height=max(1, int(frame.height * scale)), format="rgba").to_ndarray()
                    image = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.strides[0],
                                   QImage.Format_RGBA8888).copy()
                    with self._condition:
                        if not self._current(request):
                            return
                        self._latest = (request[0], image)
                    last_shown = position
                    last_delivery = time.monotonic()
                if not count or not self._current(request):
                    return
                # Include the last frame's duration; a one-frame video must not busy-loop.
                if not self._wait_until(request, started + position + 1 / max(fps, 1)):
                    return
                container.seek(stream.start_time or 0, stream=stream, any_frame=False, backward=True)
