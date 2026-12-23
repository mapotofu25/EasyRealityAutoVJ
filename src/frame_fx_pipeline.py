# -*- coding: utf-8 -*-
"""Off-tick post-processing for the legacy single-screen output route.

The render tick composes and color-grades the canvas, then submits it here.
One worker thread applies the GPU post-processing (or the CPU fallback) and
returns a fresh QImage; the engine publishes the previous tick's result, so
neither the GPU round-trip nor a CPU post-processing pass blocks the tick.
"""
from __future__ import annotations

import os
import threading
import time

import numpy as np
from PySide6.QtGui import QImage


def _effects_for(plan):
    if not plan:
        return []
    try:
        from postprocess import effect_strengths
        return effect_strengths(plan.get("postfx_cfg"), plan.get("mods"),
                                plan.get("effects_override"),
                                plan.get("filter_override"))
    except Exception:                                          # noqa: BLE001
        return []


def _gpu_ok(image, effects, allow_gpu):
    # Same eligibility rules as the synchronous AutoVJEngine._try_gpu_postfx.
    if not allow_gpu or not effects:
        return False
    if os.getenv("AUTOVJ_GPU_POSTFX") == "0":
        return False
    if not (640 * 360 <= image.width() * image.height() <= 2560 * 1440):
        return False
    if image.format() not in (QImage.Format_RGB32, QImage.Format_ARGB32,
                              QImage.Format_ARGB32_Premultiplied):
        return False
    if image.bytesPerLine() != image.width() * 4:
        return False
    if any(name in ("trails", "spectrum", "lens_distortion") for name, _ in effects):
        return False
    if len(effects) == 1 and effects[0][0] not in ("bloom", "softfocus",
                                                   "zoom_blur", "grain"):
        return False
    return True


def _flash(image, alpha):
    """Premultiplied white blend matching AutoVJEngine._paint_build_up_flash."""
    try:
        if not alpha or image is None:
            return image
        a = max(0.0, min(1.0, float(alpha) / 255.0))
        if a <= 0.0:
            return image
        import cv2
        h, w = int(image.height()), int(image.width())
        bpl = int(image.bytesPerLine())
        if h <= 0 or w <= 0 or bpl != w * 4:
            return image
        arr = np.frombuffer(image.bits(), dtype=np.uint8,
                            count=bpl * h).reshape(h, w, 4)
        white = np.full((h, w, 4), 255, dtype=np.uint8)
        cv2.addWeighted(arr, 1.0 - a, white, a, 0.0, dst=arr)
    except Exception:                                          # noqa: BLE001
        pass
    return image


class FrameFxPipeline:
    def __init__(self, log_fn=None):
        self._cv = threading.Condition()
        self._job = None
        self._result = None
        self._busy = False
        self._closed = False
        self._seq = 0
        self._log_fn = log_fn
        self._gpu_logged = False
        self._err_logged = False
        self._thread = threading.Thread(target=self._run, name="AVJ-frame-fx",
                                        daemon=True)
        self._thread.start()

    def submit(self, image, plan=None, gpu_worker=None, allow_gpu=True,
               alpha=False, flash=0):
        with self._cv:
            while (self._busy or self._job is not None) and not self._closed:
                self._cv.wait(0.05)
            if self._closed:
                return None
            self._seq += 1
            self._job = (self._seq, image, plan, gpu_worker, bool(allow_gpu),
                         bool(alpha), int(flash or 0))
            self._busy = True
            self._cv.notify_all()
            return self._seq

    def collect(self, seq, timeout=0.2):
        end = time.monotonic() + max(0.0, timeout)
        with self._cv:
            while True:
                if self._result is not None and self._result[0] == seq:
                    out = self._result[1]
                    self._result = None
                    return out
                rem = end - time.monotonic()
                if rem <= 0:
                    return None
                self._cv.wait(rem)

    def close(self):
        with self._cv:
            self._closed = True
            self._cv.notify_all()
        try:
            self._thread.join(0.5)
        except Exception:                                      # noqa: BLE001
            pass

    def _log(self, msg):
        if self._log_fn is None:
            return
        try:
            self._log_fn(msg)
        except Exception:                                      # noqa: BLE001
            pass

    def _run(self):
        while True:
            with self._cv:
                while self._job is None and not self._closed:
                    self._cv.wait(0.2)
                if self._closed and self._job is None:
                    return
                job = self._job
                self._job = None
            seq, image, plan, gpu_worker, allow_gpu, alpha, flash = job
            try:
                out = self._process(image, plan, gpu_worker, allow_gpu, alpha, flash)
            except Exception as exc:                           # noqa: BLE001
                if not self._err_logged:
                    self._err_logged = True
                    self._log("[FFX] fallback err=%s" % type(exc).__name__)
                try:
                    out = _flash(image.copy(), flash) if image is not None else None
                except Exception:                              # noqa: BLE001
                    out = None
            with self._cv:
                self._result = (seq, out)
                self._busy = False
                self._cv.notify_all()

    def _process(self, image, plan, gpu_worker, allow_gpu, alpha, flash):
        if image is None or image.isNull():
            return None
        effects = _effects_for(plan)
        if effects and _gpu_ok(image, effects, allow_gpu) and gpu_worker is not None:
            err = getattr(gpu_worker, "error", None)
            ready = getattr(gpu_worker, "ready", None)
            if err is None and (ready is None or ready.done()):
                try:
                    gplan = {"effects": effects,
                             "seed": int(plan.get("seed", 0) or 0),
                             "spectrum": plan.get("spectrum"),
                             "reset_trails": bool(plan.get("reset_trails"))}
                    handle = QImage(image)   # shallow handle; engine canvas stays untouched
                    done = gpu_worker.apply(handle, gplan, alpha, timeout=0.1)
                    if done:
                        if not self._gpu_logged:
                            self._gpu_logged = True
                            self._log("[GPU] 后处理启动 status=ok")
                        return _flash(handle, flash)
                except Exception:                              # noqa: BLE001
                    pass
        if effects:
            from postprocess import postfx_effects_bgr, write_back_bgr
            out = image.copy()           # fresh QImage decoupled from the canvas
            bgr, changed = postfx_effects_bgr(out, None, **plan)
            if changed and bgr is not None:
                write_back_bgr(out, bgr)
            return _flash(out, flash)
        return _flash(image.copy(), flash)
